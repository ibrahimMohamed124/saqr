from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.router import router as v1_router
from app.core.config import settings
from app.core.errors import (
    AUTHORIZATION_NOT_CONFIGURED,
    INTERNAL_ERROR,
    REQUEST_VALIDATION_FAILED,
    UPLOAD_TOO_LARGE,
    ApiError,
)
from app.services.processing import queued_attempt_dispatcher

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    dispatcher = asyncio.create_task(
        queued_attempt_dispatcher(), name="saqr-queued-attempt-dispatcher"
    )
    try:
        yield
    finally:
        dispatcher.cancel()
        try:
            await dispatcher
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Saqr API",
    description="Invoice audit and supplier correction API",
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    path = request.url.path
    production_mode = settings.app_env.strip().lower() in {"prod", "production"}
    public_health_paths = {"/api/v1/health", "/api/v1/health/llm"}
    if production_mode and path.startswith("/api/v1/") and path not in public_health_paths:
        response = JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": AUTHORIZATION_NOT_CONFIGURED,
                    "message": (
                        "API data access is disabled until authentication and tenant "
                        "authorization are configured."
                    ),
                    "request_id": request_id,
                }
            },
        )
    else:
        response = await call_next(request)
    if (
        response.status_code == 413
        and request.headers.get("content-type", "").lower().startswith("multipart/form-data")
    ):
        # Starlette's body limiter sends a plain 413 response directly instead of
        # raising HTTPException, so normalize it at the outer request middleware.
        response = JSONResponse(
            status_code=413,
            content={
                "error": {
                    "code": UPLOAD_TOO_LARGE,
                    "message": "The request body exceeds the configured upload limit.",
                    "request_id": request_id,
                }
            },
        )
    response.headers["X-Request-ID"] = request_id
    return response


# Register CORS after the request middleware so Starlette places it outermost.
# It must answer preflight requests and decorate even the production 503 guard response.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.web_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "request_id": getattr(request.state, "request_id", ""),
            }
        },
    )


@app.exception_handler(StarletteHTTPException)
async def bounded_request_http_error_handler(
    request: Request, exc: StarletteHTTPException
) -> Response:
    """Normalize multipart parser and request-body limit errors."""
    content_type = request.headers.get("content-type", "").lower()
    if exc.status_code == 400 and content_type.startswith("multipart/form-data"):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": REQUEST_VALIDATION_FAILED,
                    "message": "The multipart upload exceeds the allowed file or field limits.",
                    "request_id": getattr(request.state, "request_id", ""),
                }
            },
        )
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    del exc  # Validation details may include user input; return only a stable generic message.
    request_id = getattr(request.state, "request_id", "")
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "REQUEST_VALIDATION_FAILED",
                "message": "The request did not match the API contract.",
                "request_id": request_id,
            }
        },
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    logger.error("Unhandled API exception request_id=%s type=%s", request_id, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": INTERNAL_ERROR,
                "message": "The request could not be completed.",
                "request_id": request_id,
            }
        },
    )


app.include_router(v1_router, prefix="/api/v1")
