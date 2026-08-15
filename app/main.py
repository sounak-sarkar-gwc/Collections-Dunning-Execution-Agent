"""
FastAPI application entrypoint for the AG-006 Collections & Dunning
Execution agent.

Startup seeds the in-memory store by running the LangGraph pipeline once
over the bundled AR aging feed, so `GET /api/v1/collections/accounts` has
data immediately without a manual POST /run first.
"""
from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import ConfigError, get_settings
from app.exceptions import (
    AG006Error,
    DataValidationError,
    InvalidActionStateError,
    PipelineExecutionError,
    RecordNotFoundError,
)
from app.graph.build_graph import run_pipeline
from app.models.schemas import ErrorResponse
from app.routers import collections, health
from app.storage.store import dunning_store

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("ag006.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    try:
        result = run_pipeline(settings, use_llm_narration=settings.groq_enabled)
        dunning_store.bulk_upsert(result.records)
        logger.info(
            "Startup seed run complete: %d accounts (%d final escalations, "
            "DSO=%.1fd, collection_rate=%.1f%%), llm_narration_used=%s fallback_count=%d",
            result.summary.accounts_processed,
            result.summary.final_escalation_count,
            result.summary.current_dso_days,
            result.summary.collection_rate_pct,
            result.summary.llm_narration_used,
            result.summary.llm_fallback_count,
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "Startup seed run failed; API will start with an empty store. "
            "POST /api/v1/collections/run to retry manually."
        )
    yield


def create_app() -> FastAPI:
    try:
        settings = get_settings()
    except ConfigError as exc:
        raise SystemExit(f"Invalid AG-006 configuration: {exc}") from exc

    app = FastAPI(
        title="RevGuard AG-006 — Collections & Dunning Execution Agent",
        description=(
            "Reads the AR aging report, determines the dunning stage from days "
            "overdue, computes a numeric risk score (deterministic, no LLM), and "
            "escalates unresolved final-stage accounts to an AR rep for a human "
            "collections decision. A Groq-backed LangGraph node -- guardrailed "
            "against fabricated numbers/dates -- writes only the staged "
            "communication text."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        request_id = str(uuid.uuid4())
        start = time.perf_counter()
        request.state.request_id = request_id
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error while processing request %s", request_id)
            raise
        duration_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "%s %s -> %d (%.1f ms) [%s]",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            request_id,
        )
        return response

    def _err(request: Request, status_code: int, error: str, detail: str) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        payload = ErrorResponse(error=error, detail=detail, request_id=request_id)
        return JSONResponse(status_code=status_code, content=payload.model_dump())

    @app.exception_handler(DataValidationError)
    async def handle_data_validation_error(request: Request, exc: DataValidationError):
        return _err(request, 400, "data_validation_error", str(exc))

    @app.exception_handler(RecordNotFoundError)
    async def handle_not_found(request: Request, exc: RecordNotFoundError):
        return _err(request, 404, "record_not_found", str(exc))

    @app.exception_handler(InvalidActionStateError)
    async def handle_invalid_action(request: Request, exc: InvalidActionStateError):
        return _err(request, 409, "invalid_action_state", str(exc))

    @app.exception_handler(PipelineExecutionError)
    async def handle_pipeline_error(request: Request, exc: PipelineExecutionError):
        return _err(request, 502, "pipeline_execution_error", str(exc))

    @app.exception_handler(AG006Error)
    async def handle_generic_ag006_error(request: Request, exc: AG006Error):
        return _err(request, 400, "ag006_error", str(exc))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        return _err(request, 422, "request_validation_error", str(exc.errors()))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        request_id = getattr(request.state, "request_id", "unknown")
        logger.exception("Unhandled exception for request_id=%s", request_id)
        return _err(
            request,
            500,
            "internal_server_error",
            "An unexpected error occurred. It has been logged for investigation.",
        )

    app.include_router(health.router)
    app.include_router(collections.router)

    return app


app = create_app()
