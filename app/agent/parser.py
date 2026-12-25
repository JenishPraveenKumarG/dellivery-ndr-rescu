import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

from app.agent.llm import HostedSlotModel, SLOTS


DAYS = frozenset(
    "today tomorrow monday tuesday wednesday thursday friday saturday sunday "
    "weekend kal parso parson aaj आज कल परसों நாளை இன்று மறுநாள்".split()
)
TIMES = frozenset(
    "morning mornings noon midday afternoon afternoons evening evenings subah dopahar shaam sham सुबह दोपहर शाम காலை மதியம் மாலை".split()
)
DAY_COUNTS = frozenset("zero one two three four five six seven eight nine ten".split())
NUMBER = re.compile(r"(?<![\w.:+-])\d{1,2}(?::[0-5]\d)?(?:\s*[ap]m\b)?(?![\w.:+-])", re.IGNORECASE | re.ASCII)
DAY_UNIT = re.compile(r"\s+days?\b", re.IGNORECASE)
CLOCK_PREFIX = re.compile(r"\b(?:after|before)\s*$", re.IGNORECASE)
CLOCK_VALUE = re.compile(r"(?:[01]?[0-9]|2[0-3])(?::[0-5][0-9])?(?:\s*[ap]m)?", re.IGNORECASE)
EXPLICIT_CLOCK = re.compile(
    r"\b(?:at|after|before)\s+(?:noon|midday|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
    r"|[0-9]{1,2}(?::[0-5][0-9])?)(?!\w|[:.]\d|\s+days?\b)"
    r"|\b[0-9]{1,2}(?::[0-5][0-9])?\s*[ap]m\b"
    r"|\b[0-9]{1,2}:[0-5][0-9]\b"
)
NUMERIC_DAY_MENTION = re.compile(r"[0-9]\s+days?\b", re.IGNORECASE)
CONTEXT = frozenset(
    "day days at after before in later earlier from now within not no or and but neither actually instead change same nahi nahin ya नहीं नही मत या வேண்டாம் அல்லது இல்லை".split()
)
TIME_PREFERENCE_NOTICE = "Requested {preference} IST. The exact time is not guaranteed."
LOCAL_SLOTS = {
    "hinglish": ("subah", "dopahar", "shaam"),
    "hi": ("सुबह", "दोपहर", "शाम"),
    "ta": ("காலை", "மதியம்", "மாலை"),
}
PATTERNS = {
    "en": ("Shall I book {day} ({slot})? Type yes to confirm.", "Your delivery is booked for {day} ({slot})."),
    "hinglish": ("{day} ko {slot} mein book kar doon? Confirm karne ke liye yes likhein.", "Aapki delivery {day} ko {slot} mein book ho gayi hai."),
    "hi": ("क्या {day} को {slot} की डिलीवरी बुक कर दूँ? पुष्टि के लिए yes लिखें।", "आपकी डिलीवरी {day} को {slot} के लिए बुक हो गई है।"),
    "ta": ("{day} அன்று {slot} விநியோகத்தைப் பதிவு செய்யலாமா? உறுதிப்படுத்த yes எனத் தட்டச்சு செய்யுங்கள்.", "உங்கள் விநியோகம் {day} அன்று {slot}க்கு பதிவு செய்யப்பட்டது."),
}


def today_in_india():
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date()


def words(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(
        char if unicodedata.category(char)[0] in "LM" else " " for char in normalized
    ).split()


def is_confirmation(text):
    return text.strip().casefold() == "yes"


def is_action_confirmation(text):
    accepted = {"yes", "yes correct", "haan", "haan sahi hai", "हाँ", "हाँ सही है", "ஆம்", "ஆம் சரி"}
    return not any(character.isdecimal() for character in text) and " ".join(words(text)) in accepted


def scheduling_projection(text):
    """Allow only scheduling vocabulary. Never send the original message."""
    cleaned = re.sub(r"\S+@\S+|(?:https?://|www\.)\S+", " ", text, flags=re.IGNORECASE)
    tokens, scheduling_numbers = [], set()
    saw_day_count = saw_clock = False
    end = 0
    for match in NUMBER.finditer(cleaned):
        tokens.extend(words(cleaned[end:match.start()]))
        number = match.group().lower()
        is_day_count = number.isdecimal() and DAY_UNIT.match(cleaned, match.end())
        is_clock = not is_day_count and CLOCK_VALUE.fullmatch(number) and (
            ":" in number or number.endswith(("am", "pm")) or CLOCK_PREFIX.search(cleaned[:match.start()])
        )
        if is_day_count or is_clock:
            tokens.append(number)
            scheduling_numbers.add(number)
            saw_day_count = saw_day_count or bool(is_day_count)
            saw_clock = saw_clock or bool(is_clock)
        end = match.end()
    tokens.extend(words(cleaned[end:]))
    if not saw_day_count and NUMERIC_DAY_MENTION.search(cleaned):
        return ""
    relative_day = any(
        (quantity in DAY_COUNTS or quantity.isascii() and quantity.isdecimal())
        and unit in {"day", "days"}
        for quantity, unit in zip(tokens, tokens[1:])
    )
    vocabulary = DAYS | TIMES | CONTEXT | DAY_COUNTS | {"eleven", "twelve"}
    allowed_at = DAY_COUNTS | {"eleven", "twelve", "noon", "midday"} | scheduling_numbers
    projected = " ".join(
        token for index, token in enumerate(tokens)
        if (token in vocabulary or token in scheduling_numbers)
        and (token != "at" or index + 1 < len(tokens) and tokens[index + 1] in allowed_at)
    )
    if "stop" in tokens or not (
        TIMES.intersection(tokens) or DAYS.intersection(tokens) or relative_day or saw_clock
        or EXPLICIT_CLOCK.search(projected)
    ):
        return ""
    return projected + ("?" if "?" in cleaned else "")


def allowed_date(day, today):
    return 0 <= (day - today).days <= 3 and day.weekday() != 6


def parse_slot(text, today, model=None, *, record_usage=None):
    projection = ""
    if model is None:
        proposal = (1, "evening") if text.strip().casefold() == "tomorrow evening" else None
    elif projection := scheduling_projection(text):
        if isinstance(model, HostedSlotModel) and record_usage is not None:
            proposal = model.extract(projection, today=today, record_usage=record_usage)
        else:
            proposal = model.extract(projection, today=today)
    else:
        return None
    return validate_slot(proposal, projection, today)


def validate_slot(proposal, projection, today):
    if proposal is None:
        return None
    offset, slot, *preference = proposal
    if EXPLICIT_CLOCK.search(projection):
        if not preference:
            return None
    else:
        preference = []
    if offset is None:
        return None, slot, *preference
    target = today + timedelta(days=offset)
    return (target.isoformat(), slot, *preference) if allowed_date(target, today) else None


def slot_message(day, slot, reply, *, booked=False, preference=None):
    if any("\u0b80" <= char <= "\u0bff" for char in reply):
        language = "ta"
    elif any("\u0900" <= char <= "\u097f" for char in reply):
        language = "hi"
    elif set(words(reply)) & {"kal", "parso", "parson", "aaj", "subah", "dopahar", "shaam", "sham"}:
        language = "hinglish"
    else:
        language = "en"
    label = LOCAL_SLOTS[language][SLOTS.index(slot)] if language in LOCAL_SLOTS else slot
    pattern = PATTERNS[language][int(booked)]
    message = pattern.format(day=date.fromisoformat(day).isoformat(), slot=label)
    if preference:
        message += " " + TIME_PREFERENCE_NOTICE.format(preference=preference)
    return message
