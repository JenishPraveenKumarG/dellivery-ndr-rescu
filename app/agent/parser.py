from collections import Counter
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

from app.agent.llm import HostedSlotModel, SLOTS
from app.safety.model_input import redact_reply


DAYS = frozenset(
    "सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार "
    "திங்கள் செவ்வாய் புதன் வியாழன் வெள்ளி சனி ஞாயிறு "
    "సోమవారం మంగళవారం బుధవారం గురువారం శుక్రవారం శనివారం ఆదివారం "
    "ಸೋಮವಾರ ಮಂಗಳವಾರ ಬುಧವಾರ ಗುರುವಾರ ಶುಕ್ರವಾರ ಶನಿವಾರ ಭಾನುವಾರ "
    "today tomorrow monday tuesday wednesday thursday friday saturday sunday "
    "నేడు ఈరోజు రేపు ఎల్లుండి ಇಂದು ನಾಳೆ ನಾಡಿದ್ದು weekend kal parso parson aaj आज कल परसों நாளை இன்று மறுநாள்".split()
)
TIMES = frozenset(
    "ఉదయం మధ్యాహ్నం సాయంత్రం ಬೆಳಗ್ಗೆ ಬೆಳಿಗ್ಗೆ ಮಧ್ಯಾಹ್ನ ಸಂಜೆ morning mornings noon midday afternoon afternoons evening evenings subah dopahar shaam sham सुबह दोपहर शाम காலை மதியம் மாலை".split()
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
    "te": ("ఉదయం", "మధ్యాహ్నం", "సాయంత్రం"),
    "kn": ("ಬೆಳಿಗ್ಗೆ", "ಮಧ್ಯಾಹ್ನ", "ಸಂಜೆ"),
    "hinglish": ("subah", "dopahar", "shaam"),
    "hi": ("सुबह", "दोपहर", "शाम"),
    "ta": ("காலை", "மதியம்", "மாலை"),
}
PATTERNS = {
    "te": ("{day} {slot} డెలివరీ బుక్ చేయాలా? నిర్ధారించడానికి అవును అని పంపండి.", "మీ డెలివరీ {day} {slot} బుక్ అయింది."),
    "kn": ("{day} {slot} ವಿತರಣೆಯನ್ನು ಬುಕ್ ಮಾಡಲೇ? ದೃಢೀಕರಿಸಲು ಹೌದು ಎಂದು ಕಳುಹಿಸಿ.", "ನಿಮ್ಮ ವಿತರಣೆ {day} {slot} ಬುಕ್ ಆಗಿದೆ."),
    "en": ("Can we deliver on {day} in the {slot}? Reply yes to confirm.", "Your delivery is booked for {day} in the {slot}."),
    "hinglish": ("{day} ko {slot} mein book kar doon? Confirm karne ke liye yes likhein.", "Aapki delivery {day} ko {slot} mein book ho gayi hai."),
    "hi": ("क्या {day} को {slot} की डिलीवरी बुक कर दूँ? पुष्टि के लिए हाँ लिखें।", "आपकी डिलीवरी {day} को {slot} के लिए बुक हो गई है।"),
    "ta": ("{day} அன்று {slot} விநியோகத்தைப் பதிவு செய்யலாமா? உறுதிப்படுத்த ஆம் எனத் தட்டச்சு செய்யுங்கள்.", "உங்கள் விநியோகம் {day} அன்று {slot}க்கு பதிவு செய்யப்பட்டது."),
}


def today_in_india():
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date()


def words(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(
        char if unicodedata.category(char)[0] in "LM" else " " for char in normalized
    ).split()


def close_spelling(word, target):
    limit = len(target) // 4
    if abs(len(word) - len(target)) > limit:
        return False
    # A scrambled suffix can move several letters while preserving their counts.
    if len(target) >= 7 and word[:4] == target[:4] and len(word) == len(target):
        if sum((Counter(target) - Counter(word)).values()) <= 1:
            return True
    row = list(range(len(target) + 1))
    for i, letter in enumerate(word, 1):
        previous, row = row, [i]
        for j, expected in enumerate(target, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (letter != expected)))
    return row[-1] <= limit


def delivery_variant(word, vocabulary):
    """Keep only spelling variants built from the letters of a known delivery word."""
    if not word.isascii() or not word.isalpha() or not 2 <= len(word) <= 16:
        return False
    compact = re.sub(r"(.)\1+", r"\1", word)
    for target in vocabulary:
        if not target.isascii() or word[0] != target[0] or not set(word) <= set(target):
            continue
        if compact == re.sub(r"(.)\1+", r"\1", target):
            return True
        if len(target) == 3 and len(word) == 2 and word[-1] == target[-1]:
            return True
        if len(target) >= 6 and word[:2] == target[:2] and close_spelling(word, target):
            return True
    return False


def is_confirmation(text):
    return text.strip().casefold() in {"yes", "అవును", "ಹೌದು", "ஆம்", "हाँ", "haan"}


def accepts_date_offer(text):
    """Conversational agreement selects a day only, never authorizes a booking."""
    if is_action_confirmation(text):
        return True
    return bool(re.fullmatch(
        r"(?:(?:yes|yeah|yep|ok|okay|sure)\s+)?(?:(?:it|that)\s+)?"
        r"(?:works(?: for me)?|sounds good|is fine(?: for me)?)",
        " ".join(text.casefold().rstrip(" .!").replace(",", " ").split()),
    ))


def is_action_confirmation(text):
    accepted = {"అవును", "ಹೌದು", "yes", "yes correct", "haan", "haan sahi hai", "हाँ", "हाँ सही है", "ஆம்", "ஆம் சரி"}
    return not any(character.isdecimal() for character in text) and " ".join(words(text)) in accepted


def explicit_calendar_day(text, today):
    """Resolve a standalone calendar date locally, keeping numeric input private."""
    value = text.strip().rstrip(".!?").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{1,2} [a-zA-Z]+(?: \d{4})?", value):
        return None
    for offset in range(4):
        candidate = today + timedelta(days=offset)
        labels = {candidate.isoformat()}
        for month in ("%B", "%b"):
            label = f"{candidate.day} {candidate.strftime(month)}"
            labels.update((label.casefold(), f"{label} {candidate.year}".casefold()))
        if value.casefold().lstrip("0") in labels:
            return candidate
    return None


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
    # Retain the spelling for the model, never silently choose a date here.
    variants = {word for word in tokens if word not in DAYS | TIMES and delivery_variant(word, DAYS | TIMES)}
    relative_day = any(
        (quantity in DAY_COUNTS or quantity.isascii() and quantity.isdecimal())
        and unit in {"day", "days"}
        for quantity, unit in zip(tokens, tokens[1:])
    )
    vocabulary = DAYS | TIMES | CONTEXT | DAY_COUNTS | {"eleven", "twelve"}
    allowed_at = DAY_COUNTS | {"eleven", "twelve", "noon", "midday"} | scheduling_numbers
    projected = " ".join(
        token for index, token in enumerate(tokens)
        if (token in vocabulary or token in scheduling_numbers or token in variants)
        and (token != "at" or index + 1 < len(tokens) and tokens[index + 1] in allowed_at)
    )
    if "stop" in tokens or not (
        variants or TIMES.intersection(tokens) or DAYS.intersection(tokens) or relative_day or saw_clock
        or EXPLICIT_CLOCK.search(projected)
    ):
        return ""
    return projected + ("?" if "?" in cleaned else "")


def allowed_date(day, today):
    return 0 <= (day - today).days <= 3 and day.weekday() != 6


def parse_slot(text, today, model=None, *, record_usage=None, include_unavailable=False):
    projection = ""
    if model is None:
        proposal = (1, "evening") if text.strip().casefold() == "tomorrow evening" else None
    elif projection := scheduling_projection(redact_reply(text, standalone_schedule=True)):
        if isinstance(model, HostedSlotModel) and record_usage is not None:
            proposal = model.extract(projection, today=today, record_usage=record_usage)
        else:
            proposal = model.extract(projection, today=today)
    else:
        return None
    return validate_slot(proposal, projection, today, include_unavailable=include_unavailable)


def sunday_message(requested, choices, text, today):
    projection = scheduling_projection(redact_reply(text, standalone_schedule=True))
    offset = (requested - today).days
    if offset == 2 and re.search(r"\bday after tomorrow\b", projection):
        opening = "The day after tomorrow is a Sunday."
    elif offset == 1 and "tomorrow" in projection.split():
        opening = "Tomorrow is a Sunday."
    elif offset == 0 and "today" in projection.split():
        opening = "Today is Sunday."
    else:
        opening = f"{requested.day} {requested:%B} falls on a Sunday."

    labels = [f"{day:%A}, {day.day} {day:%B}" for day in choices]
    if len(labels) == 1:
        question = f"Would {labels[0]} work for you?"
    else:
        question = f"Would {labels[0]} or {labels[1]} work better for you?"
    return f"{opening} We don't deliver on Sundays. {question}"


def alternative_dates(requested, today):
    # Offer the nearest future delivery day on each side of the unavailable date.
    choices = []
    for direction in (-1, 1):
        for distance in range(1, 4):
            candidate = requested + timedelta(days=direction * distance)
            if candidate > today and allowed_date(candidate, today):
                choices.append(candidate)
                break
    return choices


def validate_slot(proposal, projection, today, *, include_unavailable=False):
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
    return (target.isoformat(), slot, *preference) if include_unavailable or allowed_date(target, today) else None


def reply_language(reply):
    if any("\u0c00" <= char <= "\u0c7f" for char in reply):
        return "te"
    if any("\u0c80" <= char <= "\u0cff" for char in reply):
        return "kn"
    if any("\u0b80" <= char <= "\u0bff" for char in reply):
        language = "ta"
    elif any("\u0900" <= char <= "\u097f" for char in reply):
        language = "hi"
    elif set(words(reply)) & {"kal", "parso", "parson", "aaj", "subah", "dopahar", "shaam", "sham"}:
        language = "hinglish"
    else:
        language = "en"
    return language


def slot_message(day, slot, reply, *, booked=False, preference=None, language=None):
    language = language or reply_language(reply)
    label = LOCAL_SLOTS[language][SLOTS.index(slot)] if language in LOCAL_SLOTS else slot
    pattern = PATTERNS[language][int(booked)]
    delivery = date.fromisoformat(day)
    display = f"{delivery:%A}, {delivery.day} {delivery:%B}" if language == "en" else delivery.isoformat()
    message = pattern.format(day=display, slot=label)
    if preference:
        message += " " + TIME_PREFERENCE_NOTICE.format(preference=preference)
    return message
