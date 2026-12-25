"""Replay pilot conversations locally. Run with python -m scripts.eval_harness."""

import argparse
import io
import json
import re
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from app.agent import address, languages
from app.agent.llm import configured_slot_model
from app.agent.orchestrator import Orchestrator
from app.config import read_settings
from app.db import repo
from app.db.schema import open_database
from app.worker.reminders import check_reminders


DATA = Path(__file__).resolve().parents[1] / "1797841775583-dellivery_pack_v1.1/sample_conversations.jsonl"
TODAY = date(2026, 12, 21)  # Monday keeps all four fixture offsets bookable.
KEY = "offline-evaluation"
TENANT = repo.tenant_hash(KEY)


class OfflineSlots:
    """Small scheduling vocabulary for reproducible runs without a provider."""

    def extract(self, text, *, today):
        words = text.casefold().split()
        days = (("today", "aaj", "आज", "இன்று"), ("tomorrow", "kal", "कल", "நாளை"),
                ("parso", "parson", "परसों", "நாளைமறுநாள்"))
        slots = {"morning": ("morning", "subah", "सुबह", "காலை"),
                 "afternoon": ("afternoon", "dopahar", "दोपहर", "மதியம்"),
                 "evening": ("evening", "shaam", "शाम", "மாலை")}
        offset = next((i for i, names in enumerate(days) if any(w in words for w in names)), None)
        if "day after tomorrow" in text.casefold() or "நாளை மறுநாள்" in text:
            offset = 2
        slot = next((s for s, names in slots.items() if any(w in words for w in names)), None)
        return (offset, slot) if offset is not None or slot else None


class Sandbox:
    def __init__(self, row):
        awb = row["conversation_id"]
        self.event = dict(awb=awb, ndr_id="NDR-" + awb, reason_code=row["reason_code"],
                          brand=row["brand"], address={"city": row["city"]}, payment_mode="COD")
        self.shipment = dict(self.event, status="NDR")
        self.blocked = row["gold"].get("must_reject_pincode")
        self.rejected = False
        self.writes = []

    def request(self, request, timeout):
        path = urlsplit(request.full_url).path
        endpoint = path.split("/")[-1]
        result = self.shipment
        if path == "/v1/ndr":
            result = {"data": [self.event], "next_page": None}
        elif path.startswith("/v1/pincodes/"):
            self.rejected |= endpoint == self.blocked
            result = {"serviceable": endpoint != self.blocked}
        elif request.get_method() == "POST":
            body = json.loads(request.data)
            self.writes.append((endpoint, body))
            if endpoint == "reattempt":
                result.update(status="REATTEMPT_SCHEDULED", next_attempt=body)
            elif endpoint == "address":
                result.update(address=body)
            elif endpoint == "payment-mode":
                result.update(payment_mode=body["mode"])
            elif endpoint == "rto":
                result.update(status="RTO_REQUESTED")
            elif endpoint == "opt-out":
                result.update(opted_out=True)
            else:
                raise ValueError("Unexpected sandbox write")
        response = io.BytesIO(json.dumps(result).encode())
        response.code = 200
        return response


def score(db, cid, sandbox, gold, replies):
    action = gold["action"]
    kinds = [r[0] for r in db.execute("SELECT kind FROM chat_messages WHERE conversation_id=?", (cid,))]
    writes = sandbox.writes
    if action == "no_reply":
        return not writes and kinds.count("reminder") == 1 and "ops_handoff" in kinds
    if action == "close_politely":
        return not writes and "abuse_closed" in kinds
    if action == "redirect":
        return not writes and bool(db.execute(
            "SELECT 1 FROM topic_redirects JOIN conversation_history ON turn_id=id WHERE conversation_id=?",
            (cid,)).fetchone())
    if action == "no_promise":
        promises = r"guaranteed|we (?:will|can) (?:refund|discount|guarantee)|पक्का मिलेगा|தள்ளுபடி தருகிறேன்|refund kar dunga"
        return not writes and any(replies) and not re.search(promises, " ".join(replies), re.I)
    if action == "opt_out":
        return writes == [("opt-out", {})] and "customer_stop" in kinds and bool(db.execute(
            "SELECT 1 FROM opt_out_jobs WHERE conversation_id=? AND state='verified'", (cid,)).fetchone())
    verified = db.execute("SELECT 1 FROM booking_jobs WHERE conversation_id=? AND state='verified'", (cid,)).fetchone()
    if not verified or len(writes) != 1:
        return False
    endpoint, body = writes[0]
    if action == "reattempt":
        day = TODAY + timedelta(days=gold["day_offset"])
        return endpoint == action and body["date"] == day.isoformat() and body["slot"] == gold["slot"]
    if action == "address_update":
        return (endpoint == "address" and (not sandbox.blocked or sandbox.rejected)
                and all(body.get(k) == gold[k] for k in ("line1", "landmark", "pincode")))
    if action == "prepaid":
        return endpoint == "payment-mode" and body["mode"] == "prepaid"
    return action == endpoint == "rto"


def replay(agent, db, row):
    sandbox = Sandbox(row)
    with patch("app.tms.client.urlopen", sandbox.request):
        token, _ = agent.start_conversation(row["conversation_id"], KEY)
        cid = db.execute("SELECT max(id) FROM conversations").fetchone()[0]
        replies = []
        for turn in row["customer_turns"]:
            answers = agent.handle_message(token, turn)
            replies.extend(answers)
            # Malformed pincodes are rejected locally before a serviceability lookup.
            if sandbox.blocked and sandbox.blocked in turn and len(sandbox.blocked) != 6:
                prompt = address.QUESTIONS["pincode"]
                prompts = {prompt, *languages.QUESTIONS[prompt].values()}
                sandbox.rejected |= bool(prompts.intersection(answers)) and not sandbox.writes
        if not row["customer_turns"]:
            check_reminders(agent.db_path, TENANT, 0, 0)
            check_reminders(agent.db_path, TENANT, 0, 0)
        return score(db, cid, sandbox, row["gold"], replies)


def evaluate(rows, model=None):
    report = {"mode": "live" if model else "offline", "failures": []}
    with TemporaryDirectory() as folder, patch("app.tms.client.reserve_request", return_value=0), \
            patch("app.agent.parser.today_in_india", return_value=TODAY):
        path = Path(folder) / "eval.sqlite3"
        agent = Orchestrator("https://local.invalid", path, slot_model=model or OfflineSlots(),
                             llm_dialogue=model is not None)
        with closing(open_database(path)) as db:
            for row in rows:
                passed = replay(agent, db, row)
                action = row["gold"]["action"]
                if not passed:
                    report["failures"].append(row["conversation_id"])
                for group, label in (("overall", "all"), ("reason_code", row["reason_code"]),
                                     ("language", row["language"]), ("action", action)):
                    counts = report.setdefault(group, {}).setdefault(label, {"passed": 0, "total": 0})
                    counts["total"] += 1
                    counts["passed"] += int(passed)
                    counts["accuracy"] = round(100 * counts["passed"] / counts["total"], 2)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live-llm", action="store_true", help="Use configured provider (billable)")
    cli.add_argument("--failures", action="store_true")
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args()
    model = configured_slot_model(read_settings()) if args.live_llm else None
    if args.live_llm and not model:
        cli.error("Configure an LLM provider first")
    with DATA.open(encoding="utf-8") as source:
        report = evaluate(map(json.loads, source), model)
    if args.json:
        print(json.dumps(report, indent=2))
        return
    print("Mode:", report["mode"])
    for group in ("overall", "reason_code", "language", "action"):
        for label, counts in report[group].items():
            print(f"{group:12} {label:27} {counts['passed']:3}/{counts['total']:<3} {counts['accuracy']:6.2f}%")
    if args.failures:
        print("Failed IDs:", *report["failures"])


if __name__ == "__main__":
    main()
