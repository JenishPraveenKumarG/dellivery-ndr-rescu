"""Write persisted customer opt-outs to Dellivery and verify them."""

import time
from contextlib import closing
from http.client import HTTPException

from app.db.repo import record
from app.db.schema import open_database
from app.tms.client import TmsError


def process_opt_out(client, awb=None):
    with closing(open_database(client.db_path)) as database:
        with database:
            database.execute("BEGIN IMMEDIATE")
            now = time.time()
            job = database.execute(
                """SELECT awb, conversation_id, idempotency_key, attempts FROM opt_out_jobs
                   WHERE tenant_hash = ? AND state = 'pending' AND retry_at <= ?
                     AND (? IS NULL OR awb = ?)
                   ORDER BY retry_at LIMIT 1""", (client.tenant, now, awb, awb),
            ).fetchone()
            if job is None:
                return
            awb, conversation, key, attempts = job
            # Leave time for the TMS call and let another worker recover after a crash.
            database.execute(
                "UPDATE opt_out_jobs SET retry_at = ?, attempts = attempts + 1 WHERE tenant_hash = ? AND awb = ?",
                (now + 60, client.tenant, awb),
            )

        state = "pending"
        delay = min(300, 2 ** min(attempts + 1, 9))
        try:
            shipment = client.shipment(awb)
            if shipment.get("opted_out") is not True:
                client.opt_out(awb, key)
                shipment = client.shipment(awb)
            if shipment.get("opted_out") is True:
                state = "verified"
        except TmsError as error:
            if error.status in (408, 429) or error.status >= 500:
                delay = max(delay, error.retry_after)
            else:
                state = "failed"
        except (HTTPException, OSError, ValueError):
            pass

        with database:
            updated = database.execute(
                """UPDATE opt_out_jobs SET state = ?, retry_at = ?
                   WHERE tenant_hash = ? AND awb = ? AND state = 'pending' AND attempts = ?""",
                (state, time.time() + delay, client.tenant, awb, attempts + 1),
            )
            if updated.rowcount and state == "verified":
                record(database, conversation, "opt_out_verified", "Customer opt-out verified in the TMS")
            elif updated.rowcount and state == "failed":
                record(database, conversation, "opt_out_failed", "TMS opt-out needs staff review. Outreach remains stopped.")
