"""Staff queue and replies for the configured Dellivery tenant."""

import json
import math
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from statistics import median
from secrets import compare_digest, token_urlsafe
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, SecretStr

from app.agent import address, brand_config, languages, states
from app.worker.recovery import process_booking
from app.api.customer import CustomerReply, chat_reply, chat_view
from app.db import ai_usage, repo
from app.worker.reminders import handoff
from app.db.schema import open_database
from app.tms.client import LOCAL_URL, TmsClient, TmsError
from app.worker.ndr_sync import queue_sync, sync_status


router = APIRouter(prefix="/api/ops")
SESSION_COOKIE = "dellivery_ops"
SESSION_SECONDS = 8 * 60 * 60
PAGE_SIZE = 50
INDIA_TIME = timezone(timedelta(hours=5, minutes=30))


def order_summary(event):
    """Only project catalog names and quantities into staff views."""
    brand = languages.order_label({"brand": event.get("brand")})
    items = event.get("items")
    products = []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name.strip() or "@" in name or "://" in name or sum(c.isdigit() for c in name) >= 7:
                continue
            name = " ".join(name.split())[:100]
            quantity = item.get("qty")
            if isinstance(quantity, int) and 1 < quantity <= 999:
                name += f" × {quantity}"
            products.append(name)
    if brand and (not products or not products[0].casefold().startswith(brand.casefold())):
        products.insert(0, brand)
    return " · ".join(products) or None


CASE_QUERY = """
    SELECT c.id, n.ndr_id, n.awb, n.reason_code AS reason, first.created_at AS contacted_at,
           order_summary(n.tms_payload) AS product,
           json_extract(n.tms_payload, '$.address.city') AS city,
           json_extract(n.tms_payload, '$.attempt_no') AS attempt_no,
           json_extract(n.tms_payload, '$.attempted_at') AS attempted_at,
           handoff.created_at AS handoff_at, handoff.text AS handoff_reason,
           substr(voice.text, 34) AS call_phase,
           confirmed.created_at AS resolved_at, d.status AS delivery_status,
           CASE WHEN stopped.kind IS NOT NULL THEN 'stopped'
                WHEN EXISTS (SELECT 1 FROM chat_messages m WHERE m.conversation_id = c.id AND m.kind = 'abuse_closed') THEN 'guardrails'
                WHEN takeover.kind IS NOT NULL THEN 'staff'
                WHEN handoff.kind IS NOT NULL THEN 'needs_staff'
                WHEN job.state = 'verified' THEN 'resolved'
                WHEN job.state = 'failed' THEN 'needs_staff'
                WHEN job.state = 'pending' THEN 'verifying'
                WHEN voice.kind IS NOT NULL THEN 'calling'
                WHEN last_turn.actor IN ('assistant', 'reminder')
                     AND last_turn.created_at <= datetime('now', '-15 seconds')
                     AND EXISTS (SELECT 1 FROM conversation_history h
                                 WHERE h.conversation_id=c.id AND h.actor='customer') THEN 'call_due'
                WHEN reminder.kind IS NOT NULL AND last_turn.actor='reminder' THEN 'reminded'
                WHEN c.id IS NULL AND n.tms_status = 'closed' THEN 'closed'
                WHEN c.id IS NULL THEN 'not_contacted'
                ELSE 'open' END AS state,
           CAST(strftime('%s', confirmed.created_at) - strftime('%s', first.created_at) AS INTEGER) AS resolution_seconds
    FROM ndrs n
    LEFT JOIN conversations c ON c.id = (
        SELECT MAX(previous.id) FROM conversations previous
        WHERE previous.tenant_hash = n.tenant_hash AND previous.ndr_id = n.ndr_id
    )
    LEFT JOIN booking_jobs job ON job.conversation_id = c.id
    LEFT JOIN delivery_checks d ON d.conversation_id = c.id
    LEFT JOIN chat_messages first ON first.conversation_id = c.id AND first.kind = 'first_message'
    LEFT JOIN chat_messages confirmed ON confirmed.conversation_id = c.id AND confirmed.kind = 'confirmation'
    LEFT JOIN chat_messages stopped ON stopped.conversation_id = c.id AND stopped.kind = 'customer_stop'
    LEFT JOIN chat_messages takeover ON takeover.conversation_id = c.id AND takeover.kind = 'ops_takeover'
    LEFT JOIN chat_messages handoff ON handoff.conversation_id = c.id AND handoff.kind = 'ops_handoff'
    LEFT JOIN conversation_history last_turn ON last_turn.id = (
        SELECT MAX(h.id) FROM conversation_history h WHERE h.conversation_id=c.id
    )
    LEFT JOIN chat_messages voice ON voice.conversation_id = c.id AND voice.kind = 'voice_call'
    LEFT JOIN chat_messages reminder ON reminder.conversation_id = c.id AND reminder.kind = 'reminder'
    WHERE n.tenant_hash = ?
"""


class SignIn(BaseModel):
    username: str
    password: SecretStr


def session_hash(token):
    return sha256(token.encode()).hexdigest()


@router.post("/login")
def login(body: SignIn, request: Request, response: Response):
    config = request.app.state
    user_matches = compare_digest(body.username.encode(), config.ops_admin_user.encode())
    password_matches = compare_digest(body.password.get_secret_value().encode(), config.ops_admin_password.encode())
    if not (user_matches and password_matches):
        raise HTTPException(401, "Check your username and password and try again.")
    token = token_urlsafe(32)
    now = int(time.time())
    with closing(open_database(config.agent.db_path)) as database, database:
        database.execute("DELETE FROM ops_sessions WHERE expires_at <= ?", (now,))
        database.execute(
            "INSERT INTO ops_sessions VALUES (?, ?, ?)",
            (session_hash(token), config.ops_tenant, now + SESSION_SECONDS),
        )
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_SECONDS, path="/api/ops",
        httponly=True, samesite="strict", secure=request.url.scheme == "https",
    )
    return {"username": config.ops_admin_user}


@router.post("/logout")
def logout(request: Request, response: Response):
    config = request.app.state
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with closing(open_database(config.agent.db_path)) as database, database:
            database.execute("DELETE FROM ops_sessions WHERE session_hash = ?", (session_hash(token),))
    response.delete_cookie(SESSION_COOKIE, path="/api/ops", httponly=True, samesite="strict")
    return {"signed_out": True}


@contextmanager
def staff_database(request):
    config = request.app.state
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Sign in to open delivery operations.")
    with closing(open_database(config.agent.db_path)) as database:
        session = database.execute(
            "SELECT 1 FROM ops_sessions WHERE session_hash = ? AND tenant_hash = ? AND expires_at > ?",
            (session_hash(token), config.ops_tenant, int(time.time())),
        ).fetchone()
        if session is None:
            raise HTTPException(401, "Sign in to open delivery operations.")
        database.row_factory = sqlite3.Row
        database.create_function("order_summary", 1, lambda payload: order_summary(json.loads(payload)), deterministic=True)
        yield database, config.ops_tenant


@router.get("/brands")
def brands(request: Request):
    with staff_database(request) as (database, tenant):
        return brand_config.listing(database, tenant, request.app.state.agent.brand_defaults)


@router.post("/brands")
def update_brand(body: brand_config.Update, request: Request):
    with staff_database(request) as (database, tenant), database:
        brand_config.save(database, tenant, body)
        return dict(body.model_dump(), customized=True)


class ScenarioRequest(BaseModel):
    reason: Literal[
        "CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED", "ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED",
    ]


@router.post("/scenarios")
def start_scenario(body: ScenarioRequest, request: Request):
    with staff_database(request) as (database, tenant):
        config = request.app.state
        try:
            token, _ = config.agent.start_fresh_conversation(config.ops_tms_key, body.reason)
        except TmsError as error:
            if error.status == 429:
                wait = max(1, math.ceil(error.retry_after))
                raise HTTPException(
                    429, f"Delivery system rate limit reached while finding a case. Try again in {wait} seconds.",
                    headers={"Retry-After": str(wait)},
                ) from None
            raise
        chat = chat_view(config.agent.db_path, token, tenant, defaults=config.agent.brand_defaults)
        event = json.loads(repo.lookup_conversation(database, token)[3])
        chat["order_brand"] = languages.order_label({"brand": event.get("brand")})
        chat["case_id"] = database.execute(
            "SELECT conversation_id FROM conversation_tokens WHERE token = ?", (token,)
        ).fetchone()[0]
        return chat


class VoiceEvent(BaseModel):
    call_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    event: Literal["ringing", "answered", "declined", "missed", "ended"]


VOICE_DETAIL = {
    "ringing": "One in-browser voice reminder started",
    "answered": "Customer accepted the browser call",
    "declined": "Customer declined the browser call",
    "missed": "No answer to the browser call",
    "ended": "Browser call ended",
}


@router.post("/scenarios/{token}/call")
def scenario_call(token: str, body: VoiceEvent, request: Request):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN IMMEDIATE")
        row = repo.lookup_conversation(database, token)
        if not row or row[1] != tenant:
            raise HTTPException(404, "Conversation not found.")
        cid, _, reason, _ = row
        existing = repo.read_message(database, cid, "voice_call")
        if existing:
            call_id, phase = existing.split(":")
            if call_id != body.call_id:
                raise HTTPException(409, "This case already had a call.")
            if phase == body.event:
                return {"event": phase}
            allowed = {"ringing": ("answered", "missed", "declined"), "answered": ("ended",)}
            if body.event not in allowed.get(phase, ()):
                raise HTTPException(409, "The call has already moved on.")
        elif body.event != "ringing":
            raise HTTPException(409, "This reminder is unavailable.")

        if body.event in ("ringing", "answered"):
            if repo.automation_paused(database, cid) or states.current_state(database, cid, reason) not in (
                states.AWAITING_REPLY, states.AWAITING_CONFIRMATION,
            ):
                raise HTTPException(409, "This case is no longer waiting for a reply.")
            repo.seed_history(database, cid)
            last = database.execute(
                """SELECT actor, created_at <= datetime('now', '-15 seconds') FROM conversation_history
                   WHERE conversation_id=? ORDER BY id DESC LIMIT 1""", (cid,),
            ).fetchone()
            if not last or last[0] not in ("assistant", "reminder") or not last[1]:
                raise HTTPException(409, "Wait for 15 seconds without a customer reply.")
        database.execute(
            """INSERT INTO chat_messages (conversation_id, kind, text) VALUES (?, 'voice_call', ?)
               ON CONFLICT(conversation_id, kind) DO UPDATE SET text=excluded.text""",
            (cid, body.call_id + ":" + body.event),
        )
        repo.record(database, cid, "voice_" + body.event, VOICE_DETAIL[body.event])
        if body.event in ("missed", "declined", "ended") and states.current_state(database, cid, reason) in (
            states.AWAITING_REPLY, states.AWAITING_CONFIRMATION,
        ):
            handoff(database, cid, "no_reply", VOICE_DETAIL[body.event] + ". Delivery still unresolved.")
        return {"event": body.event}


@router.post("/scenarios/{token}/messages")
def scenario_message(token: str, body: CustomerReply, request: Request):
    with staff_database(request) as (_, tenant):
        config = request.app.state
        chat_view(config.agent.db_path, token, tenant, defaults=config.agent.brand_defaults)
        config.agent.keys[tenant] = config.ops_tms_key
        replies = config.agent.handle_message(token, body.text, language=body.language)
        return chat_reply(chat_view(config.agent.db_path, token, tenant, defaults=config.agent.brand_defaults), replies, body)


@router.get("/scenarios/{token}/updates")
def scenario_updates(token: str, request: Request, after: int = 0):
    with staff_database(request) as (_, tenant):
        return chat_view(request.app.state.agent.db_path, token, tenant, after=max(0, after), mark_reminders=True)


def load_case(database, tenant, case_id):
    row = database.execute(CASE_QUERY + " AND c.id = ?", (tenant, case_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Case not found.")
    return dict(row)


def shipment_summary(event):
    address = event.get("address")
    return {
        "brand": event.get("brand"),
        "city": address.get("city") if isinstance(address, dict) else None,
        "payment_mode": event.get("payment_mode"),
        "attempt_no": event.get("attempt_no"),
        "attempted_at": event.get("attempted_at"),
    }


def attempt_day(value):
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            return timestamp.astimezone(INDIA_TIME).date().isoformat()
        except ValueError:
            pass
    return None


@lru_cache(maxsize=1)
def pilot_cases():
    # Keep the read-only fixture separate from live, tenant-scoped records.
    root = Path(__file__).resolve().parents[2]
    fixtures = sorted(root.glob("*-dellivery_pack*/ndr_events.jsonl"))
    if not fixtures:
        fixtures = [root / "app" / "pilot_queue.jsonl"]
        if not fixtures[0].is_file():
            return {}
    result = {}
    with fixtures[0].open(encoding="utf-8") as source:
        for line in source:
            event = json.loads(line)
            result[event["ndr_id"]] = {
                "id": None, "ndr_id": event["ndr_id"], "awb": event["awb"], "reason": event["reason_code"],
                "state": "sample", "contacted_at": None, "resolved_at": None, "delivery_status": None,
                "resolution_seconds": None, "shipment": shipment_summary(event), "product": order_summary(event),
                "attempt_day": attempt_day(event.get("attempted_at")),
            }
    return result


def case_rows(database, tenant, source):
    if source == "pilot":
        return list(pilot_cases().values())
    order = """ ORDER BY CASE state WHEN 'needs_staff' THEN 0 WHEN 'staff' THEN 1
                                  WHEN 'verifying' THEN 2 ELSE 3 END,
                      CASE WHEN state = 'needs_staff' THEN COALESCE(handoff_at, contacted_at) END,
                      id DESC, ndr_id"""
    return [dict(row) for row in database.execute(f"SELECT * FROM ({CASE_QUERY})" + order, (tenant,))]


# Only final shipment outcomes belong in the rescue rate. A return request
# or an in-transit parcel can still change, so unknown statuses remain pending.
UNSUCCESSFUL = {"RTO_DELIVERED", "RETURNED_TO_ORIGIN", "RETURNED", "CANCELLED", "CANCELED", "LOST"}


def shipment_outcomes(rows):
    # A shipment can produce several failure reports. Use its latest contacted case.
    latest = {}
    for row in rows:
        if row["contacted_at"] and (row["awb"] not in latest or row["id"] > latest[row["awb"]]["id"]):
            latest[row["awb"]] = row
    statuses = Counter((row["delivery_status"] or "").strip().upper() for row in latest.values())
    delivered = statuses["DELIVERED"]
    unsuccessful = sum(statuses[status] for status in UNSUCCESSFUL)
    known = delivered + unsuccessful
    checked = len(latest) - statuses[""]
    return {
        "contacted_shipments": len(latest),
        "delivery_checks": checked,
        "known_outcomes": known,
        "delivered": delivered,
        "unsuccessful": unsuccessful,
        "pending_outcomes": checked - known,
        "unchecked": statuses[""],
        "rescued_percent": round(100 * delivered / known) if known else None,
    }


def add_rescue_cost(usage, delivered):
    spend = usage["estimated_cost_inr"]
    usage["rescued_shipments"] = delivered
    usage["estimated_per_rescue_inr"] = spend / delivered if spend is not None and delivered else None


def summarize(rows):
    resolved = [row for row in rows if row["resolved_at"] is not None]
    times = [row["resolution_seconds"] for row in resolved if row["resolution_seconds"] is not None]
    return {
        "total_cases": len(rows),
        "contacted": sum(row["contacted_at"] is not None for row in rows),
        "resolved": len(resolved),
        **shipment_outcomes(rows),
        "average_resolution_seconds": round(sum(times) / len(times)) if times else None,
        "median_resolution_seconds": median(times) if times else None,
    }


def recent_attempt_volume(database, tenant, source, rows):
    if source == "pilot":
        days = (row["attempt_day"] for row in rows)
    else:
        attempts = database.execute(
            "SELECT json_extract(tms_payload, '$.attempted_at') FROM ndrs WHERE tenant_hash = ?", (tenant,),
        )
        days = (attempt_day(row[0]) for row in attempts)
    counts = Counter(day for day in days if day)
    if not counts:
        return []
    latest = date.fromisoformat(max(counts))
    first = max(date.fromisoformat(min(counts)), latest - timedelta(days=6))
    recent_days = ((first + timedelta(days=offset)).isoformat() for offset in range((latest - first).days + 1))
    return [{"day": day, "count": counts[day]} for day in recent_days]


def active_model(request):
    model = request.app.state.agent.slot_model
    if model and hasattr(model, "provider") and hasattr(model, "model"):
        return f"{model.provider}:{model.model}"
    return None


class ModelRates(BaseModel):
    provider: str
    model: str
    exchange: str
    incoming: str
    outgoing: str
    cached: str = ""


@router.post("/costs/rates")
def save_rates(body: ModelRates, request: Request):
    exchange = ai_usage.nonnegative_rate(body.exchange)
    values = [ai_usage.nonnegative_rate(value) for value in (body.incoming, body.outgoing, body.cached)]
    if not exchange or None in values[:2] or (body.cached and values[2] is None):
        raise HTTPException(422, "Enter a positive exchange rate and nonnegative token prices.")
    name = f"{body.provider}:{body.model}"
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN IMMEDIATE")
        defaults = request.app.state.llm_pricing
        known = database.execute(
            """SELECT 1 FROM llm_usage_events e JOIN conversations c ON e.conversation_id = c.id
               WHERE c.tenant_hash = ? AND e.provider = ? AND e.model = ? LIMIT 1""",
            (tenant, body.provider, body.model),
        ).fetchone()
        if not known and name not in defaults[1] and name != active_model(request):
            raise HTTPException(422, "Choose a configured or previously used model.")
        row = database.execute("SELECT model_rates FROM ops_rates WHERE tenant_hash = ?", (tenant,)).fetchone()
        rates = json.loads(row[0]) if row else {}
        rates[name] = [str(rate) if rate is not None else None for rate in values]
        database.execute("""
            INSERT INTO ops_rates (tenant_hash, exchange_rate, model_rates) VALUES (?, ?, ?)
            ON CONFLICT(tenant_hash) DO UPDATE SET exchange_rate = excluded.exchange_rate,
                model_rates = excluded.model_rates, updated_at = CURRENT_TIMESTAMP
        """, (tenant, str(exchange), json.dumps(rates)))
    return {"saved": True}


@router.get("/costs")
def costs(request: Request, conversation: int | None = None, page: int = 1):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN")
        report = ai_usage.summarize(database, tenant, request.app.state.llm_pricing,
                                    details=True, conversation=conversation, page=max(1, page))
        shipments = database.execute(
            """SELECT c.id, n.awb, first.created_at AS contacted_at, d.status AS delivery_status
               FROM conversations c JOIN ndrs n ON n.tenant_hash=c.tenant_hash AND n.ndr_id=c.ndr_id
               JOIN chat_messages first ON first.conversation_id=c.id AND first.kind='first_message'
               LEFT JOIN delivery_checks d ON d.conversation_id=c.id
               WHERE c.tenant_hash=? AND (? IS NULL OR c.id=?)""", (tenant, conversation, conversation),
        )
        add_rescue_cost(report, shipment_outcomes(shipments)["delivered"])
        report["pricing"]["active"] = active_model(request)
        return report


@router.get("/overview")
def overview(request: Request, source: Literal["sandbox", "pilot"] = "sandbox"):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN")
        rows = case_rows(database, tenant, source)
        sync = sync_status(database, tenant) if source == "sandbox" else None
        daily_attempts = recent_attempt_volume(database, tenant, source, rows)
        usage = ai_usage.summarize(database, tenant, request.app.state.llm_pricing) if source == "sandbox" else None
    metrics = summarize(rows)
    if usage is not None:
        add_rescue_cost(usage, metrics["delivered"])
    return {
        "local_simulation": request.app.state.agent.base_url == LOCAL_URL,
        "metrics": metrics,
        "reasons": dict(Counter(row["reason"] or "UNKNOWN" for row in rows)),
        "states": dict(Counter(row["state"] for row in rows)),
        "sync": sync,
        "daily_attempts": daily_attempts,
        "ai_usage": usage,
        "attention": [
            {key: row[key] for key in ("ndr_id", "awb", "reason")}
            for row in rows if row["state"] == "needs_staff"
        ][:3],
    }


@router.post("/sync", status_code=202)
def start_sync(request: Request):
    with staff_database(request) as (database, tenant):
        if not request.app.state.agent.base_url:
            raise HTTPException(503, "The sandbox endpoint is not configured.")
        return queue_sync(database, tenant)


def queue_item(row):
    item = {key: value for key, value in row.items() if key not in {"shipment", "attempt_day"}}
    if "shipment" in row:
        for key in ("city", "attempt_no", "attempted_at"):
            item[key] = row["shipment"].get(key)
    return item


@router.get("/cases")
def cases(
    request: Request, source: Literal["sandbox", "pilot"] = "sandbox",
    page: int = Query(default=1, ge=1), page_size: int = Query(default=PAGE_SIZE, ge=1, le=PAGE_SIZE),
    state: str = "", reason: str = "", search: str = "",
):
    with staff_database(request) as (database, tenant):
        rows = case_rows(database, tenant, source)
    needle = search.strip().casefold()
    candidates = [
        row for row in rows
        if not needle or needle in row["awb"].casefold() or needle in row["ndr_id"].casefold()
        or needle in (row.get("product") or "").casefold()
    ]
    # Count the whole matching set before pagination. Each facet respects the other selection.
    states = Counter(row["state"] for row in candidates if not reason or reason == (row["reason"] or "UNKNOWN"))
    reasons = Counter(row["reason"] or "UNKNOWN" for row in candidates if not state or state == row["state"])
    matches = [
        row for row in candidates
        if (not state or state == row["state"]) and (not reason or reason == (row["reason"] or "UNKNOWN"))
    ]
    total_pages = max(1, (len(matches) + page_size - 1) // page_size)
    page = min(page, total_pages)
    start = (page - 1) * page_size
    return {
        "cases": [queue_item(row) for row in matches[start:start + page_size]],
        "state_counts": Counter(row["state"] for row in rows),
        "reason_counts": Counter(row["reason"] or "UNKNOWN" for row in rows),
        "metrics": summarize(rows), "page": page, "page_size": page_size,
        "total": len(matches), "total_pages": total_pages, "filters": {"states": states, "reasons": reasons},
    }


class OpenChat(BaseModel):
    ndr_id: str


@router.post("/shipment/start")
def open_queue_chat(body: OpenChat, request: Request):
    """Start only the selected, still-eligible sandbox shipment, once."""
    with staff_database(request) as (database, tenant):
        row = database.execute(
            CASE_QUERY + " AND n.ndr_id = ?", (tenant, body.ndr_id),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Shipment not found.")
        if row["state"] != "not_contacted" or repo.shipment_opt_out_queued(database, tenant, row["awb"]):
            raise HTTPException(409, "This shipment is closed, opted out or already contacted.")
        config = request.app.state
        agent = config.agent
        client = TmsClient(agent.base_url, config.ops_tms_key, agent.db_path)
        event = next((item for item in client.iter_ndrs(awb=row["awb"])
                      if item.get("ndr_id") == body.ndr_id and item.get("awb") == row["awb"]
                      and item.get("status") in (None, "open")), None)
        if not event or event.get("reason_code") != row["reason"]:
            raise HTTPException(409, "The failure record changed. Refresh the sandbox feed.")
        shipment = client.shipment(row["awb"])
        if shipment.get("status") != "NDR" or shipment.get("next_attempt") or shipment.get("opted_out"):
            raise HTTPException(409, "This shipment is no longer eligible for a chat.")
        agent.open_ndr_conversation(client, event, shipment, require_unused=True)
        return {"state": "open"}


@router.get("/shipment")
def shipment_detail(request: Request, ndr_id: str, source: Literal["sandbox", "pilot"] = "sandbox"):
    with staff_database(request) as (database, tenant):
        if source == "pilot":
            case = pilot_cases().get(ndr_id)
        else:
            row = database.execute(CASE_QUERY + " AND n.ndr_id = ?", (tenant, ndr_id)).fetchone()
            case = dict(row) if row else None
            if case:
                payload = database.execute(
                    "SELECT tms_payload FROM ndrs WHERE tenant_hash = ? AND ndr_id = ?", (tenant, ndr_id),
                ).fetchone()
                case["shipment"] = shipment_summary(json.loads(payload[0]))
                if case["id"] is not None:
                    if request.app.state.agent.base_url == LOCAL_URL and case["state"] == "resolved":
                        from app.tms.local import outcome_choices, read_shipment
                        case["local_outcomes"] = outcome_choices(read_shipment(database, case["awb"])["status"])
                    return with_conversation(database, case)
        if not case:
            raise HTTPException(404, "Case not found.")
        return {**case, "messages": [], "timeline": []}


# Each row is a completed conversation. A shipment may have several separate runs.
AUDIT_CASES = """
    SELECT c.id, n.awb, c.ndr_id, n.reason_code AS reason, e.event AS outcome,
           order_summary(n.tms_payload) AS product,
           e.created_at AS ended_at, COALESCE(first.created_at, (
               SELECT created_at FROM demo_timeline WHERE conversation_id = c.id AND event = 'first_message'
           )) AS started_at,
           CASE WHEN e.event = 'outreach_suppressed' THEN opt.state END AS opt_out,
           job.retry_count, d.status AS delivery_status
    FROM conversations c
    JOIN ndrs n ON n.tenant_hash = c.tenant_hash AND n.ndr_id = c.ndr_id
    JOIN demo_timeline e ON e.rowid = (
        SELECT MAX(t.rowid) FROM demo_timeline t WHERE t.conversation_id = c.id
        AND t.event IN ('booking_verified', 'address_update_verified', 'return_verified',
                        'payment_mode_verified', 'outreach_suppressed', 'abuse_closed')
    )
    LEFT JOIN chat_messages first ON first.conversation_id = c.id AND first.kind = 'first_message'
    LEFT JOIN booking_jobs job ON job.conversation_id = c.id
    LEFT JOIN opt_out_jobs opt ON opt.conversation_id = c.id
    LEFT JOIN delivery_checks d ON d.conversation_id = c.id
    WHERE c.tenant_hash = ?
"""


@router.get("/audit")
def audit(request: Request):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN")
        pricing, _ = ai_usage.current_rates(database, tenant, request.app.state.llm_pricing)
        ai_usage.register_estimator(database, pricing)
        rows = database.execute(f"""
            WITH closed AS ({AUDIT_CASES}), calls AS (
                SELECT g.conversation_id,
                       estimate_inr(g.provider, g.model, g.price_snapshot, g.input_tokens,
                                    g.output_tokens, g.cached_input_tokens) AS cost
                FROM llm_usage_events g JOIN closed ON closed.id = g.conversation_id
            ), spend AS (
                SELECT conversation_id, COUNT(*) AS calls, SUM(cost) AS spend,
                       COUNT(*) - COUNT(cost) AS unknown
                FROM calls GROUP BY conversation_id
            )
            SELECT closed.*, COALESCE(spend.calls, 0) AS calls, spend.spend,
                   COALESCE(spend.unknown, 0) AS unknown
            FROM closed LEFT JOIN spend ON spend.conversation_id = closed.id
            ORDER BY ended_at DESC, closed.id DESC
        """, (tenant,))
        return {"cases": [dict(row) for row in rows]}


@router.get("/audit/{case_id}")
def audit_detail(case_id: int, request: Request):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN")
        case = database.execute(AUDIT_CASES + " AND c.id = ?", (tenant, case_id)).fetchone()
        if case is None:
            raise HTTPException(404, "Closed case not found.")
        events = [dict(row) for row in database.execute(
            """SELECT event, detail, created_at FROM demo_timeline
               WHERE conversation_id = ? ORDER BY rowid""", (case_id,),
        )]
        messages = [dict(row) for row in database.execute(
            """SELECT actor, text, created_at FROM conversation_history
               WHERE conversation_id = ? ORDER BY id""", (case_id,),
        )]
        if not messages:
            # Older runs stored only individual messages. Reading an audit must not seed or change history.
            messages = [dict(row) for row in database.execute(
                """SELECT CASE WHEN kind = 'customer_reply' THEN 'customer' ELSE 'assistant' END AS actor,
                          text, created_at FROM chat_messages
                   WHERE conversation_id = ? AND kind IN ('first_message','customer_reply','confirmation_prompt','confirmation')
                   ORDER BY CASE kind WHEN 'first_message' THEN 1 WHEN 'customer_reply' THEN 2
                                      WHEN 'confirmation_prompt' THEN 3 ELSE 4 END""", (case_id,),
            )]
        usage = ai_usage.summarize(database, tenant, request.app.state.llm_pricing, conversation=case_id)
        for entry in events:
            entry["detail"] = re.sub(r"https?://\S+", "[link hidden]", entry["detail"], flags=re.I)
        for message in messages:
            message["text"] = re.sub(r"https?://\S+", "[link hidden]", message["text"], flags=re.I)
        return {**dict(case), "events": events, "messages": messages,
                "calls": usage["calls"], "spend": usage["estimated_cost_inr"], "unknown": usage["unknown"]}


@router.get("/cases/{case_id}/chat")
def resume_chat(case_id: int, request: Request):
    with staff_database(request) as (database, tenant):
        case = load_case(database, tenant, case_id)
        if case["state"] not in ("call_due", "reminded"):
            raise HTTPException(409, "This case is no longer waiting for a call.")
        token = database.execute("SELECT token FROM conversation_tokens WHERE conversation_id=?", (case_id,)).fetchone()[0]
        agent = request.app.state.agent
        chat = chat_view(agent.db_path, token, tenant, defaults=agent.brand_defaults, mark_reminders=True)
        chat["case_id"] = case_id
        chat["order_brand"] = languages.order_label({"brand": json.loads(repo.lookup_conversation(database, token)[3]).get("brand")})
        return chat


@router.get("/cases/{case_id}")
def case_detail(case_id: int, request: Request):
    with staff_database(request) as (database, tenant):
        case = load_case(database, tenant, case_id)
        return with_conversation(database, case)


def with_conversation(database, case):
    case_id = case["id"]
    with database:
        database.execute("BEGIN IMMEDIATE")
        repo.seed_history(database, case_id)
    if case["handoff_reason"] == address.REVIEW and case["state"] in ("needs_staff", "staff"):
        draft = database.execute(
            "SELECT request_body FROM booking_jobs WHERE conversation_id=? AND state='failed' AND last_error=?",
            (case_id, address.REVIEW),
        ).fetchone()
        if draft:
            original = json.loads(repo.read_message(database, case_id, "address_original"))
            case["address_review"] = {
                "original": {field: original.get(field) for field in address.FIELDS},
                "proposed": json.loads(draft[0]),
                "cursor": database.execute(
                    "SELECT max(id) FROM conversation_history WHERE conversation_id=?", (case_id,)
                ).fetchone()[0],
            }
    case["messages"] = [dict(row) for row in database.execute(
        """SELECT actor, text, created_at FROM conversation_history
           WHERE conversation_id = ? ORDER BY id""", (case_id,),
    )]
    case["timeline"] = [dict(row) for row in database.execute(
        """SELECT event, detail, created_at FROM demo_timeline WHERE conversation_id = ?
           ORDER BY rowid""", (case_id,),
    )]
    return case


class AddressApproval(BaseModel):
    cursor: int


@router.post("/cases/{case_id}/approve-address")
def approve_address(case_id: int, body: AddressApproval, request: Request):
    config = request.app.state
    with staff_database(request) as (database, tenant):
        with database:
            database.execute("BEGIN IMMEDIATE")
            case = load_case(database, tenant, case_id)
            if case["state"] not in ("needs_staff", "staff") or case["handoff_reason"] != address.REVIEW:
                raise HTTPException(409, "This address is no longer awaiting approval.")
            latest = database.execute(
                "SELECT max(id) FROM conversation_history WHERE conversation_id=?", (case_id,)
            ).fetchone()[0]
            if body.cursor != latest:
                raise HTTPException(409, "New messages arrived. Review the latest conversation first.")
            changed = database.execute(
                "UPDATE booking_jobs SET state='pending', last_error=NULL, retry_at=0 "
                "WHERE conversation_id=? AND state='failed' AND last_error=?", (case_id, address.REVIEW)
            )
            if not changed.rowcount:
                raise HTTPException(409, "No confirmed address pending review.")
            repo.save_message(database, case_id, "address_approved", repo.read_message(database, case_id, "address_original"))
            database.execute(
                "DELETE FROM chat_messages WHERE conversation_id=? AND kind IN ('ops_takeover','ops_handoff')",
                (case_id,),
            )
            repo.record(database, case_id, "address_approved", "Staff approved the customer-confirmed address")
        client = TmsClient(config.agent.base_url, config.ops_tms_key, config.agent.db_path)
        return {"state": process_booking(database, client, case_id)}


@router.post("/cases/{case_id}/takeover")
def takeover(case_id: int, request: Request):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN IMMEDIATE")
        case = load_case(database, tenant, case_id)
        if case["state"] in {"resolved", "stopped", "guardrails", "verifying", "closed"}:
            raise HTTPException(409, "This case is closed or has an update awaiting verification.")
        repo.save_message(database, case_id, "ops_takeover", "staff")
        repo.record(database, case_id, "ops_takeover", "Staff took over the conversation")
    return {"state": "staff"}


@router.post("/cases/{case_id}/messages")
def staff_reply(case_id: int, body: CustomerReply, request: Request):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN IMMEDIATE")
        case = load_case(database, tenant, case_id)
        if case["state"] != "staff":
            raise HTTPException(409, "Take over this conversation before replying.")
        if not body.text.strip():
            raise HTTPException(422, "Enter a message.")
        repo.seed_history(database, case_id)
        repo.append_history(database, case_id, "staff", body.text.strip())
    return {"state": "staff"}


class CourierOutcome(BaseModel):
    status: Literal["DELIVERED", "ATTEMPT_FAILED", "RETURNED_TO_ORIGIN"]


@router.post("/cases/{case_id}/local-outcome")
def simulate_delivery(case_id: int, body: CourierOutcome, request: Request):
    if request.app.state.agent.base_url != LOCAL_URL:
        raise HTTPException(404, "Local simulation only.")
    from app.tms.local import courier_outcome

    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN IMMEDIATE")
        case = load_case(database, tenant, case_id)
        if case["state"] != "resolved":
            raise HTTPException(409, "Verify the shipment update before recording an outcome.")
        try:
            courier_outcome(database, case["awb"], body.status, case_id)
        except TmsError as error:
            raise HTTPException(error.status, "This outcome is unavailable for the shipment.") from None
        save_delivery_check(database, case_id, body.status)
    return {"delivery_status": body.status}


def save_delivery_check(database, case_id, status):
    database.execute(
        """INSERT INTO delivery_checks VALUES (?, ?)
           ON CONFLICT (conversation_id) DO UPDATE SET status = excluded.status""", (case_id, status),
    )


@router.post("/cases/{case_id}/check-delivery")
def check_delivery(case_id: int, request: Request):
    with staff_database(request) as (database, tenant):
        case = load_case(database, tenant, case_id)
        config = request.app.state
        client = TmsClient(config.agent.base_url, config.ops_tms_key, config.agent.db_path)
        status = client.shipment(case["awb"]).get("status")
        if not isinstance(status, str) or not status:
            raise HTTPException(502, "Dellivery did not return a shipment status.")
        with database:
            save_delivery_check(database, case_id, status)
    return {"delivery_status": status}
