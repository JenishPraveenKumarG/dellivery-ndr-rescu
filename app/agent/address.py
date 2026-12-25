"""Collect address fields locally, without sending address text to a model."""

import re

from app.agent.parser import words


FIELDS = ("line1", "landmark", "city", "pincode")
OPENING = "What is the correct address? Please include the house or flat number, street, landmark, city, and six-digit pincode."
STREET_QUESTION = "What street or locality is that flat or house on?"
QUESTIONS = {
    "line1": "What is the house or flat number and street for the corrected address?",
    "landmark": "What landmark is near the corrected address?",
    "city": "Which city is the corrected address in?",
    "pincode": "What is the six-digit pincode for the corrected address?",
}
PINCODE = re.compile(r"(?<![0-9])[0-9]{6}(?![0-9])")
LABEL = re.compile(r"(?:^|[\n;,])\s*(address|line1|landmark|city|pincode|pin)\s*:\s*", re.I)
PIN_LABEL = re.compile(r"\b(?:pincode|pin|postal code)\b|पिनकोड|பின்கோடு", re.I)
TRAILING_PIN = re.compile(r",\s*([0-9]{5,7})\s*[.;,]?\s*$")
LANDMARK_PREFIX = re.compile(r"(?:,\s*|\n)(?:near|landmark)\s+", re.I)
LANDMARK_SUFFIX = re.compile(r"\s+(?:ke paas|के पास|அருகில்)\s*$", re.I)
UNIT_ONLY = re.compile(
    r"(?:(?:flat|house|room|unit|door|plot|apartment)\s*)?(?:(?:number|no\.?|#)\s*)?"
    r"[a-z]?[0-9][a-z0-9/-]*(?:\s+[a-z])?",
    re.I,
)
ACKNOWLEDGEMENTS = {"అవును", "ಹೌದು", "yes", "yes correct", "haan sahi hai", "हाँ सही है", "ஆம் சரி"}


def is_confirmation(text):
    return not any(character.isdecimal() for character in text) and " ".join(words(text)) in ACKNOWLEDGEMENTS


def clean(value):
    return " ".join(value.strip(" \n\r,;:.").split())


def needs_street(line):
    return bool(line and UNIT_ONLY.fullmatch(line))


def parse_fields(text, draft):
    updates = {}
    labels = list(LABEL.finditer(text))
    for index, label in enumerate(labels):
        name = {"address": "line1", "pin": "pincode"}.get(label[1].lower(), label[1].lower())
        end = labels[index + 1].start() if index + 1 < len(labels) else len(text)
        value = clean(text[label.end():end])
        if value:
            updates[name] = value

    if labels and "line1" not in updates:
        prefix = clean(text[:labels[0].start()])
        if any(character.isdecimal() for character in prefix):
            updates["line1"] = prefix

    if not labels:
        pin_text = PIN_LABEL.split(text)[-1] if PIN_LABEL.search(text) else ""
        labeled_pin = re.match(r"\s*[:=-]?\s*([0-9]{3,9})(?![0-9])", pin_text)
        trailing_pin = TRAILING_PIN.search(text)
        pins = {labeled_pin[1]} if labeled_pin else set(PINCODE.findall(text))
        if not pins and trailing_pin and (LANDMARK_PREFIX.search(text) or PIN_LABEL.search(text)):
            pins = {trailing_pin[1]}
        if len(pins) == 1:
            updates["pincode"] = pins.pop()
        without_pin = text
        if "pincode" in updates:
            head, _, tail = text.rpartition(updates["pincode"])
            without_pin = head + tail
        without_pin = clean(PIN_LABEL.sub("", without_pin))
        parts = LANDMARK_PREFIX.split(without_pin, maxsplit=1)
        if len(parts) == 1 and LANDMARK_SUFFIX.search(without_pin) and "," in without_pin:
            line, landmark = without_pin.rsplit(",", 1)
            parts = [line, LANDMARK_SUFFIX.sub("", landmark)]
        if len(parts) == 2:
            line = re.split(r"[.!?।]\s+|\bfull address:\s*|\bit is\s+", parts[0], flags=re.I)[-1]
            landmark = clean(parts[1])
            if draft.get("city") and "," in landmark:
                name, city = landmark.rsplit(",", 1)
                if clean(city).casefold() == draft["city"].casefold():
                    landmark = clean(name)
            updates.update(line1=clean(line), landmark=landmark)
        elif not updates:
            field = next((field for field in FIELDS if not draft.get(field)), None)
            if needs_street(draft.get("line1")) and not is_confirmation(text):
                if UNIT_ONLY.fullmatch(clean(text)):
                    updates["line1"] = clean(text)
                elif any(character.isalpha() for character in text):
                    updates["line1"] = f"{draft['line1']}, {clean(text)}"
            elif field == "line1" and any(character.isdecimal() for character in text):
                updates[field] = clean(text)
            elif field in {"landmark", "city"} and len(text.split()) <= 12 and any(
                character.isalpha() for character in text
            ) and not is_confirmation(text):
                updates[field] = clean(text)

    return {field: value for field, value in updates.items() if 0 < len(value) <= 240}


def confirm_prompt(draft):
    return (
        f"Please confirm this address: {draft['line1']}, near {draft['landmark']}, "
        f"{draft['city']}, {draft['pincode']}. Type yes to save it."
    )


def matches(shipment, address):
    actual = shipment.get("address")
    return isinstance(actual, dict) and all(
        clean(str(actual.get(field, ""))).casefold() == clean(address[field]).casefold()
        for field in FIELDS
    )


REVIEW = "address_review"


def same_destination(original, proposed):
    """Allow unit and landmark edits only when the routing fields are known."""
    if not isinstance(original, dict):
        return False

    def street(line):
        # Strip only an explicit unit. A bare number could identify a different building.
        line = re.sub(r"^(?:flat|unit|room|apartment)\s*(?:no\.?\s*|#)?[a-z]?\d+[a-z0-9/-]*[ ,]+",
                      "", line.strip(), flags=re.I)
        return " ".join(line.casefold().replace(",", " ").split())

    for field in ("city", "pincode", "line1"):
        if not original.get(field) or not proposed.get(field):
            return False
    return (str(original["pincode"]).strip() == proposed["pincode"]
            and clean(original["city"]).casefold() == clean(proposed["city"]).casefold()
            and bool(street(original["line1"]))
            and street(original["line1"]) == street(proposed["line1"]))
