"""Import the configured sandbox feed and checkpoint after each page."""

import time
from contextlib import closing
from http.client import HTTPException
from uuid import uuid4

from app.db.repo import upsert_ndrs
from app.db.schema import open_database
from app.tms.client import TmsError
from app.worker.outreach import enqueue_page


def sync_status(database, tenant):
    row = database.execute(
        "SELECT state, pages, fetched, total, issue FROM ndr_sync WHERE tenant_hash = ?", (tenant,),
    ).fetchone()
    return dict(zip(("state", "pages", "fetched", "total", "issue"), row or ("idle", 0, 0, None, None)))


def queue_sync(database, tenant):
    with database:
        database.execute(
            """INSERT INTO ndr_sync (tenant_hash) VALUES (?)
               ON CONFLICT(tenant_hash) DO UPDATE SET
                 next_page = CASE WHEN state = 'complete' THEN 1 ELSE next_page END,
                 pages = CASE WHEN state = 'complete' THEN 0 ELSE pages END,
                 fetched = CASE WHEN state = 'complete' THEN 0 ELSE fetched END,
                 state = 'queued', failures = 0, retry_at = 0, issue = NULL
               WHERE state IN ('complete', 'failed')""", (tenant,),
        )
    return sync_status(database, tenant)


def process_sync_page(client, *, refresh_seconds=None, outreach=False):
    tenant = client.tenant
    token = uuid4().hex
    automatic = refresh_seconds is not None
    with closing(open_database(client.db_path)) as database:
        now = time.time()
        with database:
            if automatic:
                database.execute("INSERT OR IGNORE INTO ndr_sync (tenant_hash) VALUES (?)", (tenant,))
            claim = database.execute(
                """UPDATE ndr_sync SET state = 'running', lease_token = ?, lease_until = ?, issue = NULL,
                     next_page = CASE WHEN state = 'complete' THEN 1 ELSE next_page END,
                     pages = CASE WHEN state = 'complete' THEN 0 ELSE pages END,
                     fetched = CASE WHEN state = 'complete' THEN 0 ELSE fetched END,
                     failures = CASE WHEN state IN ('complete', 'failed') THEN 0 ELSE failures END
                   WHERE tenant_hash = ? AND retry_at <= ? AND lease_until <= ?
                     AND (state IN ('queued', 'running')
                          OR (? AND (state = 'complete' OR (state = 'failed' AND issue IN ('quota', 'unavailable')))))""",
                (token, now + 90, tenant, now, now, automatic),
            )
            if not claim.rowcount:
                return False
            page, failures = database.execute(
                "SELECT next_page, failures FROM ndr_sync WHERE tenant_hash = ?", (tenant,),
            ).fetchone()
        try:
            result = client.ndr_page(page=page, per_page=50)
            next_page = result.get("next_page")
            if next_page is not None:
                next_page = int(next_page)
                if next_page <= page:
                    raise ValueError("Invalid next page")
            total = result.get("total")
            if not isinstance(total, int) or total < 0:
                total = None
            next_refresh = time.time() + refresh_seconds if next_page is None and automatic else 0
            with database:
                checkpoint = database.execute(
                    """UPDATE ndr_sync SET state = ?, next_page = ?, total = COALESCE(?, total),
                         pages = pages + 1, fetched = fetched + ?, failures = 0, retry_at = ?,
                         lease_token = NULL, lease_until = 0
                       WHERE tenant_hash = ? AND lease_token = ?""",
                    ("queued" if next_page is not None else "complete", next_page or page,
                     total, len(result["data"]), next_refresh, tenant, token),
                )
                if checkpoint.rowcount:
                    if outreach:
                        enqueue_page(database, tenant, result["data"], next_page is None)
                    upsert_ndrs(database, tenant, result)
            return bool(checkpoint.rowcount and next_page is not None)
        except TmsError as error:
            retryable = error.status in (408, 429) or error.status >= 500
            rate_limited = error.status == 429
            retry_after = error.retry_after
        except (HTTPException, OSError):
            retryable, rate_limited, retry_after = True, False, 0
        except (ValueError, KeyError, AttributeError, TypeError):
            retryable, rate_limited, retry_after = False, False, 0
        retry = retryable and failures < 4
        backoff = max(retry_after or 0, 2 ** (failures + 1))
        if not retry and automatic:
            backoff = max(backoff, refresh_seconds)
        issue = "quota" if rate_limited else "unavailable" if retryable else "rejected"
        with database:
            database.execute(
                """UPDATE ndr_sync SET state = ?, failures = failures + 1, retry_at = ?, issue = ?,
                     lease_token = NULL, lease_until = 0 WHERE tenant_hash = ? AND lease_token = ?""",
                ("queued" if retry else "failed", time.time() + backoff, issue, tenant, token),
            )
        return False
