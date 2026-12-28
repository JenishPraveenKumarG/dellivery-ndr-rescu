"""Opt-in pilot transport simulator. No network or provider credentials."""
import json
from contextlib import closing
from urllib.parse import parse_qs, unquote, urlsplit

from app.db.repo import upsert_ndrs
from app.db.schema import open_database
from app.tms.client import TmsError

SCHEMA = """
CREATE TABLE IF NOT EXISTS local_shipments (
    awb TEXT PRIMARY KEY,
    event TEXT NOT NULL,
    shipment TEXT NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS local_pincodes (pincode TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS local_writes (
    operation_key TEXT PRIMARY KEY,
    awb TEXT NOT NULL REFERENCES local_shipments(awb),
    action TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def seed(path, tenant, fixture):
    with closing(open_database(path)) as db, db:
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM local_shipments LIMIT 1").fetchone():
            with fixture.open(encoding="utf-8") as source:
                for line in source:
                    event = json.loads(line)
                    event["status"] = "open"
                    shipment = dict(event, status="NDR", opted_out=False)
                    db.execute("INSERT INTO local_shipments VALUES (?,?,?,0)",
                               (event["awb"], json.dumps(event), json.dumps(shipment)))
                    db.execute("INSERT OR IGNORE INTO local_pincodes VALUES (?)",
                               (str(event["address"]["pincode"]),))
        events = [json.loads(row[0]) for row in db.execute("SELECT event FROM local_shipments")]
        upsert_ndrs(db, tenant, {"data": events})
        return len(events)


def page(db, query):
    params = parse_qs(query)
    number = max(1, int(params.get("page", ["1"])[0]))
    size = max(1, min(50, int(params.get("per_page", ["50"])[0])))
    where, args = " WHERE 1=1", []
    if "awb" in params:
        where += " AND awb=?"
        args.append(params["awb"][0])
    if "status" in params:
        where += " AND closed=?"
        args.append(int(params["status"][0] == "closed"))
    total = db.execute("SELECT count(*) FROM local_shipments" + where, args).fetchone()[0]
    rows = db.execute("SELECT event FROM local_shipments" + where + " ORDER BY rowid LIMIT ? OFFSET ?",
                      (*args, size, (number - 1) * size))
    return {"data": [json.loads(row[0]) for row in rows], "total": total,
            "next_page": number + 1 if number * size < total else None}


def read_shipment(db, awb):
    row = db.execute("SELECT shipment FROM local_shipments WHERE awb=?", (awb,)).fetchone()
    if not row:
        raise TmsError(404)
    return json.loads(row[0])


def serviceable(db, code):
    return bool(db.execute("SELECT 1 FROM local_pincodes WHERE pincode=?", (code,)).fetchone())


def write(db, awb, action, body, key):
    if not key:
        raise ValueError("Local writes require an operation key.")
    encoded = json.dumps(body, sort_keys=True)
    prior = db.execute("SELECT awb, action, body FROM local_writes WHERE operation_key=?", (key,)).fetchone()
    shipment = read_shipment(db, awb)
    if prior:
        if prior != (awb, action, encoded):
            raise TmsError(409)
        return shipment
    if action == "opt-out":
        shipment["opted_out"] = True
    elif shipment["status"] != "NDR" or shipment["opted_out"]:
        raise TmsError(409)
    elif action == "reattempt":
        shipment.update(status="REATTEMPT_SCHEDULED", next_attempt=body)
    elif action == "address":
        if not serviceable(db, str(body["pincode"])):
            raise TmsError(422)
        shipment["address"] = body
    elif action == "payment-mode" and body.get("mode") == "prepaid":
        shipment.update(payment_mode="prepaid_pending", payment_link="https://payment.invalid/demo")
    elif action == "rto":
        shipment["status"] = "RTO_REQUESTED"
    else:
        raise TmsError(422)
    db.execute("INSERT INTO local_writes(operation_key,awb,action,body) VALUES (?,?,?,?)",
               (key, awb, action, encoded))
    # Closing the failure report is distinct from successful delivery.
    db.execute("""UPDATE local_shipments SET shipment=?, closed=1,
                  event=json_set(event,'$.status','closed') WHERE awb=?""", (json.dumps(shipment), awb))
    return shipment


def request(path, route, body, key):
    url = urlsplit(route)
    with closing(open_database(path)) as db, db:
        if url.path == "/v1/ndr":
            return 200, page(db, url.query)
        if url.path.startswith("/v1/pincodes/"):
            return 200, {"serviceable": serviceable(db, url.path.split("/")[-1])}
        if not url.path.startswith("/v1/shipments/"):
            raise TmsError(404)
        awb, _, action = url.path[len("/v1/shipments/"):].partition("/")
        awb = unquote(awb)
        if body is None:
            return 200, read_shipment(db, awb)
        db.execute("BEGIN IMMEDIATE")
        return 200, write(db, awb, action, json.loads(body), key)


def courier_outcome(db, awb, status, conversation):
    """Called inside a staff transaction after the original action was verified."""
    from app.db.repo import record

    shipment = read_shipment(db, awb)
    if shipment["status"] == status:
        return
    if status not in outcome_choices(shipment["status"]):
        raise TmsError(409)
    shipment["status"] = status
    db.execute("UPDATE local_shipments SET shipment=? WHERE awb=?", (json.dumps(shipment), awb))
    record(db, conversation, "local_" + status.lower(), "Simulated courier: " + status.replace("_", " "))


def outcome_choices(status):
    if status in {"DELIVERED", "RETURNED_TO_ORIGIN"}:
        return []
    if status == "RTO_REQUESTED":
        return ["RETURNED_TO_ORIGIN"]
    return ["DELIVERED", "ATTEMPT_FAILED", "RETURNED_TO_ORIGIN"]
