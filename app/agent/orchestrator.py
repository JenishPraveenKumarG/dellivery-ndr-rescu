import json
import logging
import time
from contextlib import closing
from dataclasses import replace
from datetime import date
from functools import partial

from app.agent import brand_config, address, dialogue, guardrails, languages, parser, prepaid, returns, states
from app.agent.llm import SlotModelError
from app.db import repo
from app.db.ai_usage import record_call
from app.db.schema import open_database
from app.tms.client import TmsClient, TmsError
from app.worker.opt_out import process_opt_out
from app.worker.recovery import process_booking


OPENINGS = {
    "FUTURE_DELIVERY_REQUESTED": "You asked for a later delivery. Which day and time would suit you?",
    "CUSTOMER_NOT_REACHABLE": "We missed you when we tried to deliver your order. Which day and time would work better?",
    "ADDRESS_ISSUE": "We had trouble finding your delivery address. " + address.OPENING,
    prepaid.REASON: "We couldn’t collect cash at delivery. " + prepaid.OPENING,
    returns.REASON: "Our driver marked the delivery as refused. " + returns.OPENING,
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
    def __init__(self, base_url, db_path=None, wait_seconds=20, slot_model=None, *, llm_dialogue=True, pricing=None):
        self.base_url = base_url
        self.db_path = db_path
        self.wait_seconds = wait_seconds
        self.pricing = pricing
        self.slot_model = slot_model
        self.dialogue_model = slot_model if llm_dialogue else None
        self.brand_defaults = {}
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
                brand = event.get("brand")
                policy = brand_config.lookup(database, client.tenant, brand, self.brand_defaults)
                action = brand_config.REQUIRED[event["reason_code"]]
                blocked = policy and action not in policy.allowed_actions
                if blocked:
                    opening = brand_config.HANDOFF_TEXT[policy.languages[0]]
                elif policy:
                    opening = languages.OPENINGS.get(event["reason_code"], {}).get(policy.languages[0], opening)
                if not blocked:
                    opening = languages.greeting(event, policy.languages[0] if policy else "en", opening)
                token = repo.start_conversation(database, client.tenant, event["ndr_id"], opening)
                conversation = repo.lookup_conversation(database, token)[0]
                paused = repo.automation_paused(database, conversation)
                if blocked and not paused:
                    brand_config.handoff(database, conversation, action, brand)
        self.keys[client.tenant] = client.key
        return token, [opening] if not paused else []

    def handle_message(self, conversation_id, text, *, language="auto"):
        with closing(open_database(self.db_path)) as database:
            row = repo.lookup_conversation(database, conversation_id)
            if row is None:
                raise ConversationError(404, "Conversation not found.")
            internal_id, tenant, reason, payload = row
            key = self.keys.get(tenant)
            is_stop = text.strip().casefold() in {"stop", "stop bhejna band karo"}
            with database:
                database.execute("BEGIN IMMEDIATE")
                already_stopped = repo.read_message(database, internal_id, "customer_stop")
                if not is_stop:
                    if already_stopped or repo.read_message(database, internal_id, "abuse_closed"):
                        return []
                    if not key:
                        raise ConversationError(409, "Start the conversation again with the same shipment and key.")
                brand = json.loads(payload).get("brand")
                policy = brand_config.lookup(database, tenant, brand, self.brand_defaults)
                automatic = language == "auto"
                previous = languages.selected(database, internal_id)
                if automatic:
                    language = parser.reply_language(text)
                    if language == "en" and reason == returns.REASON:
                        language = returns.requested_language(text) or language
                    if previous and (languages.is_neutral(text) or (text.isascii() and parser.is_action_confirmation(text))):
                        language = previous
                if policy and language not in policy.languages:
                    language = policy.languages[0]
                languages.remember(database, internal_id, language)
                stop_reply = languages.STOP.get(language, STOP_REPLY)
                if not already_stopped:
                    repo.seed_history(database, internal_id)
                    repo.append_history(database, internal_id, "customer", text)
                    turn_id = database.execute("SELECT last_insert_rowid()").fetchone()[0]
                if is_stop:
                    awb = json.loads(payload)["awb"]
                    repo.queue_opt_out(database, tenant, awb, internal_id)
                    if not already_stopped:
                        repo.append_history(database, internal_id, "assistant", stop_reply)
            if is_stop:
                if key:
                    process_opt_out(TmsClient(self.base_url, key, self.db_path), awb)
                return [] if already_stopped else [stop_reply]

            turn = None
            state = states.current_state(database, internal_id, reason)
            usage = partial(record_call, database, internal_id, pricing=self.pricing, turn_id=turn_id, task="draft")
            paused = repo.automation_paused(database, internal_id)
            if paused and repo.read_message(database, internal_id, "abuse_closed"):
                return []
            if not paused:
                decision = guardrails.check_reply(
                    text, self.dialogue_model, partial(usage, task="guardrail"), reason=reason, state=state,
                    preferred=language if policy or not automatic or language in {"te", "kn"} else None,
                )
                if decision:
                    kind, reply, *fallback = decision
                    with database:
                        database.execute("BEGIN IMMEDIATE")
                        if repo.automation_paused(database, internal_id):
                            return []
                        # Serialize the warning and the next turn, even for concurrent replies.
                        if kind == "frustration":
                            if repo.read_message(database, internal_id, "empathy_retry"):
                                kind, reply = "abuse", fallback[0]
                            else:
                                # Keep the actual question visible so a subsequent "yes" has a clear referent.
                                question = (repo.read_message(database, internal_id, "confirmation_prompt")
                                            or repo.read_message(database, internal_id, "first_message"))
                                if question:
                                    reply += " " + question
                                repo.save_message(database, internal_id, "empathy_retry", reply)
                                repo.record(database, internal_id, "empathy_retry", "Offered one retry after a delivery complaint")
                        if kind == "abuse":
                            repo.save_message(database, internal_id, "abuse_closed", reply)
                            repo.record(database, internal_id, "abuse_closed",
                                        "Chat ended after repeated hostility" if fallback else "Chat ended after abusive language")
                        elif kind == "off_topic":
                            database.execute("INSERT INTO topic_redirects (turn_id) VALUES (?)", (turn_id,))
                        repo.append_history(database, internal_id, "assistant", reply)
                    return [reply]
            action = brand_config.REQUIRED.get(reason)
            if policy and action not in policy.allowed_actions and not paused:
                with database:
                    database.execute("BEGIN IMMEDIATE")
                    if repo.automation_paused(database, internal_id):
                        return []
                    reply = brand_config.HANDOFF_TEXT[language]
                    brand_config.handoff(database, internal_id, action, brand)
                    repo.append_history(database, internal_id, "assistant", reply)
                return [reply]
            if self.dialogue_model:
                try:
                    today = parser.today_in_india()
                    choices = ()
                    if reason in dialogue.RESCHEDULE_REASONS:
                        offer = repo.slot_alternatives(database, internal_id)
                        if offer and offer[1] == today.isoformat():
                            choices = parser.alternative_dates(date.fromisoformat(offer[0]), today)
                    turn = dialogue.interpret(
                        self.dialogue_model, text, reason, state, today, partial(usage, task="interpret"), choices=choices,
                    )
                except SlotModelError as error:
                    logger.warning("Dialogue model unavailable: %s", error)
                    if paused:
                        return []
                    if not parser.is_action_confirmation(text):
                        raise ConversationError(503, "I couldn't process your reply right now. Try again, or type STOP to opt out.") from None
                if turn:
                    if automatic and language == "en" and turn.language != "en" and turn.safe_text and not languages.is_neutral(text):
                        language = turn.language if not policy or turn.language in policy.languages else policy.languages[0]
                        with database:
                            languages.remember(database, internal_id, language)
                    turn = replace(turn, language=language)
                if turn and turn.intent == "opt_out":
                    return self.stop_from_dialogue(database, internal_id, tenant, json.loads(payload)["awb"], key, reason, turn, usage)
            if paused or repo.automation_paused(database, internal_id):
                return []

            replies = self.automated_reply(database, internal_id, reason, payload, key, text, turn, usage)
            if repo.read_message(database, internal_id, "ops_handoff") == address.REVIEW:
                return replies
            verified = repo.read_message(database, internal_id, "confirmation")
            rendered = replies
            if turn and state != states.VERIFIED:
                current = states.current_state(database, internal_id, reason)
                rendered = [
                    dialogue.draft_reply(self.dialogue_model, turn, reply, reason, current, usage,
                                         tone=policy.tone if policy else "concise_professional",
                                         protect=current in {states.VERIFIED, states.AWAITING_CONFIRMATION})
                    if reply not in languages.QUESTIONS else reply
                    for reply in replies
                ]
            rendered = [languages.QUESTIONS.get(reply, {}).get(language, reply) for reply in rendered]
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
        reply = dialogue.draft_reply(self.dialogue_model, turn, languages.STOP.get(turn.language, STOP_REPLY), reason, "stopped", usage, protect=True)
        with database:
            repo.append_history(database, conversation, "assistant", reply)
        return [reply]

    def automated_reply(self, database, internal_id, reason, payload, key, text, turn=None, usage=None):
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
        confirmed_slot = parser.is_action_confirmation(text) or (
            state == states.AWAITING_CONFIRMATION and turn and turn.intent == "confirm"
            and not turn.proposal and turn.safe_text and dialogue.standalone_agreement(text)
        )
        if state in (states.AWAITING_REPLY, states.AWAITING_CONFIRMATION) and (not confirmed_slot or repo.slot_alternatives(database, internal_id)):
            if turn and turn.intent == "confirm" and state == states.AWAITING_CONFIRMATION and not turn.proposal:
                return [repo.read_message(database, internal_id, "confirmation_prompt") or ASK_FOR_SLOT]
            reply = self.revise_slot(database, internal_id, text, turn, usage)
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
                return self.revise_slot(database, internal_id, text, turn, usage) or [ASK_FOR_SLOT]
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
                    if language:
                        language = languages.selected(database, conversation) or language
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
                    language = languages.selected(database, conversation)
                    if ready and language in languages.ADDRESS_CHECK:
                        details = ", ".join(draft[field] for field in address.FIELDS)
                        prompt = languages.ADDRESS_CHECK[language].format(details=details)
                    if repo.save_address_revision(database, conversation, version, draft, ready, text, prompt):
                        return [prompt]
                    if repo.automation_paused(database, conversation):
                        return []
                    return ["A newer reply is being processed. Please check the latest address before confirming."]
        return [self.wait_for_booking(database, client, conversation, action="Address update")]

    def revise_slot(self, database, conversation, text, turn=None, usage=None):
        revision = repo.start_slot_revision(database, conversation)
        if revision is None:
            return None
        old_day, old_slot, version, old_preference = revision
        language = languages.selected(database, conversation) or "en"
        today = parser.today_in_india()
        try:
            parsed = turn.proposal if turn else parser.parse_slot(
                text, today, self.slot_model, include_unavailable=True, record_usage=partial(usage, task="slot") if usage else None,
            )
        except SlotModelError as error:
            logger.warning("Slot model unavailable: %s", error)
            raise ConversationError(503, MODEL_UNAVAILABLE) from None
        prompt = ASK_FOR_SLOT
        calendar_day = parser.explicit_calendar_day(text, today)
        if calendar_day:
            parsed = (calendar_day.isoformat(), None)
        offer = repo.slot_alternatives(database, conversation)
        requested = date.fromisoformat(parsed[0]) if parsed and parsed[0] else None
        if offer and not requested:
            requested = date.fromisoformat(offer[0])
            choices = parser.alternative_dates(requested, today)
            if (offer[1] == today.isoformat() and len(choices) == 1
                    and (parser.accepts_date_offer(text) or (turn and turn.intent == "confirm" and not parsed))):
                requested = choices[0]
                parsed = (requested.isoformat(), None)
        alternatives = None
        if requested and requested.weekday() == 6:
            choices = parser.alternative_dates(requested, today)
            day, slot, preference = None, None, None
            if offer and offer[1] == today.isoformat() and not (parsed and parsed[0]):
                slot, preference = old_slot, old_preference
                if parsed and parsed[1]:
                    slot = parsed[1]
                    preference = parsed[2] if len(parsed) > 2 else None
            if choices:
                alternatives = (requested.isoformat(), today.isoformat())
                if language in languages.SUNDAY:
                    labels = languages.OR[language].join(choice.isoformat() for choice in choices)
                    if slot:
                        label = parser.LOCAL_SLOTS[language][parser.SLOTS.index(slot)]
                        prompt = languages.CHOOSE_DAY[language].format(slot=label, choices=labels)
                    else:
                        prompt = languages.SUNDAY[language].format(day=requested, choices=labels)
                else:
                    prompt = parser.sunday_message(requested, choices, text, today)
        elif parsed is None:
            day, slot, preference = None, None, None
            if old_day and not old_slot and parser.allowed_date(date.fromisoformat(old_day), today):
                day = old_day
                prompt = f"For {day}, would you prefer morning, afternoon, or evening?"
        else:
            new_day, new_slot, *time_details = parsed
            preference = time_details[0] if time_details else None
            if not new_slot:
                preference = old_preference
            if offer and offer[1] != today.isoformat() and not new_slot:
                old_slot, preference = None, None
            if old_day and not parser.allowed_date(date.fromisoformat(old_day), today):
                old_day = None
            day, slot = new_day or old_day, new_slot or old_slot
            if day and slot:
                prompt = parser.slot_message(day, slot, text, preference=preference, language=language)
            elif day:
                prompt = f"For {day}, would you prefer morning, afternoon, or evening?"
            else:
                prompt = f"Which day works for the {slot} slot? I can check today through three days ahead, excluding Sundays."
        if prompt == ASK_FOR_SLOT:
            prompt = languages.WHEN.get(language, prompt)
        if day and not slot and language in languages.TIME:
            prompt = languages.TIME[language].format(day=day)
        elif slot and not day and not alternatives and language in languages.DAY:
            prompt = languages.DAY[language].format(slot=parser.LOCAL_SLOTS[language][parser.SLOTS.index(slot)])
        if repo.save_slot_revision(database, conversation, version, day, slot, text, prompt, preference=preference, alternatives=alternatives):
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
                if repo.read_message(database, conversation, "ops_handoff") == address.REVIEW:
                    return languages.ADDRESS_REVIEW[languages.selected(database, conversation) or "en"]
                raise ConversationError(409, f"{action} needs staff review.")
            next_retry = database.execute(
                "SELECT retry_at FROM booking_jobs WHERE conversation_id = ?", (conversation,)
            ).fetchone()[0]
            delay = max(0.05, next_retry - time.time())
            if time.monotonic() + delay > deadline:
                raise ConversationError(503, f"{action} is pending verification.", max(1, int(delay + 0.999)))
            time.sleep(delay)
