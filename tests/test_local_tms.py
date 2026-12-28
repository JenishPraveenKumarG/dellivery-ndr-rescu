from datetime import date
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.tms.client import TmsClient, TmsError, LOCAL_URL
from scripts.local_demo import local_app, LOCAL_KEY


class LocalPilot(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        path = Path(work.name)
        self.db = path / 'test.sqlite3'
        self.fixture = path / 'events.jsonl'
        reasons = ('CUSTOMER_NOT_REACHABLE', 'FUTURE_DELIVERY_REQUESTED', 'ADDRESS_ISSUE',
                   'COD_NOT_READY', 'CUSTOMER_REFUSED')
        with self.fixture.open('w') as file:
            for i, reason in enumerate(reasons):
                event = dict(awb=f"TEST{i}", ndr_id=f"DEMO{i}", reason_code=reason, brand="Test",
                             payment_mode="COD", address={"line1": "12 Demo Road", "city": "Test City",
                                                          "pincode": "560038"})
                print(json.dumps(event), file=file)
        self.app = local_app(self.db, self.fixture, "private-test")
        self.tms = TmsClient(LOCAL_URL, LOCAL_KEY, self.db)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.client.post('/api/ops/login', json={'username':'admin','password':'private-test'}).raise_for_status()

    def start(self, reason):
        response = self.client.post('/api/ops/scenarios', json={'reason':reason})
        response.raise_for_status()
        self.chat = response.json()
        return self.chat['case_id']

    def send(self, text):
        url = '/api/ops/scenarios/' + self.chat['conversation_id'] + '/messages'
        result = self.client.post(url, json={'text':text})
        result.raise_for_status()
        return result.json()['state']

    @patch('app.tms.client.urlopen', side_effect=AssertionError('external TMS access'))
    def test_booking_courier_and_metrics(self, network):
        case = self.start("CUSTOMER_NOT_REACHABLE")
        url = f"/api/ops/cases/{case}/local-outcome"
        self.assertEqual(self.client.post(url,json={'status':'DELIVERED'}).status_code,409)
        with patch('app.agent.parser.today_in_india',return_value=date(2026, 12, 28)):
            self.assertEqual(self.send("Tomorrow morning"),'awaiting_confirmation')
            self.assertEqual(self.tms.shipment('TEST0')['status'],'NDR')
            self.assertEqual(self.send("yes"),'verified')
        self.assertEqual(self.tms.shipment('TEST0')['next_attempt']['slot'],'morning')
        for status in ('ATTEMPT_FAILED','DELIVERED'):
            self.client.post(url,json={'status':status}).raise_for_status()
        self.assertEqual(self.client.post(url,json={'status':'RETURNED_TO_ORIGIN'}).status_code,409)
        self.assertEqual(self.client.get('/api/ops/overview').json()['metrics']['delivered'],1)
        self.assertEqual(self.client.post(url.replace('local-outcome','check-delivery')).json()['delivery_status'],'DELIVERED')
        self.assertEqual(local_app(self.db,self.fixture,"private-test").state.agent.base_url, LOCAL_URL)
        self.assertEqual(self.tms.shipment('TEST0')['status'],'DELIVERED')
        network.assert_not_called()

    def test_return_prepaid_and_stop(self):
        case = self.start("CUSTOMER_REFUSED")
        self.assertEqual(self.send('Return parcel'),'awaiting_confirmation')
        self.assertEqual(self.send('yes'),'verified')
        url = f"/api/ops/cases/{case}/local-outcome"
        self.assertEqual(self.client.post(url,json={'status':'DELIVERED'}).status_code,409)
        self.client.post(url,json={'status':'RETURNED_TO_ORIGIN'}).raise_for_status()
        self.start("COD_NOT_READY")
        self.assertEqual(self.send('yes'),'verified')
        self.assertEqual(self.tms.shipment('TEST3')['payment_mode'],'prepaid_pending')
        self.start("FUTURE_DELIVERY_REQUESTED")
        self.assertEqual(self.send('STOP'),'stopped')
        self.assertTrue(self.tms.shipment('TEST1')['opted_out'])

    def test_address_review_and_staff_control(self):
        case = self.start("ADDRESS_ISSUE")
        self.assertEqual(self.send("Flat 302, Example Road; Landmark: Sample Park; City: Bengaluru; Pincode: 560038"),
                         "awaiting_confirmation")
        self.assertEqual(self.send("yes"), "staff")
        self.assertNotEqual(self.tms.shipment("TEST2")["address"]["city"], "Bengaluru")
        self.client.cookies.clear()
        response = self.client.post(f"/api/ops/cases/{case}/local-outcome", json={"status": "DELIVERED"})
        self.assertEqual(response.status_code, 401)

    def test_serviceability_and_idempotency(self):
        self.assertFalse(self.tms.pincode_serviceable('000000'))
        self.assertTrue(self.tms.pincode_serviceable('560038'))
        body = json.dumps({'line1':'12 Demo Road','landmark':'Park','city':'Test City','pincode':'560038'})
        self.tms.update_address('TEST2',body,'key1')
        self.tms.update_address('TEST2',body,'key1')
        self.assertEqual(self.tms.shipment('TEST2')['address']['landmark'],'Park')
        with self.assertRaises(TmsError):
            self.tms.update_address('TEST2',body.replace('Park','Hall'),'key1')
        self.assertEqual(len(list(self.tms.iter_ndrs(status='open',per_page=2))),4)
