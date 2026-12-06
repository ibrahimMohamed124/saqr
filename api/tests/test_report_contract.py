"""Tests for the public report response contract without a database."""

import uuid
from types import SimpleNamespace

import pytest

from app.api.v1.reports import _read_report
from app.models.enums import ReportLanguage, ReportStatus
from app.schemas.client_report import ReportLocale


@pytest.mark.parametrize(
    ("language", "expected_locale"),
    [
        (ReportLanguage.EN, ReportLocale.EN),
        (ReportLanguage.AR, ReportLocale.AR),
    ],
)
def test_report_response_returns_persisted_source_fingerprint(
    language: ReportLanguage,
    expected_locale: ReportLocale,
) -> None:
    fingerprint = "a" * 64
    report = SimpleNamespace(
        id=uuid.uuid4(),
        batch_id=uuid.uuid4(),
        language=language,
        version=1,
        is_current=True,
        source_fingerprint=fingerprint,
        body="Synthetic report",
        status=ReportStatus.DRAFT,
    )
    batch = SimpleNamespace(client_id=uuid.uuid4(), demo_seed_version=None)
    source = SimpleNamespace(source_fingerprint=fingerprint)

    response = _read_report(report, batch, source)

    assert response.language is expected_locale
    assert response.source_fingerprint == fingerprint
    assert response.supplier_notes == []
