from app.agent import prepaid, returns


AWAITING_REPLY = "awaiting_reply"
AWAITING_CONFIRMATION = "awaiting_confirmation"
PENDING = "pending"
VERIFIED = "verified"
FAILED = "failed"


def current_state(database, conversation, reason=None):
    job = database.execute(
        "SELECT state FROM booking_jobs WHERE conversation_id = ?", (conversation,)
    ).fetchone()
    if job:
        return job[0]
    if reason == prepaid.REASON:
        return AWAITING_CONFIRMATION
    if reason == returns.REASON and database.execute(
        "SELECT 1 FROM chat_messages WHERE conversation_id = ? AND kind = 'return_proposal'", (conversation,)
    ).fetchone():
        return AWAITING_CONFIRMATION
    if database.execute(
        "SELECT 1 FROM address_drafts WHERE conversation_id = ? AND ready = 1", (conversation,)
    ).fetchone():
        return AWAITING_CONFIRMATION
    if database.execute(
        "SELECT 1 FROM proposed_slots WHERE conversation_id = ?", (conversation,)
    ).fetchone():
        return AWAITING_CONFIRMATION
    return AWAITING_REPLY
