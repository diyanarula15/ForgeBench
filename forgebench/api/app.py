"""FastAPI application factory, error handling, and /v1 routes."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from forgebench.config import AccessScope, Settings
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import IsolationMode
from forgebench.service import ApplicationService


class ImportRepositoryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    commit: str | None = None
    isolation_mode: IsolationMode | None = None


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

    def resolve_scope(token: str | None) -> AccessScope:
        return svc.settings.resolve_scope(token)

    @app.get("/v1/health")
    def get_health() -> dict[str, object]:
        return svc.health().model_dump(mode="json")

    @app.get("/v1/policies")
    def get_policies() -> dict[str, object]:
        return {"items": svc.list_policies()}

    @app.post("/v1/repositories", status_code=202)
    def post_repository(
        body: ImportRepositoryBody,
        idempotency_key: str | None = Header(default=None),
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> JSONResponse:
        scope = resolve_scope(x_forgebench_operator_token)
        payload = body.model_dump(mode="json")
        if idempotency_key:
            cached = svc.idempotency.lookup(
                scope="post_repositories", key=idempotency_key, payload=payload
            )
            if cached is not None:
                return JSONResponse(status_code=cached[0], content=cached[1])

        result = svc.import_repository(
            body.source,
            commit=body.commit,
            allow_local_paths=(scope == AccessScope.OPERATOR),
            isolation_mode=body.isolation_mode,
        )
        repo_data = result["repository"]
        assert isinstance(repo_data, dict)
        response_body: dict[str, object] = {
            "job_id": str(uuid.uuid4()),
            "status_url": f"/v1/repositories/{repo_data['id']}",
            **result,
        }
        if idempotency_key:
            svc.idempotency.save(
                scope="post_repositories",
                key=idempotency_key,
                payload=payload,
                status_code=202,
                response=response_body,
            )
        return JSONResponse(status_code=202, content=response_body)

    @app.get("/v1/repositories")
    def list_repositories(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, object]:
        items = [
            r.model_dump(mode="json") for r in svc.list_repositories(limit=limit, offset=offset)
        ]
        return {"items": items, "limit": limit, "offset": offset}

    @app.get("/v1/repositories/{repo_id}")
    def get_repository(repo_id: str) -> dict[str, object]:
        return svc.get_repository(repo_id)

    @app.get("/v1/repositories/{repo_id}/graph")
    def get_repository_graph(repo_id: str) -> dict[str, object]:
        return svc.get_repository_graph(repo_id).model_dump(mode="json")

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
