"""Staff queue and replies for the configured Dellivery tenant."""

import json
import sqlite3
import time
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, SecretStr

from app.api.customer import CustomerReply, chat_reply, chat_view
from app.db import ai_usage, repo
from app.db.schema import open_database
from app.tms.client import TmsClient
from app.worker.ndr_sync import queue_sync, sync_status


router = APIRouter(prefix="/api/ops")
SESSION_COOKIE = "dellivery_ops"
SESSION_SECONDS = 8 * 60 * 60
PAGE_SIZE = 50
INDIA_TIME = timezone(timedelta(hours=5, minutes=30))
CASE_QUERY = """
    SELECT c.id, n.ndr_id, n.awb, n.reason_code AS reason, first.created_at AS contacted_at,
           confirmed.created_at AS resolved_at, d.status AS delivery_status,
           CASE WHEN stopped.kind IS NOT NULL THEN 'stopped'
                WHEN takeover.kind IS NOT NULL THEN 'staff'
                WHEN handoff.kind IS NOT NULL THEN 'needs_staff'
                WHEN job.state = 'verified' THEN 'resolved'
                WHEN job.state = 'failed' THEN 'needs_staff'
                WHEN job.state = 'pending' THEN 'verifying'
                WHEN reminder.kind IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM conversation_history h WHERE h.conversation_id = c.id AND h.actor = 'customer'
                ) THEN 'reminded'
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
        yield database, config.ops_tenant


class ScenarioRequest(BaseModel):
    reason: Literal[
        "CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED", "ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED",
    ]


@router.post("/scenarios")
def start_scenario(body: ScenarioRequest, request: Request):
    with staff_database(request) as (_, tenant):
        config = request.app.state
        token, _ = config.agent.start_fresh_conversation(config.ops_tms_key, body.reason)
        return chat_view(config.agent.db_path, token, tenant)


@router.post("/scenarios/{token}/messages")
def scenario_message(token: str, body: CustomerReply, request: Request):
    with staff_database(request) as (_, tenant):
        config = request.app.state
        chat_view(config.agent.db_path, token, tenant)
        config.agent.keys[tenant] = config.ops_tms_key
        replies = config.agent.handle_message(token, body.text)
        return chat_reply(chat_view(config.agent.db_path, token, tenant), replies)


@router.get("/scenarios/{token}/updates")
def scenario_updates(token: str, request: Request, after: int = 0):
    with staff_database(request) as (_, tenant):
        return chat_view(request.app.state.agent.db_path, token, tenant, after=max(0, after))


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
        return {}
    result = {}
    with fixtures[0].open(encoding="utf-8") as source:
        for line in source:
            event = json.loads(line)
            result[event["ndr_id"]] = {
                "id": None, "ndr_id": event["ndr_id"], "awb": event["awb"], "reason": event["reason_code"],
                "state": "sample", "contacted_at": None, "resolved_at": None, "delivery_status": None,
                "resolution_seconds": None, "shipment": shipment_summary(event),
                "attempt_day": attempt_day(event.get("attempted_at")),
            }
    return result


def case_rows(database, tenant, source):
    if source == "pilot":
        return list(pilot_cases().values())
    order = " ORDER BY CASE WHEN state = 'needs_staff' THEN 0 ELSE 1 END, id DESC, ndr_id"
    return [dict(row) for row in database.execute(f"SELECT * FROM ({CASE_QUERY})" + order, (tenant,))]


def summarize(rows):
    resolved = [row for row in rows if row["resolved_at"] is not None]
    # Count delivery only when a staff refresh confirms it with the TMS.
    checked = [row for row in rows if row["contacted_at"] and row["delivery_status"]]
    rescued = sum(row["delivery_status"] == "DELIVERED" for row in checked)
    times = [row["resolution_seconds"] for row in resolved if row["resolution_seconds"] is not None]
    return {
        "total_cases": len(rows),
        "contacted": sum(row["contacted_at"] is not None for row in rows),
        "resolved": len(resolved),
        "rescued_percent": round(100 * rescued / len(checked)) if checked else None,
        "delivery_checks": len(checked),
        "average_resolution_seconds": round(sum(times) / len(times)) if times else None,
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


@router.get("/overview")
def overview(request: Request, source: Literal["sandbox", "pilot"] = "sandbox"):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN")
        rows = case_rows(database, tenant, source)
        sync = sync_status(database, tenant) if source == "sandbox" else None
        daily_attempts = recent_attempt_volume(database, tenant, source, rows)
        usage = ai_usage.summarize(database, tenant, request.app.state.llm_pricing) if source == "sandbox" else None
    return {
        "metrics": summarize(rows),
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


@router.get("/cases")
def cases(
    request: Request, source: Literal["sandbox", "pilot"] = "sandbox",
    page: int = Query(default=1, ge=1), state: str = "", reason: str = "", search: str = "",
):
    with staff_database(request) as (database, tenant):
        rows = case_rows(database, tenant, source)
    needle = search.strip().casefold()
    matches = [
        row for row in rows
        if (not state or state == row["state"]) and (not reason or reason == (row["reason"] or "UNKNOWN"))
        and (not needle or needle in row["awb"].casefold() or needle in row["ndr_id"].casefold())
    ]
    total_pages = max(1, (len(matches) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, total_pages)
    start = (page - 1) * PAGE_SIZE
    return {
        "cases": [
            {key: value for key, value in row.items() if key not in {"shipment", "attempt_day"}}
            for row in matches[start:start + PAGE_SIZE]
        ],
        "metrics": summarize(rows), "page": page, "page_size": PAGE_SIZE,
        "total": len(matches), "total_pages": total_pages,
    }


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
                    return with_conversation(database, case)
        if not case:
            raise HTTPException(404, "Case not found.")
        return {**case, "messages": [], "timeline": []}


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
    case["messages"] = [dict(row) for row in database.execute(
        """SELECT actor, text, created_at FROM conversation_history
           WHERE conversation_id = ? ORDER BY id""", (case_id,),
    )]
    case["timeline"] = [dict(row) for row in database.execute(
        """SELECT event, detail, created_at FROM demo_timeline WHERE conversation_id = ?
           ORDER BY rowid""", (case_id,),
    )]
    return case


@router.post("/cases/{case_id}/takeover")
def takeover(case_id: int, request: Request):
    with staff_database(request) as (database, tenant), database:
        database.execute("BEGIN IMMEDIATE")
        case = load_case(database, tenant, case_id)
        if case["state"] in {"resolved", "stopped", "verifying"}:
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
            database.execute(
                """INSERT INTO delivery_checks VALUES (?, ?)
                   ON CONFLICT (conversation_id) DO UPDATE SET status = excluded.status""", (case_id, status),
            )
    return {"delivery_status": status}
