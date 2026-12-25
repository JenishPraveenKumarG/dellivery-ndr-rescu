"""Fetch or import NDRs for the configured sandbox tenant."""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.config import OUTPUT_DIR, database_path, read_settings
from app.db.repo import save_ndrs, tenant_hash
from app.db.schema import open_database
from app.safety.masking import mask_personal_details
from app.tms.client import TmsClient, TmsError


def save_json(path, data):
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as output:
        temp_path = Path(output.name)
        try:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def list_ndrs(database, tenant):
    count = database.execute(
        "SELECT COUNT(*) FROM ndrs WHERE tenant_hash = ?", (tenant,)
    ).fetchone()[0]
    print(f"{count} NDRs stored for this tenant (showing up to 20).")
    for row in database.execute(
        """
        SELECT ndr_id, awb, reason_code, tms_status
        FROM ndrs WHERE tenant_hash = ? ORDER BY ndr_id LIMIT 20
        """,
        (tenant,),
    ):
        print("\t".join(str(value) if value is not None else "-" for value in row))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--from-file", type=Path, help="Import a raw JSON response from the configured tenant")
    modes.add_argument("--list", action="store_true", help="List stored NDRs for the configured tenant")
    modes.add_argument("--all", action="store_true", help="Fetch every sandbox page and upsert it in SQLite")
    args = parser.parse_args()
    settings = read_settings()
    live = not (args.from_file or args.list)
    required = ("TMS_API_KEY", "TMS_BASE_URL") if live else ("TMS_API_KEY",)
    missing = [name for name in required if not settings[name]]
    if missing:
        print(f"Missing settings in .env.local or environment: {', '.join(missing)}", file=sys.stderr)
        return 1

    tenant = tenant_hash(settings["TMS_API_KEY"])
    try:
        if args.list:
            with closing(open_database()) as database:
                list_ndrs(database, tenant)
            return 0
        if args.all:
            client = TmsClient(settings["TMS_BASE_URL"], settings["TMS_API_KEY"])
            count = 0
            print("Reading live sandbox pages. The per-key quota can introduce a pause.", flush=True)
            with closing(open_database()) as database:
                for page in client.iter_ndr_pages(page=1, per_page=50, wait_for_quota=True):
                    count += save_ndrs(database, tenant, page)
                total = database.execute("SELECT COUNT(*) FROM ndrs WHERE tenant_hash = ?", (tenant,)).fetchone()[0]
            print(f"Fetched {count} records. SQLite now contains {total} cases for this tenant.")
            return 0
        if args.from_file:
            data = json.loads(args.from_file.read_text(encoding="utf-8"))
        else:
            data = TmsClient(settings["TMS_BASE_URL"], settings["TMS_API_KEY"]).ndr_page()
        with closing(open_database()) as database:
            count = save_ndrs(database, tenant, data)
        print(f"Upserted {count} NDRs in {database_path()}.")
        if data.get("next_page") is not None:
            print(f"The sandbox reports more results (next page: {data['next_page']}).")
        if live:
            OUTPUT_DIR.mkdir(mode=0o700, exist_ok=True)
            save_json(OUTPUT_DIR / "ndr-raw.json", data)
            save_json(OUTPUT_DIR / "ndr-masked.json", mask_personal_details(data))
            print("Saved raw and masked JSON in .ndr-output/.")
    except TmsError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Could not complete the NDR operation: {error}", file=sys.stderr)
        return 1
    return 0


