"""Launch the local-only pilot on loopback with an isolated, resumable database."""
import argparse
import json
import re
import secrets
from pathlib import Path

import uvicorn

from app.config import OUTPUT_DIR
from app.db.repo import tenant_hash
from app.main import create_app
from app.tms.client import LOCAL_URL
from app.tms.local import seed
from app.agent.orchestrator import OPENINGS

ROOT = Path(__file__).resolve().parents[1]
LOCAL_KEY = "offline-pilot"


class DemoSlots:
    """Deterministic day and slot phrases for use without provider credentials."""
    def extract(self, text, *, today):
        days = re.search(r"\b(day after tomorrow|tomorrow|today)\b", text, re.I)
        slot = re.search(r"\b(morning|afternoon|evening)\b", text, re.I)
        if days or slot:
            offset = {"today": 0, "tomorrow": 1, "day after tomorrow": 2}
            return (offset[days[0].lower()] if days else None, slot[0].lower() if slot else None)


def synthetic_pilot():
    for i, reason in enumerate(OPENINGS, 1):
        yield dict(awb=f"DEMO{i:05}", ndr_id=f"LOCAL{i}", reason_code=reason, brand="Sample Shop",
                   payment_mode="COD", attempt_no=1, address={"line1": "12 Example Road",
                   "landmark": "Park", "city": "Bengaluru", "pincode": "560038"})


def local_app(path, fixture, password):
    total = seed(path, tenant_hash(LOCAL_KEY), fixture)
    if not total:
        raise ValueError("The pilot file is empty.")
    settings = {
        "ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": password,
        "ENABLE_CUSTOMER_DEMO": "1", "CUSTOMER_DEMO_AWB": "auto",
        "TMS_API_KEY": LOCAL_KEY, "TMS_BASE_URL": LOCAL_URL, "ENABLE_LLM_DIALOGUE": "0",
    }
    application = create_app(settings, db_path=path)
    application.state.agent.slot_model = DemoSlots()
    print(f"Local simulation: {total} shipments. No cloud TMS or hosted model calls.")
    return application


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", default="pilot", help="Use a new name for a fresh demo")
    parser.add_argument("--fixture", type=Path, default=next(ROOT.glob("*pack*/ndr_events.jsonl"), None))
    args = parser.parse_args()
    if not re.fullmatch("[a-zA-Z0-9_-]{1,48}", args.run):
        parser.error("Use a short run name with letters, numbers, dashes or underscores.")
    if args.fixture is None:
        print("Pilot file missing. Starting with synthetic cases.")
        args.fixture = OUTPUT_DIR / "local" / "synthetic.jsonl"
        args.fixture.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        args.fixture.write_text("".join(json.dumps(r) + "\n" for r in synthetic_pilot()))
    if not args.fixture.is_file():
        parser.error("Supply --fixture /path/to/ndr_events.jsonl from the pilot pack.")
    password = secrets.token_urlsafe(12)
    demo = local_app(OUTPUT_DIR / "local" / (args.run + ".sqlite3"), args.fixture, password)
    print(f"Local login: admin / {password}", flush=True)
    uvicorn.run(demo, host="127.0.0.1", port=8000, access_log=False)
