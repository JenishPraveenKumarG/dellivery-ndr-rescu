"""Compare duplicate sandbox bookings with and without an idempotency key."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from uuid import uuid4

from app.config import read_settings
from app.db.schema import open_database
from app.tms.client import TmsClient


def request_json(settings, path, body=None, operation_key=None):
    client = TmsClient(settings["TMS_BASE_URL"], settings["TMS_API_KEY"])
    payload = json.dumps(body).encode() if body is not None else None
    return client.request(path, payload, operation_key, probe=True)


def shipment_timeline(data):
    if isinstance(data, dict):
        if isinstance(data.get("timeline"), list):
            return data["timeline"]
        for key in ("shipment", "data"):
            timeline = shipment_timeline(data.get(key))
            if timeline is not None:
                return timeline
    return None


def read_timeline(settings, path):
    status, data = request_json(settings, path)
    if not 200 <= status < 300:
        raise ValueError(f"Shipment read returned HTTP {status}.")
    timeline = shipment_timeline(data)
    if timeline is None:
        raise ValueError("Shipment response did not have a recognized timeline.")
    return Counter(json.dumps(entry, sort_keys=True) for entry in timeline)


def count_bookings(entries):
    return sum(
        count
        for entry, count in entries.items()
        if isinstance(event := json.loads(entry), dict)
        and event.get("event") == "REATTEMPT_SCHEDULED"
    )


def show_candidates(settings):
    tenant_hash = hashlib.sha256(settings["TMS_API_KEY"].encode()).hexdigest()
    with closing(open_database()) as database:
        rows = database.execute(
            """
            SELECT n.awb FROM ndrs AS n
            WHERE n.tenant_hash = ? AND n.reason_code = 'FUTURE_DELIVERY_REQUESTED'
              AND COALESCE(n.tms_status, '') != 'closed'
              AND NOT EXISTS (
                  SELECT 1 FROM conversations AS c
                  WHERE c.tenant_hash = n.tenant_hash AND c.ndr_id = n.ndr_id
              )
            ORDER BY n.ndr_id
            """,
            (tenant_hash,),
        ).fetchall()
    print("Local future-delivery candidates without an app conversation:")
    for (awb,) in rows:
        print(awb)
    if not rows:
        print("No candidates found. Use the AWB of a fresh sandbox test shipment.")
    print("Pick a disposable sandbox shipment and rerun with --awb <AWB>.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--awb", help="Tracking number of a disposable sandbox shipment")
    parser.add_argument("--idempotent", action="store_true", help="Reuse one idempotency key for both writes")
    args = parser.parse_args()
    settings = read_settings()
    try:
        if not settings["TMS_API_KEY"]:
            raise ValueError("Set TMS_API_KEY in .env.local.")
        if not args.awb:
            show_candidates(settings)
            return 0
        if not settings["TMS_BASE_URL"]:
            raise ValueError("Set TMS_BASE_URL in .env.local.")

        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
        day = today + timedelta(days=1)
        if day.weekday() == 6:
            day += timedelta(days=1)
        operation_key = uuid4().hex if args.idempotent else None
        note = "Duplicate booking same-key test" if operation_key else "Duplicate booking baseline test"
        body = {"date": day.isoformat(), "slot": "evening", "note": note}
        path = f"/v1/shipments/{quote(args.awb, safe='')}"
        baseline = read_timeline(settings, path)
        previous = baseline
        print(f"AWB {args.awb}. Before test: {sum(previous.values())} timeline entries.")
        key_description = "with the same idempotency key" if operation_key else "without an idempotency key"
        print(f"This sends two real sandbox booking requests for {day}, evening, {key_description}.")
        if input("Type yes to proceed: ").strip().casefold() != "yes":
            print("No bookings sent.")
            return 0

        for attempt in (1, 2):
            status, data = request_json(settings, f"{path}/reattempt", body, operation_key)
            print(f"Write {attempt}: HTTP {status}")
            if data is not None:
                if isinstance(data, dict):
                    summary = {key: data[key] for key in ("status", "next_attempt") if key in data}
                    print(json.dumps(summary, indent=2))
            current = read_timeline(settings, path)
            added = current - previous
            print(f"New timeline entries after write {attempt}: {sum(added.values())}")
            for entry in added.elements():
                event = json.loads(entry)
                print(json.dumps({key: event[key] for key in ("at", "event") if key in event}))
            previous = current
        count = count_bookings(previous - baseline)
        print(f"New REATTEMPT_SCHEDULED entries across both writes: {count}")
        if args.idempotent:
            if count != 1:
                print("FAIL: expected exactly one new booking entry.")
                return 1
            print("PASS: both requests together added exactly one booking entry.")
    except (EOFError, OSError, ValueError) as error:
        print(f"Probe stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
