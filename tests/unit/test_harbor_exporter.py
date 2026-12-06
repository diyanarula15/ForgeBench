"""Behavioral unit tests for Harbor v0.25.x task exporter, reward evaluator, and validation harness."""

from __future__ import annotations

import json
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from forgebench.evaluation.harbor import (
    HarborTaskSpec,
    export_harbor_task,
    run_harbor_validation,
)

VALID_SHA = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"


def _sample_spec() -> HarborTaskSpec:
    return HarborTaskSpec(
        task_id="click-sample-feature-task",
        title="Add Sample Feature Option",
        repository_url="https://github.com/pallets/click/",
        base_commit=VALID_SHA.upper(),
        license_spdx="BSD-3-Clause",
        category="feature",
        difficulty="medium",
        author_name="PunjabiAgye oye",
        instruction_md="# Sample Feature\n\nImplement behavior R01.\n",
        solution_patch="--- a/src/click/core.py\n+++ b/src/click/core.py\n@@ -1 +1 @@\n-a\n+b\n",
        feature_test_code=(
            "def test_feature_one():\n    assert True\n\ndef test_feature_two():\n    assert True\n"
        ),
        fail_to_pass=[
            "tests/test_feature.py::test_feature_one",
            "tests/test_feature.py::test_feature_two",
        ],
        pass_to_pass=["tests/test_basic.py"],
        target_files=["src/click/core.py"],
    )


def test_harbor_task_spec_validates_slug_commit_and_url() -> None:
    spec = _sample_spec()
    assert spec.base_commit == VALID_SHA
    assert spec.repository_url == "https://github.com/pallets/click"

    with pytest.raises(ValidationError):
        HarborTaskSpec(**{**spec.model_dump(), "task_id": "Bad_Slug!"})

    with pytest.raises(ValidationError):
        HarborTaskSpec(**{**spec.model_dump(), "base_commit": "cf19179"})

    with pytest.raises(ValidationError):
        HarborTaskSpec(**{**spec.model_dump(), "repository_url": "http://insecure.example/repo"})


def test_export_harbor_task_writes_valid_five_part_package(tmp_path: Path) -> None:
    task_dir = tmp_path / "click-sample-feature-task"
    spec = _sample_spec()
    exported = export_harbor_task(spec, task_dir)
    assert exported == task_dir

    parsed_toml = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
    assert parsed_toml["schema_version"] == "1.4"
    meta = parsed_toml["metadata"]
    assert meta["task_id"] == "click-sample-feature-task"
    assert meta["base_commit"] == VALID_SHA
    assert meta["repository"] == "https://github.com/pallets/click"
    assert meta["license"] == "BSD-3-Clause"
    assert meta["author_name"] == "PunjabiAgye oye"
    assert "verifier" in parsed_toml
    assert "agent" in parsed_toml
    assert "environment" in parsed_toml

    dockerfile = (task_dir / "environment" / "Dockerfile").read_text(encoding="utf-8")
    assert "git clone https://github.com/pallets/click.git /app" in dockerfile
    assert f"git checkout {VALID_SHA}" in dockerfile

    solve_sh = task_dir / "solution" / "solve.sh"
    test_sh = task_dir / "tests" / "test.sh"
    assert solve_sh.is_file()
    assert test_sh.is_file()
    assert bool(solve_sh.stat().st_mode & stat.S_IXUSR)
    assert bool(test_sh.stat().st_mode & stat.S_IXUSR)
    assert (task_dir / "solution" / "patch.diff").is_file()
    assert (task_dir / "instruction.md").is_file()
    assert json.loads((task_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8")) == [
        "tests/test_feature.py::test_feature_one",
        "tests/test_feature.py::test_feature_two",
    ]
    assert json.loads((task_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8")) == [
        "tests/test_basic.py"
    ]


@pytest.mark.parametrize(
    ("reg_passes", "feat_one_passes", "feat_two_passes", "expected_reward"),
    [
        (True, False, False, 0.0),
        (True, True, False, 0.5),
        (True, True, True, 1.0),
        (False, True, True, 0.0),
    ],
)
def test_exported_evaluate_py_computes_exact_track1_reward(
    tmp_path: Path,
    reg_passes: bool,
    feat_one_passes: bool,
    feat_two_passes: bool,
    expected_reward: float,
) -> None:
    """Execute the generated Harbor verifier script across nop, partial, oracle, and regression-fail cases."""
    spec = _sample_spec()
    spec.feature_test_code = (
        f"def test_feature_one():\n    assert {feat_one_passes}\n\n"
        f"def test_feature_two():\n    assert {feat_two_passes}\n"
    )
    spec.pass_to_pass = ["tests/test_reg.py"]
    task_dir = export_harbor_task(spec, tmp_path / "pkg")

    app_dir = tmp_path / "app"
    (app_dir / "tests").mkdir(parents=True)
    (app_dir / "tests" / "test_reg.py").write_text(
        f"def test_existing_regression():\n    assert {reg_passes}\n",
        encoding="utf-8",
    )
    logs_dir = tmp_path / "logs"
    work_dir = tmp_path / "work"

    eval_src = (task_dir / "tests" / "evaluate.py").read_text(encoding="utf-8")
    # Redirect container-absolute paths to isolated temp directories for host-side verification.
    adapted_src = (
        eval_src.replace('Path("/tests")', f"Path({str(task_dir / 'tests')!r})")
        .replace('Path("/logs/verifier")', f"Path({str(logs_dir)!r})")
        .replace('Path("/tmp/forgebench_verifier_tests")', f"Path({str(work_dir)!r})")
        .replace('Path("/app")', f"Path({str(app_dir)!r})")
    )
    eval_script = tmp_path / "run_evaluate.py"
    eval_script.write_text(adapted_src, encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(eval_script)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    reward = float((logs_dir / "reward.txt").read_text(encoding="utf-8").strip())
    assert reward == expected_reward
    results = json.loads((logs_dir / "results.json").read_text(encoding="utf-8"))
    assert results["reward"] == expected_reward


def test_run_harbor_validation_parses_nop_and_oracle_outcomes(tmp_path: Path) -> None:
    task_dir = export_harbor_task(_sample_spec(), tmp_path / "pkg")
    shim = tmp_path / "fake_harbor.py"
    shim.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "agent = args[args.index('-a') + 1]\n"
        "out_dir = Path(args[args.index('-o') + 1])\n"
        "ver_dir = out_dir / 'job' / 'trial' / 'verifier'\n"
        "ver_dir.mkdir(parents=True, exist_ok=True)\n"
        "reward = '0.0' if agent == 'nop' else '1.0'\n"
        "(ver_dir / 'reward.txt').write_text(reward + '\\n', encoding='utf-8')\n"
        "(ver_dir / 'results.json').write_text(json.dumps({'reward': float(reward)}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)

    result = run_harbor_validation(task_dir, tmp_path / "runs", harbor_bin=shim)
    assert result.task_id == "click-sample-feature-task"
    assert result.nop.reward == 0.0
    assert result.oracle.reward == 1.0
    assert result.passed_validation is True


def test_harbor_suite_api_enforces_public_vs_operator_scope_and_verified_counts(
    tmp_path: Path,
) -> None:
    """GET /v1/harbor/suite serves real recorded Harbor packages and hides solution patches in public scope."""
    from fastapi.testclient import TestClient

    from forgebench.api.app import create_app
    from forgebench.config import load_settings

    repo_root = Path(__file__).resolve().parents[2]
    settings = load_settings(
        workspace_root=repo_root,
        data_dir=tmp_path / "data",
        operator_token="test-op-token",
    )
    app = create_app(settings=settings)
    client = TestClient(app)

    pub_resp = client.get("/v1/harbor/suite")
    assert pub_resp.status_code == 200
    pub_data = pub_resp.json()
    assert pub_data["available"] is True
    assert pub_data["scope"] == "public"
    assert pub_data["counts"] == {
        "proposals": 18,
        "validated": 5,
        "rejected": 13,
        "feature_tests": 27,
        "mutants_killed": 17,
        "mutants_eligible": 20,
    }
    assert len(pub_data["packages"]) == 5
    for pkg in pub_data["packages"]:
        assert pkg["harbor_status"] == "HARBOR_VALIDATED"
        assert pkg["forgebench_certification_status"] == "NOT_FORGEBENCH_CERTIFIED"
        assert "solution_patch" not in pkg
        assert "solve_sh" not in pkg
        assert pkg["mutant_details"] == []
        assert pkg["instruction_md"]

    op_resp = client.get(
        "/v1/harbor/suite", headers={"X-ForgeBench-Operator-Token": "test-op-token"}
    )
    assert op_resp.status_code == 200
    op_data = op_resp.json()
    assert op_data["scope"] == "operator"
    for pkg in op_data["packages"]:
        assert pkg["solution_patch"].startswith("diff --git ")
        assert "git apply" in pkg["solve_sh"]
        assert len(pkg["mutant_details"]) >= 1


def test_discover_regression_targets_preserves_core_suites_with_large_submodule_dir(
    tmp_path: Path,
) -> None:
    """Submodule test_<stem>/ directories with >=6 files must not truncate core top-level regression suites."""
    from forgebench.factory.harbor_pipeline import _discover_regression_targets

    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "utils.py").write_text("def helper(): return 1\n", encoding="utf-8")
    sub_tests = tmp_path / "tests" / "test_utils"
    sub_tests.mkdir(parents=True)
    for i in range(8):
        (sub_tests / f"test_part_{i}.py").write_text(
            "def test_ok(): assert True\n", encoding="utf-8"
        )
    (tmp_path / "tests" / "test_basic.py").write_text(
        "def test_b(): assert True\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_options.py").write_text(
        "def test_o(): assert True\n", encoding="utf-8"
    )

    targets = _discover_regression_targets(tmp_path, "src/pkg/utils.py")
    assert "tests/test_basic.py" in targets
    assert "tests/test_options.py" in targets
    assert sum(1 for t in targets if t.startswith("tests/test_utils/")) == 6


def test_harbor_pipeline_reuses_canonical_edit_compiler_and_secret_guard(
    tmp_path: Path,
) -> None:
    """Harbor edit compiler rejects out-of-scope or ambiguous edits, and LLM wrapper blocks secrets."""
    from forgebench.domain.errors import ErrorCode, ForgeBenchError
    from forgebench.factory.harbor_pipeline import _call_llm_json, _compile_edits_to_patch
    from forgebench.model_gateway import FileEdit

    (tmp_path / "mod.py").write_text(
        "def f():\n    return 1\n\ndef g():\n    return 1\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="outside allowed target"):
        _compile_edits_to_patch(
            tmp_path,
            [FileEdit(path="other.py", old_text="return 1", new_text="return 2")],
            "mod.py",
        )

    with pytest.raises(ValueError, match="ambiguous"):
        _compile_edits_to_patch(
            tmp_path, [FileEdit(path="mod.py", old_text="return 1", new_text="return 2")], "mod.py"
        )

    diff = _compile_edits_to_patch(
        tmp_path,
        [
            FileEdit(
                path="mod.py", old_text="def f():\n    return 1", new_text="def f():\n    return 2"
            )
        ],
        "mod.py",
    )
    assert "+    return 2" in diff

    with pytest.raises(ForgeBenchError) as exc_info:
        _call_llm_json(
            base_url="http://127.0.0.1:9999/v1",
            api_key="dummy",
            model_name="test-model",
            role="architect",
            target_file="mod.py",
            attempt=1,
            system_prompt="system",
            user_prompt="leaked key sk-1234567890abcdefghijklmnop",
            telemetry=[],
        )
    assert exc_info.value.code == ErrorCode.FORBIDDEN_SCOPE
