import io
import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch
from urllib.error import HTTPError

from app.db.repo import reserve_request
from app.db.schema import open_database
from app.tms.client import TmsClient, TmsError


class TmsClientTest(unittest.TestCase):
    def test_full_import_waits_for_quota_and_resumes_the_same_page(self):
        client = TmsClient("https://invalid.example", "first")
        first_page = {"data": [{"ndr_id": "one"}], "next_page": 2}
        second_page = {"data": [{"ndr_id": "two"}], "next_page": None}
        with patch.object(client, "ndr_page", side_effect=[first_page, TmsError(429, 12), second_page]) as fetch, patch(
            "app.tms.client.time.sleep"
        ) as sleep:
            self.assertEqual(list(client.iter_ndr_pages(page=1, per_page=50, wait_for_quota=True)), [first_page, second_page])
        self.assertEqual(fetch.call_args_list, [call(page=1, per_page=50), call(page=2, per_page=50), call(page=2, per_page=50)])
        sleep.assert_called_once_with(12)

    def test_pagination_and_per_key_quota(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "tms.sqlite3"
            client = TmsClient("https://invalid.example", "first", path)
            with patch.object(client, "request", side_effect=[
                (200, {"data": [{"ndr_id": "one"}], "next_page": 2}),
                (200, {"data": [{"ndr_id": "two"}], "next_page": None}),
            ]) as request:
                self.assertEqual([row["ndr_id"] for row in client.iter_ndrs(status="open")], ["one", "two"])
                self.assertIn("page=2", request.call_args.args[0])
            with closing(open_database(path)) as database, patch("app.db.repo.time.time", return_value=1):
                for _ in range(30):
                    self.assertEqual(reserve_request(database, client.tenant), 0)
                self.assertEqual(reserve_request(database, client.tenant), 60)
                self.assertEqual(reserve_request(database, "other-tenant"), 0)

    def test_temporary_write_retries_same_body_and_key_and_honors_retry_after(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "tms.sqlite3"
            client = TmsClient("https://invalid.example", "first", path)
            writes = []

            def mock_tms(request, timeout):
                writes.append((request.data, request.get_header("Idempotency-key")))
                if len(writes) == 1:
                    raise HTTPError(request.full_url, 500, "error", {}, io.BytesIO())
                if len(writes) == 3:
                    raise HTTPError(request.full_url, 429, "limited", {"Retry-After": "25"}, io.BytesIO())
                response = io.BytesIO(json.dumps({}).encode())
                response.code = 200
                return response

            with patch("app.tms.client.urlopen", side_effect=mock_tms), patch("app.tms.client.time.sleep"):
                client.book("AWB-1", "{}", "same-key")
                self.assertEqual(writes, [(b"{}", "same-key")] * 2)
                with self.assertRaises(TmsError) as limited:
                    client.book("AWB-1", "{}", "same-key")
                self.assertEqual(limited.exception.retry_after, 25)
                with self.assertRaises(TmsError) as cooldown:
                    client.book("AWB-1", "{}", "same-key")
                self.assertGreater(cooldown.exception.retry_after, 0)
                self.assertEqual(len(writes), 3)
