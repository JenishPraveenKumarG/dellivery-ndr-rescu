"""Browser-only demo routes scoped to one server-configured sandbox shipment."""

import json
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.agent import brand_config, languages, prepaid, returns
from app.agent.states import current_state
from app.db.repo import automation_paused, read_message, tenant_hash
from app.db.schema import open_database


router = APIRouter(prefix="/api/customer/conversations")


class CustomerReply(BaseModel):
    language: Literal["auto", "en", "ta", "te", "hi", "kn", "hinglish"] = "auto"
    text: str = Field(min_length=1, max_length=600)


def conversation_view(request, token, after=None):
    key, awb = request.app.state.customer_shipment
    return chat_view(request.app.state.agent.db_path, token, tenant_hash(key), after=after, awb=awb, defaults=request.app.state.agent.brand_defaults)


def chat_view(db_path, token, tenant, *, after=None, awb=None, defaults=None, mark_reminders=False):
    with closing(open_database(db_path)) as database:
        row = database.execute(
            """SELECT c.id, n.reason_code, n.awb, n.tms_payload FROM conversation_tokens t
               JOIN conversations c ON c.id = t.conversation_id
               JOIN ndrs n ON n.tenant_hash = c.tenant_hash AND n.ndr_id = c.ndr_id
               WHERE t.token = ? AND n.tenant_hash = ? AND (? IS NULL OR n.awb = ?)""",
            (token, tenant, awb, awb),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Conversation not found.")
        conversation, reason, awb, payload = row
        event = json.loads(payload)
        brand = event.get("brand")
        state = current_state(database, conversation, reason)
        if read_message(database, conversation, "customer_stop"):
            state = "stopped"
        elif read_message(database, conversation, "abuse_closed"):
            state = "guardrails"
        elif automation_paused(database, conversation):
            state = "staff"
        if after is None:
            history = database.execute(
                """SELECT id, actor, text FROM conversation_history
                   WHERE conversation_id = ? ORDER BY id""", (conversation,),
            ).fetchall()
        else:
            history = database.execute(
                """SELECT id, actor, text FROM conversation_history WHERE conversation_id = ?
                   AND id > ? AND (actor IN ('staff', 'reminder') OR (
                       ? = 'verified' AND actor = 'assistant' AND text = (
                           SELECT text FROM chat_messages WHERE conversation_id = ? AND kind = 'confirmation'
                       )
                   )) ORDER BY id""", (conversation, after, state, conversation),
            ).fetchall()
        messages = []
        for _, actor, text in history:
            message = {"role": "assistant" if actor == "reminder" else actor, "text": text}
            if mark_reminders and actor == "reminder":
                message["reminder"] = True
            messages.append(message)
        cursor = history[-1][0] if history else after or 0
        if after is not None:
            return {"state": state, "messages": messages, "cursor": cursor}
        if not messages:
            for kind, role in (
                ("first_message", "assistant"), ("customer_reply", "customer"),
                ("confirmation_prompt", "assistant"), ("confirmation", "assistant"),
            ):
                text = read_message(database, conversation, kind)
                if text:
                    messages.append({"role": role, "text": text})
        view = {"conversation_id": token, "awb": awb, "state": state, "messages": messages}
        if messages and messages[0]["role"] == "assistant" and messages[0]["text"] == read_message(database, conversation, "first_message"):
            openings = languages.OPENINGS.get(reason, {})
            policy = brand_config.lookup(database, tenant, brand, defaults or {})
            if policy:
                openings = {code: value for code, value in openings.items() if code in policy.languages}
            if read_message(database, conversation, "ops_handoff") != "brand_policy":
                view["openings"] = {code: languages.greeting(event, code, text) for code, text in openings.items()}
        view["reply_language"] = languages.selected(database, conversation) or "en"
        view["cursor"] = cursor
        if reason == "ADDRESS_ISSUE":
            view["flow"] = "address"
        elif reason == prepaid.REASON:
            view["flow"] = "prepaid"
        elif reason == returns.REASON:
            view["flow"] = "return"
        if state == "awaiting_reply" and database.execute(
            "SELECT 1 FROM slot_drafts WHERE conversation_id = ? AND date IS NOT NULL AND slot IS NULL",
            (conversation,),
        ).fetchone():
            view["needs_time"] = True
        return view


@router.post("")
def start(request: Request):
    state = request.app.state
    with state.customer_selection_lock:
        key, awb = state.customer_shipment
        if not key or not awb:
            raise HTTPException(503, "No test shipment has been configured.")
        token = getattr(state, "customer_auto_token", None)
        if token is None and awb.lower() == "auto":
            token, selected_awb = state.agent.start_fresh_conversation(key, state.customer_reason)
            state.customer_shipment = (key, selected_awb)
            state.customer_auto_token = token
    if token is None:
        token, _ = state.agent.start_conversation(awb, key)
    view = conversation_view(request, token)
    if not hasattr(state, "ops_tenant"):
        view.pop("cursor")
        view.pop("openings", None)
        view.pop("reply_language", None)
    return view


@router.post("/{token}/messages")
def reply(token: str, body: CustomerReply, request: Request):
    conversation_view(request, token)
    replies = request.app.state.agent.handle_message(token, body.text, language=body.language)
    view = conversation_view(request, token)
    return chat_reply(view, replies, body)


def chat_reply(view, replies, body: CustomerReply):
    result = {"state": view["state"], "messages": [{"role": "assistant", "text": text} for text in replies]}
    if "language" in body.model_fields_set:
        result["reply_language"] = view["reply_language"]
    if view.get("needs_time"):
        result["needs_time"] = True
    return result


@router.get("/{token}/updates")
def updates(token: str, request: Request, after: int = Query(default=0, ge=0)):
    return conversation_view(request, token, after)
