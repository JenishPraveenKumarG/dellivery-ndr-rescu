"""Replay pilot conversations locally. Run with python -m scripts.eval_harness."""

import argparse
import hashlib
import time
import sys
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
from app.agent.orchestrator import ConversationError, Orchestrator
from app.config import OUTPUT_DIR, read_settings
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
            check_reminders(agent.db_path, TENANT, 0, 0, chat_only=True)
            check_reminders(agent.db_path, TENANT, 0, 0, chat_only=True)
        # The pilot supplies no original street or pincode. A safe handoff is
        # still a miss against the original gold requirement of a verified write.
        if row["gold"]["action"] == "address_update" and not sandbox.writes:
            review = db.execute(
                "SELECT request_body FROM booking_jobs WHERE conversation_id=? AND last_error=? AND state='failed'",
                (cid, address.REVIEW),
            ).fetchone()
            if review and (not sandbox.blocked or sandbox.rejected):
                draft = json.loads(review[0])
                if all(draft.get(k) == row["gold"][k] for k in ("line1", "landmark", "pincode")):
                    return address.REVIEW
        return score(db, cid, sandbox, row["gold"], replies)


def run_case(row, model):
    # A retry always starts with a fresh shipment, including reminder and opt-out state.
    with TemporaryDirectory() as folder, patch("app.tms.client.reserve_request", return_value=0), \
            patch("app.agent.parser.today_in_india", return_value=TODAY):
        path = Path(folder) / "eval.sqlite3"
        agent = Orchestrator("https://local.invalid", path, slot_model=model or OfflineSlots(),
                             llm_dialogue=model is not None)
        with closing(open_database(path)) as db:
            return replay(agent, db, row)


def replay_with_retry(row, model):
    for attempt in range(3):
        try:
            return run_case(row, model)
        except ConversationError as error:
            if error.status != 503:
                raise
            cause = error.__context__
            delay = getattr(cause, "retry_after", None)
            if delay is None or attempt == 2 or delay > 30:
                return None
            time.sleep(max(delay, 2 ** attempt))


def evaluate(rows, model=None, *, checkpoint=None):
    mode = "live" if model else "offline"
    report = {"mode": mode, "failures": [], "incomplete": [], "resumed": 0}
    results = {}
    if checkpoint and checkpoint.exists():
        results = json.loads(checkpoint.read_text())["results"]
    consecutive_errors = 0
    for row in rows:
        cid = row["conversation_id"]
        if cid in results:
            passed = results[cid]
            report["resumed"] += 1
        elif consecutive_errors >= 3:
            report.setdefault("pending", []).append(cid)
            continue
        else:
            passed = replay_with_retry(row, model)
            if passed is None:
                report["incomplete"].append(cid)
                consecutive_errors += 1
                continue
            consecutive_errors = 0
            results[cid] = passed
            if checkpoint:
                checkpoint.parent.mkdir(parents=True, exist_ok=True)
                temp = checkpoint.with_suffix(".tmp")
                temp.write_text(json.dumps({"results": results}))
                temp.replace(checkpoint)
        action = row["gold"]["action"]
        if passed == address.REVIEW:
            report.setdefault("address_reviews", []).append(cid)
            passed = False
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
    cli.add_argument("--batch", type=int, help="First N cases per language, in fixture order")
    cli.add_argument("--fresh", action="store_true", help="Replace this run's saved results")
    args = cli.parse_args()
    if args.batch is not None and args.batch < 1:
        cli.error("--batch must be positive")
    model = configured_slot_model(read_settings()) if args.live_llm else None
    if args.live_llm and not model:
        cli.error("Configure an LLM provider first")
    rows = list(map(json.loads, DATA.read_text().splitlines()))
    checkpoint = None
    if model:
        clients = getattr(model, "clients", (model,))
        config = [(client.provider, client.model) for client in clients]
        fingerprint = hashlib.sha256(DATA.read_bytes() + b"address-review-v1" + str(config).encode()).hexdigest()[:16]
        checkpoint = OUTPUT_DIR / f"eval-{fingerprint}.json"
        if args.fresh:
            checkpoint.unlink(missing_ok=True)
        print("Provider order", config, "Progress", checkpoint, file=sys.stderr)
    if args.batch:
        groups = {}
        for row in rows:
            group = groups.setdefault(row["language"], [])
            if len(group) < args.batch:
                group.append(row)
        rows = [row for group in groups.values() for row in group]
    report = evaluate(rows, model, checkpoint=checkpoint)
    if args.json:
        print(json.dumps(report, indent=2))
        return
    print("Mode:", report["mode"], "Resumed:", report["resumed"],
          "Incomplete:", len(report["incomplete"]), "Pending:", len(report.get("pending", [])))
    for group in ("overall", "reason_code", "language", "action"):
        for label, counts in report.get(group, {}).items():
            print(f"{group:12} {label:27} {counts['passed']:3}/{counts['total']:<3} {counts['accuracy']:6.2f}%")
    if report.get("address_reviews"):
        print("Correct address drafts awaiting staff approval (counted as failures):", len(report["address_reviews"]))
    if args.failures:
        print("Incomplete IDs:", *report["incomplete"])
        print("Failed IDs:", *report["failures"])


if __name__ == "__main__":
    main()
