"""Allow one reminder across browser chat and scenario calls, then hand silence to ops."""

from contextlib import closing

from app.db import repo
from app.db.schema import open_database


REMINDER = "Do you still need help with your delivery? Reply here and we'll help with the next step."


def check_reminders(db_path, tenant, reminder_seconds, handoff_seconds):
    with closing(open_database(db_path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        due = database.execute(
            """SELECT c.id, reminder.created_at FROM conversations c
               JOIN chat_messages first ON first.conversation_id = c.id AND first.kind = 'first_message'
               LEFT JOIN chat_messages reminder ON reminder.conversation_id = c.id AND reminder.kind IN ('reminder', 'voice_call')
               LEFT JOIN booking_jobs job ON job.conversation_id = c.id
               WHERE c.tenant_hash = ? AND c.state = 'active' AND job.conversation_id IS NULL
                 AND NOT EXISTS (SELECT 1 FROM chat_messages m WHERE m.conversation_id = c.id
                     AND m.kind IN ('customer_stop', 'abuse_closed', 'ops_takeover', 'ops_handoff', 'customer_reply', 'return_proposal'))
                 AND NOT EXISTS (SELECT 1 FROM conversation_history h
                     WHERE h.conversation_id = c.id AND h.actor = 'customer')
                 AND NOT (reminder.kind IS 'voice_call' AND (
                     (reminder.text LIKE '%:ringing' AND reminder.created_at > datetime('now', '-30 seconds'))
                     OR (reminder.text LIKE '%:answered' AND reminder.created_at > datetime('now', '-2 minutes'))))
                 AND ((reminder.created_at IS NULL AND first.created_at <= datetime('now', ?))
                      OR reminder.created_at <= datetime('now', ?))""",
            (tenant, f"-{reminder_seconds} seconds", f"-{handoff_seconds} seconds"),
        ).fetchall()
        for conversation, reminder_sent_at in due:
            if reminder_sent_at is None:
                repo.seed_history(database, conversation)
                repo.save_message(database, conversation, "reminder", REMINDER)
                repo.append_history(database, conversation, "reminder", REMINDER)
                repo.record(database, conversation, "reminder_sent", "One reminder sent to the customer chat")
            else:
                repo.save_message(database, conversation, "ops_handoff", "no_reply")
                repo.record(database, conversation, "ops_handoff", "No reply after the reminder")
