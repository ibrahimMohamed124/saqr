from fastapi import APIRouter

from app.api.v1.batches import router as batches_router
from app.api.v1.clients import router as clients_router
from app.api.v1.invoices import router as invoices_router
from app.api.v1.reports import router as reports_router
from app.api.v1.scan_preview import router as scan_preview_router
from app.core.config import get_settings
from app.integrations.openai_compatible import describe_configuration

router = APIRouter()


@router.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "saqr-api"}


@router.get("/health/llm", tags=["health"])
async def llm_configuration() -> dict[str, object]:
    """Secret-free provider configuration summary; makes no outbound provider call."""
    settings = get_settings()
    return {
        **describe_configuration(
            settings.llm_provider, settings.llm_model, settings.llm_base_url, settings.llm_api_key
        ),
        "investigator_enabled": settings.investigator_enabled,
    }


router.include_router(batches_router, prefix="/batches")
router.include_router(invoices_router, prefix="/invoices")

router.include_router(clients_router, prefix="/clients")

router.include_router(reports_router)

router.include_router(scan_preview_router)
