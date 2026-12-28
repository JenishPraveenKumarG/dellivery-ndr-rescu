import json
import time
from contextlib import closing
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from app.db.repo import reserve_request, set_cooldown, tenant_hash
from app.db.schema import open_database


class TmsError(Exception):
    def __init__(self, status, retry_after=0):
        self.status = status
        self.retry_after = retry_after
        super().__init__(f"TMS HTTP {status}")


def retry_delay(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return 0


LOCAL_URL = "local://pilot"


class TmsClient:
    def __init__(self, base_url, key, db_path=None):
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.tenant = tenant_hash(key)
        self.db_path = db_path

    def request(self, path, body=None, operation_key=None, *, probe=False):
        if self.base_url == LOCAL_URL:
            from app.tms.local import request
            return request(self.db_path, path, body, operation_key)
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json"}
        if body is not None:
            if not operation_key and not probe:
                raise ValueError("A booking write needs an idempotency key.")
            headers["Content-Type"] = "application/json"
        if operation_key:
            headers["Idempotency-Key"] = operation_key
        request = Request(self.base_url + path, headers=headers, data=body)
        for attempt in range(1 if probe else 3):
            with closing(open_database(self.db_path)) as database:
                wait = reserve_request(database, self.tenant)
            if wait:
                raise TmsError(429, wait)
            try:
                with urlopen(request, timeout=5) as response:
                    raw = response.read()
                    return response.code, json.loads(raw) if raw else None
            except HTTPError as error:
                with error:
                    status = error.code
                    delay = max(2 ** attempt, retry_delay(error.headers.get("Retry-After")))
                    if status == 429:
                        with closing(open_database(self.db_path)) as database:
                            set_cooldown(database, self.tenant, delay)
                    if probe:
                        try:
                            return status, json.load(error)
                        except ValueError:
                            return status, None
                if attempt == 2 or delay > 2 or (status != 429 and not 500 <= status < 600):
                    raise TmsError(status, delay) from None
                time.sleep(delay)

    def ndr_page(self, **query):
        return self.request("/v1/ndr" + ("?" + urlencode(query) if query else ""))[1]

    def iter_ndrs(self, **query):
        for page in self.iter_ndr_pages(**query):
            yield from page["data"]

    def iter_ndr_pages(self, *, wait_for_quota=False, **query):
        seen = {query.get("page", 1)}
        while True:
            for attempt in range(4):
                try:
                    page = self.ndr_page(**query)
                    break
                except TmsError as error:
                    if not wait_for_quota or error.status != 429 or attempt == 3:
                        raise
                    time.sleep(max(1, error.retry_after))
            yield page
            next_page = page.get("next_page")
            if next_page is None:
                return
            if next_page in seen:
                raise ValueError("TMS repeated a page.")
            seen.add(next_page)
            query["page"] = next_page

    def shipment(self, awb):
        _, response = self.request(f"/v1/shipments/{quote(awb, safe='')}")
        if isinstance(response, dict):
            for shipment in (response, response.get("shipment"), response.get("data")):
                if isinstance(shipment, dict) and shipment.get("awb") == awb:
                    return shipment
        raise ValueError("Unrecognized shipment response.")

    def book(self, awb, body, key):
        self.request(f"/v1/shipments/{quote(awb, safe='')}/reattempt", body.encode(), key)

    def pincode_serviceable(self, pincode):
        try:
            _, result = self.request(f"/v1/pincodes/{quote(pincode, safe='')}")
        except TmsError as error:
            if error.status == 404:
                return False
            raise
        if isinstance(result, dict) and isinstance(result.get("serviceable"), bool):
            return result["serviceable"]
        raise TmsError(502)

    def update_address(self, awb, body, key):
        self.request(f"/v1/shipments/{quote(awb, safe='')}/address", body.encode(), key)

    def update_payment_mode(self, awb, body, key):
        self.request(f"/v1/shipments/{quote(awb, safe='')}/payment-mode", body.encode(), key)

    def return_to_origin(self, awb, body, key):
        self.request(f"/v1/shipments/{quote(awb, safe='')}/rto", body.encode(), key)

    def opt_out(self, awb, key):
        self.request(f"/v1/shipments/{quote(awb, safe='')}/opt-out", b"{}", key)
