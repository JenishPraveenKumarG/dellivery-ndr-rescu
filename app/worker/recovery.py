"""Verify and recover confirmed sandbox bookings."""

import argparse
import json
import logging
import sys
import time
from contextlib import closing
from http.client import HTTPException

from app.agent import address, languages, prepaid, returns
from app.agent.parser import slot_message
from app.config import read_settings
from app.db.repo import append_history, booking_time_preference, read_message, record, save_message, seed_history
from app.db.schema import open_database
from app.tms.client import TmsClient, TmsError


def booking_matches(shipment, booking):
    if not isinstance(shipment, dict):
        return False
    attempt = shipment.get("next_attempt")
    return (
        shipment.get("status") == "REATTEMPT_SCHEDULED"
        and isinstance(attempt, dict)
        and attempt.get("date") == booking["date"]
        and attempt.get("slot") == booking["slot"]
    )


MAX_RETRIES = 5


def defer_booking(database, conversation_id, retry_count, reason, retry_after=None):
    # Route repeated outages to the existing review queue instead of retrying forever.
    if retry_count >= MAX_RETRIES:
        return fail_booking(database, conversation_id, "Verification needs staff review")
    delay = 2 ** (retry_count + 1)
    delay = max(delay, retry_after or 0)
    with database:
        database.execute(
            """
            UPDATE booking_jobs
            SET retry_count = retry_count + 1, retry_at = ?, last_error = ?
            WHERE conversation_id = ? AND state = 'pending'
            """,
            (time.time() + delay, reason, conversation_id),
        )
    return "pending"


def fail_booking(database, conversation_id, reason):
    with database:
        database.execute(
            """
            UPDATE booking_jobs SET state = 'failed', last_error = ?
            WHERE conversation_id = ? AND state = 'pending'
            """,
            (reason, conversation_id),
        )
    return "failed"


def request_address_review(database, conversation_id, original):
    with database:
        database.execute("BEGIN IMMEDIATE")
        changed = database.execute(
            "UPDATE booking_jobs SET state='failed', last_error=? WHERE conversation_id=? AND state='pending'",
            (address.REVIEW, conversation_id),
        )
        if changed.rowcount:
            save_message(database, conversation_id, "ops_handoff", address.REVIEW)
            save_message(database, conversation_id, "address_original", json.dumps(original, sort_keys=True))
            record(database, conversation_id, "ops_handoff", "Address change requires staff approval")
            language = languages.selected(database, conversation_id) or "en"
            append_history(database, conversation_id, "assistant", languages.ADDRESS_REVIEW[language])
    return "failed"


def process_booking(database, client, conversation_id, *, shipment=None):
    tenant = client.tenant
    job = database.execute(
        """
        SELECT j.request_body, j.idempotency_key, j.state, j.retry_count, j.retry_at, n.awb, j.last_error
        FROM booking_jobs AS j
        JOIN conversations AS c ON c.id = j.conversation_id
        JOIN ndrs AS n ON n.tenant_hash = c.tenant_hash AND n.ndr_id = c.ndr_id
        WHERE j.conversation_id = ? AND c.tenant_hash = ?
        """,
        (conversation_id, tenant),
    ).fetchone()
    if job is None:
        raise ValueError("Booking job not found for the configured tenant.")
    body, key, state, retry_count, retry_at, awb, last_error = job
    # Older versions rejected PREPAID_PENDING after a successful TMS write.
    # Recheck those jobs by reading the shipment only.
    recheck = state == "failed" and last_error == prepaid.INELIGIBLE
    if not recheck and (state != "pending" or retry_at > time.time()):
        return state
    if retry_at and not recheck:
        # Claim a due retry before network I/O. A crashed worker releases it by expiry.
        with database:
            claimed = database.execute(
                """UPDATE booking_jobs SET retry_at = ?
                   WHERE conversation_id = ? AND state = 'pending' AND retry_at = ?""",
                (time.time() + 60, conversation_id, retry_at),
            )
        if not claimed.rowcount:
            return database.execute(
                "SELECT state FROM booking_jobs WHERE conversation_id = ?", (conversation_id,)
            ).fetchone()[0]
    if read_message(database, conversation_id, "customer_stop"):
        return fail_booking(database, conversation_id, "Customer requested STOP")

    booking = json.loads(body)
    address_update = "line1" in booking
    payment_update = "mode" in booking
    return_update = "reason" in booking
    if payment_update:
        matches, write = prepaid.matches, client.update_payment_mode
    elif return_update:
        matches, write = returns.matches, client.return_to_origin
    elif address_update:
        matches, write = address.matches, client.update_address
    else:
        matches, write = booking_matches, client.book
    step = "initial shipment lookup"
    try:
        if shipment is None:
            shipment = client.shipment(awb)
        if shipment.get("opted_out"):
            return fail_booking(database, conversation_id, "Customer opted out")
        if not matches(shipment, booking):
            if recheck:
                return "failed"
            # A deferred write may already have succeeded. Always read back before
            # escalating, and avoid another write once the retry budget is spent.
            if retry_count >= MAX_RETRIES:
                return fail_booking(database, conversation_id, "Verification needs staff review")
            if payment_update and not prepaid.can_switch(shipment):
                return fail_booking(database, conversation_id, prepaid.INELIGIBLE)
            if return_update and shipment.get("status") != "NDR":
                return fail_booking(database, conversation_id, "Shipment is no longer eligible for a return")
            if read_message(database, conversation_id, "customer_stop"):
                return fail_booking(database, conversation_id, "Customer requested STOP")
            if address_update:
                original = shipment.get("address") or {}
                approved = read_message(database, conversation_id, "address_approved")
                if approved and approved != json.dumps(original, sort_keys=True):
                    return fail_booking(database, conversation_id, "Shipment address changed after staff review")
                if not approved and not address.same_destination(original, booking):
                    return request_address_review(database, conversation_id, original)
            step = "confirmed write"
            write(awb, body, key)
            step = "verification lookup"
            shipment = client.shipment(awb)
    except TmsError as error:
        logging.getLogger("uvicorn.error").warning(
            "TMS %s returned HTTP %d (retry %d)", step, error.status, retry_count,
        )
        if recheck:
            return "failed"
        if error.status in (408, 429) or error.status >= 500:
            return defer_booking(database, conversation_id, retry_count, str(error), error.retry_after)
        return fail_booking(database, conversation_id, str(error))
    except (HTTPException, OSError, ValueError):
        logging.getLogger("uvicorn.error").warning("TMS %s unavailable (retry %d)", step, retry_count)
        if recheck:
            return "failed"
        return defer_booking(database, conversation_id, retry_count, "TMS response unavailable")

    if not matches(shipment, booking):
        return defer_booking(database, conversation_id, retry_count, "TMS update not verified")

    with database:
        database.execute("BEGIN IMMEDIATE")
        if read_message(database, conversation_id, "customer_stop"):
            return fail_booking(database, conversation_id, "Customer requested STOP")
        updated = database.execute(
            """
            UPDATE booking_jobs SET state = 'verified', last_error = NULL
            WHERE conversation_id = ?
              AND (state = 'pending' OR (? AND state = 'failed' AND last_error = ?))
            """,
            (conversation_id, recheck, prepaid.INELIGIBLE),
        )
        if updated.rowcount:
            if payment_update:
                record(database, conversation_id, "payment_mode_verified", "Online payment mode verified in the TMS")
                language = languages.selected(database, conversation_id)
                message = prepaid.confirmation(shipment, languages.PAYMENT.get(language, prepaid.PAYMENT_PENDING))
            elif return_update:
                record(database, conversation_id, "return_verified", "Return to sender verified in the TMS")
                language = read_message(database, conversation_id, "return_proposal")
                language = languages.selected(database, conversation_id) or language
                message = returns.COMPLETIONS.get(language, returns.COMPLETIONS["en"])
            elif address_update:
                record(database, conversation_id, "address_update_verified", "Corrected address verified in the TMS")
                message = languages.ADDRESS_SAVED.get(languages.selected(database, conversation_id), "Your delivery address has been updated.")
            else:
                date, slot = booking["date"], booking["slot"]
                record(database, conversation_id, "booking_verified", f"{date} {slot}")
                reply = read_message(database, conversation_id, "customer_reply") or ""
                message = slot_message(date, slot, reply, booked=True, language=languages.selected(database, conversation_id), preference=booking_time_preference(booking))
            seed_history(database, conversation_id)
            save_message(database, conversation_id, "confirmation", message)
            append_history(database, conversation_id, "assistant", message)
            database.execute(
                "UPDATE conversations SET state = 'closed' WHERE id = ?", (conversation_id,)
            )
    return database.execute(
        "SELECT state FROM booking_jobs WHERE conversation_id = ?", (conversation_id,)
    ).fetchone()[0]


def recover_due_booking(client):
    """Resume a deferred update even if the customer has left the chat."""
    with closing(open_database(client.db_path)) as database:
        job = database.execute(
            """SELECT j.conversation_id FROM booking_jobs AS j
               JOIN conversations AS c ON c.id = j.conversation_id
               WHERE c.tenant_hash = ? AND j.state = 'pending'
                 AND j.retry_at <= ?
                 AND (j.retry_at > 0 OR EXISTS (
                     SELECT 1 FROM demo_timeline t WHERE t.conversation_id = j.conversation_id
                       AND t.event LIKE '%_requested' AND t.created_at < datetime('now','-90 seconds')
                 ))
               ORDER BY j.retry_at, j.conversation_id LIMIT 1""",
            (client.tenant, time.time()),
        ).fetchone()
        if job:
            # A restart can interrupt a confirmed request before its first retry is scheduled.
            with database:
                database.execute(
                    "UPDATE booking_jobs SET retry_at = 1 WHERE conversation_id = ? AND state = 'pending' AND retry_at = 0",
                    (job[0],),
                )
            return process_booking(database, client, job[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="Keep checking for due jobs")
    args = parser.parse_args()
    settings = read_settings()
    if not settings["TMS_API_KEY"] or not settings["TMS_BASE_URL"]:
        print("Set TMS_BASE_URL and TMS_API_KEY in .env.local.", file=sys.stderr)
        return 1
    client = TmsClient(settings["TMS_BASE_URL"], settings["TMS_API_KEY"])
    with closing(open_database()) as database:
        while True:
            jobs = database.execute(
                """
                SELECT j.conversation_id FROM booking_jobs AS j
                JOIN conversations AS c ON c.id = j.conversation_id
                WHERE c.tenant_hash = ? AND j.state = 'pending' AND j.retry_at <= ?
                ORDER BY j.retry_at, j.conversation_id LIMIT 1
                """,
                (client.tenant, time.time()),
            ).fetchall()
            for (conversation_id,) in jobs:
                state = process_booking(database, client, conversation_id)
                print(f"Booking for conversation {conversation_id}: {state}", flush=True)
            if not args.watch:
                if not jobs:
                    print("No bookings ready to process.")
                return 0
            time.sleep(7)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
