"""Share a persistent outreach queue between push notifications and feed scans."""

import asyncio
import logging
import sqlite3
import time
from contextlib import closing
from http.client import HTTPException

from app.agent.orchestrator import ConversationError
from app.db.schema import open_database
from app.tms.client import TmsError


def enqueue(db, tenant, ndr_id, awb):
    result = db.execute(
        """INSERT OR IGNORE INTO outreach_jobs (tenant_hash, ndr_id, awb)
           VALUES (?, ?, ?)""", (tenant, ndr_id, awb),
    )
    return bool(result.rowcount)


def enqueue_page(db, tenant, events, last_page):
    # The first complete scan establishes a baseline without contacting the backlog.
    ready = db.execute("SELECT 1 FROM outreach_baselines WHERE tenant_hash=?", (tenant,)).fetchone()
    if ready:
        for event in events:
            if event.get("status") in (None, "open") and not db.execute(
                "SELECT 1 FROM ndrs WHERE tenant_hash=? AND ndr_id=?", (tenant, event["ndr_id"]),
            ).fetchone():
                enqueue(db, tenant, event["ndr_id"], event["awb"])
    elif last_page:
        db.execute("INSERT INTO outreach_baselines VALUES (?)", (tenant,))


def process_outreach(agent, client):
    with closing(open_database(client.db_path)) as db:
        with db:
            now = time.time()
            job = db.execute(
                """UPDATE outreach_jobs SET retry_at=?, attempts=attempts+1 WHERE rowid=(
                     SELECT rowid FROM outreach_jobs WHERE tenant_hash=? AND retry_at<=?
                     ORDER BY retry_at, rowid LIMIT 1)
                   RETURNING ndr_id, awb, attempts""", (now + 120, client.tenant, now),
            ).fetchone()
        if not job:
            return False
        ndr_id, awb, attempts = job
        retry = None
        try:
            event = next((item for item in client.iter_ndrs(awb=awb, status="open")
                          if item.get("ndr_id") == ndr_id and item.get("awb") == awb
                          and item.get("status") in (None, "open")), None)
            if event:
                shipment = client.shipment(awb)
                if shipment.get("status") == "NDR" and not shipment.get("next_attempt") and not shipment.get("opted_out"):
                    agent.open_ndr_conversation(client, event, shipment, require_unused=True)
            elif attempts < 3:
                retry = 10
        except ConversationError as error:
            if error.status not in (409, 422):
                retry = error.retry_after or 60
        except TmsError as error:
            if error.status != 404:
                retry = max(error.retry_after or 0, min(300, 2 ** min(attempts, 8)))
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            retry = 60
        with db:
            db.execute("""UPDATE outreach_jobs SET retry_at=? WHERE tenant_hash=? AND ndr_id=? AND attempts=?""",
                       (None if retry is None else time.time() + retry, client.tenant, ndr_id, attempts))
        return True


async def outreach_loop(agent, client):
    while True:
        try:
            await asyncio.to_thread(process_outreach, agent, client)
        except sqlite3.Error:
            logging.getLogger("uvicorn.error").warning("Outreach queue unavailable. Retrying.")
        await asyncio.sleep(2)
