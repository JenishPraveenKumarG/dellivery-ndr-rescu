"""Stage the backend and the read-only pilot queue for Railway."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def stage_backend(target):
    for name in ("Dockerfile", ".dockerignore", "requirements.txt", "railway.toml"):
        shutil.copy(ROOT / name, target)
    shutil.copytree(ROOT / "app", target / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env*"))
    fixture, = ROOT.glob("*-dellivery_pack*/ndr_events.jsonl")
    output = target / "app" / "pilot_queue.jsonl"
    with fixture.open(encoding="utf-8") as source, output.open("w", encoding="utf-8") as dest:
        for line in source:
            event = json.loads(line)
            row = {key: event.get(key) for key in (
                "ndr_id", "awb", "reason_code", "brand", "payment_mode", "attempt_no", "attempted_at"
            )}
            row["address"] = {"city": (event.get("address") or {}).get("city")}
            row["items"] = [
                {"name": item.get("name"), "qty": item.get("qty")}
                for item in event.get("items") or [] if isinstance(item, dict)
            ]
            print(json.dumps(row), file=dest)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        stage_backend(Path(directory))
        subprocess.run(["railway", "up", directory, "--path-as-root", "--detach", "-s", "backend"], check=True)
