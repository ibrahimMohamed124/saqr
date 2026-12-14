"""Bounded upload reads, content validation and canonical page generation."""

from __future__ import annotations

import math
import unicodedata
import warnings
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium  # type: ignore[import-untyped]
from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from app.core.errors import (
    PDF_PAGE_LIMIT_EXCEEDED,
    UPLOAD_INVALID_CONTENT,
    UPLOAD_TOO_LARGE,
    UPLOAD_TYPE_NOT_ALLOWED,
    ApiError,
)
from app.services.private_storage import PrivateFileStorage

CHUNK_BYTES = 1024 * 1024
PDF_RENDER_SCALE = 2.0  # 144 DPI from PDF points; fixed for stable OCR/viewer geometry.
MAX_CANONICAL_PIXELS = 20_000_000
MIME_SUFFIX = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


@dataclass(slots=True)
class StagedPage:
    page_index: int
    width_px: int
    height_px: int
    mime_type: str
    file_key: str
    staged_path: Path


@dataclass(slots=True)
class PreparedInvoiceUpload:
    filename: str
    mime_type: str
    size_bytes: int
    pages: list[StagedPage]


@dataclass(slots=True)
class PreparedCheckRecordUpload:
    filename: str
    mime_type: str
    size_bytes: int
    page_count: int
    file_key: str
    staged_path: Path


def safe_display_filename(filename: str | None) -> str:
    """Keep a bounded display name, never a path or a storage key."""
    raw = (filename or "invoice").replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in raw if unicodedata.category(ch) != "Cc").strip()
    return cleaned[:255] or "invoice"


def detect_mime(prefix: bytes) -> str:
    # Recognize raster formats from their leading magic bytes first. Metadata
    # segments may legally contain strings such as "%PDF-" without being PDFs.
    if prefix.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(prefix) >= 12 and prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        return "image/webp"
    # PDF readers accept a header within the first 1024 bytes, not only at byte zero.
    if b"%PDF-" in prefix[:1024]:
        return "application/pdf"
    raise ApiError(UPLOAD_TYPE_NOT_ALLOWED, "Upload a supported PDF, JPEG, PNG or WebP file.", 415)


def _check_declared_mime(declared: str | None, actual: str) -> None:
    value = (declared or "").split(";", maxsplit=1)[0].strip().lower()
    if value and value not in {actual, "application/octet-stream"}:
        raise ApiError(
            UPLOAD_INVALID_CONTENT,
            "The file content does not match its declared media type.",
            422,
        )


async def _stage_upload(
    upload: UploadFile, storage: PrivateFileStorage, max_bytes: int
) -> tuple[Path, int, str]:
    staged = storage.new_stage_path()
    total = 0
    prefix = bytearray()
    try:
        with staged.open("wb") as output:
            while chunk := await upload.read(CHUNK_BYTES):
                total += len(chunk)
                if total > max_bytes:
                    raise ApiError(
                        UPLOAD_TOO_LARGE,
                        "The uploaded file exceeds the per-file size limit.",
                        413,
                    )
                if len(prefix) < 1024:
                    prefix.extend(chunk[: 1024 - len(prefix)])
                output.write(chunk)
            output.flush()
        if total == 0:
            raise ApiError(UPLOAD_INVALID_CONTENT, "The uploaded file is empty.", 422)
        actual_mime = detect_mime(bytes(prefix))
        _check_declared_mime(upload.content_type, actual_mime)
        return staged, total, actual_mime
    except Exception:
        storage.remove_stage(staged)
        raise


def _check_dimensions(width: float, height: float) -> tuple[int, int]:
    if not math.isfinite(width) or not math.isfinite(height) or width <= 0 or height <= 0:
        raise ApiError(UPLOAD_INVALID_CONTENT, "The document page dimensions are invalid.", 422)
    pixel_width, pixel_height = math.ceil(width), math.ceil(height)
    if pixel_width * pixel_height > MAX_CANONICAL_PIXELS:
        raise ApiError(
            UPLOAD_INVALID_CONTENT,
            "The document page dimensions are not supported.",
            422,
        )
    return pixel_width, pixel_height


def _save_canonical_image(
    image: Image.Image, storage: PrivateFileStorage, page_index: int
) -> StagedPage:
    width, height = _check_dimensions(*image.size)

    # Flatten transparency on white so visual content remains legible and deterministic.
    rgba: Image.Image | None = None
    if "A" in image.getbands():
        rgba = image.convert("RGBA")
        canonical = Image.new("RGB", rgba.size, "white")
        try:
            canonical.paste(rgba, mask=rgba.getchannel("A"))
        finally:
            rgba.close()
    else:
        canonical = image.convert("RGB")

    staged = storage.new_stage_path(".png")
    try:
        canonical.save(staged, format="PNG", optimize=False)
    except Exception:
        storage.remove_stage(staged)
        raise
    finally:
        canonical.close()
    key = storage.new_key(".png")
    return StagedPage(page_index, width, height, "image/png", key, staged)


def _canonicalize_raster(source: Path, storage: PrivateFileStorage) -> list[StagedPage]:
    pages: list[StagedPage] = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source) as image:
                detected_format = (image.format or "").upper()
                if detected_format not in {"JPEG", "PNG", "WEBP"}:
                    raise ApiError(
                        UPLOAD_TYPE_NOT_ALLOWED,
                        "Upload a supported image or PDF file.",
                        415,
                    )
                if getattr(image, "n_frames", 1) != 1:
                    raise ApiError(
                        UPLOAD_INVALID_CONTENT,
                        "Animated images are not supported as invoice pages.",
                        422,
                    )
                _check_dimensions(*image.size)
                image.verify()
            with Image.open(source) as image:
                if getattr(image, "n_frames", 1) != 1:
                    raise ApiError(
                        UPLOAD_INVALID_CONTENT,
                        "Animated images are not supported as invoice pages.",
                        422,
                    )
                _check_dimensions(*image.size)
                oriented = ImageOps.exif_transpose(image)
                try:
                    pages.append(_save_canonical_image(oriented, storage, 0))
                finally:
                    if oriented is not image:
                        oriented.close()
    except ApiError:
        for item in pages:
            storage.remove_stage(item.staged_path)
        raise
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombError,
        ValueError,
        Warning,
    ) as exc:
        for item in pages:
            storage.remove_stage(item.staged_path)
        raise ApiError(
            UPLOAD_INVALID_CONTENT,
            "The uploaded image is corrupt or cannot be decoded.",
            422,
        ) from exc
    return pages


def _canonicalize_pdf(
    source: Path, storage: PrivateFileStorage, max_pages: int
) -> list[StagedPage]:
    pages: list[StagedPage] = []
    document: pdfium.PdfDocument | None = None
    try:
        document = pdfium.PdfDocument(str(source))
        page_count = len(document)
        if page_count < 1:
            raise ApiError(UPLOAD_INVALID_CONTENT, "The PDF contains no pages.", 422)
        if page_count > max_pages:
            raise ApiError(
                PDF_PAGE_LIMIT_EXCEEDED,
                "The PDF exceeds the configured page limit.",
                422,
            )
        for index in range(page_count):
            page = document[index]
            bitmap = None
            try:
                # Reject absurd page dimensions before asking PDFium to allocate a bitmap.
                point_width, point_height = page.get_size()
                _check_dimensions(point_width * PDF_RENDER_SCALE, point_height * PDF_RENDER_SCALE)
                bitmap = page.render(scale=PDF_RENDER_SCALE)
                image = bitmap.to_pil()
                try:
                    pages.append(_save_canonical_image(image, storage, index))
                finally:
                    image.close()
            finally:
                if bitmap is not None:
                    bitmap.close()
                page.close()
    except ApiError:
        for item in pages:
            storage.remove_stage(item.staged_path)
        raise
    except Exception as exc:
        for item in pages:
            storage.remove_stage(item.staged_path)
        raise ApiError(
            UPLOAD_INVALID_CONTENT,
            "The uploaded PDF is corrupt, encrypted or cannot be rendered.",
            422,
        ) from exc
    finally:
        if document is not None:
            document.close()
    return pages


def _count_pdf_pages(source: Path, max_pages: int) -> int:
    """Validate every supporting-PDF page can render within the page resource ceiling."""
    document: pdfium.PdfDocument | None = None
    try:
        document = pdfium.PdfDocument(str(source))
        count = len(document)
        if count < 1:
            raise ApiError(UPLOAD_INVALID_CONTENT, "The PDF contains no pages.", 422)
        if count > max_pages:
            raise ApiError(
                PDF_PAGE_LIMIT_EXCEEDED,
                "The PDF exceeds the configured page limit.",
                422,
            )
        for index in range(count):
            page = document[index]
            bitmap = None
            try:
                point_width, point_height = page.get_size()
                _check_dimensions(
                    point_width * PDF_RENDER_SCALE, point_height * PDF_RENDER_SCALE
                )
                bitmap = page.render(scale=PDF_RENDER_SCALE)
            finally:
                if bitmap is not None:
                    bitmap.close()
                page.close()
        return count
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError(
            UPLOAD_INVALID_CONTENT,
            "The uploaded PDF is corrupt, encrypted or contains an invalid page.",
            422,
        ) from exc
    finally:
        if document is not None:
            document.close()


async def prepare_invoice_upload(
    upload: UploadFile,
    storage: PrivateFileStorage,
    *,
    max_bytes: int,
    max_pages: int,
) -> PreparedInvoiceUpload:
    source, size_bytes, mime_type = await _stage_upload(upload, storage, max_bytes)
    pages: list[StagedPage] = []
    try:
        if mime_type == "application/pdf":
            pages = await run_in_threadpool(_canonicalize_pdf, source, storage, max_pages)
        else:
            pages = await run_in_threadpool(_canonicalize_raster, source, storage)
        return PreparedInvoiceUpload(
            safe_display_filename(upload.filename), mime_type, size_bytes, pages
        )
    except Exception:
        for page in pages:
            storage.remove_stage(page.staged_path)
        raise
    finally:
        storage.remove_stage(source)


async def prepare_check_record_upload(
    upload: UploadFile,
    storage: PrivateFileStorage,
    *,
    max_bytes: int,
    max_pages: int,
) -> PreparedCheckRecordUpload:
    source, size_bytes, mime_type = await _stage_upload(upload, storage, max_bytes)
    try:
        if mime_type == "application/pdf":
            page_count = await run_in_threadpool(_count_pdf_pages, source, max_pages)
        else:
            # Decode the image as well as checking its magic bytes; the CheckRecord keeps
            # the original private file, while the temporary canonical image is discarded.
            validation_pages = await run_in_threadpool(_canonicalize_raster, source, storage)
            for page in validation_pages:
                storage.remove_stage(page.staged_path)
            page_count = 1
        key = storage.new_key(MIME_SUFFIX[mime_type])
        return PreparedCheckRecordUpload(
            safe_display_filename(upload.filename), mime_type, size_bytes, page_count, key, source
        )
    except Exception:
        storage.remove_stage(source)
        raise
