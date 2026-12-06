"""Runtime settings, environment validation, and access scope resolution."""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import IsolationMode


class AccessScope(StrEnum):
    PUBLIC = "public"
    OPERATOR = "operator"


DEFAULT_ALLOWED_HTTPS_HOSTS = ("github.com", "gitlab.com", "codeberg.org")


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_root: Path
    data_dir: Path
    db_path: Path
    artifact_dir: Path
    policy_path: Path
    policies_dir: Path
    fixtures_dir: Path
    runner_mode: IsolationMode = IsolationMode.TRUSTED_LOCAL_SUBPROCESS
    docker_image: str = "forgebench-runner:py312"
    model_mode: Literal["recorded", "live"] = "recorded"
    model_provider: str = "recorded"
    model_name: str = "recorded-deterministic-v1"
    model_base_url: str | None = None
    model_api_key_env: str = "FORGEBENCH_MODEL_API_KEY"
    operator_token: str | None = None
    allowed_https_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HTTPS_HOSTS
    max_import_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)
    max_single_file_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)

    def has_live_model_key(self) -> bool:
        value = os.environ.get(self.model_api_key_env, "").strip()
        return bool(value)

    def resolve_scope(self, provided_token: str | None) -> AccessScope:
        """Resolve caller access scope on the server; default is strictly public."""
        if not self.operator_token or not provided_token:
            return AccessScope.PUBLIC
        if len(provided_token) == len(self.operator_token) and _constant_time_eq(
            provided_token, self.operator_token
        ):
            return AccessScope.OPERATOR
        return AccessScope.PUBLIC


def _constant_time_eq(left: str, right: str) -> bool:
    import hmac

    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def load_settings(
    *,
    workspace_root: Path | None = None,
    data_dir: Path | None = None,
    policy_path: Path | None = None,
    runner_mode: str | None = None,
    model_mode: str | None = None,
    operator_token: str | None = None,
) -> Settings:
    """Build and validate runtime Settings from arguments and environment variables."""
    root = (workspace_root or Path(os.environ.get("FORGEBENCH_WORKSPACE", Path.cwd()))).resolve()
    resolved_data = (
        data_dir or Path(os.environ.get("FORGEBENCH_DATA_DIR", root / ".forgebench"))
    ).resolve()
    resolved_policies_dir = root / "policies"
    default_policy = (
        policy_path
        or (
            Path(os.environ["FORGEBENCH_POLICY_PATH"])
            if "FORGEBENCH_POLICY_PATH" in os.environ
            else (
                resolved_policies_dir / "default.yaml"
                if (resolved_policies_dir / "default.yaml").is_file()
                else root / "quality_policy.yaml"
            )
        )
    ).resolve()

    if not default_policy.is_file():
        raise ForgeBenchError(
            ErrorCode.CONFIG_INVALID,
            f"Configured policy path does not exist: {default_policy}",
            status_code=500,
            safe_details={"policy_path": str(default_policy)},
        )

    raw_model_mode = (model_mode or os.environ.get("FORGEBENCH_MODEL_MODE", "recorded")).strip()
    default_runner_mode = (
        IsolationMode.DOCKER_VM_ISOLATED.value
        if raw_model_mode == "live"
        else IsolationMode.TRUSTED_LOCAL_SUBPROCESS.value
    )
    raw_runner_mode = (
        runner_mode or os.environ.get("FORGEBENCH_RUNNER_MODE", default_runner_mode)
    ).strip()
    if raw_model_mode not in {"recorded", "live"}:
        raise ForgeBenchError(
            ErrorCode.CONFIG_INVALID,
            f"Unsupported FORGEBENCH_MODEL_MODE: {raw_model_mode}",
            status_code=500,
            safe_details={"allowed": ["recorded", "live"]},
        )

    raw_hosts = os.environ.get("FORGEBENCH_ALLOWED_HTTPS_HOSTS", "").strip()
    allowed_hosts = (
        tuple(host.strip().lower() for host in raw_hosts.split(",") if host.strip())
        if raw_hosts
        else DEFAULT_ALLOWED_HTTPS_HOSTS
    )

    resolved_token = (
        operator_token
        if operator_token is not None
        else os.environ.get("FORGEBENCH_OPERATOR_TOKEN")
    )

    try:
        return Settings(
            workspace_root=root,
            data_dir=resolved_data,
            db_path=resolved_data / "forgebench.sqlite3",
            artifact_dir=resolved_data / "artifacts",
            policy_path=default_policy,
            policies_dir=resolved_policies_dir,
            fixtures_dir=root / "fixtures",
            runner_mode=IsolationMode(raw_runner_mode),
            docker_image=os.environ.get("FORGEBENCH_DOCKER_IMAGE", "forgebench-runner:py312"),
            model_mode="live" if raw_model_mode == "live" else "recorded",
            model_provider=os.environ.get("FORGEBENCH_MODEL_PROVIDER", "recorded"),
            model_name=os.environ.get("FORGEBENCH_MODEL_NAME", "recorded-deterministic-v1"),
            model_base_url=os.environ.get("FORGEBENCH_MODEL_BASE_URL"),
            model_api_key_env=os.environ.get(
                "FORGEBENCH_MODEL_API_KEY_ENV", "FORGEBENCH_MODEL_API_KEY"
            ),
            operator_token=resolved_token.strip() if resolved_token else None,
            allowed_https_hosts=allowed_hosts,
            api_host=os.environ.get("FORGEBENCH_API_HOST", "127.0.0.1"),
            api_port=int(os.environ.get("FORGEBENCH_API_PORT", "8000")),
        )
    except (ValueError, ValidationError) as exc:
        raise ForgeBenchError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid runtime configuration: {exc}",
            status_code=500,
        ) from exc
