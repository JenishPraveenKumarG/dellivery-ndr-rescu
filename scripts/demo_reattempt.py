"""Play the hardcoded reschedule conversation in a terminal."""

import argparse
from contextlib import closing

from app.agent.llm import configured_slot_model
from app.agent.orchestrator import ConversationError, Orchestrator
from app.config import read_settings
from app.db.repo import tenant_hash
from app.db.schema import open_database
from app.tms.client import TmsError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--awb", help="Pick a specific future-delivery shipment")
    args = parser.parse_args()
    settings = read_settings()
    key, base_url = settings["TMS_API_KEY"], settings["TMS_BASE_URL"]
    if not key or not base_url:
        print("Set TMS_API_KEY and TMS_BASE_URL in .env.local.")
        return 1
    awb = args.awb
    if not awb:
        with closing(open_database()) as db:
            row = db.execute(
                """SELECT awb FROM ndrs WHERE tenant_hash = ?
                   AND reason_code = 'FUTURE_DELIVERY_REQUESTED'
                   AND COALESCE(tms_status, '') != 'closed' ORDER BY ndr_id LIMIT 1""",
                (tenant_hash(key),),
            ).fetchone()
        if not row:
            print("Poll for shipments or pass an AWB with --awb.")
            return 1
        awb = row[0]

    agent = Orchestrator(base_url, slot_model=configured_slot_model(settings))
    try:
        token, opening = agent.start_conversation(awb, key)
        print(f"Agent: {opening[0]}")
        for prompt in ("Customer (when?): ", "Customer (confirm the slot): "):
            reply = input(prompt)
            replies = agent.handle_message(token, reply)
            for message in replies:
                print(f"Agent: {message}")
            if not replies or replies[0].startswith("Please "):
                break
    except ConversationError as error:
        print(error)
        return 1
    except (EOFError, OSError, ValueError, TmsError):
        print("Could not complete the demo.")
        return 1
    return 0
