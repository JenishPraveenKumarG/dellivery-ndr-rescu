import hashlib
import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.db import repo
from app.db.schema import open_database
from app.worker import recovery as worker


class BookingRecoveryTest(unittest.TestCase):
    def test_lost_response_after_commit_is_verified_after_restart(self):
        self.exercise_lost_response(saved_first_write=True)

    def test_lost_response_before_commit_reuses_saved_key(self):
        self.exercise_lost_response(saved_first_write=False)

    def test_restart_recovers_unclaimed_request_after_grace_period(self):
        with TemporaryDirectory() as directory:
            client = unittest.mock.Mock(db_path=Path(directory) / "restart.db", tenant="tenant")
            client.shipment.return_value = {
                "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-24", "slot": "evening"}
            }
            with closing(open_database(client.db_path)) as db:
                repo.save_ndrs(db, "tenant", {"data": [{"ndr_id": "NDR-1", "awb": "AWB-1"}]})
                with db:
                    cid = db.execute(
                        "INSERT INTO conversations (tenant_hash, ndr_id) VALUES ('tenant', 'NDR-1')"
                    ).lastrowid
                repo.queue_booking(db, cid, "2026-12-24", "evening")
                self.assertIsNone(worker.recover_due_booking(client))
                with db:
                    db.execute("UPDATE demo_timeline SET created_at = datetime('now', '-2 minutes')")
            self.assertEqual(worker.recover_due_booking(client), "verified")
            client.book.assert_not_called()

    def test_persistent_outage_goes_to_review(self):
        with TemporaryDirectory() as directory, closing(open_database(Path(directory) / "retry.db")) as db:
            repo.save_ndrs(db, "tenant", {"data": [{"ndr_id": "NDR-1", "awb": "AWB-1"}]})
            with db:
                cid = db.execute(
                    "INSERT INTO conversations (tenant_hash, ndr_id) VALUES ('tenant', 'NDR-1')"
                ).lastrowid
            repo.queue_booking(db, cid, "2026-12-24", "evening")
            self.assertEqual(worker.defer_booking(db, cid, 5, "TMS unavailable"), "failed")
            self.assertEqual(db.execute("SELECT state FROM booking_jobs").fetchone()[0], "failed")
            self.assertIsNone(repo.read_message(db, cid, "confirmation"))

    def exercise_lost_response(self, saved_first_write):
        
        tenant = hashlib.sha256(b"test-only").hexdigest()
        writes = []
        timeline = []
        shipment = {"awb": "AWB-1", "status": "NDR"}

        class FakeTms:
            @property
            def tenant(self):
                return tenant

            def shipment(self, awb):
                return shipment.copy()

            def book(self, awb, body, operation_key):
                writes.append((body, operation_key))
                if len(writes) > 1 or saved_first_write:
                    booking = json.loads(body)
                    shipment.update(
                        status="REATTEMPT_SCHEDULED",
                        next_attempt={"date": booking["date"], "slot": booking["slot"]},
                    )
                    timeline.append("REATTEMPT_SCHEDULED")
                if len(writes) == 1:
                    raise TimeoutError("Response dropped")

        client = FakeTms()
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "booking.sqlite3"
            with closing(open_database(db_path)) as database:
                repo.save_ndrs(database, tenant, {"data": [{"ndr_id": "NDR-1", "awb": "AWB-1"}]})
                with database:
                    conversation = database.execute(
                        "INSERT INTO conversations (tenant_hash, ndr_id) VALUES (?, ?)",
                        (tenant, "NDR-1"),
                    ).lastrowid
                repo.queue_booking(database, conversation, "2026-12-24", "evening")
                original_key = database.execute("SELECT idempotency_key FROM booking_jobs").fetchone()[0]
                self.assertEqual(worker.process_booking(database, client, conversation), "pending")
                self.assertEqual(database.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0], 0)
                retry_at = database.execute("SELECT retry_at FROM booking_jobs").fetchone()[0]

            with closing(open_database(db_path)) as database, patch.object(
                worker.time, "time", return_value=retry_at + 1
            ):
                self.assertEqual(worker.process_booking(database, client, conversation), "verified")
                self.assertEqual(worker.process_booking(database, client, conversation), "verified")
                self.assertEqual(database.execute("SELECT kind FROM chat_messages").fetchall(), [("confirmation",)])
                self.assertEqual(database.execute("SELECT state FROM conversations").fetchone()[0], "closed")
                verified = database.execute(
                    "SELECT COUNT(*) FROM demo_timeline WHERE event = 'booking_verified'"
                ).fetchone()[0]
                self.assertEqual(verified, 1)
        self.assertEqual(len(writes), 1 if saved_first_write else 2)
        self.assertTrue(all(write == (writes[0][0], original_key) for write in writes))
        self.assertEqual(timeline, ["REATTEMPT_SCHEDULED"])


if __name__ == "__main__":
    unittest.main()
