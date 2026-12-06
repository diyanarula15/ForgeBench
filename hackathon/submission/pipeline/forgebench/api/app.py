"""FastAPI application factory, error handling, SSE streaming, and full /v1 routes."""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Literal

from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from forgebench.config import AccessScope, Settings
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import IsolationMode, TaskCategory
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.service import ApplicationService


class ImportRepositoryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    commit: str | None = None
    isolation_mode: IsolationMode | None = None


class CreateRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: str
    count: int = Field(default=6, ge=1, le=50)
    categories: list[TaskCategory] = Field(default_factory=list)
    seed: int = 42
    max_tokens: int = Field(default=250_000, ge=500)
    max_cost_usd: float = Field(default=10.0, ge=0.0)
    replay_runs: int | None = Field(default=None, ge=1, le=20)
    concurrency: int = Field(default=1, ge=1, le=8)
    run_async: bool = False


class CreateWaiverBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3)
    owner: str = Field(min_length=1)
    evidence_hash: str | None = None


class EvaluateCandidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_label: str = "candidate"
    patch_text: str = Field(min_length=1)
    include_reduction: bool = False
    run_performance: bool = True


class CreateReplayBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runs: int = Field(default=5, ge=1, le=20)


class RunExperimentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2)
    kind: Literal["E1", "E2", "E3", "E4", "E5"]
    seed: int = 42
    repos: list[str] = Field(default_factory=lambda: ["shop_api", "taskflow", "textkit"])
    tasks_per_repo: int = Field(default=10, ge=1, le=20)
    replay_runs: int = Field(default=5, ge=1, le=10)
    bundles_to_replay: int = Field(default=5, ge=1, le=10)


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

    @app.post("/v1/runs", status_code=202)
    def post_run(
        body: CreateRunBody,
        idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        payload = body.model_dump(mode="json")
        if idempotency_key:
            cached = svc.idempotency.lookup(scope="post_runs", key=idempotency_key, payload=payload)
            if cached is not None:
                return JSONResponse(status_code=cached[0], content=cached[1])

        cfg = FactoryRunConfig(
            repository_id=body.repository_id,
            count=body.count,
            categories=body.categories,
            seed=body.seed,
            max_tokens=body.max_tokens,
            max_cost_usd=body.max_cost_usd,
            replay_runs=body.replay_runs,
            concurrency=body.concurrency,
        )
        res = svc.create_factory_run(cfg, run_async=body.run_async)
        if idempotency_key:
            svc.idempotency.save(
                scope="post_runs",
                key=idempotency_key,
                payload=payload,
                status_code=202,
                response=res,
            )
        return JSONResponse(status_code=202, content=res)

    @app.get("/v1/runs")
    def list_runs(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, object]:
        return {
            "items": svc.list_runs(limit=limit, offset=offset),
            "limit": limit,
            "offset": offset,
        }

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, object]:
        return svc.get_run(run_id)

    @app.post("/v1/runs/{run_id}/cancel")
    def cancel_run(run_id: str) -> dict[str, object]:
        return svc.cancel_run(run_id)

    @app.get("/v1/runs/{run_id}/events")
    def get_run_events(
        run_id: str,
        after: int = Query(default=0, ge=0),
        format: Literal["json", "sse"] = Query(default="json"),
    ) -> Response:
        events = svc.get_run_events(run_id, after_seq=after)
        if format == "sse":

            def _stream() -> Iterator[str]:
                for ev in events:
                    yield f"id: {ev['seq']}\nevent: {ev['stage']}\ndata: {json.dumps(ev)}\n\n"

            return StreamingResponse(_stream(), media_type="text/event-stream")
        return JSONResponse(content={"run_id": run_id, "after": after, "items": events})

    @app.get("/v1/tasks")
    def list_tasks(
        run_id: str | None = Query(default=None),
        repository_id: str | None = Query(default=None),
        state: str | None = Query(default=None),
        category: str | None = Query(default=None),
        family_id: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, object]:
        items = svc.list_tasks(
            run_id=run_id,
            repository_id=repository_id,
            state=state,
            category=category,
            family_id=family_id,
            limit=limit,
            offset=offset,
        )
        return {"items": items, "limit": limit, "offset": offset}

    @app.get("/v1/tasks/{task_id}/versions/{version}")
    def get_task_version(
        task_id: str,
        version: int,
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> dict[str, object]:
        scope = resolve_scope(x_forgebench_operator_token)
        return svc.get_task_version(task_id, version, scope=scope)

    @app.post("/v1/tasks/{task_id}/versions/{version}/findings/{finding_id}/waiver")
    def post_waiver(
        task_id: str,
        version: int,
        finding_id: str,
        body: CreateWaiverBody,
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> dict[str, object]:
        scope = resolve_scope(x_forgebench_operator_token)
        return svc.waive_finding(
            task_id=task_id,
            task_version=version,
            finding_id=finding_id,
            reason=body.reason,
            owner=body.owner,
            scope=scope,
            evidence_hash=body.evidence_hash,
        )

    @app.post("/v1/tasks/{task_id}/versions/{version}/evaluations", status_code=202)
    def post_evaluation(
        task_id: str,
        version: int,
        body: EvaluateCandidateBody,
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> JSONResponse:
        scope = resolve_scope(x_forgebench_operator_token)
        res = svc.evaluate_candidate(
            task_id=task_id,
            task_version=version,
            patch_text=body.patch_text,
            candidate_label=body.candidate_label,
            include_reduction=(body.include_reduction and scope == AccessScope.OPERATOR),
            run_performance=body.run_performance,
        )
        if scope == AccessScope.PUBLIC:
            ev = res.get("evaluation")
            if isinstance(ev, dict):
                ev.pop("holdout_execution_hash", None)
                ev.pop("reduction_suggestions", None)
        ev_obj = res.get("evaluation")
        ev_id = str(ev_obj["id"]) if isinstance(ev_obj, dict) else ""
        return JSONResponse(
            status_code=202, content={"status_url": f"/v1/evaluations/{ev_id}", **res}
        )

    @app.get("/v1/tasks/{task_id}/versions/{version}/evaluations")
    def list_task_evaluations(task_id: str, version: int) -> dict[str, object]:
        return {"items": svc.list_evaluations(task_id, version)}

    @app.get("/v1/evaluations/{evaluation_id}")
    def get_evaluation(
        evaluation_id: str,
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> dict[str, object]:
        scope = resolve_scope(x_forgebench_operator_token)
        return svc.get_evaluation(evaluation_id, scope=scope)

    @app.post("/v1/tasks/{task_id}/versions/{version}/replays", status_code=202)
    def post_replay(task_id: str, version: int, body: CreateReplayBody) -> JSONResponse:
        res = svc.replay_task(task_id=task_id, task_version=version, runs=body.runs)
        rep_obj = res.get("replay")
        replay_id = str(rep_obj["id"]) if isinstance(rep_obj, dict) else ""
        return JSONResponse(
            status_code=202, content={"status_url": f"/v1/replays/{replay_id}", **res}
        )

    @app.get("/v1/replays/{replay_id}")
    def get_replay(replay_id: str) -> dict[str, object]:
        return svc.get_replay(replay_id)

    @app.get("/v1/tasks/{task_id}/versions/{version}/export")
    def export_task(
        task_id: str,
        version: int,
        view: Literal["public", "operator"] = Query(default="public"),
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> Response:
        scope = resolve_scope(x_forgebench_operator_token)
        data = svc.export_task_bundle(task_id=task_id, task_version=version, view=view, scope=scope)
        filename = f"forgebench-{task_id[:8]}-v{version}-{view}.zip"
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/v1/datasets/export")
    def export_dataset(
        fmt: Literal["jsonl", "csv"] = Query(default="jsonl"),
        view: Literal["public", "operator"] = Query(default="public"),
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> Response:
        scope = resolve_scope(x_forgebench_operator_token)
        text = svc.export_dataset(fmt=fmt, view=view, scope=scope)
        media = "application/x-ndjson" if fmt == "jsonl" else "text/csv"
        return Response(content=text, media_type=media)

    @app.get("/v1/experiments")
    def list_experiments() -> dict[str, object]:
        return {"items": svc.list_experiments()}

    @app.post("/v1/experiments", status_code=202)
    def post_experiment(body: RunExperimentBody) -> JSONResponse:
        res = svc.run_experiment_from_config(body.model_dump(mode="json"))
        return JSONResponse(status_code=202, content=res)

    @app.get("/v1/experiments/{experiment_id}")
    def get_experiment(experiment_id: str) -> dict[str, object]:
        return svc.get_experiment(experiment_id)

    @app.get("/v1/harbor/suite")
    def get_harbor_suite(
        x_forgebench_operator_token: str | None = Header(default=None),
    ) -> dict[str, object]:
        scope = resolve_scope(x_forgebench_operator_token)
        return svc.get_harbor_suite(scope=scope)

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
