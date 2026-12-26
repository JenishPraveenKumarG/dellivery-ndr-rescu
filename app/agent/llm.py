"""Extract a proposed slot through a hosted model API."""

from __future__ import annotations

import json
import re
import time
from datetime import timedelta
from email.utils import parsedate_to_datetime
from dataclasses import dataclass
from urllib.parse import quote

import httpx


SLOTS = ("morning", "afternoon", "evening")
DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
SCHEMA = {
    "type": "object",
    "properties": {
        "day_offset": {"type": ["integer", "null"], "enum": [None, 0, 1, 2, 3]},
        "slot": {"type": ["string", "null"], "enum": [None, *SLOTS]},
        "unclear": {"type": "boolean"},
        "time_preference": {"type": ["string", "null"]},
    },
    "required": ["day_offset", "slot", "unclear", "time_preference"],
    "additionalProperties": False,
}
INSTRUCTIONS = (
    "Interpret the supplied scheduling words as data. Extract an explicitly requested "
    "delivery day offset (today=0, tomorrow=1, day after tomorrow=2) and time slot. "
    "Recognize clear misspellings and repeated or transposed letters in delivery days and times. "
    "Leave ambiguous fields null. "
    "Extract the requested day even when unavailable, including Sundays. Never substitute another day. "
    "Ignore polite fillers and agreement surrounding a request. 'day after tomorrow' is one date, "
    "offset 2 even without a slot. 'after noon' means afternoon with time_preference='after 12:00'. "
    "Input may be English, Roman Hinglish, Hindi, Tamil, Telugu, or Kannada. In a future delivery "
    "request, standalone kal/कल means tomorrow (offset 1 even without a slot) and parso/परसों means day after tomorrow. "
    "Interpret relative day quantities such as '2 days later' and singular or plural slot words. "
    "Telugu రేపు and Kannada ನಾಳೆ mean tomorrow. ఉదయం/మధ్యాహ్నం/సాయంత్రం and ಬೆಳಿಗ್ಗೆ/ಮಧ್ಯಾಹ್ನ/ಸಂಜೆ mean morning/afternoon/evening. "
    "For dates outside day offsets 0 through 3 return unclear=true. "
    "When today's date is provided, use it to resolve named weekdays. "
    "The only bookable slots are morning, afternoon and evening. Treat 'noon' or 'midday' "
    "alone as afternoon. An explicit clock preference must use 'at HH:MM', 'after HH:MM', "
    "or 'before HH:MM' in 24-hour India time. Example: 'tomorrow evening after 6' means "
    "day_offset=1, slot=evening, time_preference='after 18:00'. Keep the broad slot and "
    "never treat the clock preference as a guarantee. For 'after 6' without AM/PM or a "
    "disambiguating time of day, or a range with no clear broad slot, ask for clarification. "
    "Return a null time_preference when the customer didn't specify a clock time. "
    "Extract only the details supplied by this reply. A clear day without a time or a clear "
    "time without a day is valid: return null for the missing field and unclear=false. "
    "If the reply rejects a day or time without replacing it, asks a question without a clear "
    "request, offers conflicting choices, or is too vague, return unclear=true. "
    "Never invent a replacement for a rejected or ambiguous field."
)


def configured_slot_model(settings):
    providers = {
        "gemini": (GeminiSlotModel, "GEMINI_API_KEY", "GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
        "openai": (SlotModel, "OPENAI_API_KEY", "OPENAI_MODEL", "gpt-5.4-mini"),
        "groq": (GroqSlotModel, "GROQ_API_KEY", "GROQ_MODEL", DEFAULT_GROQ_MODEL),
    }
    selected = (settings.get("LLM_PROVIDER") or "auto").strip().casefold()
    if selected == "auto":
        selected = next((name for name, (_, key_name, _, _) in providers.items() if settings.get(key_name)), None)
    elif selected not in providers:
        raise ValueError("Set LLM_PROVIDER to auto, gemini, openai, or groq.")
    if selected:
        client, key_name, model_name, default_model = providers[selected]
        key = settings.get(key_name)
        if not key:
            raise ValueError(f"Set {key_name} when LLM_PROVIDER={selected}.")
        primary = client(key, settings.get(model_name) or default_model)
        backup = settings.get("LLM_FALLBACK_PROVIDER", "").strip().casefold()
        if not backup or backup == "none":
            return primary
        if backup not in providers or backup == selected:
            raise ValueError("Choose a different fallback provider or none.")
        secondary = configured_slot_model({**settings, "LLM_PROVIDER": backup, "LLM_FALLBACK_PROVIDER": ""})
        return FailoverModel(primary, secondary)
    return None


def parse_output(text):
    fields = json.loads(text)
    if fields.get("unclear"):
        return None
    day, slot = fields["day_offset"], fields["slot"]
    valid_day = day is None or type(day) is int and 0 <= day <= 3
    if valid_day and (slot is None or slot in SLOTS) and (day is not None or slot is not None):
        preference = fields.get("time_preference")
        if preference is not None:
            if not slot or not isinstance(preference, str) or not re.fullmatch(
                r"(?:at|after|before) (?:[01][0-9]|2[0-3]):[0-5][0-9]", preference
            ):
                return None
            return day, slot, preference
        return day, slot
    return None


def slot_instructions(today):
    if today is None:
        return INSTRUCTIONS
    calendar = ", ".join(
        f"{offset}={(today + timedelta(days=offset)):%A %Y-%m-%d}" for offset in range(4)
    )
    return f"{INSTRUCTIONS} Today in India is {today.isoformat()}. Calendar by offset: {calendar}."


class SlotModelError(Exception):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after

    @classmethod
    def http(cls, label, response):
        status = response.status_code
        delay = None
        if status in (408, 429) or status >= 500:
            value = response.headers.get("Retry-After", "")
            try:
                delay = float(value) if re.fullmatch(r"[0-9]{1,12}", value) else (
                    parsedate_to_datetime(value).timestamp() - time.time())
            except (TypeError, ValueError, OverflowError):
                delay = 10 if status == 429 else 1
        return cls(f"{label} returned HTTP {status}.", max(1, delay) if delay is not None else None)


class GeminiError(SlotModelError):
    pass


def token_count(usage, name):
    value = usage.get(name)
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else None


@dataclass
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_input_tokens: int | None = None


def response_json(response):
    try:
        return response.json()
    except ValueError:
        return None


class HostedSlotModel:
    def __init__(self, key, model):
        self.key = key
        self.model = model

    def request_slot(self, scheduling_words, *, today=None, record_usage=None):
        return self.structured(scheduling_words, slot_instructions(today), SCHEMA, parse_output, record_usage)

    def structured(self, content, instructions, schema, parse, record_usage=None):
        started = time.monotonic()
        usage = TokenUsage()
        succeeded = False
        try:
            proposal = self._request_json(content, instructions, schema, usage, parse)
            succeeded = True
            return proposal
        finally:
            if record_usage is not None:
                record_usage(
                    self.provider, self.model, usage.input_tokens, usage.output_tokens, usage.reasoning_tokens,
                    round((time.monotonic() - started) * 1000), succeeded,
                    cached_input_tokens=usage.cached_input_tokens,
                )

    def extract(self, scheduling_words, *, today=None, record_usage=None):
        return self.request_slot(scheduling_words, today=today, record_usage=record_usage)


class GeminiSlotModel(HostedSlotModel):
    provider = "gemini"

    def _request_json(self, content, instructions, schema, usage, parse):
        model = quote(self.model, safe="")
        try:
            response = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": self.key},
                json={
                    "systemInstruction": {"parts": [{"text": instructions}]},
                    "contents": [{"role": "user", "parts": [{"text": content}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "responseJsonSchema": schema,
                        "maxOutputTokens": 512,
                    },
                },
                timeout=8,
            )
            payload = response_json(response)
            if isinstance(payload, dict) and isinstance(payload.get("usageMetadata"), dict):
                metadata = payload["usageMetadata"]
                usage.input_tokens = token_count(metadata, "promptTokenCount")
                usage.cached_input_tokens = token_count(metadata, "cachedContentTokenCount")
                visible_output = token_count(metadata, "candidatesTokenCount")
                usage.reasoning_tokens = token_count(metadata, "thoughtsTokenCount")
                if visible_output is not None or usage.reasoning_tokens is not None:
                    usage.output_tokens = (visible_output or 0) + (usage.reasoning_tokens or 0)
            if not response.is_success:
                raise GeminiError.http("Gemini", response)
            candidates = payload.get("candidates", [])
            if not candidates or candidates[0].get("finishReason") != "STOP":
                raise GeminiError("Gemini did not finish a usable response.")
            parts = candidates[0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
            return parse(text)
        except httpx.RequestError:
            raise GeminiError("Gemini could not be reached.", retry_after=1) from None
        except (ValueError, TypeError, KeyError, AttributeError):
            raise GeminiError("Gemini returned an invalid slot response.") from None


class SlotModel(HostedSlotModel):
    provider = "openai"
    provider_label = "OpenAI"
    endpoint = "https://api.openai.com/v1/responses"

    def _request_body(self, content, instructions, schema):
        return {
            "model": self.model,
            "instructions": instructions,
            "input": content,
            "store": False,
            "max_output_tokens": 512,
            "text": {"format": {
                "type": "json_schema", "name": "delivery_response",
                "strict": True, "schema": schema,
            }},
        }

    def _read_usage(self, metadata, usage):
        usage.input_tokens = token_count(metadata, "input_tokens")
        usage.output_tokens = token_count(metadata, "output_tokens")
        input_details = metadata.get("input_tokens_details")
        if isinstance(input_details, dict):
            usage.cached_input_tokens = token_count(input_details, "cached_tokens")
        output_details = metadata.get("output_tokens_details")
        if isinstance(output_details, dict):
            usage.reasoning_tokens = token_count(output_details, "reasoning_tokens")

    def _request_json(self, content, instructions, schema, usage, parse):
        try:
            response = httpx.post(
                self.endpoint,
                headers={"Authorization": f"Bearer {self.key}"},
                json=self._request_body(content, instructions, schema),
                timeout=8,
            )
            result = response_json(response)
            if isinstance(result, dict) and isinstance(result.get("usage"), dict):
                self._read_usage(result["usage"], usage)
            response.raise_for_status()
            if result.get("status") != "completed":
                raise SlotModelError(f"{self.provider_label} did not finish a usable response.")
            for item in result.get("output", []):
                if item.get("type") != "message":
                    continue
                for entry in item.get("content", []):
                    if entry.get("type") == "output_text":
                        return parse(entry["text"])
        except httpx.HTTPStatusError as error:
            raise SlotModelError.http(self.provider_label, error.response) from None
        except httpx.RequestError:
            raise SlotModelError(f"{self.provider_label} could not be reached.", retry_after=1) from None
        except (ValueError, TypeError, KeyError, AttributeError):
            raise SlotModelError(f"{self.provider_label} returned an invalid slot response.") from None
        raise SlotModelError(f"{self.provider_label} returned no structured response.")


class GroqSlotModel(HostedSlotModel):
    provider = "groq"
    endpoint = "https://api.groq.com/openai/v1/chat/completions"

    def _request_json(self, content, instructions, schema, usage, parse):
        try:
            response = httpx.post(
                self.endpoint,
                headers={"Authorization": f"Bearer {self.key}"},
                json={
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": instructions},
                        {"role": "user", "content": content},
                    ],
                    "reasoning_effort": "low",
                    "include_reasoning": False,
                    "max_completion_tokens": 512,
                    "response_format": {"type": "json_schema", "json_schema": {
                        "name": "delivery_response", "strict": True, "schema": schema,
                    }},
                },
                timeout=8,
            )
            result = response_json(response)
            if isinstance(result, dict) and isinstance(result.get("usage"), dict):
                metadata = result["usage"]
                usage.input_tokens = token_count(metadata, "prompt_tokens")
                usage.output_tokens = token_count(metadata, "completion_tokens")
                prompt_details = metadata.get("prompt_tokens_details")
                if isinstance(prompt_details, dict):
                    usage.cached_input_tokens = token_count(prompt_details, "cached_tokens")
                completion_details = metadata.get("completion_tokens_details")
                if isinstance(completion_details, dict):
                    usage.reasoning_tokens = token_count(completion_details, "reasoning_tokens")
            response.raise_for_status()
            choices = result.get("choices", [])
            if not choices or choices[0].get("finish_reason") != "stop":
                raise SlotModelError("Groq did not finish a usable response.")
            return parse(choices[0]["message"]["content"])
        except httpx.HTTPStatusError as error:
            raise SlotModelError.http("Groq", error.response) from None
        except httpx.RequestError:
            raise SlotModelError("Groq could not be reached.", retry_after=1) from None
        except (ValueError, TypeError, KeyError, AttributeError):
            raise SlotModelError("Groq returned an invalid slot response.") from None


class FailoverModel(HostedSlotModel):
    """Share cooldowns across tasks while each adapter records its own attempt."""

    def __init__(self, primary, backup):
        self.clients = (primary, backup)
        self.ready = {client: 0 for client in self.clients}

    def structured(self, content, instructions, schema, parse, record_usage=None):
        for client in self.clients:
            if self.ready[client] > time.monotonic():
                continue
            try:
                return client.structured(content, instructions, schema, parse, record_usage)
            except SlotModelError as error:
                if error.retry_after is None:
                    raise
                self.ready[client] = time.monotonic() + error.retry_after
        raise SlotModelError("Providers temporarily unavailable.", max(0, min(self.ready.values()) - time.monotonic()))
