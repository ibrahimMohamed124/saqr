from app.core.config import Settings


def test_upload_limits_are_fixed_and_ignore_environment_overrides(monkeypatch) -> None:
    monkeypatch.setenv("MAX_BATCH_INVOICES", "7")
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "1048576")
    monkeypatch.setenv("MAX_UPLOAD_PAGES", "5")

    settings = Settings(_env_file=None)

    assert settings.max_batch_invoices == 20
    assert settings.max_upload_bytes == 20 * 1024 * 1024
    assert settings.max_upload_pages == 30
    assert not {
        "max_batch_invoices",
        "max_upload_bytes",
        "max_upload_pages",
    }.intersection(Settings.model_fields)
