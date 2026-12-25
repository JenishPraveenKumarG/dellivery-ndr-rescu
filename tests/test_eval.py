import io
import json
import unittest
from collections import defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import ANY, patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.db import repo
from app.db.schema import open_database
from app.main import create_app
from app.tms.client import TmsClient
from app.worker.opt_out import process_opt_out


class EvaluatorTest(unittest.TestCase):
    def test_disabled_by_default(self):
        app = create_app({"TMS_BASE_URL": "https://invalid.example"})
        client = TestClient(app)
        self.assertEqual(client.post("/api/eval/conversations", json={}).status_code, 404)
        self.assertEqual(client.post("/api/customer/conversations").status_code, 404)
        self.assertEqual(client.get("/health").json(), {"status": "ok"})
        self.assertEqual(client.get("/").status_code, 404)

    def test_customer_auto_selects_one_unused_open_shipment(self):
        def event(awb, reason="FUTURE_DELIVERY_REQUESTED"):
            return {"awb": awb, "ndr_id": f"NDR-{awb}", "reason_code": reason}

        calls = []

        def mock_tms(request, timeout):
            self.assertEqual(request.get_method(), "GET")
            url = urlsplit(request.full_url)
            calls.append(url.path)
            if url.path == "/v1/ndr":
                query = parse_qs(url.query)
                self.assertEqual(query["status"], ["open"])
                if query["page"] == ["1"]:
                    result = {
                        "data": [event("WRONG-ADDRESS", "ADDRESS_ISSUE"), event("USED"), event("SCHEDULED")],
                        "next_page": 2,
                    }
                else:
                    result = {"data": [event("OPTED-OUT"), event("FRESH")], "next_page": None}
            else:
                awb = url.path.rsplit("/", 1)[1]
                result = {"awb": awb, "status": "REATTEMPT_SCHEDULED" if awb == "SCHEDULED" else "NDR",
                          "opted_out": awb == "OPTED-OUT"}
            response = io.BytesIO(json.dumps(result).encode())
            response.code = 200
            return response

        with TemporaryDirectory() as directory, patch("app.tms.client.urlopen", side_effect=mock_tms):
            db_path = Path(directory) / "auto.sqlite3"
            with closing(open_database(db_path)) as database:
                tenant = repo.tenant_hash("demo-key")
                repo.save_ndrs(database, tenant, {"data": [event("USED")]})
                repo.start_conversation(database, tenant, "NDR-USED", "Earlier chat.")
            client = TestClient(create_app({
                "TMS_BASE_URL": "https://invalid.example", "TMS_API_KEY": "demo-key",
                "ENABLE_CUSTOMER_DEMO": "1", "CUSTOMER_DEMO_AWB": "auto",
            }, db_path=db_path))
            path = "/api/customer/conversations"
            opened = client.post(path)
            self.assertEqual(opened.status_code, 200)
            self.assertEqual(opened.json()["awb"], "FRESH")
            self.assertEqual(client.post(path).json(), opened.json())
            self.assertEqual(calls, [
                "/v1/ndr", "/v1/shipments/SCHEDULED", "/v1/ndr",
                "/v1/shipments/OPTED-OUT", "/v1/shipments/FRESH",
            ])

    def test_http_flow_verifies_one_booking_and_isolates_tenants(self):
        shipments = defaultdict(lambda: {"awb": "AWB-1", "status": "NDR"})
        writes = []
        opt_out_writes = []
        lookups = []

        def mock_tms(request, timeout):
            key = request.get_header("Authorization")
            url = urlsplit(request.full_url)
            shipment = shipments[key]
            if url.path == "/v1/ndr":
                lookups.append((key, parse_qs(url.query)["awb"]))
                result = {"data": [] if shipment["status"] == "REATTEMPT_SCHEDULED" else [{
                    "awb": "AWB-1", "ndr_id": "NDR-1", "reason_code": "FUTURE_DELIVERY_REQUESTED",
                }]}
            elif url.path.endswith("/opt-out"):
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(json.loads(request.data), {})
                opt_out_writes.append((key, request.get_header("Idempotency-key")))
                shipment["opted_out"] = True
                result = shipment
            elif request.get_method() == "POST":
                body = json.loads(request.data)
                writes.append((key, request.get_header("Idempotency-key")))
                shipment.update(status="REATTEMPT_SCHEDULED", next_attempt={
                    "date": body["date"], "slot": body["slot"]
                })
                result = shipment
            else:
                result = shipment
            response = io.BytesIO(json.dumps(result).encode())
            response.code = 200
            return response

        with TemporaryDirectory() as directory, patch(
            "app.tms.client.urlopen", side_effect=mock_tms
        ), patch("app.agent.parser.today_in_india", return_value=date(2026, 12, 23)):
            settings = {
                "TMS_BASE_URL": "https://invalid.example",
                "ENABLE_EVAL_API": "1",
                "OPENAI_API_KEY": "fake-model-key", "ENABLE_LLM_DIALOGUE": "0",
                "ENABLE_CUSTOMER_DEMO": "1",
                "CUSTOMER_DEMO_AWB": "AWB-1",
                "TMS_API_KEY": "first",
            }
            db_path = Path(directory) / "eval.sqlite3"
            api = TestClient(create_app(settings, db_path=db_path))
            base = "/api/eval/conversations"
            first = api.post(base, json={"awb": "AWB-1", "tms_api_key": "first"}).json()
            other = api.post(base, json={"awb": "AWB-1", "tms_api_key": "second"}).json()
            self.assertNotEqual(first["conversation_id"], other["conversation_id"])
            self.assertEqual(lookups, [("Bearer first", ["AWB-1"]), ("Bearer second", ["AWB-1"])])
            self.assertEqual(set(first), {"conversation_id", "messages"})
            path = f"{base}/{first['conversation_id']}/messages"
            with patch("app.agent.llm.SlotModel.extract", return_value=(1, "evening")) as extract:
                prompt = api.post(path, json={"text": "tomorrow evening"}).json()
                extract.assert_called_once_with("tomorrow evening", today=date(2026, 12, 23), record_usage=ANY)
            self.assertIn("Thursday, 24 December", prompt["messages"][0]["text"])
            self.assertEqual(writes, [])
            customer = "/api/customer/conversations"
            view = api.post(customer).json()
            self.assertEqual(view["state"], "awaiting_confirmation")
            self.assertEqual(view["conversation_id"], first["conversation_id"])
            self.assertEqual(set(view), {"conversation_id", "awb", "state", "messages"})
            self.assertEqual(api.post(f"{customer}/{other['conversation_id']}/messages", json={"text": "yes"}).status_code, 404)
            customer_result = api.post(f"{customer}/{first['conversation_id']}/messages", json={"text": "yes"})
            self.assertEqual(customer_result.status_code, 200)
            self.assertEqual(customer_result.json(), {
                "state": "verified",
                "messages": [{"role": "assistant", "text": "Your delivery is booked for Thursday, 24 December in the evening."}],
            })
            result = api.post(path, json={"text": "yes"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json(), {"messages": [{"text": "Your delivery is booked for Thursday, 24 December in the evening."}]})
            self.assertEqual(api.post(path, json={"text": "yes"}).json(), result.json())

            # Booking removed the NDR from the open feed. Restart with an empty key cache.
            restarted = TestClient(create_app(settings, db_path=db_path))
            self.assertEqual(restarted.post(path, json={"text": "yes"}).status_code, 409)
            reopened = restarted.post(base, json={"awb": "AWB-1", "tms_api_key": "first"})
            self.assertEqual(reopened.status_code, 200)
            self.assertEqual(reopened.json(), {
                "conversation_id": first["conversation_id"], "messages": result.json()["messages"],
            })
            self.assertEqual(restarted.post(path, json={"text": "yes"}).json(), result.json())
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0][0], "Bearer first")
            self.assertTrue(writes[0][1])
            self.assertEqual(shipments["Bearer second"]["status"], "NDR")
            other_path = f"{base}/{other['conversation_id']}/messages"
            with patch("app.agent.llm.SlotModel.extract", return_value=(1, "evening")) as extract:
                proposed = api.post(other_path, json={"text": "Kal shaam"}).json()
                self.assertIn("shaam", proposed["messages"][0]["text"])
                self.assertEqual(api.post(other_path, json={"text": "STOP"}).json(), {
                    "messages": [{"text": "Sorry for the inconvenience. Thank you for your time. We’ll stop sending messages about this delivery."}],
                })
                self.assertEqual(api.post(other_path, json={"text": " stop "}).json(), {"messages": []})
                self.assertEqual(api.post(other_path, json={"text": "Haan sahi hai"}).json(), {"messages": []})
                extract.assert_called_once_with("kal shaam", today=date(2026, 12, 23), record_usage=ANY)
            self.assertEqual(len(writes), 1)
            self.assertEqual(len(opt_out_writes), 1)
            self.assertEqual(opt_out_writes[0][0], "Bearer second")
            self.assertTrue(opt_out_writes[0][1])
            self.assertTrue(shipments["Bearer second"]["opted_out"])
            self.assertFalse(shipments["Bearer first"].get("opted_out"))
            self.assertEqual(api.post(base, json={"awb": "AWB-1", "tms_api_key": "second"}).status_code, 409)

    def test_stop_recovers_after_a_lost_tms_response(self):
        key = "test-key"
        base = "/api/eval/conversations"
        settings = {"ENABLE_EVAL_API": "1", "TMS_BASE_URL": "https://invalid.example"}
        event = {"awb": "AWB-1", "ndr_id": "NDR-1", "reason_code": "CUSTOMER_NOT_REACHABLE"}
        for committed in (False, True):
            with self.subTest(committed=committed), TemporaryDirectory() as directory:
                path = Path(directory) / "opt-out.sqlite3"
                shipment = {"awb": event["awb"], "opted_out": False}
                writes = []

                def write(client, awb, operation_key):
                    writes.append(operation_key)
                    if committed or len(writes) > 1:
                        shipment["opted_out"] = True
                    if len(writes) == 1:
                        raise TimeoutError("Response lost")

                with patch.object(TmsClient, "iter_ndrs", return_value=iter([event])), patch.object(
                    TmsClient, "shipment", side_effect=lambda awb: shipment.copy()
                ), patch.object(TmsClient, "opt_out", autospec=True, side_effect=write):
                    api = TestClient(create_app(settings, db_path=path))
                    opened = api.post(base, json={"awb": "AWB-1", "tms_api_key": key}).json()
                    messages = f"{base}/{opened['conversation_id']}/messages"
                    self.assertEqual(api.post(messages, json={"text": "STOP"}).json(), {
                        "messages": [{"text": "Sorry for the inconvenience. Thank you for your time. We’ll stop sending messages about this delivery."}],
                    })
                    self.assertEqual(api.post(messages, json={"text": "tomorrow evening"}).json(), {"messages": []})
                    with closing(open_database(path)) as database, database:
                        self.assertEqual(database.execute("SELECT state FROM opt_out_jobs").fetchone()[0], "pending")
                        database.execute("UPDATE opt_out_jobs SET retry_at = 0")
                    process_opt_out(TmsClient(settings["TMS_BASE_URL"], key, path))
                    with closing(open_database(path)) as database:
                        self.assertEqual(database.execute("SELECT state FROM opt_out_jobs").fetchone()[0], "verified")
                        events = database.execute("SELECT event FROM demo_timeline ORDER BY rowid").fetchall()
                    self.assertEqual(events, [("first_message",), ("outreach_suppressed",), ("opt_out_verified",)])
                    self.assertTrue(shipment["opted_out"])
                    self.assertEqual(writes, [writes[0]] * (1 if committed else 2))
