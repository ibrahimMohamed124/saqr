from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    web_origin: str = "http://localhost:3000"
    database_url: str = "postgresql+psycopg://saqr:saqr_local_dev_only@localhost:5432/saqr"
    upload_dir: str = "./data/uploads"
    max_batch_invoices: int = 20
    # The PRD leaves the exact per-file byte limit to the team. Set it before enabling uploads.
    max_upload_bytes: int = 20 * 1024 * 1024
    max_upload_pages: int = 30
    llm_provider: str = "mock"
    llm_model: str = ""
    llm_api_key: str = ""
    ocr_engine: str = "tesseract"
    tesseract_langs: str = "eng+ara"
    tts_enabled: bool = False
    elevenlabs_api_key: str = ""
    ruleset_path: str = "app/rules/config.yaml"
    processing_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    processing_output_tokens_per_call: int = Field(default=1600, gt=0, le=8000)
    processing_total_output_tokens: int = Field(default=3200, gt=0, le=16000)
    processing_min_ocr_confidence: float = Field(default=75.0, gt=0, le=100)
    processing_heartbeat_seconds: float = Field(default=10.0, gt=0, le=60)
    processing_stale_after_seconds: int = Field(default=180, gt=0, le=3600)
    processing_queue_grace_seconds: int = Field(default=30, gt=0, le=600)
    log_level: str = "INFO"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
