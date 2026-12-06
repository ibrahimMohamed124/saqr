"""Static contract checks that need no database."""

import json
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from app.main import app

ROOT = Path(__file__).resolve().parents[1]


def test_alembic_has_a_single_linear_head() -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    script = ScriptDirectory.from_config(config)
    assert len(script.get_heads()) == 1
    assert [rev.revision for rev in script.walk_revisions()]  # history is readable


def test_openapi_builds_and_exposes_no_private_storage_fields() -> None:
    schema = app.openapi()
    assert "/api/v1/health/llm" in schema["paths"]
    text = json.dumps(schema)
    for forbidden in ("file_key", "storage_key", "file_path", "api_key", "llm_api_key"):
        assert forbidden not in text
