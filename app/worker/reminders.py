"""Follow up on the latest unanswered turn of an unresolved delivery."""

from contextlib import closing

from app.db import repo
from app.db.schema import open_database


REMINDER = "Do you still need help with your delivery? Reply here and we'll help with the next step."


def handoff(database, conversation, reason, detail):
    if not repo.automation_paused(database, conversation):
        repo.save_message(database, conversation, "ops_handoff", reason)
        repo.record(database, conversation, "ops_handoff", detail)


def check_reminders(db_path, tenant, reminder_seconds, handoff_seconds, *, chat_only=False):
    with closing(open_database(db_path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        due = database.execute(
            """SELECT c.id, reminder.created_at, voice.text,
                      COALESCE(last.created_at, first.created_at) <= datetime('now', ?),
                      max(CASE WHEN last.actor='reminder' THEN first.created_at ELSE COALESCE(last.created_at, first.created_at) END,
                          COALESCE(reminder.created_at, first.created_at)) <= datetime('now', ?),
                      voice.created_at <= datetime('now', '-30 seconds'),
                      max(voice.created_at, COALESCE(last.created_at, first.created_at)) <= datetime('now', '-2 minutes')
               FROM conversations c
               JOIN chat_messages first ON first.conversation_id=c.id AND first.kind='first_message'
               LEFT JOIN chat_messages reminder ON reminder.conversation_id=c.id AND reminder.kind='reminder'
               LEFT JOIN chat_messages voice ON voice.conversation_id=c.id AND voice.kind='voice_call'
               LEFT JOIN conversation_history last ON last.id=(
                   SELECT MAX(id) FROM conversation_history WHERE conversation_id=c.id)
               WHERE c.tenant_hash=? AND c.state='active'
                 AND NOT EXISTS (SELECT 1 FROM booking_jobs WHERE conversation_id=c.id)
                 AND NOT EXISTS (SELECT 1 FROM chat_messages m WHERE m.conversation_id=c.id
                     AND m.kind IN ('customer_stop','abuse_closed','ops_takeover','ops_handoff'))
                 AND (voice.kind IS NOT NULL OR (
                     (last.actor IS NULL OR last.actor IN ('assistant','reminder'))
                     AND NOT EXISTS (SELECT 1 FROM chat_messages m WHERE m.conversation_id=c.id AND m.kind='call_due')
                 ))""",
            (f"-{reminder_seconds} seconds", f"-{handoff_seconds} seconds", tenant),
        ).fetchall()
        for cid, reminder, voice, idle, overdue, ring_expired, call_expired in due:
            if voice:
                phase = voice.split(":")[-1]
                if phase == "ringing" and ring_expired:
                    database.execute("UPDATE chat_messages SET text=? WHERE conversation_id=? AND kind='voice_call'",
                                     (voice.split(":")[0] + ":missed", cid))
                    repo.record(database, cid, "voice_missed", "Browser call timed out")
                    phase = "missed"
                if phase in ("declined", "missed", "ended") or (phase == "answered" and call_expired):
                    handoff(database, cid, "no_reply", {
                        "missed": "Customer missed the call",
                        "declined": "Customer declined the call",
                        "answered": "Call inactive for two minutes without resolution",
                        "ended": "Call ended without resolving the delivery",
                    }[phase])
            elif not reminder and idle:
                repo.seed_history(database, cid)
                repo.save_message(database, cid, "reminder", REMINDER)
                repo.append_history(database, cid, "reminder", REMINDER)
                repo.record(database, cid, "reminder_sent", "One reminder sent to the customer chat")
            elif reminder and overdue:
                if chat_only:
                    handoff(database, cid, "no_reply", "No reply after the reminder")
                elif database.execute(
                    "SELECT 1 FROM conversation_history WHERE conversation_id=? AND actor='customer' LIMIT 1",
                    (cid,),
                ).fetchone():
                    repo.save_message(database, cid, "call_due", "unresolved")
                    repo.record(database, cid, "call_due", "Delivery still unresolved after the reminder")
