"""Bounded, non-persistent local camera OCR preview."""

import asyncio
from io import BytesIO
from typing import Annotated

from fastapi import APIRouter, File, UploadFile
from PIL import Image
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.errors import ApiError
from app.integrations.llm_provider import VisionPage
from app.integrations.ocr_tesseract import OCRError, TesseractOCR
from app.services.scan_preview import Preview, inspect_frame

router = APIRouter(tags=["scan preview"])
_MAX_BYTES = 1_500_000
_MAX_PIXELS = 2_000_000
_slot = asyncio.Lock()


def _page(data: bytes) -> VisionPage:
    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            if (
                image.format != "JPEG" or width * height > _MAX_PIXELS
                or min(width, height) < 1 or image.getexif().get(274, 1) != 1
            ):
                raise ValueError("Invalid preview frame")
            image.load()
        return VisionPage(0, "image/jpeg", data, width, height)
    except Exception:
        raise ApiError("UPLOAD_INVALID_CONTENT", "Invalid JPEG preview frame.", 422) from None


@router.post(
    "/scan-preview",
    response_model=Preview,
    max_body_size=_MAX_BYTES + 16384,
    form_limits={"max_files": 1, "max_fields": 0, "max_part_size": 1024},
)
async def scan_preview(frame: Annotated[UploadFile, File()]) -> Preview:
    """One bounded OCR attempt; no model, storage, database or final findings."""
    settings = get_settings()
    if settings.app_env.strip().lower() not in {"development", "test"}:
        raise ApiError("PREVIEW_UNAVAILABLE", "Live preview is unavailable.", 503)
    try:
        if frame.content_type != "image/jpeg":
            raise ApiError("UPLOAD_TYPE_NOT_ALLOWED", "JPEG required.", 415)
        if _slot.locked():
            raise ApiError("PREVIEW_BUSY", "Preview is busy.", 429)
        async with _slot:
            data = await frame.read(_MAX_BYTES + 1)
            if len(data) > _MAX_BYTES:
                raise ApiError("UPLOAD_TOO_LARGE", "Preview frame too large.", 413)
            page = await run_in_threadpool(_page, data)
            try:
                observed = await TesseractOCR(settings.tesseract_langs).read(
                    page, timeout_seconds=5.0,
                )
            except (OCRError, ValueError):
                raise ApiError("PREVIEW_UNAVAILABLE", "Live OCR unavailable.", 503) from None
            return inspect_frame(observed)
    finally:
        await frame.close()
