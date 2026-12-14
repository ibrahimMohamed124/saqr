"""Offline tests for upload content validation and canonical private page preparation."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import anyio
import pytest
from PIL import Image
from starlette.datastructures import Headers, UploadFile

from app.core.errors import ApiError
from app.services.private_storage import PrivateFileStorage
from app.services.upload_files import (
    detect_mime,
    prepare_check_record_upload,
    prepare_invoice_upload,
)


def image_bytes(*, image_format: str = "PNG", size: tuple[int, int] = (120, 80)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, "white").save(buffer, format=image_format)
    return buffer.getvalue()


def pdf_bytes(page_count: int = 1) -> bytes:
    images = [Image.new("RGB", (100 + index, 80), "white") for index in range(page_count)]
    buffer = BytesIO()
    images[0].save(buffer, format="PDF", save_all=True, append_images=images[1:], resolution=72)
    for image in images:
        image.close()
    return buffer.getvalue()


def upload(data: bytes, filename: str, content_type: str) -> UploadFile:
    return UploadFile(
        filename=filename,
        file=BytesIO(data),
        headers=Headers({"content-type": content_type}),
    )


def run(coro):  # type: ignore[no-untyped-def]
    async def invoke():
        return await coro

    return anyio.run(invoke)


def test_detect_mime_uses_signatures_not_names() -> None:
    assert detect_mime(b"%PDF-1.7") == "application/pdf"
    assert detect_mime(b"\xef\xbb\xbf\n%PDF-1.7") == "application/pdf"
    assert detect_mime(b"\xff\xd8\xff\xe0") == "image/jpeg"
    assert detect_mime(b"\x89PNG\r\n\x1a\nrest") == "image/png"
    assert detect_mime(b"RIFF0000WEBP") == "image/webp"
    with pytest.raises(ApiError) as error:
        detect_mime(b"MZ executable")
    assert error.value.code == "UPLOAD_TYPE_NOT_ALLOWED"
    assert error.value.status_code == 415


def test_jpeg_metadata_with_pdf_marker_remains_a_jpeg(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    jpeg = image_bytes(image_format="JPEG")
    comment = b"Camera metadata contains %PDF-1.7 but this remains a JPEG."
    # JPEG COM segments include their two-byte length, then arbitrary comment bytes.
    metadata_segment = b"\\xff\\xfe" + (len(comment) + 2).to_bytes(2, "big") + comment
    data = jpeg[:2] + metadata_segment + jpeg[2:]

    assert b"%PDF-" in data[:1024]
    with Image.open(BytesIO(data)) as decoded:
        assert decoded.format == "JPEG"
    assert detect_mime(data[:1024]) == "image/jpeg"

    prepared = run(
        prepare_invoice_upload(
            upload(data, "metadata.jpg", "image/jpeg"),
            storage,
            max_bytes=1024 * 1024,
            max_pages=30,
        )
    )
    try:
        assert prepared.mime_type == "image/jpeg"
        assert len(prepared.pages) == 1
        with Image.open(prepared.pages[0].staged_path) as canonical:
            assert canonical.format == "PNG"
    finally:
        for page in prepared.pages:
            storage.remove_stage(page.staged_path)


def test_prepare_image_creates_one_canonical_png_page(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    prepared = run(
        prepare_invoice_upload(
            upload(image_bytes(), "../../invoice.png", "image/png"),
            storage,
            max_bytes=1024 * 1024,
            max_pages=30,
        )
    )
    try:
        assert prepared.filename == "invoice.png"
        assert prepared.mime_type == "image/png"
        assert prepared.size_bytes > 0
        assert len(prepared.pages) == 1
        page = prepared.pages[0]
        assert (page.page_index, page.width_px, page.height_px) == (0, 120, 80)
        assert page.mime_type == "image/png"
        assert page.file_key.endswith(".png")
        assert page.staged_path.parent == storage.staging
        with Image.open(page.staged_path) as canonical:
            assert canonical.format == "PNG"
            assert canonical.size == (120, 80)
    finally:
        for page in prepared.pages:
            storage.remove_stage(page.staged_path)


def test_prepare_pdf_creates_one_invoice_with_ordered_pages(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    prepared = run(
        prepare_invoice_upload(
            upload(pdf_bytes(3), "invoice.pdf", "application/pdf"),
            storage,
            max_bytes=1024 * 1024,
            max_pages=3,
        )
    )
    try:
        assert prepared.mime_type == "application/pdf"
        assert len(prepared.pages) == 3
        assert [page.page_index for page in prepared.pages] == [0, 1, 2]
        assert all(page.width_px > 0 and page.height_px > 0 for page in prepared.pages)
        assert all(page.mime_type == "image/png" for page in prepared.pages)
    finally:
        for page in prepared.pages:
            storage.remove_stage(page.staged_path)


def test_upload_size_is_bounded(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    with pytest.raises(ApiError) as error:
        run(
            prepare_invoice_upload(
                upload(image_bytes(), "invoice.png", "image/png"),
                storage,
                max_bytes=10,
                max_pages=30,
            )
        )
    assert error.value.code == "UPLOAD_TOO_LARGE"
    assert error.value.status_code == 413


def test_mime_mismatch_and_corrupt_image_are_rejected(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    with pytest.raises(ApiError) as mismatch:
        run(
            prepare_invoice_upload(
                upload(image_bytes(), "invoice.jpg", "image/jpeg"),
                storage,
                max_bytes=1024 * 1024,
                max_pages=30,
            )
        )
    assert mismatch.value.code == "UPLOAD_INVALID_CONTENT"

    corrupt = b"\x89PNG\r\n\x1a\nnot-a-real-png"
    with pytest.raises(ApiError) as invalid:
        run(
            prepare_invoice_upload(
                upload(corrupt, "invoice.png", "image/png"),
                storage,
                max_bytes=1024 * 1024,
                max_pages=30,
            )
        )
    assert invalid.value.code == "UPLOAD_INVALID_CONTENT"


def test_animated_webp_is_rejected_instead_of_silently_dropping_frames(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    first = Image.new("RGB", (10, 10), "white")
    second = Image.new("RGB", (10, 10), "black")
    buffer = BytesIO()
    first.save(buffer, format="WEBP", save_all=True, append_images=[second], duration=100, loop=0)
    first.close()
    second.close()

    with pytest.raises(ApiError) as error:
        run(
            prepare_invoice_upload(
                upload(buffer.getvalue(), "animated.webp", "image/webp"),
                storage,
                max_bytes=1024 * 1024,
                max_pages=30,
            )
        )
    assert error.value.code == "UPLOAD_INVALID_CONTENT"


def test_pdf_page_limit_is_enforced(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    with pytest.raises(ApiError) as error:
        run(
            prepare_invoice_upload(
                upload(pdf_bytes(2), "invoice.pdf", "application/pdf"),
                storage,
                max_bytes=1024 * 1024,
                max_pages=1,
            )
        )
    assert error.value.code == "PDF_PAGE_LIMIT_EXCEEDED"
    assert error.value.status_code == 422


def test_check_record_keeps_original_private_document_and_page_count(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    prepared = run(
        prepare_check_record_upload(
            upload(pdf_bytes(2), "support.pdf", "application/pdf"),
            storage,
            max_bytes=1024 * 1024,
            max_pages=30,
        )
    )
    try:
        assert prepared.filename == "support.pdf"
        assert prepared.mime_type == "application/pdf"
        assert prepared.page_count == 2
        assert prepared.file_key.endswith(".pdf")
        assert prepared.staged_path.exists()
    finally:
        storage.remove_stage(prepared.staged_path)


def test_safe_display_filename_removes_control_characters_and_path_components() -> None:
    from app.services.upload_files import safe_display_filename

    assert safe_display_filename("../../report\n\x00.pdf") == "report.pdf"


def test_private_storage_rejects_user_controlled_path_keys(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    for key in ("../invoice.png", "/tmp/invoice.png", "x.png", "a" * 32 + ".exe"):
        with pytest.raises(ValueError):
            storage.path_for_key(key)


def test_private_storage_refuses_public_web_root(tmp_path: Path) -> None:
    from app.services.private_storage import PrivateFileStorage

    public_uploads = Path(__file__).resolve().parents[2] / "web" / "public" / "uploads"
    with pytest.raises(ValueError, match="public web root"):
        PrivateFileStorage(public_uploads)


def test_raster_exif_orientation_is_applied_before_page_dimensions(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    source = Image.new("RGB", (40, 20), "white")
    exif = source.getexif()
    exif[274] = 6  # Rotate 90 degrees clockwise for display.
    buffer = BytesIO()
    source.save(buffer, format="JPEG", exif=exif)
    source.close()

    prepared = run(
        prepare_invoice_upload(
            upload(buffer.getvalue(), "rotated.jpg", "image/jpeg"),
            storage,
            max_bytes=1024 * 1024,
            max_pages=30,
        )
    )
    try:
        page = prepared.pages[0]
        assert (page.width_px, page.height_px) == (20, 40)
        with Image.open(page.staged_path) as canonical:
            assert canonical.size == (20, 40)
    finally:
        for page in prepared.pages:
            storage.remove_stage(page.staged_path)


def test_empty_upload_is_rejected_and_staging_file_is_removed(tmp_path: Path) -> None:
    storage = PrivateFileStorage(tmp_path)
    with pytest.raises(ApiError) as error:
        run(
            prepare_invoice_upload(
                upload(b"", "empty.pdf", "application/pdf"),
                storage,
                max_bytes=1024 * 1024,
                max_pages=30,
            )
        )
    assert error.value.code == "UPLOAD_INVALID_CONTENT"
    assert not list(storage.staging.iterdir())
