import io
import json
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.db.ai_usage import record_call
from app.db.repo import read_message, save_message, save_ndrs, start_conversation, tenant_hash
from app.db.schema import open_database
from app.main import create_app
from app.tms.client import TmsClient, TmsError
from app.worker.ndr_sync import process_sync_page
from app.worker.reminders import check_reminders


class OpsTest(unittest.TestCase):
    def test_rescue_metrics_count_final_shipments_once_and_separate_pending(self):
        from app.api.ops import summarize

        def case(cid, awb, status, seconds=None):
            return dict(id=cid, awb=awb, contacted_at="start", delivery_status=status,
                        resolution_seconds=seconds, resolved_at="end" if seconds is not None else None)

        rows = [case(1, "A", "DELIVERED", 30), case(2, "A", "DELIVERED", 60),
                case(3, "B", "RETURNED_TO_ORIGIN", 120), case(4, "C", "IN_TRANSIT", 3600),
                case(5, "D", None), case(6, "E", "RTO_REQUESTED")]
        metrics = summarize(rows)
        self.assertEqual(metrics["median_resolution_seconds"], 90)
        self.assertEqual(metrics["contacted_shipments"], 5)
        self.assertEqual(metrics["delivered"], 1)
        self.assertEqual(metrics["unsuccessful"], 1)
        self.assertEqual(metrics["known_outcomes"], 2)
        self.assertEqual(metrics["rescued_percent"], 50)
        self.assertEqual(metrics["pending_outcomes"], 2)
        self.assertEqual(metrics["unchecked"], 1)
        self.assertIsNone(summarize(rows[-2:])["rescued_percent"])
        self.assertIsNone(summarize([])["median_resolution_seconds"])

    def test_reroute_needs_explicit_staff_approval(self):
        original = {"line1": "Flat 12, Example Road", "city": "Bengaluru", "pincode": "560038"}
        event = {"ndr_id": "N1", "awb": "A1", "reason_code": "ADDRESS_ISSUE", "address": original}
        shipment = dict(event, status="NDR")
        settings = {"ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "password", "TMS_API_KEY": "key",
                    "TMS_BASE_URL": "https://invalid.example", "ENABLE_LLM_DIALOGUE": "0"}

        def update(awb, body, key):
            shipment["address"] = json.loads(body)
            return shipment

        with TemporaryDirectory() as directory, patch.object(TmsClient, "iter_ndrs", return_value=iter([event])), patch.object(
            TmsClient, "shipment", side_effect=lambda awb: shipment.copy()
        ), patch.object(TmsClient, "pincode_serviceable", return_value=True), patch.object(
            TmsClient, "update_address", side_effect=update
        ) as write:
            client = TestClient(create_app(settings, db_path=Path(directory) / "ops.sqlite3"))
            client.post("/api/ops/login", json={"username": "admin", "password": "password"}).raise_for_status()
            chat = client.post("/api/ops/scenarios", json={"reason": "ADDRESS_ISSUE"}).json()
            path = f"/api/ops/scenarios/{chat['conversation_id']}/messages"
            case = f"/api/ops/cases/{chat['case_id']}"
            client.post(path, json={"text": "Flat 12, Another Road; Landmark: Park; City: Bengaluru; Pincode: 560038"}).raise_for_status()
            answer = client.post(path, json={"text": "yes"})
            self.assertIn("review", answer.json()["messages"][0]["text"])
            detail = client.get(case).json()
            self.assertEqual(detail["state"], "needs_staff")
            review = detail["address_review"]
            self.assertEqual(review["original"]["line1"], original["line1"])
            self.assertEqual(review["proposed"]["line1"], "Flat 12, Another Road")
            approve = case + "/approve-address"
            self.assertEqual(client.post(approve, json={"cursor": 0}).status_code, 409)
            write.assert_not_called()
            body = {"cursor": review["cursor"]}
            self.assertEqual(client.post(approve, json=body).json(), {"state": "verified"})
            self.assertEqual(client.get(case).json()["state"], "resolved")
            self.assertEqual(client.post(approve, json=body).status_code, 409)
            write.assert_called_once()

    def test_admin_scenarios_use_fresh_shipments_and_the_shared_agent(self):
        reasons = {
            "CUSTOMER_NOT_REACHABLE": "we missed you",
            "FUTURE_DELIVERY_REQUESTED": "you asked for a later delivery",
            "ADDRESS_ISSUE": "what is the correct address",
            "COD_NOT_READY": "switch from cash on delivery",
            "CUSTOMER_REFUSED": "return",
        }
        events = [
            {"ndr_id": f"{reason}-{i}", "awb": f"{reason}-{i}", "reason_code": reason}
            for reason in reasons for i in range(2)
        ]
        shipments = {event["awb"]: {"awb": event["awb"], "status": "NDR", "payment_mode": "COD"} for event in events}
        settings = {"ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "password", "TMS_API_KEY": "key", "TMS_BASE_URL": "https://invalid.example"}

        def book(awb, body, key):
            self.assertTrue(key)
            slot = json.loads(body)
            shipments[awb].update(status="REATTEMPT_SCHEDULED", next_attempt={"date": slot["date"], "slot": slot["slot"]})

        with TemporaryDirectory() as directory, patch.object(TmsClient, "iter_ndrs", side_effect=lambda **query: iter(events)), patch.object(
            TmsClient, "shipment", side_effect=lambda awb: shipments[awb].copy(),
        ), patch.object(TmsClient, "book", side_effect=book) as writes, patch(
            "app.agent.parser.today_in_india", return_value=date(2026, 12, 24),
        ):
            path = Path(directory) / "scenarios.sqlite3"
            client = TestClient(create_app(settings, db_path=path))
            scenarios = "/api/ops/scenarios"
            later = {"reason": "FUTURE_DELIVERY_REQUESTED"}
            self.assertEqual(client.post(scenarios, json=later).status_code, 401)
            client.post("/api/ops/login", json={"username": "admin", "password": "password"}).raise_for_status()
            self.assertEqual(client.post(scenarios, json={"reason": "UNKNOWN"}).status_code, 422)
            with patch.object(TmsClient, "iter_ndrs", side_effect=TmsError(429, 4.2)):
                limited = client.post(scenarios, json=later)
                self.assertEqual(limited.status_code, 429)
                self.assertEqual(limited.headers["retry-after"], "5")
                self.assertIn("finding a case", limited.json()["detail"])
            opened = {}
            for reason, opening in reasons.items():
                response = client.post(scenarios, json={"reason": reason})
                response.raise_for_status()
                opened[reason] = response.json()
                self.assertEqual(response.json()["awb"], f"{reason}-0")
                self.assertIn(opening, response.json()["messages"][0]["text"].casefold())
                self.assertEqual(set(opened[reason]["openings"]), {"hi", "ta", "te", "kn", "hinglish"})
            missed = opened["CUSTOMER_NOT_REACHABLE"]
            self.assertIn("संपर्क नहीं कर पाए", missed["openings"]["hi"])
            missed_path = f"{scenarios}/{missed['conversation_id']}/messages"
            auto = client.post(missed_path, json={"text": "कल", "language": "auto"}).json()
            self.assertEqual(auto["reply_language"], "hi")
            self.assertRegex(auto["messages"][0]["text"], "[अ-ह]")
            followup = client.post(missed_path, json={"text": "yes", "language": "auto"}).json()
            self.assertRegex(followup["messages"][0]["text"], "[अ-ह]")
            tamil = client.post(missed_path, json={"text": "நாளை", "language": "auto"}).json()
            self.assertEqual(tamil["reply_language"], "ta")
            self.assertRegex(tamil["messages"][0]["text"], "[அ-ஹ]")
            english = client.post(missed_path, json={"text": "tomorrow evening", "language": "auto"}).json()
            self.assertEqual(english["reply_language"], "en")
            self.assertIn("evening", english["messages"][0]["text"])
            chat = opened[later["reason"]]
            messages = f"{scenarios}/{chat['conversation_id']}/messages"
            self.assertEqual(client.post(messages, json={"text": "yes", "language": "invalid"}).status_code, 422)
            proposal = client.post(messages, json={"text": "tomorrow evening", "language": "te"}).json()
            self.assertEqual(proposal["state"], "awaiting_confirmation")
            self.assertIn("సాయంత్రం", proposal["messages"][0]["text"])
            writes.assert_not_called()
            confirmed = client.post(messages, json={"text": "అవును", "language": "te"}).json()
            self.assertEqual(confirmed["state"], "verified")
            self.assertIn("బుక్ అయింది", confirmed["messages"][0]["text"])
            writes.assert_called_once()
            audit = "/api/ops/audit"
            self.assertEqual(TestClient(client.app).get(audit).status_code, 401)
            closed = client.get(audit).json()["cases"]
            self.assertEqual([item["id"] for item in closed], [chat["case_id"]])
            self.assertEqual(closed[0]["calls"], 0)
            self.assertIsNone(closed[0]["spend"])
            with closing(open_database(path)) as database:
                record_call(database, chat["case_id"], "test", "mock", 1000, 500, 0, 20, True,
                            task="interpret", pricing=(80, {"test:mock": (1, 2, None)}))
                record_call(database, chat["case_id"], "test", "mock", None, None, None, 25, False,
                            task="draft")
            priced = client.get(audit).json()["cases"][0]
            self.assertEqual((priced["calls"], priced["unknown"]), (2, 1))
            self.assertAlmostEqual(priced["spend"], 0.16)
            detail = client.get(f"{audit}/{chat['case_id']}").json()
            self.assertEqual(detail["outcome"], "booking_verified")
            self.assertEqual(detail["spend"], priced["spend"])
            self.assertIn("booking_requested", [event["event"] for event in detail["events"]])
            self.assertTrue(any(message["actor"] == "customer" for message in detail["messages"]))
            self.assertNotIn(chat["conversation_id"], json.dumps(detail))
            writes.assert_called_once()
            next_chat = client.post(scenarios, json=later).json()
            self.assertEqual(next_chat["awb"], "FUTURE_DELIVERY_REQUESTED-1")
            self.assertNotEqual(next_chat["conversation_id"], chat["conversation_id"])
            self.assertEqual(client.get(f"{audit}/{next_chat['case_id']}").status_code, 404)
            self.assertEqual(client.post(scenarios, json=later).status_code, 404)
            with closing(open_database(path)) as database:
                other = tenant_hash("other-key")
                save_ndrs(database, other, {"data": [events[0]]})
                token = start_conversation(database, other, events[0]["ndr_id"], "Other tenant")
            self.assertEqual(client.get(f"{scenarios}/{token}/updates").status_code, 404)
            self.assertEqual(client.post(f"{scenarios}/{token}/messages", json={"text": "STOP"}).status_code, 404)

    def test_automatic_sync_loads_on_start_and_adds_cases_on_the_next_scan(self):
        first = {"ndr_id": "FIRST", "awb": "FIRST-AWB", "reason_code": "ADDRESS_ISSUE"}
        updated = {**first, "brand": "Updated brand"}
        second = {"ndr_id": "SECOND", "awb": "SECOND-AWB", "reason_code": "COD_NOT_READY"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "auto-sync.sqlite3"
            tms = TmsClient("https://invalid.example", "test-key", path)
            with patch.object(tms, "ndr_page", side_effect=[
                {"data": [first], "next_page": None, "total": 1},
                {"data": [updated, second], "next_page": None, "total": 2},
            ]) as fetch, patch("app.worker.ndr_sync.time.time", return_value=1000) as clock:
                self.assertFalse(process_sync_page(tms, refresh_seconds=300))
                with closing(open_database(path)) as database:
                    token = start_conversation(database, tms.tenant, "FIRST", "How can we help?")
                    with database:
                        conversation = database.execute("SELECT id FROM conversations").fetchone()[0]
                        save_message(database, conversation, "customer_reply", "Saved reply")
                    self.assertEqual(database.execute("SELECT retry_at FROM ndr_sync").fetchone()[0], 1300)
                clock.return_value = 1299
                self.assertFalse(process_sync_page(tms, refresh_seconds=300))
                self.assertEqual(fetch.call_count, 1)
                clock.return_value = 1300
                self.assertFalse(process_sync_page(tms, refresh_seconds=300))
                self.assertEqual([call.kwargs["page"] for call in fetch.call_args_list], [1, 1])
            with closing(open_database(path)) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM ndrs").fetchone()[0], 2)
                self.assertEqual(database.execute("SELECT fetched, total, pages FROM ndr_sync").fetchone(), (2, 2, 1))
                self.assertEqual(database.execute("SELECT token FROM conversation_tokens").fetchone()[0], token)
                self.assertEqual(read_message(database, conversation, "customer_reply"), "Saved reply")

    def test_sandbox_sync_checkpoints_pages_and_waits_for_rate_limit(self):
        settings = {
            "ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "test-password",
            "TMS_API_KEY": "test-tms-key", "TMS_BASE_URL": "https://invalid.example",
        }
        first = {"data": [{
            "ndr_id": "FIRST", "awb": "ONE", "reason_code": "ADDRESS_ISSUE", "attempted_at": "2026-12-22T21:00:00Z",
        }], "next_page": 2, "total": 2}
        second = {"data": [{
            "ndr_id": "SECOND", "awb": "TWO", "reason_code": "COD_NOT_READY", "attempted_at": "2026-12-25T01:00:00Z",
        }], "next_page": None, "total": 2}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ops.sqlite3"
            client = TestClient(create_app(settings, db_path=path))
            tms = TmsClient(settings["TMS_BASE_URL"], settings["TMS_API_KEY"], path)
            self.assertEqual(client.post("/api/ops/sync").status_code, 401)
            client.post("/api/ops/login", json={"username": "admin", "password": "test-password"})
            self.assertEqual(client.post("/api/ops/sync").status_code, 202)
            with patch.object(tms, "ndr_page", side_effect=[first, TmsError(429, 45), second]) as fetch:
                self.assertTrue(process_sync_page(tms))
                self.assertEqual(client.post("/api/ops/sync").json()["pages"], 1)
                self.assertFalse(process_sync_page(tms))
                self.assertEqual(client.get("/api/ops/overview").json()["sync"]["issue"], "quota")
                self.assertFalse(process_sync_page(tms))
                self.assertEqual(fetch.call_count, 2)
                with closing(open_database(path)) as database, database:
                    database.execute("UPDATE ndr_sync SET retry_at = 0")
                self.assertFalse(process_sync_page(tms))
                self.assertEqual([call.kwargs["page"] for call in fetch.call_args_list], [1, 2, 2])
            overview = client.get("/api/ops/overview").json()
            self.assertEqual(overview["sync"], {"state": "complete", "pages": 2, "fetched": 2, "total": 2, "issue": None})
            self.assertEqual(overview["metrics"]["total_cases"], 2)
            self.assertEqual(overview["daily_attempts"], [
                {"day": "2026-12-23", "count": 1}, {"day": "2026-12-24", "count": 0}, {"day": "2026-12-25", "count": 1},
            ])

    def test_queue_starts_only_the_selected_eligible_shipment(self):
        config = {"ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "test-password",
                  "TMS_API_KEY": "test-tms-key", "TMS_BASE_URL": "https://invalid.example"}
        event = {"ndr_id": "E1", "awb": "SHIP", "reason_code": "ADDRESS_ISSUE", "status": "open",
                 "address": {"city": "Chennai", "line1": "PRIVATE"}, "attempt_no": 2,
                 "brand": "Example", "items": [{"name": "Blue Tee", "qty": 2, "sku": "PRIVATE"}, {"name": "Cap"}],
                 "attempted_at": "2026-12-25T01:00:00Z", "customer": {"name": "PRIVATE"}}
        with TemporaryDirectory() as directory, patch.object(TmsClient, "iter_ndrs", side_effect=lambda **kw: iter([event])), \
                patch.object(TmsClient, "shipment") as shipment, patch.object(TmsClient, "book") as book:
            path = Path(directory) / "cases.db"
            with closing(open_database(path)) as db:
                save_ndrs(db, tenant_hash(config["TMS_API_KEY"]), {"data": [event]})
            client = TestClient(create_app(config, db_path=path))
            start = "/api/ops/shipment/start"
            body = {"ndr_id": "E1"}
            self.assertEqual(client.post(start, json=body).status_code, 401)
            client.post("/api/ops/login", json={"username": "admin", "password": "test-password"}).raise_for_status()
            self.assertEqual(client.post(start, json={"ndr_id": "missing"}).status_code, 404)
            queue = client.get("/api/ops/cases?page_size=8").json()
            self.assertEqual(queue["page_size"], 8)
            self.assertEqual(queue["cases"][0]["city"], "Chennai")
            self.assertEqual(queue["cases"][0]["product"], "Example · Blue Tee × 2 · Cap")
            self.assertEqual(client.get("/api/ops/cases?search=blue").json()["total"], 1)
            self.assertEqual(queue["cases"][0]["attempt_no"], 2)
            self.assertNotIn("PRIVATE", json.dumps(queue))
            for blocked in ({"opted_out": True}, {"next_attempt": {"date":"2026-12-26"}}, {"status":"DELIVERED"}):
                shipment.return_value = {"status":"NDR", **blocked}
                self.assertEqual(client.post(start, json=body).status_code, 409)
            shipment.return_value = {"status": "NDR"}
            self.assertEqual(client.post(start, json=body).status_code, 200)
            self.assertEqual(client.post(start, json=body).status_code, 409)
            detail = client.get("/api/ops/shipment?ndr_id=E1").json()
            self.assertEqual(detail["state"], "open")
            self.assertEqual(len(detail["messages"]), 1)
            self.assertEqual(detail["shipment"]["city"], "Chennai")
            book.assert_not_called()

    def test_queue_pages_all_ndrs_and_keeps_pilot_records_separate(self):
        settings = {"ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "test-password", "TMS_API_KEY": "test-tms-key"}
        tenant = tenant_hash(settings["TMS_API_KEY"])
        items = [
            {"ndr_id": f"CASE-{index:03}", "awb": f"SHIP-{index:03}", "reason_code": "ADDRESS_ISSUE"}
            for index in range(101)
        ]
        pilot = {"PILOT": {
            "id": None, "ndr_id": "PILOT", "awb": "SAMPLE", "reason": "CUSTOMER_REFUSED",
            "state": "sample", "contacted_at": None, "resolved_at": None, "delivery_status": None,
            "resolution_seconds": None, "shipment": {"brand": "Sample"},
        }}
        with TemporaryDirectory() as directory, patch("app.api.ops.pilot_cases", return_value=pilot):
            path = Path(directory) / "ops.sqlite3"
            with closing(open_database(path)) as database:
                save_ndrs(database, tenant, {"data": items})
                save_ndrs(database, "another-tenant", {"data": [{"ndr_id": "PRIVATE", "awb": "PRIVATE"}]})
            client = TestClient(create_app(settings, db_path=path))
            self.assertEqual(client.get("/api/ops/overview?source=pilot").status_code, 401)
            login = client.post("/api/ops/login", json={"username": "admin", "password": "test-password"})
            self.assertEqual(login.status_code, 200)

            pages = [client.get("/api/ops/cases", params={"page": page}).json() for page in (1, 2, 3)]
            self.assertEqual([len(page["cases"]) for page in pages], [50, 50, 1])
            self.assertEqual([page["page"] for page in pages], [1, 2, 3])
            self.assertEqual([case["ndr_id"] for page in pages for case in page["cases"]], [item["ndr_id"] for item in items])
            filtered = client.get("/api/ops/cases?reason=ADDRESS_ISSUE&search=ship-100").json()
            self.assertEqual(filtered["total"], 1)
            self.assertEqual(filtered["filters"]["states"], {"not_contacted": 1})
            self.assertEqual(filtered["filters"]["reasons"], {"ADDRESS_ISSUE": 1})
            self.assertEqual(pages[0]["filters"]["reasons"], {"ADDRESS_ISSUE": 101})
            self.assertEqual(filtered["cases"][0]["state"], "not_contacted")
            self.assertEqual(client.get("/api/ops/shipment?ndr_id=PRIVATE").status_code, 404)
            overview = client.get("/api/ops/overview").json()
            self.assertEqual(overview["metrics"]["total_cases"], 101)
            self.assertEqual(overview["reasons"], {"ADDRESS_ISSUE": 101})
            self.assertEqual(overview["states"], {"not_contacted": 101})
            sample = client.get("/api/ops/cases?source=pilot").json()
            self.assertEqual([case["ndr_id"] for case in sample["cases"]], ["PILOT"])
            detail = client.get("/api/ops/shipment?source=pilot&ndr_id=PILOT").json()
            self.assertEqual(detail["id"], None)
            self.assertEqual(detail["shipment"], {"brand": "Sample"})
            self.assertEqual(detail["messages"], [])
            self.assertEqual(client.get("/api/ops/shipment?ndr_id=PILOT").status_code, 404)

    def test_reminder_worker_starts_with_the_ops_api(self):
        started = Event()
        settings = {
            "ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "test-password", "TMS_API_KEY": "test-tms-key",
            "OPS_REMINDER_SECONDS": "30", "OPS_HANDOFF_SECONDS": "40",
        }
        with patch("app.main.check_reminders", side_effect=lambda *args: started.set()) as check:
            with TestClient(create_app(settings)):
                self.assertTrue(started.wait(timeout=2))
                check.assert_called_once_with(None, tenant_hash("test-tms-key"), 30, 40)

    def test_one_reminder_hands_off_and_staff_reply_reaches_customer(self):
        requests = []
        shipment_status = "NDR"
        opted_out = False

        def fake_tms(request, timeout):
            nonlocal opted_out
            url = urlsplit(request.full_url)
            requests.append((request.get_method(), url.path))
            if url.path == "/v1/ndr":
                awb = parse_qs(url.query)["awb"][0]
                result = {"data": [{"awb": awb, "ndr_id": awb, "reason_code": "FUTURE_DELIVERY_REQUESTED"}]}
            elif url.path.endswith("/opt-out"):
                opted_out = True
                result = {}
            else:
                result = {"awb": url.path.rsplit("/", 1)[-1], "status": shipment_status, "opted_out": opted_out}
            response = io.BytesIO(json.dumps(result).encode())
            response.code = 200
            return response

        settings = {
            "ENABLE_CUSTOMER_DEMO": "1", "ENABLE_EVAL_API": "1", "ENABLE_OPS_API": "1",
            "OPS_ADMIN_PASSWORD": "test-password", "CUSTOMER_DEMO_AWB": "STAFF-AWB",
            "TMS_API_KEY": "test-tms-key", "TMS_BASE_URL": "https://invalid.example",
        }
        tenant = tenant_hash(settings["TMS_API_KEY"])
        with TemporaryDirectory() as directory, patch("app.tms.client.urlopen", side_effect=fake_tms):
            db_path = Path(directory) / "ops.sqlite3"
            client = TestClient(create_app(settings, db_path=db_path))
            customer = "/api/customer/conversations"
            opened = client.post(customer).json()
            path = f"{customer}/{opened['conversation_id']}"
            client.post("/api/eval/conversations", json={"awb": "OTHER-TENANT", "tms_api_key": "other-key"})
            self.assertEqual(client.get("/api/ops/cases").status_code, 401)
            self.assertEqual(client.post("/api/ops/login", json={"username": "admin", "password": "wrong"}).status_code, 401)
            login = client.post("/api/ops/login", json={"username": "admin", "password": "test-password"})
            self.assertEqual(login.status_code, 200)
            self.assertIn("HttpOnly", login.headers["set-cookie"])
            self.assertIn("SameSite=strict", login.headers["set-cookie"])
            queue = client.get("/api/ops/cases").json()
            self.assertEqual([case["awb"] for case in queue["cases"]], ["STAFF-AWB"])
            self.assertEqual(queue["metrics"]["contacted"], 1)
            case = f"/api/ops/cases/{queue['cases'][0]['id']}"
            self.assertEqual(client.post(f"{case}/messages", json={"text": "Hello"}).status_code, 409)

            with closing(open_database(db_path)) as database, database:
                database.execute("UPDATE chat_messages SET created_at = datetime('now', '-1 hour')")
            check_reminders(db_path, tenant, 30, 30)
            check_reminders(db_path, tenant, 30, 30)
            update = client.get(f"{path}/updates", params={"after": opened["cursor"]}).json()
            self.assertEqual(len(update["messages"]), 1)
            self.assertEqual(client.get(case).json()["state"], "reminded")

            with closing(open_database(db_path)) as database, database:
                database.execute("UPDATE chat_messages SET created_at = datetime('now', '-1 hour') WHERE kind = 'reminder'")
                database.execute("UPDATE conversation_history SET created_at = datetime('now', '-1 hour') WHERE actor = 'reminder'")
            check_reminders(db_path, tenant, 30, 30)
            self.assertEqual(client.get(case).json()["state"], "reminded")
            self.assertEqual(client.get(case + "/chat").json()["conversation_id"], opened["conversation_id"])
            conversation = opened["conversation_id"]
            for event in ("ringing", "missed"):
                client.post(f"/api/ops/scenarios/{conversation}/call",
                            json={"event": event, "call_id": "a"*32}).raise_for_status()
            self.assertEqual(client.get(case).json()["state"], "needs_staff")
            response = client.post(f"{path}/messages", json={"text": "tomorrow evening"})
            self.assertEqual(response.json(), {"state": "staff", "messages": []})
            self.assertEqual(client.post(f"{case}/takeover").status_code, 200)
            self.assertEqual(client.post(
                f"{case}/messages", json={"text": "I can help with your delivery."},
            ).status_code, 200)
            staff_update = client.get(f"{path}/updates", params={"after": update["cursor"]}).json()
            self.assertEqual(staff_update["messages"], [{"role": "staff", "text": "I can help with your delivery."}])
            self.assertEqual(client.get(f"{path}/updates", params={"after": staff_update["cursor"]}).json()["messages"], [])
            detail = client.get(case).json()
            self.assertEqual([item["actor"] for item in detail["messages"]], ["assistant", "reminder", "customer", "staff"])
            self.assertEqual([item["event"] for item in detail["timeline"]], ["first_message", "reminder_sent", "voice_ringing", "voice_missed", "ops_handoff", "ops_takeover"])

            with closing(open_database(db_path)) as database:
                record_call(database, detail["id"], "test", "mock", 1000, 500, 0, 20, True,
                            task="interpret", pricing=(80, {"test:mock": (1, 2, None)}))
            shipment_status = "DELIVERED"
            self.assertEqual(client.post(f"{case}/check-delivery").json(), {"delivery_status": "DELIVERED"})
            self.assertEqual(client.get("/api/ops/cases").json()["metrics"]["rescued_percent"], 100)
            for endpoint in ("/api/ops/overview", "/api/ops/costs"):
                data = client.get(endpoint).json()
                usage = data.get("ai_usage", data)
                self.assertEqual(usage["rescued_shipments"], 1)
                self.assertAlmostEqual(usage["estimated_per_rescue_inr"], 0.16)
                self.assertEqual(usage["estimated_per_rescue_inr"], usage["estimated_cost_inr"])
            shipment_status = "IN_TRANSIT"
            client.post(case + "/check-delivery").raise_for_status()
            self.assertIsNone(client.get("/api/ops/costs").json()["estimated_per_rescue_inr"])
            self.assertEqual(client.get("/api/ops/overview").json()["metrics"]["pending_outcomes"], 1)
            closing_message = {"role": "assistant", "text": "Sorry for the inconvenience. Thank you for your time. We’ll stop sending messages about this delivery."}
            self.assertEqual(client.post(f"{path}/messages", json={"text": "STOP"}).json(), {
                "state": "stopped", "messages": [closing_message],
            })
            self.assertEqual(client.get(case).json()["messages"][-1]["text"], closing_message["text"])
            self.assertTrue(opted_out)
            self.assertEqual(client.post(f"{case}/messages", json={"text": "Hello"}).status_code, 409)
            session = client.cookies.get("dellivery_ops")
            self.assertEqual(client.post("/api/ops/logout").status_code, 200)
            self.assertEqual(client.get("/api/ops/cases", headers={"Cookie": f"dellivery_ops={session}"}).status_code, 401)
            self.assertEqual([route for method, route in requests if method == "POST"], ["/v1/shipments/STAFF-AWB/opt-out"])
