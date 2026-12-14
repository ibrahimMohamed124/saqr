from functools import lru_cache
from typing import ClassVar

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    web_origin: str = "http://localhost:3000"
    database_url: str = "postgresql+psycopg://saqr:saqr_local_dev_only@localhost:5433/saqr"
    upload_dir: str = "./data/uploads"
    # Deployment-invariant upload contract; change only through a versioned cross-stack update.
    max_batch_invoices: ClassVar[int] = 20
    max_upload_bytes: ClassVar[int] = 20 * 1024 * 1024
    max_upload_pages: ClassVar[int] = 30
    llm_provider: str = "mock"
    llm_model: str = ""
    llm_api_key: str = ""
    # Base URL of an OpenAI-compatible inference server (vLLM, TGI, Ollama, llama.cpp ...)
    # serving open-weight Hugging Face models. Used only when LLM_PROVIDER=openai_compatible.
    llm_base_url: str = ""
    investigator_enabled: bool = False
    investigator_timeout_seconds: float = Field(default=45.0, gt=0, le=300)
    investigator_max_model_calls: int = Field(default=3, ge=1, le=6)
    investigator_max_tool_calls: int = Field(default=2, ge=0, le=5)
    investigator_output_tokens_per_call: int = Field(default=600, gt=0, le=4000)
    investigator_max_input_tokens: int = Field(default=12000, gt=0, le=64000)
    investigator_max_concurrency: int = Field(default=2, ge=1, le=8)
    # Extra full runs after a transient provider failure (timeout/unavailable only).
    investigator_max_retries: int = Field(default=1, ge=0, le=3)
    processing_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    processing_output_tokens_per_call: int = Field(default=1600, gt=0, le=8000)
    processing_total_output_tokens: int = Field(default=3200, gt=0, le=16000)
    processing_min_ocr_confidence: int = Field(default=75, ge=0, le=100)
    processing_heartbeat_seconds: float = Field(default=10.0, gt=0, le=120)
    processing_stale_after_seconds: float = Field(default=180.0, gt=0, le=3600)
    processing_queue_grace_seconds: float = Field(default=0.0, ge=0, le=600)
    processing_max_concurrency: int = Field(default=2, ge=1, le=8)
    processing_dispatch_interval_seconds: float = Field(default=2.0, gt=0, le=60)
    ocr_engine: str = "tesseract"
    tesseract_langs: str = "eng+ara"
    tts_enabled: bool = False
    elevenlabs_api_key: str = ""
    ruleset_path: str = "app/rules/config.yaml"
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
