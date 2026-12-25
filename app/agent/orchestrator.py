import json
import logging
import time
from contextlib import closing
from datetime import date
from functools import partial

from app.agent import address, dialogue, parser, prepaid, returns, states
from app.agent.llm import SlotModelError
from app.db import repo
from app.db.ai_usage import record_call
from app.db.schema import open_database
from app.tms.client import TmsClient, TmsError
from app.worker.opt_out import process_opt_out
from app.worker.recovery import process_booking


OPENINGS = {
    "FUTURE_DELIVERY_REQUESTED": "You asked for a later delivery. When should we try again?",
    "CUSTOMER_NOT_REACHABLE": "We missed you. When can we try again?",
    "ADDRESS_ISSUE": address.OPENING,
    prepaid.REASON: prepaid.OPENING,
    returns.REASON: returns.OPENING,
}
RESCHEDULE_REASONS = {"FUTURE_DELIVERY_REQUESTED", "CUSTOMER_NOT_REACHABLE"}
ASK_FOR_SLOT = "Which day and time works for you? For example, tomorrow evening."
MODEL_UNAVAILABLE = "I couldn't look up a delivery slot right now. Please try your message again."
STOP_REPLY = "Sorry for the inconvenience. Thank you for your time. We’ll stop sending messages about this delivery."
logger = logging.getLogger("uvicorn.error")


class ConversationError(Exception):
    def __init__(self, status, message, retry_after=None):
        self.status = status
        self.retry_after = retry_after
        super().__init__(message)


class Orchestrator:
    def __init__(self, base_url, db_path=None, wait_seconds=20, slot_model=None, *, llm_dialogue=True):
        self.base_url = base_url
        self.db_path = db_path
        self.wait_seconds = wait_seconds
        self.slot_model = slot_model
        self.dialogue_model = slot_model if llm_dialogue else None
        self.keys = {}

    def start_conversation(self, awb, key):
        client = TmsClient(self.base_url, key, self.db_path)
        with closing(open_database(self.db_path)) as database:
            if repo.shipment_opt_out_queued(database, client.tenant, awb):
                self.keys[client.tenant] = key
                raise ConversationError(409, "Customer opted out.")
            existing = repo.find_existing_booking(database, client.tenant, awb)
            if existing:
                internal_id, token, state = existing
                shipment = client.shipment(awb)
                if shipment.get("opted_out"):
                    raise ConversationError(409, "Customer opted out.")
                self.keys[client.tenant] = key
                if repo.automation_paused(database, internal_id):
                    return token, []
                if state == states.FAILED:
                    state = process_booking(database, client, internal_id, shipment=shipment)
                if state == states.VERIFIED:
                    return token, [repo.read_message(database, internal_id, "confirmation")]
                if state == states.FAILED:
                    return token, ["This case needs staff review."]
                return token, ["Your update is pending verification."]

        events = client.iter_ndrs(awb=awb)
        event = next((event for event in events if event.get("awb") == awb and event.get("status") != "closed"), None)
        if event is None:
            raise ConversationError(404, "Open failed delivery not found.")
        return self.open_ndr_conversation(client, event)

    def start_fresh_conversation(self, key, reason=None):
        if reason and reason not in OPENINGS:
            raise ConversationError(422, "Unsupported demo failure reason.")
        reasons = {reason} if reason else RESCHEDULE_REASONS
        client = TmsClient(self.base_url, key, self.db_path)
        with closing(open_database(self.db_path)) as database:
            used_awbs = {
                awb for (awb,) in database.execute(
                    """SELECT n.awb FROM ndrs n JOIN conversations c
                       ON c.tenant_hash = n.tenant_hash AND c.ndr_id = n.ndr_id
                       WHERE n.tenant_hash = ?""",
                    (client.tenant,),
                )
            }
        for event in client.iter_ndrs(status="open", page=1, per_page=50):
            awb = event.get("awb")
            if not awb or awb in used_awbs or event.get("reason_code") not in reasons:
                continue
            try:
                shipment = client.shipment(awb)
            except TmsError as error:
                if error.status == 404:
                    continue
                raise
            if shipment.get("status") != "NDR" or shipment.get("next_attempt") or shipment.get("opted_out"):
                continue
            if reason == prepaid.REASON and not prepaid.can_switch(shipment):
                continue
            try:
                token, _ = self.open_ndr_conversation(client, event, shipment, require_unused=True)
            except ConversationError as error:
                if error.status == 409:
                    continue
                raise
            return token, awb
        description = {
            "ADDRESS_ISSUE": "address correction", prepaid.REASON: "cash-on-delivery", returns.REASON: "refused",
            "CUSTOMER_NOT_REACHABLE": "unreachable customer", "FUTURE_DELIVERY_REQUESTED": "later delivery",
        }.get(reason, "reschedule")
        raise ConversationError(404, f"No unused open {description} shipment was found.")

    def open_ndr_conversation(self, client, event, shipment=None, *, require_unused=False):
        opening = OPENINGS.get(event.get("reason_code"))
        if not opening:
            raise ConversationError(422, "This failure reason is not supported yet.")
        if shipment is None:
            shipment = client.shipment(event["awb"])
        if shipment.get("opted_out"):
            raise ConversationError(409, "Customer opted out.")
        if event.get("reason_code") == prepaid.REASON and not prepaid.can_switch(shipment):
            raise ConversationError(409, "This shipment is no longer eligible to switch to online payment.")
        if event.get("reason_code") == returns.REASON and shipment.get("status") != "NDR":
            raise ConversationError(409, "This shipment is no longer eligible for a return through this chat.")
        with closing(open_database(self.db_path)) as database:
            repo.save_ndrs(database, client.tenant, {"data": [event]})
            with database:
                database.execute("BEGIN IMMEDIATE")
                if repo.shipment_opt_out_queued(database, client.tenant, event["awb"]):
                    raise ConversationError(409, "Customer opted out.")
                if require_unused and database.execute(
                    """SELECT 1 FROM conversations c JOIN ndrs n
                       ON n.tenant_hash = c.tenant_hash AND n.ndr_id = c.ndr_id
                       WHERE c.tenant_hash = ? AND n.awb = ? LIMIT 1""", (client.tenant, event["awb"]),
                ).fetchone():
                    raise ConversationError(409, "This demo shipment already has a conversation.")
                token = repo.start_conversation(database, client.tenant, event["ndr_id"], opening)
            conversation = repo.lookup_conversation(database, token)[0]
            paused = repo.automation_paused(database, conversation)
        self.keys[client.tenant] = client.key
        return token, [] if paused else [opening]

    def handle_message(self, conversation_id, text):
        with closing(open_database(self.db_path)) as database:
            row = repo.lookup_conversation(database, conversation_id)
            if row is None:
                raise ConversationError(404, "Conversation not found.")
            internal_id, tenant, reason, payload = row
            key = self.keys.get(tenant)
            is_stop = text.strip().casefold() == "stop"
            with database:
                database.execute("BEGIN IMMEDIATE")
                already_stopped = repo.read_message(database, internal_id, "customer_stop")
                if not is_stop:
                    if already_stopped:
                        return []
                    if not key:
                        raise ConversationError(409, "Start the conversation again with the same shipment and key.")
                if not already_stopped:
                    repo.seed_history(database, internal_id)
                    repo.append_history(database, internal_id, "customer", text)
                if is_stop:
                    awb = json.loads(payload)["awb"]
                    repo.queue_opt_out(database, tenant, awb, internal_id)
                    if not already_stopped:
                        repo.append_history(database, internal_id, "assistant", STOP_REPLY)
            if is_stop:
                if key:
                    process_opt_out(TmsClient(self.base_url, key, self.db_path), awb)
                return [] if already_stopped else [STOP_REPLY]

            turn = None
            state = states.current_state(database, internal_id, reason)
            usage = partial(record_call, database, internal_id)
            paused = repo.automation_paused(database, internal_id)
            if self.dialogue_model:
                try:
                    turn = dialogue.interpret(self.dialogue_model, text, reason, state, parser.today_in_india(), usage)
                except SlotModelError as error:
                    logger.warning("Dialogue model unavailable: %s", error)
                    if paused:
                        return []
                    if not parser.is_action_confirmation(text):
                        raise ConversationError(503, "I couldn't process your reply right now. Try again, or type STOP to opt out.") from None
                if turn and turn.intent == "opt_out":
                    return self.stop_from_dialogue(database, internal_id, tenant, json.loads(payload)["awb"], key, reason, turn, usage)
            if paused or repo.automation_paused(database, internal_id):
                return []

            replies = self.automated_reply(database, internal_id, reason, payload, key, text, turn)
            verified = repo.read_message(database, internal_id, "confirmation")
            rendered = replies
            if turn and state != states.VERIFIED:
                current = states.current_state(database, internal_id, reason)
                rendered = [
                    dialogue.draft_reply(self.dialogue_model, turn, reply, reason, current, usage,
                                         protect=current in {states.VERIFIED, states.AWAITING_CONFIRMATION})
                    for reply in replies
                ]
            with database:
                database.execute("BEGIN IMMEDIATE")
                if repo.automation_paused(database, internal_id):
                    return []
                for original, reply in zip(replies, rendered):
                    if original != verified:
                        repo.append_history(database, internal_id, "assistant", reply)
                    elif reply != original:
                        database.execute("UPDATE chat_messages SET text = ? WHERE conversation_id = ? AND kind = 'confirmation' AND text = ?",
                                         (reply, internal_id, original))
                        database.execute("""UPDATE conversation_history SET text = ? WHERE id = (
                            SELECT MAX(id) FROM conversation_history WHERE conversation_id = ? AND actor = 'assistant' AND text = ?
                        )""", (reply, internal_id, original))
            return rendered

    def stop_from_dialogue(self, database, conversation, tenant, awb, key, reason, turn, usage):
        with database:
            database.execute("BEGIN IMMEDIATE")
            if repo.read_message(database, conversation, "customer_stop"):
                return []
            repo.queue_opt_out(database, tenant, awb, conversation)
        if key:
            process_opt_out(TmsClient(self.base_url, key, self.db_path), awb)
        reply = dialogue.draft_reply(self.dialogue_model, turn, STOP_REPLY, reason, "stopped", usage, protect=True)
        with database:
            repo.append_history(database, conversation, "assistant", reply)
        return [reply]

    def automated_reply(self, database, internal_id, reason, payload, key, text, turn=None):
        state = states.current_state(database, internal_id, reason)
        if reason == "ADDRESS_ISSUE":
            client = TmsClient(self.base_url, key, self.db_path)
            return self.handle_address(database, internal_id, state, text, json.loads(payload), client)
        if reason == prepaid.REASON:
            if state == states.AWAITING_CONFIRMATION:
                if text.strip().casefold() == "no" or (turn and turn.intent == "decline"):
                    return ["Okay, cash on delivery stays in place. If you prefer online payment later, type yes to confirm."]
                if not parser.is_action_confirmation(text):
                    return [prepaid.OPENING]
                if not repo.queue_prepaid_update(database, internal_id):
                    return []
            client = TmsClient(self.base_url, key, self.db_path)
            return [self.wait_for_booking(database, client, internal_id, action="Payment mode update")]
        if reason == returns.REASON:
            return self.handle_return(database, internal_id, text, key, turn)
        if state in (states.AWAITING_REPLY, states.AWAITING_CONFIRMATION) and not parser.is_confirmation(text):
            if turn and turn.intent == "confirm" and state == states.AWAITING_CONFIRMATION and not turn.proposal:
                return [repo.read_message(database, internal_id, "confirmation_prompt") or ASK_FOR_SLOT]
            reply = self.revise_slot(database, internal_id, text, turn)
            if reply is not None:
                return reply
        elif state == states.AWAITING_REPLY:
            return [repo.read_message(database, internal_id, "confirmation_prompt") or ASK_FOR_SLOT]
        elif state == states.AWAITING_CONFIRMATION:
            proposal = repo.get_proposal(database, internal_id)
            if not proposal:
                return [ASK_FOR_SLOT]
            day, slot, preference = proposal
            if not parser.allowed_date(date.fromisoformat(day), parser.today_in_india()):
                return self.revise_slot(database, internal_id, text, turn) or [ASK_FOR_SLOT]
            if not repo.queue_booking(database, internal_id, day, slot, preference=preference, require_proposal=True):
                return ["The slot changed. Please review the latest proposal before confirming."]
        client = TmsClient(self.base_url, key, self.db_path)
        return [self.wait_for_booking(database, client, internal_id)]

    def handle_return(self, database, conversation, text, key, turn=None):
        with database:
            database.execute("BEGIN IMMEDIATE")
            if repo.automation_paused(database, conversation):
                return []
            state = states.current_state(database, conversation, returns.REASON)
            if state in (states.AWAITING_REPLY, states.AWAITING_CONFIRMATION):
                if state == states.AWAITING_CONFIRMATION and parser.is_action_confirmation(text):
                    repo.queue_confirmed_action(
                        database, conversation, {"reason": returns.REASON},
                        "return_requested", "Customer confirmed return to sender",
                    )
                else:
                    language = returns.requested_language(text)
                    if turn and turn.intent == "return":
                        language = turn.language
                    database.execute(
                        "DELETE FROM chat_messages WHERE conversation_id = ? AND kind IN ('return_proposal', 'confirmation_prompt')",
                        (conversation,),
                    )
                    if not language:
                        if " ".join(parser.words(text)) in returns.KEEP or (turn and turn.intent == "keep"):
                            return ["Okay, you can keep the parcel. Contact delivery support to arrange another attempt."]
                        return [returns.OPENING]
                    repo.save_message(database, conversation, "return_proposal", language)
                    prompt = returns.PROMPTS[language]
                    repo.save_message(database, conversation, "confirmation_prompt", prompt)
                    return [prompt]
        client = TmsClient(self.base_url, key, self.db_path)
        return [self.wait_for_booking(database, client, conversation, action="Return request")]

    def handle_address(self, database, conversation, state, text, event, client):
        if state in (states.AWAITING_REPLY, states.AWAITING_CONFIRMATION):
            if address.is_confirmation(text):
                if state != states.AWAITING_CONFIRMATION or not repo.queue_address_update(database, conversation):
                    return [repo.read_message(database, conversation, "confirmation_prompt") or address.OPENING]
            else:
                revision = repo.begin_address_revision(database, conversation)
                if revision is not None:
                    draft, version = revision
                    saved_address = event.get("address") or {}
                    if not draft.get("city") and saved_address.get("city"):
                        draft["city"] = saved_address["city"]
                    updates = address.parse_fields(text, draft)
                    draft.update(updates)
                    missing = next((field for field in address.FIELDS if not draft.get(field)), None)
                    ready = False
                    if address.needs_street(draft.get("line1")):
                        prompt = address.STREET_QUESTION
                    elif missing:
                        prompt = address.QUESTIONS[missing]
                    elif not updates:
                        prompt = "What needs to change? Please send the corrected details, such as pincode: 560001."
                    elif not address.PINCODE.fullmatch(draft["pincode"]):
                        draft.pop("pincode")
                        prompt = address.QUESTIONS["pincode"]
                    else:
                        try:
                            ready = client.pincode_serviceable(draft["pincode"])
                        except (TmsError, OSError, ValueError):
                            prompt = "I couldn't check that pincode right now. Please send the pincode again."
                        else:
                            if ready:
                                prompt = address.confirm_prompt(draft)
                            else:
                                draft.pop("pincode")
                                prompt = "That pincode isn't serviceable. What is the correct six-digit pincode?"
                    if repo.save_address_revision(database, conversation, version, draft, ready, text, prompt):
                        return [prompt]
                    if repo.automation_paused(database, conversation):
                        return []
                    return ["A newer reply is being processed. Please check the latest address before confirming."]
        return [self.wait_for_booking(database, client, conversation, action="Address update")]

    def revise_slot(self, database, conversation, text, turn=None):
        revision = repo.start_slot_revision(database, conversation)
        if revision is None:
            return None
        old_day, old_slot, version, old_preference = revision
        today = parser.today_in_india()
        try:
            parsed = turn.proposal if turn else parser.parse_slot(
                text, today, self.slot_model, record_usage=partial(record_call, database, conversation),
            )
        except SlotModelError as error:
            logger.warning("Slot model unavailable: %s", error)
            raise ConversationError(503, MODEL_UNAVAILABLE) from None
        if parsed is None:
            day, slot, prompt = None, None, ASK_FOR_SLOT
            preference = None
        else:
            new_day, new_slot, *time_details = parsed
            preference = time_details[0] if time_details else None
            if not new_slot:
                preference = old_preference
            if old_day and not parser.allowed_date(date.fromisoformat(old_day), today):
                old_day = None
            day, slot = new_day or old_day, new_slot or old_slot
            if day and slot:
                prompt = parser.slot_message(day, slot, text, preference=preference)
            elif day:
                prompt = f"For {day}, would you prefer morning, afternoon, or evening?"
            else:
                prompt = f"Which day works for the {slot} slot? I can check today through three days ahead, excluding Sundays."
        if repo.save_slot_revision(database, conversation, version, day, slot, text, prompt, preference=preference):
            return [prompt]
        if repo.automation_paused(database, conversation):
            return []
        return ["A newer reply is being processed. Please check the latest slot before confirming."]

    def wait_for_booking(self, database, client, conversation, *, action="Booking"):
        deadline = time.monotonic() + self.wait_seconds
        while True:
            state = process_booking(database, client, conversation)
            if state == states.VERIFIED:
                return repo.read_message(database, conversation, "confirmation")
            if state == states.FAILED:
                raise ConversationError(409, f"{action} needs staff review.")
            next_retry = database.execute(
                "SELECT retry_at FROM booking_jobs WHERE conversation_id = ?", (conversation,)
            ).fetchone()[0]
            delay = max(0.05, next_retry - time.time())
            if time.monotonic() + delay > deadline:
                raise ConversationError(503, f"{action} is pending verification.", max(1, int(delay + 0.999)))
            time.sleep(delay)
