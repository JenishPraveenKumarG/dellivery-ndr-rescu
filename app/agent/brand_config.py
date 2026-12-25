"""Tenant-specific delivery policies, with optional deployment defaults."""

import json

from pydantic import BaseModel, Field, field_validator

from app.db import repo

PILOT = ("Bewakoof", "Bombay Shaving Co", "Lenskart Lite", "Mamaearth", "Plum",
         "Snitch", "Sugar Cosmetics", "The Souled Store", "Wakefit", "boAt")
ACTIONS = ("reattempt", "address_update", "prepaid", "rto")
LANGUAGES = ("en", "hinglish", "hi", "ta")
TONES = ("warm_casual", "concise_professional", "empathetic_formal")
REQUIRED = {"FUTURE_DELIVERY_REQUESTED": "reattempt", "CUSTOMER_NOT_REACHABLE": "reattempt",
            "ADDRESS_ISSUE": "address_update", "COD_NOT_READY": "prepaid", "CUSTOMER_REFUSED": "rto"}
HANDOFF = "A delivery specialist will help you with this shipment."
HANDOFF_TEXT = {
    "en": HANDOFF,
    "hi": "इस डिलीवरी में हमारी टीम आपकी मदद करेगी।",
    "ta": "இந்த டெலிவரிக்கு எங்கள் குழு உங்களுக்கு உதவும்.",
    "hinglish": "Hamari delivery team is shipment mein aapki madad karegi.",
}


class Policy(BaseModel):
    tone: str = "concise_professional"
    allowed_actions: tuple[str, ...] = ACTIONS
    languages: tuple[str, ...] = LANGUAGES

    @field_validator("tone")
    @classmethod
    def valid_tone(cls, value):
        if value not in TONES:
            raise ValueError("Unknown tone")
        return value

    @field_validator("allowed_actions", "languages")
    @classmethod
    def valid_choices(cls, values, info):
        options = ACTIONS if info.field_name == "allowed_actions" else LANGUAGES
        if not values or len(set(values)) != len(values) or not set(values) <= set(options):
            raise ValueError("Choose one or more distinct supported options")
        return values


class Update(Policy):
    brand: str = Field(min_length=1, max_length=160)
    tone: str
    allowed_actions: tuple[str, ...]
    languages: tuple[str, ...]

    @field_validator("brand")
    @classmethod
    def display_name(cls, value):
        if not value.strip():
            raise ValueError("Missing brand")
        return value.strip()


def seeds(raw):
    return {name.strip().casefold(): Update(brand=name, **fields)
            for name, fields in json.loads(raw or "{}").items()}


def lookup(db, tenant, name, defaults):
    if not isinstance(name, str) or not name.strip():
        return None
    key = name.strip().casefold()
    row = db.execute("SELECT tone, allowed_actions, languages FROM brand_configs WHERE tenant_hash=? AND brand_key=?",
                     (tenant, key)).fetchone()
    if row:
        return Policy(tone=row[0], allowed_actions=json.loads(row[1]), languages=json.loads(row[2]))
    return defaults.get(key)


def listing(db, tenant, defaults):
    names = {key: item.brand for key, item in defaults.items()}
    for (name,) in db.execute("SELECT DISTINCT json_extract(tms_payload, '$.brand') FROM ndrs WHERE tenant_hash=?", (tenant,)):
        if isinstance(name, str) and name.strip():
            names[name.strip().casefold()] = name.strip()
    names.update(db.execute("SELECT brand_key, brand_name FROM brand_configs WHERE tenant_hash=?", (tenant,)))
    names.update({name.casefold(): name for name in PILOT})
    result = []
    for key, name in sorted(names.items()):
        policy = lookup(db, tenant, name, defaults)
        result.append(dict((policy or Policy()).model_dump(), brand=name, customized=policy is not None))
    return result


def save(db, tenant, rule):
    db.execute("""INSERT INTO brand_configs (tenant_hash, brand_key, brand_name, tone, allowed_actions, languages)
                  VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(tenant_hash, brand_key) DO UPDATE SET
                  tone=excluded.tone, allowed_actions=excluded.allowed_actions, languages=excluded.languages,
                  updated_at=CURRENT_TIMESTAMP""",
               (tenant, rule.brand.casefold(), rule.brand, rule.tone,
                json.dumps(rule.allowed_actions), json.dumps(rule.languages)))


def handoff(db, cid, action, brand):
    repo.save_message(db, cid, "ops_handoff", "brand_policy")
    repo.record(db, cid, "ops_handoff", f"Automated action '{action}' disabled for brand '{brand}'")
