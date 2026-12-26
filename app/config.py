"""Settings (environment variables) and clinic data (data/clinic.json)."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "change-me"


class Settings:
    def __init__(self, **overrides):
        env = lambda key, default="": os.getenv(key, default).strip()
        self.db_path = env("DB_PATH", str(ROOT / "var" / "clinic.db"))
        self.redis_url = env("REDIS_URL")
        self.clinic_file = env("CLINIC_FILE", str(ROOT / "data" / "clinic.json"))
        self.staff_api_key = env("STAFF_API_KEY")
        self.id_hash_secret = env("ID_HASH_SECRET")
        self.llm_api_key = env("ANTHROPIC_API_KEY")
        self.llm_model = env("LLM_MODEL", "claude-haiku-5-5")
        self.wa_token = env("WHATSAPP_TOKEN")
        self.wa_phone_id = env("WHATSAPP_PHONE_NUMBER_ID")
        self.wa_verify_token = env("WHATSAPP_VERIFY_TOKEN")
        self.wa_app_secret = env("WHATSAPP_APP_SECRET")
        self.wa_api_version = env("WHATSAPP_API_VERSION", "v23.0")
        self.wa_reminder_template = env("WHATSAPP_REMINDER_TEMPLATE", "appointment_reminder")
        self.voice_secret = env("VOICE_WEBHOOK_SECRET")
        self.alert_webhook = env("STAFF_ALERT_WEBHOOK")
        self.cors_origins = [o.strip() for o in env("CORS_ORIGINS").split(",") if o.strip()]
        self.handoff_timeout_minutes = int(env("HANDOFF_TIMEOUT_MINUTES", "30"))
        for key, value in overrides.items():
            if not hasattr(self, key):
                raise AttributeError(f"Unknown setting: {key}")
            setattr(self, key, value)

    def problems(self):
        """Settings that must be fixed before the server may start."""
        found = []
        for name, value in (("STAFF_API_KEY", self.staff_api_key),
                            ("ID_HASH_SECRET", self.id_hash_secret)):
            if len(value) < 16 or value.startswith(PLACEHOLDER):
                found.append(f"{name} must be a random value of at least 16 characters")
        return found


def load_clinic(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)
