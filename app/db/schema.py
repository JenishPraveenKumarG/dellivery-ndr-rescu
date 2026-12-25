import os
import sqlite3

from app.config import database_path


SCHEMA = """
CREATE TABLE IF NOT EXISTS ndrs (
    tenant_hash TEXT NOT NULL,
    ndr_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    reason_code TEXT,
    tms_status TEXT,
    tms_payload TEXT NOT NULL,
    PRIMARY KEY (tenant_hash, ndr_id)
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    tenant_hash TEXT NOT NULL,
    ndr_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'closed')),
    FOREIGN KEY (tenant_hash, ndr_id) REFERENCES ndrs (tenant_hash, ndr_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_conversation
ON conversations (tenant_hash, ndr_id) WHERE state = 'active';
CREATE INDEX IF NOT EXISTS conversations_by_ndr ON conversations (tenant_hash, ndr_id, id);

CREATE TABLE IF NOT EXISTS first_message_jobs (
    tenant_hash TEXT NOT NULL,
    ndr_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    PRIMARY KEY (tenant_hash, ndr_id),
    FOREIGN KEY (tenant_hash, ndr_id) REFERENCES ndrs (tenant_hash, ndr_id)
);
"""

BOOKING_SCHEMA = """
        CREATE TABLE IF NOT EXISTS booking_jobs (
            conversation_id INTEGER PRIMARY KEY REFERENCES conversations (id),
            request_body TEXT NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE,
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'verified', 'failed')),
            retry_count INTEGER NOT NULL DEFAULT 0,
            retry_at REAL NOT NULL DEFAULT 0,
            last_error TEXT
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            conversation_id INTEGER NOT NULL REFERENCES conversations (id),
            kind TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (conversation_id, kind)
        );

        CREATE TABLE IF NOT EXISTS opt_out_jobs (
            tenant_hash TEXT NOT NULL,
            awb TEXT NOT NULL,
            conversation_id INTEGER NOT NULL REFERENCES conversations (id),
            idempotency_key TEXT NOT NULL UNIQUE,
            state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'verified', 'failed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            retry_at REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (tenant_hash, awb)
        );

        CREATE TABLE IF NOT EXISTS demo_timeline (
            conversation_id INTEGER NOT NULL REFERENCES conversations (id),
            event TEXT NOT NULL,
            detail TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (conversation_id, event)
        );
    """

def open_database(path=None):
    path = path or database_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(descriptor)
    database = sqlite3.connect(path, timeout=10)
    try:
        if database.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise sqlite3.OperationalError("Could not enable WAL mode")
        database.execute("PRAGMA foreign_keys=ON")
        database.executescript(SCHEMA + BOOKING_SCHEMA + API_SCHEMA)
        ensure_usage_view(database)
    except sqlite3.Error:
        database.close()
        raise
    return database


def ensure_usage_view(database):
    view = database.execute("SELECT sql FROM sqlite_master WHERE type = 'view' AND name = 'llm_usage_events'").fetchone()
    if view and "price_snapshot" in view[0]:
        return
    with database:
        database.execute("BEGIN IMMEDIATE")
        columns = {column[1] for column in database.execute("PRAGMA table_info(llm_calls)")}
        if "cached_input_tokens" not in columns:
            database.execute("ALTER TABLE llm_calls ADD COLUMN cached_input_tokens INTEGER")
        for field, datatype in (("task", "TEXT"), ("turn_id", "INTEGER"), ("price_snapshot", "TEXT")):
            if field not in columns:
                database.execute(f"ALTER TABLE llm_calls ADD COLUMN {field} {datatype}")
        database.execute("DROP VIEW IF EXISTS llm_usage_events")
        database.execute("""
            CREATE VIEW llm_usage_events AS
                SELECT conversation_id, provider, model, input_tokens, output_tokens, reasoning_tokens,
                       latency_ms, succeeded, created_at, cached_input_tokens, task, turn_id, price_snapshot FROM llm_calls
                UNION ALL
                SELECT conversation_id, 'gemini', model, input_tokens,
                       CASE WHEN output_tokens IS NOT NULL OR thinking_tokens IS NOT NULL
                            THEN COALESCE(output_tokens, 0) + COALESCE(thinking_tokens, 0) END,
                       thinking_tokens, latency_ms, succeeded, created_at, NULL, NULL, NULL, NULL FROM gemini_calls
        """)


API_SCHEMA = """
CREATE TABLE IF NOT EXISTS outreach_baselines (tenant_hash TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS outreach_jobs (
    tenant_hash TEXT NOT NULL,
    ndr_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    retry_at REAL DEFAULT 0,
    PRIMARY KEY (tenant_hash, ndr_id)
);
CREATE INDEX IF NOT EXISTS outreach_ready ON outreach_jobs(tenant_hash, retry_at);

CREATE TABLE IF NOT EXISTS brand_configs (
    tenant_hash TEXT NOT NULL,
    brand_key TEXT NOT NULL,
    brand_name TEXT NOT NULL,
    tone TEXT NOT NULL,
    allowed_actions TEXT NOT NULL,
    languages TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_hash, brand_key)
);

CREATE TABLE IF NOT EXISTS conversation_tokens (
    token TEXT PRIMARY KEY,
    conversation_id INTEGER NOT NULL UNIQUE REFERENCES conversations (id)
);

CREATE TABLE IF NOT EXISTS proposed_slots (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations (id),
    date TEXT NOT NULL,
    slot TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS slot_drafts (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations (id),
    date TEXT,
    slot TEXT,
    revision INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS slot_alternatives (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations (id),
    requested_date TEXT NOT NULL,
    offered_on TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS slot_time_preferences (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations (id),
    preference TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS address_drafts (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations (id),
    fields TEXT NOT NULL,
    ready INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tms_requests (
    tenant_hash TEXT NOT NULL,
    sent_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS tms_request_window ON tms_requests (tenant_hash, sent_at);

CREATE TABLE IF NOT EXISTS tms_cooldowns (
    tenant_hash TEXT PRIMARY KEY,
    until REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_history (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    actor TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS conversation_history_lookup ON conversation_history(conversation_id, id);

CREATE TABLE IF NOT EXISTS gemini_calls (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    model TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    thinking_tokens INTEGER,
    latency_ms INTEGER NOT NULL,
    succeeded INTEGER NOT NULL CHECK (succeeded IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS gemini_calls_by_conversation ON gemini_calls (conversation_id);

CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    reasoning_tokens INTEGER,
    cached_input_tokens INTEGER,
    latency_ms INTEGER NOT NULL,
    succeeded INTEGER NOT NULL CHECK (succeeded IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS llm_calls_by_conversation ON llm_calls (conversation_id);

CREATE TABLE IF NOT EXISTS delivery_checks (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations (id),
    status TEXT
);

CREATE TABLE IF NOT EXISTS ops_rates (
    tenant_hash TEXT PRIMARY KEY,
    exchange_rate TEXT NOT NULL,
    model_rates TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Retain opt-outs across demo resets without keeping the conversation or raw AWB.
CREATE TABLE IF NOT EXISTS outreach_exclusions (
    tenant_hash TEXT NOT NULL,
    shipment_hash TEXT NOT NULL,
    PRIMARY KEY (tenant_hash, shipment_hash)
);

CREATE TABLE IF NOT EXISTS topic_redirects (
    turn_id INTEGER PRIMARY KEY REFERENCES conversation_history(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ops_sessions (
    session_hash TEXT PRIMARY KEY,
    tenant_hash TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ndr_sync (
    tenant_hash TEXT PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'queued',
    next_page INTEGER NOT NULL DEFAULT 1,
    fetched INTEGER NOT NULL DEFAULT 0,
    total INTEGER,
    pages INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    retry_at REAL NOT NULL DEFAULT 0,
    issue TEXT,
    lease_token TEXT,
    lease_until REAL NOT NULL DEFAULT 0
);
"""
