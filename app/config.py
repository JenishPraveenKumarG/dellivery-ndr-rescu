import os
from pathlib import Path


ENV_FILE = Path(__file__).resolve().parent.parent / ".env.local"
OUTPUT_DIR = ENV_FILE.with_name(".ndr-output")
def read_settings():
    settings = {}
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("#"):
                continue
            name, separator, value = line.partition("=")
            if separator:
                settings[name.strip()] = value.strip().strip("'\"")
    return {
        name: os.environ.get(name, settings.get(name, ""))
        for name in (
            "TMS_BASE_URL", "TMS_API_KEY", "NDR_DB_PATH", "ENABLE_EVAL_API",
            "OPENAI_API_KEY", "OPENAI_MODEL", "GEMINI_API_KEY", "GEMINI_MODEL",
            "LLM_PROVIDER", "LLM_FALLBACK_PROVIDER", "GROQ_API_KEY", "GROQ_MODEL", "ENABLE_LLM_DIALOGUE",
            "GEMINI_INPUT_USD_PER_MTOK", "GEMINI_OUTPUT_USD_PER_MTOK", "USD_INR_RATE", "LLM_PRICING_JSON",
            "ENABLE_CUSTOMER_DEMO", "CUSTOMER_DEMO_AWB", "CUSTOMER_DEMO_REASON",
            "ENABLE_OPS_API", "OPS_ADMIN_USER", "OPS_ADMIN_PASSWORD", "OPS_REMINDER_SECONDS", "OPS_HANDOFF_SECONDS",
            "NDR_WEBHOOK_SECRET", "OPS_SYNC_INTERVAL_SECONDS", "BRAND_CONFIG_JSON",
        )
    }


def database_path():
    return Path(read_settings()["NDR_DB_PATH"] or OUTPUT_DIR / "ndr.sqlite3")
