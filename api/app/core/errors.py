"""Stable public API errors. Internal exception details never cross the API boundary."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class ApiError(Exception):
    code: str
    message: str
    status_code: int

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


REQUEST_VALIDATION_FAILED = "REQUEST_VALIDATION_FAILED"
UPLOAD_TYPE_NOT_ALLOWED = "UPLOAD_TYPE_NOT_ALLOWED"
UPLOAD_INVALID_CONTENT = "UPLOAD_INVALID_CONTENT"
UPLOAD_TOO_LARGE = "UPLOAD_TOO_LARGE"
PDF_PAGE_LIMIT_EXCEEDED = "PDF_PAGE_LIMIT_EXCEEDED"
BATCH_LIMIT_REACHED = "BATCH_LIMIT_REACHED"
RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
INTERNAL_ERROR = "INTERNAL_ERROR"

DEMO_BATCH_NOT_EMPTY = "DEMO_BATCH_NOT_EMPTY"
INVOICE_NOT_RETRYABLE = "INVOICE_NOT_RETRYABLE"
