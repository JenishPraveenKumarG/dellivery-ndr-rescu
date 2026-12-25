import hashlib
import json
import time
from uuid import uuid4


TIME_NOTE = "; requested time: "


def tenant_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def save_ndrs(database, tenant_hash, data):
    with database:
        return upsert_ndrs(database, tenant_hash, data)


def upsert_ndrs(database, tenant_hash, data):
    events = data.get("data") if isinstance(data, dict) else None
    if not isinstance(events, list):
        raise ValueError("Expected the sandbox response to have a data array.")

    records = []
    for event in events:
        if not isinstance(event, dict) or any(
            not isinstance(event.get(field), str) or not event[field].strip()
            for field in ("ndr_id", "awb")
        ):
            raise ValueError("An NDR was missing a valid ndr_id or awb.")
        records.append((
            tenant_hash, event["ndr_id"], event["awb"], event.get("reason_code"),
            event.get("status"), json.dumps(event, ensure_ascii=False),
        ))

    database.executemany(
        """
        INSERT INTO ndrs (tenant_hash, ndr_id, awb, reason_code, tms_status, tms_payload)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (tenant_hash, ndr_id) DO UPDATE SET
            awb = excluded.awb,
            reason_code = excluded.reason_code,
            tms_status = excluded.tms_status,
            tms_payload = excluded.tms_payload
        """,
        records,
    )
    return len(records)


def record(database, conversation_id, event, detail):
    database.execute(
        """
        INSERT INTO demo_timeline (conversation_id, event, detail)
        VALUES (?, ?, ?) ON CONFLICT (conversation_id, event) DO NOTHING
        """,
        (conversation_id, event, detail),
    )


def save_message(database, conversation_id, kind, text):
    database.execute(
        """
        INSERT INTO chat_messages (conversation_id, kind, text)
        VALUES (?, ?, ?) ON CONFLICT (conversation_id, kind) DO NOTHING
        """,
        (conversation_id, kind, text),
    )


def automation_paused(database, conversation):
    return database.execute(
        """SELECT 1 FROM chat_messages WHERE conversation_id = ?
           AND kind IN ('customer_stop', 'abuse_closed', 'ops_takeover', 'ops_handoff') LIMIT 1""", (conversation,),
    ).fetchone() is not None


def shipment_hash(tenant, awb):
    return hashlib.sha256(f"{tenant}:{awb}".encode()).hexdigest()


def preserve_opt_out(database, tenant, awb):
    database.execute("INSERT OR IGNORE INTO outreach_exclusions VALUES (?, ?)", (tenant, shipment_hash(tenant, awb)))


def queue_opt_out(database, tenant, awb, conversation):
    preserve_opt_out(database, tenant, awb)
    database.execute(
        """INSERT INTO opt_out_jobs (tenant_hash, awb, conversation_id, idempotency_key)
           VALUES (?, ?, ?, ?) ON CONFLICT (tenant_hash, awb) DO NOTHING""",
        (tenant, awb, conversation, uuid4().hex),
    )
    database.execute(
        """INSERT INTO chat_messages (conversation_id, kind, text)
           SELECT c.id, 'customer_stop', 'STOP' FROM conversations c
           JOIN ndrs n ON n.tenant_hash = c.tenant_hash AND n.ndr_id = c.ndr_id
           WHERE c.tenant_hash = ? AND n.awb = ?
           ON CONFLICT (conversation_id, kind) DO NOTHING""", (tenant, awb),
    )
    record(database, conversation, "outreach_suppressed", "Customer requested STOP")


def shipment_opt_out_queued(database, tenant, awb):
    return database.execute(
        """SELECT 1 FROM opt_out_jobs WHERE tenant_hash = ? AND awb = ?
           UNION ALL SELECT 1 FROM outreach_exclusions WHERE tenant_hash = ? AND shipment_hash = ? LIMIT 1""",
        (tenant, awb, tenant, shipment_hash(tenant, awb)),
    ).fetchone() is not None


def append_history(database, conversation, actor, text):
    database.execute(
        "INSERT INTO conversation_history (conversation_id, actor, text) VALUES (?, ?, ?)",
        (conversation, actor, text),
    )


def seed_history(database, conversation):
    database.execute(
        """INSERT INTO conversation_history (conversation_id, actor, text, created_at)
           SELECT conversation_id, CASE WHEN kind = 'customer_reply' THEN 'customer' ELSE 'assistant' END, text, created_at
           FROM chat_messages WHERE conversation_id = ?
             AND kind IN ('first_message', 'customer_reply', 'confirmation_prompt', 'confirmation')
             AND NOT EXISTS (SELECT 1 FROM conversation_history WHERE conversation_id = ?)
           ORDER BY CASE kind WHEN 'first_message' THEN 1 WHEN 'customer_reply' THEN 2
                              WHEN 'confirmation_prompt' THEN 3 ELSE 4 END""",
        (conversation, conversation),
    )


def booking_time_preference(booking):
    return booking.get("note", "").partition(TIME_NOTE)[2].removesuffix(" IST") or None


def get_proposal(database, conversation_id):
    return database.execute(
        """SELECT s.date, s.slot, p.preference FROM proposed_slots s
           LEFT JOIN slot_time_preferences p USING (conversation_id)
           WHERE s.conversation_id = ?""",
        (conversation_id,),
    ).fetchone()


def queue_booking(database, conversation_id, date, slot, *, preference=None, require_proposal=False):
    note = "Customer confirmed in demo chat"
    if preference:
        note += f"{TIME_NOTE}{preference} IST"
    body = json.dumps({"date": date, "slot": slot, "note": note})
    with database:
        if require_proposal:
            database.execute("BEGIN IMMEDIATE")
            if get_proposal(database, conversation_id) != (date, slot, preference) or automation_paused(
                database, conversation_id
            ):
                return False
        database.execute(
            """
            INSERT INTO booking_jobs (conversation_id, request_body, idempotency_key)
            VALUES (?, ?, ?) ON CONFLICT (conversation_id) DO NOTHING
            """,
            (conversation_id, body, uuid4().hex),
        )
        detail = f"{date} {slot}" + (f"{TIME_NOTE}{preference} IST" if preference else "")
        record(database, conversation_id, "booking_requested", detail)
    return True


def start_conversation(database, tenant, ndr_id, opening):
    with database:
        database.execute(
            """INSERT INTO first_message_jobs VALUES (?, ?, 'sent')
               ON CONFLICT (tenant_hash, ndr_id) DO NOTHING""",
            (tenant, ndr_id),
        )
        row = database.execute(
            """SELECT id FROM conversations WHERE tenant_hash = ? AND ndr_id = ?
               ORDER BY id DESC LIMIT 1""",
            (tenant, ndr_id),
        ).fetchone()
        conversation_id = row[0] if row else database.execute(
            "INSERT INTO conversations (tenant_hash, ndr_id) VALUES (?, ?)",
            (tenant, ndr_id),
        ).lastrowid
        save_message(database, conversation_id, "first_message", opening)
        record(database, conversation_id, "first_message", opening)
        database.execute(
            """INSERT INTO conversation_tokens VALUES (?, ?)
               ON CONFLICT (conversation_id) DO NOTHING""",
            (uuid4().hex, conversation_id),
        )
        return database.execute(
            "SELECT token FROM conversation_tokens WHERE conversation_id = ?", (conversation_id,)
        ).fetchone()[0]


def lookup_conversation(database, token):
    return database.execute(
        """SELECT c.id, c.tenant_hash, n.reason_code, n.tms_payload FROM conversation_tokens AS t
           JOIN conversations AS c ON c.id = t.conversation_id
           JOIN ndrs AS n ON n.tenant_hash = c.tenant_hash AND n.ndr_id = c.ndr_id
           WHERE t.token = ?""",
        (token,),
    ).fetchone()


def find_existing_booking(database, tenant, awb):
    return database.execute(
        """SELECT c.id, t.token, j.state FROM ndrs AS n
           JOIN conversations AS c ON c.tenant_hash = n.tenant_hash AND c.ndr_id = n.ndr_id
           JOIN conversation_tokens AS t ON t.conversation_id = c.id
           JOIN booking_jobs AS j ON j.conversation_id = c.id
           WHERE n.tenant_hash = ? AND n.awb = ?
           ORDER BY c.id DESC LIMIT 1""",
        (tenant, awb),
    ).fetchone()


def start_slot_revision(database, conversation):
    """Withdraw the confirmable slot before interpreting a new reply."""
    with database:
        database.execute("BEGIN IMMEDIATE")
        if database.execute(
            "SELECT 1 FROM booking_jobs WHERE conversation_id = ?", (conversation,)
        ).fetchone():
            return None
        proposal = database.execute(
            "SELECT date, slot FROM proposed_slots WHERE conversation_id = ?", (conversation,)
        ).fetchone()
        database.execute("DELETE FROM proposed_slots WHERE conversation_id = ?", (conversation,))
        database.execute(
            "DELETE FROM chat_messages WHERE conversation_id = ? AND kind = 'confirmation_prompt'",
            (conversation,),
        )
        database.execute(
            """INSERT INTO slot_drafts (conversation_id, date, slot) VALUES (?, ?, ?)
               ON CONFLICT (conversation_id) DO UPDATE SET revision = revision + 1""",
            (conversation, *(proposal or (None, None))),
        )
        return database.execute(
            """SELECT d.date, d.slot, d.revision, p.preference FROM slot_drafts d
               LEFT JOIN slot_time_preferences p USING (conversation_id)
               WHERE d.conversation_id = ?""",
            (conversation,),
        ).fetchone()


def slot_alternatives(database, conversation):
    return database.execute(
        "SELECT requested_date, offered_on FROM slot_alternatives WHERE conversation_id = ?", (conversation,)
    ).fetchone()


def save_slot_revision(database, conversation, revision, date, slot, reply, prompt, *, preference=None, alternatives=None):
    with database:
        database.execute("BEGIN IMMEDIATE")
        if automation_paused(database, conversation):
            return False
        saved = database.execute(
            "UPDATE slot_drafts SET date = ?, slot = ? WHERE conversation_id = ? AND revision = ?",
            (date, slot, conversation, revision),
        )
        if not saved.rowcount:
            return False
        database.execute("DELETE FROM slot_time_preferences WHERE conversation_id = ?", (conversation,))
        database.execute("DELETE FROM slot_alternatives WHERE conversation_id = ?", (conversation,))
        if alternatives:
            database.execute("INSERT INTO slot_alternatives VALUES (?, ?, ?)", (conversation, *alternatives))
        if preference:
            database.execute("INSERT INTO slot_time_preferences VALUES (?, ?)", (conversation, preference))
        if date and slot:
            database.execute("INSERT INTO proposed_slots VALUES (?, ?, ?)", (conversation, date, slot))
        save_reply_and_prompt(database, conversation, reply, prompt)
        record(database, conversation, "customer_reply", "Customer discussed a delivery slot")
    return True


def save_reply_and_prompt(database, conversation, reply, prompt):
    for kind, text in (("customer_reply", reply), ("confirmation_prompt", prompt)):
        database.execute(
            """INSERT INTO chat_messages (conversation_id, kind, text) VALUES (?, ?, ?)
               ON CONFLICT (conversation_id, kind) DO UPDATE SET text = excluded.text""",
            (conversation, kind, text),
        )


def begin_address_revision(database, conversation):
    with database:
        database.execute("BEGIN IMMEDIATE")
        if database.execute(
            "SELECT 1 FROM booking_jobs WHERE conversation_id = ?", (conversation,)
        ).fetchone():
            return None
        database.execute(
            """INSERT INTO address_drafts (conversation_id, fields) VALUES (?, '{}')
               ON CONFLICT (conversation_id) DO UPDATE SET ready = 0, revision = revision + 1""",
            (conversation,),
        )
        database.execute(
            "DELETE FROM chat_messages WHERE conversation_id = ? AND kind = 'confirmation_prompt'",
            (conversation,),
        )
        fields, revision = database.execute(
            "SELECT fields, revision FROM address_drafts WHERE conversation_id = ?", (conversation,)
        ).fetchone()
    return json.loads(fields), revision


def save_address_revision(database, conversation, revision, fields, ready, reply, prompt):
    with database:
        database.execute("BEGIN IMMEDIATE")
        if automation_paused(database, conversation):
            return False
        changed = database.execute(
            """UPDATE address_drafts SET fields = ?, ready = ?
               WHERE conversation_id = ? AND revision = ?""",
            (json.dumps(fields, ensure_ascii=False), int(ready), conversation, revision),
        )
        if not changed.rowcount:
            return False
        save_reply_and_prompt(database, conversation, reply, prompt)
    return True


def queue_address_update(database, conversation):
    from app.agent.address import STREET_QUESTION, needs_street

    with database:
        database.execute("BEGIN IMMEDIATE")
        row = database.execute(
            "SELECT fields FROM address_drafts WHERE conversation_id = ? AND ready = 1", (conversation,)
        ).fetchone()
        if not row or automation_paused(database, conversation):
            return False
        if needs_street(json.loads(row[0]).get("line1")):
            database.execute("UPDATE address_drafts SET ready = 0 WHERE conversation_id = ?", (conversation,))
            database.execute(
                "UPDATE chat_messages SET text = ? WHERE conversation_id = ? AND kind = 'confirmation_prompt'",
                (STREET_QUESTION, conversation),
            )
            return False
        database.execute(
            """INSERT INTO booking_jobs (conversation_id, request_body, idempotency_key)
               VALUES (?, ?, ?) ON CONFLICT (conversation_id) DO NOTHING""",
            (conversation, row[0], uuid4().hex),
        )
        record(database, conversation, "address_update_requested", "Customer confirmed the corrected address")
    return True


def queue_prepaid_update(database, conversation):
    with database:
        database.execute("BEGIN IMMEDIATE")
        if automation_paused(database, conversation):
            return False
        queue_confirmed_action(
            database, conversation, {"mode": "prepaid"},
            "payment_mode_requested", "Customer confirmed a switch to online payment",
        )
    return True


def queue_confirmed_action(database, conversation, body, event, detail):
    database.execute(
        """INSERT INTO booking_jobs (conversation_id, request_body, idempotency_key)
           VALUES (?, ?, ?) ON CONFLICT (conversation_id) DO NOTHING""",
        (conversation, json.dumps(body), uuid4().hex),
    )
    record(database, conversation, event, detail)


def read_message(database, conversation, kind):
    row = database.execute(
        "SELECT text FROM chat_messages WHERE conversation_id = ? AND kind = ?",
        (conversation, kind),
    ).fetchone()
    return row[0] if row else None


def reserve_request(database, tenant):
    """Reserve one request across all processes using this SQLite file."""
    with database:
        database.execute("BEGIN IMMEDIATE")
        now = time.time()
        database.execute("DELETE FROM tms_requests WHERE tenant_hash = ? AND sent_at <= ?", (tenant, now - 60))
        cooldown = database.execute(
            "SELECT until FROM tms_cooldowns WHERE tenant_hash = ?", (tenant,)
        ).fetchone()
        if cooldown and cooldown[0] > now:
            return cooldown[0] - now
        count, oldest = database.execute(
            "SELECT COUNT(*), MIN(sent_at) FROM tms_requests WHERE tenant_hash = ?", (tenant,)
        ).fetchone()
        if count >= 30:
            return max(0.001, oldest + 60 - now)
        database.execute("INSERT INTO tms_requests VALUES (?, ?)", (tenant, now))
        return 0


def set_cooldown(database, tenant, delay):
    with database:
        database.execute(
            """INSERT INTO tms_cooldowns VALUES (?, ?)
               ON CONFLICT (tenant_hash) DO UPDATE SET until = MAX(until, excluded.until)""",
            (tenant, time.time() + delay),
        )
