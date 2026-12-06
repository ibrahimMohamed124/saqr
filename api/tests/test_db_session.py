from pathlib import Path

import yaml
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import MAX_OVERFLOW, POOL_SIZE, create_db_engine


def test_engine_uses_postgres_url_finite_pool_and_pre_ping() -> None:
    engine = create_db_engine(get_settings().database_url)
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
        assert engine.pool.size() == POOL_SIZE  # type: ignore[attr-defined]
        assert engine.pool._max_overflow == MAX_OVERFLOW  # type: ignore[attr-defined]
        assert engine.pool._pre_ping is True  # type: ignore[attr-defined]
    finally:
        engine.dispose()


def test_default_database_url_is_not_sqlite() -> None:
    assert get_settings().database_url.startswith("postgresql+psycopg://")


def test_database_defaults_match_compose_host_port() -> None:
    root = Path(__file__).resolve().parents[2]
    default_url = Settings.model_fields["database_url"].default
    assert isinstance(default_url, str)

    example_url = next(
        line.partition("=")[2]
        for line in (root / "api/.env.example").read_text().splitlines()
        if line.startswith("DATABASE_URL=")
    )
    compose = yaml.safe_load((root / "compose.yaml").read_text())
    ports = compose["services"]["db"]["ports"]

    assert default_url == example_url
    assert make_url(default_url).port == 5433
    assert "127.0.0.1:5433:5432" in ports


def test_alembic_target_metadata_is_populated_after_models_import() -> None:
    import app.models  # noqa: F401

    assert len(Base.metadata.tables) == 14
