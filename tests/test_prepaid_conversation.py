import io
import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from app.agent import prepaid
from app.db.schema import open_database
from app.main import create_app
from app.tms.client import TmsClient
from app.worker.recovery import recover_due_booking


class PrepaidConversationTest(unittest.TestCase):
    def test_lost_payment_mode_response_is_verified_without_a_second_write(self):
        self.exercise_prepaid_recovery(previously_failed=False)

    def test_reopening_a_prepaid_pending_job_rechecks_without_a_second_write(self):
        self.exercise_prepaid_recovery(previously_failed=True)

    def test_background_confirmation_arrives_once_in_same_chat_without_resending_yes(self):
        self.exercise_prepaid_recovery(previously_failed=False, background=True)

    def exercise_prepaid_recovery(self, previously_failed, background=False):
        shipment = {"awb": "PAY-AWB", "status": "NDR", "payment_mode": "COD"}
        link = "https://pay.example/order"
        writes = []

        def fake_tms(request, timeout):
            path = urlsplit(request.full_url).path
            if path == "/v1/ndr":
                result = {"data": [{"awb": "PAY-AWB", "ndr_id": "PAY-NDR", "reason_code": "COD_NOT_READY"}]}
            elif path == "/v1/shipments/PAY-AWB/payment-mode":
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(json.loads(request.data), {"mode": "prepaid"})
                writes.append(request.get_header("Idempotency-key"))
                shipment.update(payment_mode="PREPAID_PENDING", payment_link=link)
                raise TimeoutError("Response dropped after commit")
            else:
                self.assertEqual(path, "/v1/shipments/PAY-AWB")
                self.assertEqual(request.get_method(), "GET")
                result = shipment
            response = io.BytesIO(json.dumps(result).encode())
            response.code = 200
            return response

        settings = {
            "ENABLE_CUSTOMER_DEMO": "1", "ENABLE_EVAL_API": "1",
            "CUSTOMER_DEMO_AWB": "auto", "CUSTOMER_DEMO_REASON": "COD_NOT_READY",
            "TMS_API_KEY": "fake-key", "TMS_BASE_URL": "https://invalid.example",
        }
        with TemporaryDirectory() as directory, patch("app.tms.client.urlopen", side_effect=fake_tms):
            db_path = Path(directory) / "chat.sqlite3"
            client = TestClient(create_app(settings, db_path=db_path, wait_seconds=0))
            customer = "/api/customer/conversations"
            response = client.post(customer)
            self.assertEqual(response.status_code, 200)
            opened = response.json()
            self.assertEqual(opened["flow"], "prepaid")
            self.assertEqual(opened["state"], "awaiting_confirmation")
            token = opened["conversation_id"]
            path = f"{customer}/{token}/messages"
            for text in ("no", "can I pay online?", "yes if you give me a discount"):
                self.assertEqual(client.post(path, json={"text": text}).json()["state"], "awaiting_confirmation")
            self.assertEqual(writes, [])

            pending = client.post(path, json={"text": "yes"})
            self.assertEqual(pending.status_code, 503)
            self.assertNotIn(link, pending.text)
            with closing(open_database(db_path)) as database, database:
                key, state = database.execute("SELECT idempotency_key, state FROM booking_jobs").fetchone()
                self.assertEqual(state, "pending")
                self.assertEqual(writes, [key])
                self.assertIsNone(database.execute("SELECT 1 FROM chat_messages WHERE kind = 'confirmation'").fetchone())
                if background:
                    tms = TmsClient(settings["TMS_BASE_URL"], settings["TMS_API_KEY"], db_path)
                    self.assertIsNone(recover_due_booking(tms))
                database.execute("UPDATE booking_jobs SET retry_at = ?", (1 if background else 0,))
                if previously_failed:
                    database.execute(
                        "UPDATE booking_jobs SET state = 'failed', last_error = ?", (prepaid.INELIGIBLE,)
                    )

            if background:
                other = TmsClient(settings["TMS_BASE_URL"], "different-key", db_path)
                self.assertIsNone(recover_due_booking(other))
                updates = f"{customer}/{token}/updates"
                before = client.get(updates).json()
                self.assertEqual(before["state"], "pending")
                self.assertEqual(before["messages"], [])
                self.assertEqual(recover_due_booking(tms), "verified")
                self.assertIsNone(recover_due_booking(tms))
                after = client.get(updates, params={"after": before["cursor"]}).json()
                self.assertEqual(after["state"], "verified")
                self.assertEqual(len(after["messages"]), 1)
                self.assertEqual(after["messages"][0]["role"], "assistant")
                self.assertIn(link, after["messages"][0]["text"])
                self.assertEqual(client.get(updates, params={"after": after["cursor"]}).json()["messages"], [])
                self.assertEqual(writes, [key])
                return

            restarted = TestClient(create_app(settings, db_path=db_path))
            evaluation = "/api/eval/conversations"
            start_request = {"awb": "PAY-AWB", "tms_api_key": "fake-key"}
            if previously_failed:
                shipment["payment_mode"] = "COD"
                unresolved = restarted.post(evaluation, json=start_request)
                self.assertEqual(unresolved.json()["messages"], [{"text": "This case needs staff review."}])
                self.assertEqual(writes, [key])
                shipment["payment_mode"] = "PREPAID_PENDING"
            reopened = restarted.post(evaluation, json=start_request)
            self.assertEqual(reopened.json()["conversation_id"], token)
            if previously_failed:
                self.assertIn(link, reopened.json()["messages"][0]["text"])
            confirmed = restarted.post(f"{evaluation}/{token}/messages", json={"text": "yes"})
            self.assertEqual(confirmed.status_code, 200)
            self.assertEqual(confirmed.json(), {"messages": [{
                "text": f"Your shipment was switched to online payment. Payment is pending.\n{link}",
            }]})
            duplicate = restarted.post(f"{evaluation}/{token}/messages", json={"text": "yes"})
            self.assertEqual(duplicate.json(), confirmed.json())
            self.assertTrue(key)
            self.assertEqual(writes, [key])
            with closing(open_database(db_path)) as database:
                events = database.execute("SELECT event FROM demo_timeline ORDER BY rowid").fetchall()
                self.assertEqual(events, [("first_message",), ("payment_mode_requested",), ("payment_mode_verified",)])
