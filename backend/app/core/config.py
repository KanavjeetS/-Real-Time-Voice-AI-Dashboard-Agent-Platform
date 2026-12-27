"""AI Calling Agent — Application Configuration.

All settings are sourced from environment variables with strict validation.
"""

from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

OtelExporterKind = Literal["memory", "console", "otlp", "none"]


class Settings(BaseSettings):
    """Typed runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ───────────────────────────────────
    APP_NAME: str = "bilingual-voice-agent"
    APP_VERSION: str = "1.0.0"
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    CORS_ORIGINS: str = "http://localhost:13000,http://localhost:3000"
    CORS_ALLOWED_ORIGINS: str = ""
    SECRET_KEY: str = ""

    # ── Auth & RBAC ───────────────────────────
    DEPLOYMENT_TENANT_ID: str = Field(default="default", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    AUTH_ENABLED: bool = True
    API_KEYS: str = ""
    AUTH_DEMO_USERS_JSON: str = ""
    AUTH_TOKEN_TTL_SECONDS: int = Field(default=3600, ge=60, le=86400)
    STREAM_TOKEN_TTL_SECONDS: int = Field(default=300, ge=30, le=3600)
    RECORDING_URL_TTL_SECONDS: int = Field(default=3600, ge=60, le=86400)

    # ── Rate Limiting & Input Bounds ──────────
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_BACKEND: Literal["auto", "memory", "redis"] = "auto"
    RATE_LIMIT_NAMESPACE: str = Field(default="voice", pattern=r"^[A-Za-z0-9_-]{1,48}$")
    RATE_LIMIT_USER_CAPACITY: int = Field(default=20, ge=1, le=100_000)
    RATE_LIMIT_USER_REFILL_PER_SEC: float = Field(default=1.0, ge=0.001, le=10000.0)
    RATE_LIMIT_GLOBAL_CAPACITY: int = Field(default=60, ge=1, le=100_000)
    RATE_LIMIT_GLOBAL_REFILL_PER_SEC: float = Field(default=5.0, ge=0.001, le=10000.0)
    MAX_BODY_BYTES: int = Field(default=65536, ge=256)
    MAX_TEXT_LENGTH: int = Field(default=4096, ge=32)
    MAX_PHONE_LENGTH: int = Field(default=32, ge=8)
    MAX_AGENT_NAME_LENGTH: int = Field(default=100, ge=8)
    MAX_SYSTEM_PROMPT_LENGTH: int = Field(default=8192, ge=64)

    # ── Twilio ────────────────────────────────
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_PHONE_NUMBER: str = ""
    TWILIO_WEBHOOK_BASE_URL: str = "http://localhost:18081"
    TWILIO_VALIDATE_SIGNATURE: bool = True
    TWILIO_MODE: str = "offline"  # auto/legacy live are never dial-enabled here
    WARM_TRANSFER_NUMBER: str = ""
    # Separate external affirmative-consent verifier; never use an app/auth key.
    CONTACT_VERIFIER_KEY: str = ""
    DEFAULT_PHONE_REGION: str = "IN"
    CALLING_HOURS_START_IST: int = Field(default=9, ge=0, le=23)
    CALLING_HOURS_END_IST: int = Field(default=21, ge=1, le=24)
    ENFORCE_CALLING_HOURS: bool = False

    # ── Groq / Deepgram / Providers ───────────
    STT_PROVIDER: str = "offline"  # separate offline diagnostics may select pinned faster-whisper
    LLM_PROVIDER: str = "offline"  # external service implementations are not enabled for media
    GROQ_API_KEY: str = ""
    GROQ_LLM_MODEL: str = "llama-3.1-8b-instant"
    GROQ_INTENT_MODEL: str = "llama-3.1-8b-instant"
    GROQ_STT_MODEL: str = "whisper-large-v3"
    LOCAL_WHISPER_MODEL_DIR: str = ""  # Optional verified on-disk CTranslate2 model; no download.
    GROQ_STT_LANGUAGE: str = ""
    DEEPGRAM_API_KEY: str = ""
    ENABLE_STREAMING_STT: bool = True
    STT_STREAM_ENDPOINTING_MS: int = Field(default=250, ge=50, le=2000)
    DEEPGRAM_STALL_TIMEOUT_S: float = Field(default=8.0, gt=0.5)

    # ── TTS ───────────────────────────────────
    TTS_PROVIDER: str = "offline"
    TTS_VOICE_ENGLISH: str = "af_sarah"
    TTS_VOICE_HINDI: str = "af_sky"
    TTS_EDGE_VOICE_ENGLISH: str = "en-IN-NeerjaNeural"
    TTS_EDGE_VOICE_HINDI: str = "hi-IN-SwaraNeural"
    TTS_SAMPLE_RATE: int = 8000

    # ── Database ──────────────────────────────
    DATABASE_URL: str = ""
    USE_DATABASE: bool = True

    # ── Redis ─────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"

    # ── Models ────────────────────────────────
    MODEL_TIER: str = "free"  # free | balanced | full
    STARTUP_WARM_MODELS: bool = False

    # ── Integrations ──────────────────────────
    SLACK_WEBHOOK_URL: str = ""
    SUPABASE_URL: str = ""
    SUPABASE_ANON_KEY: str = ""

    # ── Observability (OpenTelemetry) ─────────
    OTEL_ENABLED: bool = True
    OTEL_EXPORTER: OtelExporterKind = "memory"
    OTEL_SERVICE_NAME: str = "bilingual-voice-agent"
    OTEL_OTLP_ENDPOINT: str | None = None

    # ── Performance ───────────────────────────
    MAX_CONCURRENT_CALLS: int = Field(default=10, ge=1)
    CALL_TIMEOUT_SECONDS: int = Field(default=300, ge=5)
    VAD_SILENCE_THRESHOLD_MS: int = Field(default=250, ge=50)
    VAD_MIN_UTTERANCE_BYTES: int = Field(default=1600, ge=160)
    VAD_ENERGY_THRESHOLD: int = Field(default=200, ge=10)
    BARGE_IN_DEBOUNCE_MS: int = Field(default=150, ge=0)
    LLM_MAX_RESPONSE_TOKENS: int = Field(default=60, ge=10)
    LOW_LATENCY_MODE: bool = True

    @model_validator(mode="after")
    def _validate_security_and_bounds(self) -> Settings:
        if self.is_production and len(self.SECRET_KEY.strip()) < 16:
            raise ValueError(
                "SECRET_KEY (at least 16 characters) must be configured when APP_ENV=production"
            )
        if self.is_production and not self.AUTH_ENABLED:
            raise ValueError("AUTH_ENABLED=false is not allowed when APP_ENV=production")
        if self.is_production and (not self.RATE_LIMIT_ENABLED or not self.shared_admission):
            raise ValueError("Production requires shared Redis rate limiting")
        if self.RATE_LIMIT_ENABLED and self.shared_admission and not self.REDIS_URL.strip():
            raise ValueError("Shared rate limiting requires REDIS_URL")
        if self.CALLING_HOURS_END_IST <= self.CALLING_HOURS_START_IST:
            raise ValueError("CALLING_HOURS_END_IST must be greater than CALLING_HOURS_START_IST")
        return self

    @property
    def shared_admission(self) -> bool:
        return self.RATE_LIMIT_BACKEND == "redis" or (
            self.RATE_LIMIT_BACKEND == "auto" and self.is_production
        )

    @property
    def using_dev_secret_fallback(self) -> bool:
        return not self.is_production and not bool(self.SECRET_KEY.strip())

    @property
    def effective_secret_key(self) -> str:
        raw = self.SECRET_KEY.strip()
        if raw:
            return raw
        if self.is_production:
            raise ValueError("SECRET_KEY is required in production")
        # Deterministic non-production fallback so signed tokens work in local/simulator runs.
        return hashlib.sha256(b"bilingual-voice-agent-dev-fallback-key").hexdigest()

    @property
    def cors_origins(self) -> list[str]:
        raw = self.CORS_ALLOWED_ORIGINS.strip() or self.CORS_ORIGINS.strip()
        if not raw:
            return []
        if raw.startswith("["):
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(o).strip() for o in parsed if str(o).strip() and "*" not in str(o)]
        return [o.strip() for o in raw.split(",") if o.strip() and "*" not in o]

    @property
    def groq_intent_model(self) -> str:
        return self.GROQ_INTENT_MODEL or self.GROQ_LLM_MODEL

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.lower() in ("production", "prod")

    @property
    def db_configured(self) -> bool:
        return bool(self.DATABASE_URL.strip()) and self.USE_DATABASE

    @property
    def effective_llm_provider(self) -> str:
        prov = self.LLM_PROVIDER.lower().strip()
        if prov != "auto":
            return prov
        return "groq" if self.GROQ_API_KEY.strip() else "offline"

    @property
    def effective_stt_provider(self) -> str:
        prov = self.STT_PROVIDER.lower().strip()
        if prov != "auto":
            return prov
        if self.MODEL_TIER == "full":
            return "faster-whisper"
        return "groq" if self.GROQ_API_KEY.strip() else "offline"

    @property
    def effective_tts_provider(self) -> str:
        prov = self.TTS_PROVIDER.lower().strip()
        if prov != "auto":
            return prov
        return "edge"

    @property
    def synthetic_media_enabled(self) -> bool:
        """Only the actual local deterministic pipeline can serve synthetic call media."""
        return (
            self.effective_twilio_mode == "offline"
            and self.effective_stt_provider == "offline"
            and self.effective_llm_provider == "offline"
            and self.effective_tts_provider == "offline"
        )

    @property
    def effective_twilio_mode(self) -> str:
        mode = self.TWILIO_MODE.lower().strip()
        if mode != "auto":
            return mode
        if self.TWILIO_ACCOUNT_SID.strip() and self.TWILIO_AUTH_TOKEN.strip():
            return "live"
        return "offline"


settings = Settings()
