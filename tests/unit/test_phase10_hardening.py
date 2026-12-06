"""Phase 10 targeted hardening tests: ModelClient observability/retries, CQ13 guard logic, dev deps."""

from __future__ import annotations

import json
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import ExecutionReport, IsolationMode, TestCaseOutcome
from forgebench.factory.opportunities import select_opportunities
from forgebench.model_gateway import (
    AuditorOutput,
    ModelBudget,
    ModelClient,
    PatchOutput,
    TestSuiteOutput,
    _extract_json_content,
)
from forgebench.quality.static import run_radon_complexity_and_size_delta
from forgebench.repository.graph import analyze_repository
from forgebench.repository.python_adapter import PythonRepositoryAdapter, RepoInspection
from runner.protocol import ResourceLimits

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_model_client_records_latency_retries_provider_cost_and_response_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify bounded 429/503 retries, provider-reported cost capture, latency_ms, and response_hash."""
    attempts = {"count": 0}

    class _FlakyHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            attempts["count"] += 1
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            if attempts["count"] == 1:
                self.send_response(429)
                self.end_headers()
                self.wfile.write(b'{"error": "rate_limited"}')
                return
            if attempts["count"] == 2:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b'{"error": "upstream_busy"}')
                return
            body = json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "approved": True,
                                        "notes": ["Verified cleanly"],
                                        "recommended_removals": [],
                                    }
                                )
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 40,
                        "cost": 0.00425,
                    },
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = HTTPServer(("127.0.0.1", 0), _FlakyHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        monkeypatch.setenv("TEST_PHASE10_LIVE_KEY", "test-ephemeral-token")
        client = ModelClient(
            mode="live",
            provider="openai_compatible",
            model_name="test-model-v1",
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key_env="TEST_PHASE10_LIVE_KEY",
        )
        res = client.generate(
            role="auditor",
            schema=AuditorOutput,
            allowed_context={
                "opportunity_id": "op-1",
                "contract": {},
                "reference_a_patch": "",
                "reference_b_patch": "",
                "qa_test_code": "",
                "findings": [],
                "base_commit": "0" * 40,
                "policy_hash": "p1",
            },
            budget=ModelBudget(max_tokens=5000, max_cost_usd=1.0, max_calls=3),
            request_id="req-phase10-retry",
            seed=42,
        )
        assert res.output.approved is True
        assert res.provenance.retry_count == 2
        assert res.provenance.latency_ms > 0.0
        assert res.provenance.tokens_in == 120
        assert res.provenance.tokens_out == 40
        assert res.provenance.estimated_cost_usd == 0.00425
        assert len(res.provenance.response_hash) == 64
    finally:
        server.shutdown()
        server.server_close()


def test_model_client_live_fails_closed_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MISSING_PHASE10_KEY", raising=False)
    client = ModelClient(
        mode="live",
        provider="openai_compatible",
        model_name="test-model",
        api_key_env="MISSING_PHASE10_KEY",
    )
    with pytest.raises(ForgeBenchError) as exc_info:
        client.generate(
            role="auditor",
            schema=AuditorOutput,
            allowed_context={"opportunity_id": "op-1"},
            budget=ModelBudget(),
            request_id="req-missing-key",
        )
    assert exc_info.value.code == ErrorCode.MODEL_NOT_CONFIGURED


def test_cq13_distinguishes_flat_entry_validation_guards_from_unnecessary_complexity() -> None:
    """Up to 2 flat top-level entry raise guards do not falsely trigger CQ13; real complexity still does."""
    base_src = (
        "def process_record(a, b, c, d, e, f, g, h, i):\n"
        "    total = 0\n"
        "    if a:\n"
        "        total += 1\n"
        "    if b:\n"
        "        total += 1\n"
        "    if c:\n"
        "        total += 1\n"
        "    if d:\n"
        "        total += 1\n"
        "    if e:\n"
        "        total += 1\n"
        "    if f:\n"
        "        total += 1\n"
        "    if g:\n"
        "        total += 1\n"
        "    if h:\n"
        "        total += 1\n"
        "    if i:\n"
        "        total += 1\n"
        "    return total\n"
    )
    # 1. Clean flat entry guard (CC 10 -> 11, nesting unchanged): must NOT trigger CQ13.
    clean_guard_src = (
        "def process_record(a, b, c, d, e, f, g, h, i):\n"
        "    if not isinstance(a, int):\n"
        "        raise TypeError('a must be int')\n" + "\n".join(base_src.splitlines()[1:]) + "\n"
    )
    f_clean, _, _ = run_radon_complexity_and_size_delta(
        {"mod.py": base_src},
        {"mod.py": clean_guard_src},
        {"mod.py": {2, 3}},
    )
    assert [f for f in f_clean if f.rule_id == "CQ13"] == []

    # 2. Genuine if/elif/else complexity added (not a flat raise guard): MUST trigger CQ13.
    branchy_src = (
        "def process_record(a, b, c, d, e, f, g, h, i):\n"
        "    if a == 1:\n"
        "        extra = 10\n"
        "    elif a == 2:\n"
        "        extra = 20\n"
        "    else:\n"
        "        extra = 0\n" + "\n".join(base_src.splitlines()[1:]) + "\n"
    )
    f_branchy, _, _ = run_radon_complexity_and_size_delta(
        {"mod.py": base_src},
        {"mod.py": branchy_src},
        {"mod.py": {2, 3, 4, 5, 6, 7}},
    )
    assert any(f.rule_id == "CQ13" for f in f_branchy)

    # 3. Four stacked guards exceed the 2-guard credit cap: MUST trigger CQ13.
    four_guards_src = (
        "def process_record(a, b, c, d, e, f, g, h, i):\n"
        "    if a is None:\n        raise ValueError('a')\n"
        "    if b is None:\n        raise ValueError('b')\n"
        "    if c is None:\n        raise ValueError('c')\n"
        "    if d is None:\n        raise ValueError('d')\n"
        + "\n".join(base_src.splitlines()[1:])
        + "\n"
    )
    f_four, _, _ = run_radon_complexity_and_size_delta(
        {"mod.py": base_src},
        {"mod.py": four_guards_src},
        {"mod.py": {2, 3, 4, 5, 6, 7, 8, 9}},
    )
    assert any(f.rule_id == "CQ13" for f in f_four)


def test_pyproject_declares_reproducible_dev_dependency_group() -> None:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    opt = data.get("project", {}).get("optional-dependencies", {})
    dev_deps = [str(d).lower() for d in opt.get("dev", [])]
    assert any(d.startswith("playwright") for d in dev_deps)
    assert any(d.startswith("pytest") for d in dev_deps)
    assert any(d.startswith("mypy") for d in dev_deps)


def test_graph_and_opportunities_handle_singular_test_dir_and_substantive_init(
    tmp_path: Path,
) -> None:
    """Singular test/ helper files are classified as tests, and substantive __init__.py modules are eligible."""
    (tmp_path / "mylib").mkdir()
    (tmp_path / "mylib" / "__init__.py").write_text(
        "def format_grid(rows: list[list[str]]) -> str:\n    return '\\n'.join(','.join(r) for r in rows)\n",
        encoding="utf-8",
    )
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "common.py").write_text(
        "def make_fixture() -> list[list[str]]:\n    return [['a', 'b']]\n",
        encoding="utf-8",
    )
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "release.py").write_text(
        "def bump_version() -> str:\n    return '1.0.0'\n",
        encoding="utf-8",
    )
    graph = analyze_repository(tmp_path, ["."])
    by_path = {s.path: s for s in graph.symbols if s.kind == "module"}
    assert by_path["test/common.py"].is_test is True
    assert by_path["mylib/__init__.py"].is_test is False

    opps = select_opportunities(graph, count=3, seed=42, use_recorded_catalog=False)
    assert opps
    assert all(o.target_paths == ["mylib/__init__.py"] for o in opps)


def test_extract_json_content_strips_thought_blocks_and_fences() -> None:
    """Reasoning tags and code fences emitted by live providers are stripped before JSON parsing."""
    raw = (
        '<thought>plan step 1\nstep 2</thought>\n```json\n{"approved": true, "notes": ["ok"]}\n```'
    )
    parsed = _extract_json_content(raw)
    assert parsed == {"approved": True, "notes": ["ok"]}


def test_validate_untrusted_output_rejects_test_syntax_error_and_bad_hunk(tmp_path: Path) -> None:
    """Malformed generated tests and broken unified diffs fail closed as MODEL_SCHEMA_INVALID."""
    client = ModelClient(mode="recorded")
    with pytest.raises(ForgeBenchError) as syntax_exc:
        client.validate_untrusted_output(
            {
                "test_path": "tests/test_bad.py",
                "test_code": "def test_broken(:\n    pass\n",
                "requirement_map": {"R01": ["test_broken"]},
            },
            schema=TestSuiteOutput,
        )
    assert syntax_exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    (tmp_path / "pkg.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    bad_diff = (
        "--- a/pkg.py\n"
        "+++ b/pkg.py\n"
        "@@ -1,2 +1,2 @@\n"
        "-def nonexistent_line():\n"
        "+def still_wrong():\n"
        "     return a + b\n"
    )
    with pytest.raises(ForgeBenchError) as hunk_exc:
        client.validate_untrusted_output(
            {"patch_text": bad_diff, "summary": "broken hunk"},
            schema=PatchOutput,
            snapshot_dir=tmp_path,
        )
    assert hunk_exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_python_adapter_build_spec_excludes_baseline_skipped_tests() -> None:
    """Baseline-skipped optional-dependency tests must not cause false G05 regressions."""
    adapter = PythonRepositoryAdapter()
    inspection = RepoInspection(
        supported=True,
        adapter_name="python_pytest_v1",
        reason="ok",
        license="MIT",
        source_roots=["src"],
        test_paths=["tests"],
        test_argv=["python", "-m", "pytest"],
        lock_hash="abc123",
        python_files=["src/mod.py"],
        test_files=["tests/test_mod.py"],
    )
    report = ExecutionReport(
        execution_id="exec-1",
        exit_code=0,
        duration_seconds=0.1,
        collected_count=3,
        passed_count=2,
        failed_count=0,
        error_count=0,
        skipped_count=1,
        isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
        assurance_label="docker_vm_sandboxed",
        test_outcomes=[
            TestCaseOutcome(node_id="tests/test_mod.py::test_a", outcome="passed"),
            TestCaseOutcome(node_id="tests/test_mod.py::test_b", outcome="passed"),
            TestCaseOutcome(node_id="tests/test_mod.py::test_optional_dep", outcome="skipped"),
        ],
    )
    spec = adapter.build_spec(
        repository_id="repo-1",
        inspection=inspection,
        isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
        docker_image="forgebench-runner:py312",
        limits=ResourceLimits(),
        baseline_report=report,
        baseline_report_hash="h" * 64,
    )
    assert spec.baseline_passed is True
    assert spec.baseline_test_ids == [
        "tests/test_mod.py::test_a",
        "tests/test_mod.py::test_b",
    ]
