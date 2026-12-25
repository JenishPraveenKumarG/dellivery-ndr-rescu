"""Authenticated NDR notifications. Shipment facts always come from the TMS."""

import asyncio
import json
from contextlib import closing
from secrets import compare_digest

from fastapi import APIRouter, HTTPException, Request

from app.db.schema import open_database
from app.worker.outreach import enqueue


router = APIRouter()


@router.post("/api/webhooks/ndr", status_code=202)
async def receive_ndr(request: Request):
    state = request.app.state
    supplied = request.headers.get("authorization", "")
    if not compare_digest(supplied.encode(), ("Bearer " + state.ndr_secret).encode()):
        raise HTTPException(401, "Invalid webhook credentials.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 65536:
            raise HTTPException(413, "Event too large.")
        raw.extend(chunk)
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid event JSON.") from None
    if not isinstance(body, dict) or body.get("event", body.get("type", "ndr.created")) != "ndr.created":
        raise HTTPException(422, "Expected ndr.created.")
    event = body.get("data", body)
    if not isinstance(event, dict):
        raise HTTPException(422, "Expected NDR data.")
    for field in ("ndr_id", "awb"):
        value = event.get(field)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 128 or not value.isprintable():
            raise HTTPException(422, "Invalid NDR or shipment identifier.")
    def accept():
        with closing(open_database(state.agent.db_path)) as db, db:
            return enqueue(db, state.ops_tenant, event["ndr_id"], event["awb"])

    queued = await asyncio.to_thread(accept)
    return {"queued": queued}
