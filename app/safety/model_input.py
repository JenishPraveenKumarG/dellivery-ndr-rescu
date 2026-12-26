"""Local PII detection before the delivery vocabulary allowlist."""

import re
from functools import lru_cache



@lru_cache(maxsize=1)
def analyzer():
    from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
    from presidio_analyzer.nlp_engine import SpacyNlpEngine

    engine = AnalyzerEngine(nlp_engine=SpacyNlpEngine(
        models=[{"lang_code": "en", "model_name": "en_core_web_sm"}]
    ))
    # CONTACT covers email locally without fetching a public suffix list.
    engine.registry.remove_recognizer("EmailRecognizer")
    patterns = {
        "CONTACT": r"\S+@\S+|(?:https?://|www\.)\S+|(?<!\d)(?:\+?91[ -]?)?[6-9](?:[ -]?\d){9}(?!\d)",
        "POSTCODE": r"(?<!\d)\d{6}(?!\d)",
        "STREET_ADDRESS": r"(?:\b(?:address|landmark|flat|house|apartment|पता|முகவரி)\s*(?:is\b|है)?\s*[:#-]?\s+|\b\d+\s+(?=[^,;.!?]*\b(?:street|road|lane|avenue)\b))[^,;.!?\n]{1,120}",
        "NAMED_PERSON": r"(?:\bmy name is|\bmera naam|मेरा नाम|என் பெயர்|\bname:)\s+[^,;.!?\n]{1,80}",
    }
    for entity, expression in patterns.items():
        engine.registry.add_recognizer(PatternRecognizer(
            supported_entity=entity, patterns=[Pattern(entity, expression, 1.0)]
        ))
    return engine


def redact_reply(text, *, standalone_schedule=False):
    # English NER can mistake Hinglish scheduling words for names.
    # Keep explicit name and address matches even when they contain this phrase.
    slots = list(re.finditer(
        r"(?<!\w)(?:kal(?=\s+delivery\b)|(?:kal|parso|parson|aaj)\s+(?:shaam|sham|subah|dopahar)|"
        r"(?:आज|कल|परसों)\s+(?:सुबह|दोपहर|शाम))(?!\w)", text, re.I,
    ))
    try:
        matches = analyzer().analyze(
            text=text, language="en",
            entities=["PERSON", "PHONE_NUMBER", "LOCATION",
                      "CONTACT", "POSTCODE", "STREET_ADDRESS", "NAMED_PERSON"],
        )
    except Exception:
        # Never fall back to sending customer text on detector failure.
        return ""
    # A predicted name may include an entire delivery request. Preserve only
    # the scheduling phrase inside that span, never the surrounding words.
    scheduling = {i for slot in slots for i in range(slot.start(), slot.end())}
    if standalone_schedule and re.fullmatch(r"[a-zA-Z]{3,16}(?:\s+[a-zA-Z]{3,16}){0,2}[.!?]*", text.strip()):
        # NER may tag a short delivery phrase as a person. Only preserve
        # scheduling tokens when every word passes the vocabulary check.
        from app.agent.parser import DAYS, TIMES, delivery_variant
        vocabulary = DAYS | TIMES
        words = text.strip().rstrip(".!?").casefold().split()
        if all(word in vocabulary or delivery_variant(word, vocabulary) for word in words):
            scheduling.update(range(len(text)))
    result = list(text)
    for match in matches:
        predicted = match.entity_type in {"PERSON", "LOCATION"}
        for i in range(match.start, match.end):
            if not predicted or i not in scheduling:
                result[i] = " "
    return "".join(result)
