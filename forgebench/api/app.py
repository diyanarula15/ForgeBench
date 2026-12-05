"""FastAPI application factory, error handling, and /v1 routes."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Header, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from forgebench.config import AccessScope, Settings
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.service import ApplicationService


def create_app(
    *,
    service: ApplicationService | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    svc = service or ApplicationService(settings=settings)
    app = FastAPI(title="ForgeBench Control Plane", version="0.1.0")
    app.state.service = svc

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8000"],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-ForgeBench-Operator-Token"],
    )

    @app.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-Id"] = req_id
        return response

    @app.exception_handler(ForgeBenchError)
    async def handle_domain_error(request: Request, exc: ForgeBenchError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", str(uuid.uuid4()))
        return JSONResponse(status_code=exc.status_code, content=exc.to_response_body(req_id))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", str(uuid.uuid4()))
        err = ForgeBenchError(
            ErrorCode.INTERNAL_ERROR,
            "Unexpected server error",
            status_code=500,
            safe_details={"error_type": type(exc).__name__},
        )
        return JSONResponse(status_code=500, content=err.to_response_body(req_id))

    def resolve_scope(
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> AccessScope:
        return svc.settings.resolve_scope(x_forgebench_operator_token)

    @app.get("/v1/health")
    def get_health() -> dict[str, object]:
        return svc.health().model_dump(mode="json")

    @app.get("/v1/policies")
    def get_policies() -> dict[str, object]:
        return {"items": svc.list_policies()}

    @app.get("/v1/artifacts/{sha256}")
    def get_artifact(
        sha256: str,
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> Response:
        scope = resolve_scope(x_forgebench_operator_token)
        meta, raw = svc.get_artifact(sha256, scope=scope)
        media_type = str(meta.get("media_type", "application/octet-stream"))
        return Response(content=raw, media_type=media_type)

    return app
