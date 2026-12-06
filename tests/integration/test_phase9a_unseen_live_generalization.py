"""Phase 9A: Unseen repository generalization, live HTTP protocol, and dynamic Arena repair without catalog_*.py."""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from fixtures.materialize import materialize_fixture_repo
from forgebench.config import AccessScope, load_settings
from forgebench.domain.models import IsolationMode, TaskCategory
from forgebench.evaluation.bundle import verify_bundle_zip
from forgebench.factory.opportunities import select_opportunities
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.service import ApplicationService
from runner.protocol import check_docker_daemon

REPO_ROOT = Path(__file__).resolve().parents[2]
UNSEEN_ROOT = REPO_ROOT / "experiments" / "unseen_repos"


def _docker_runner_ready() -> bool:
    if not check_docker_daemon():
        return False
    probe = subprocess.run(
        ["docker", "image", "inspect", "forgebench-runner:py312"],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def test_phase9a_three_unseen_repos_ingest_and_discover_15_opportunities_without_catalogs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Import 3 unseen repos (Docker VM when available), prove zero catalog_*.py usage, discover >=15 opportunities."""
    import forgebench.model_gateway as mg

    def _forbid_catalog(*args: object, **kwargs: object) -> None:
        raise AssertionError("Blueprint catalog lookup_recorded_blueprint must NOT be called")

    monkeypatch.setattr(mg, "lookup_recorded_blueprint", _forbid_catalog)

    iso_mode = (
        IsolationMode.DOCKER_VM_ISOLATED
        if _docker_runner_ready()
        else IsolationMode.TRUSTED_LOCAL_SUBPROCESS
    )
    settings = load_settings(
        workspace_root=REPO_ROOT,
        data_dir=tmp_path / "data_unseen",
        runner_mode=iso_mode.value,
    )
    svc = ApplicationService(settings=settings)

    total_opportunities = 0
    seen_categories: set[str] = set()
    for repo_name in ("ledger_core", "cronparse", "kvcache"):
        git_dir, commit_sha = materialize_fixture_repo(
            UNSEEN_ROOT / repo_name, tmp_path / f"git_{repo_name}"
        )
        imp = svc.import_repository(str(git_dir), isolation_mode=iso_mode)
        repo_dict = imp["repository"]
        env_dict = imp["environment"]
        assert isinstance(repo_dict, dict) and isinstance(env_dict, dict)
        assert repo_dict["import_status"] == "READY"
        assert repo_dict["commit_sha"] == commit_sha
        assert env_dict["baseline_passed"] is True
        if _docker_runner_ready():
            assert env_dict["isolation_mode"] == IsolationMode.DOCKER_VM_ISOLATED.value

        graph = svc.get_repository_graph(str(repo_dict["id"]))
        opps = select_opportunities(graph, count=5, seed=42)
        assert len(opps) == 5, (
            f"Expected 5 opportunities for unseen repo {repo_name}, got {len(opps)}"
        )
        # Every discovered opportunity must point to real files/symbols in the unseen repository.
        graph_files = set(graph.files)
        for opp in opps:
            assert opp.opportunity_id.startswith(("live-", "gap-", "git-"))
            assert all(tp in graph_files for tp in opp.target_paths)
            seen_categories.add(opp.category.value)
        total_opportunities += len(opps)

    assert total_opportunities == 15
    assert seen_categories == {
        "feature",
        "input_validation",
        "bug_repair",
        "api_evolution",
        "persistence",
    }


def test_phase9a_live_http_pipeline_dynamic_arena_and_clean_vs_bloated_on_unseen_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prove full model_mode=live HTTP generation, dynamic Arena repair, G01-G12 cert, and candidate grading on unseen ledger_core."""
    import forgebench.model_gateway as mg

    def _forbid_catalog(*args: object, **kwargs: object) -> None:
        raise AssertionError(
            "Blueprint catalog lookup_recorded_blueprint must NOT be called in live mode"
        )

    monkeypatch.setattr(mg, "lookup_recorded_blueprint", _forbid_catalog)

    # Record every role + context keys sent over live HTTP to verify T05 role isolation and dynamic Arena witness.
    recorded_calls: list[dict[str, Any]] = []

    class _LiveHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            user_payload, _ = json.JSONDecoder().raw_decode(body["messages"][1]["content"].lstrip())
            role = str(user_payload["role"])
            ctx = user_payload["context"]
            recorded_calls.append({"role": role, "context_keys": sorted(ctx.keys()), "ctx": ctx})

            resp_obj = _build_live_role_response(role, ctx)
            reply = {
                "id": f"chatcmpl-{len(recorded_calls)}",
                "choices": [{"message": {"role": "assistant", "content": json.dumps(resp_obj)}}],
                "usage": {"prompt_tokens": 300, "completion_tokens": 220},
            }
            raw = json.dumps(reply).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = HTTPServer(("127.0.0.1", 0), _LiveHTTPHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        monkeypatch.setenv("FORGEBENCH_MODEL_API_KEY", "ephemeral-local-http-harness-token")
        monkeypatch.setenv("FORGEBENCH_MODEL_BASE_URL", f"http://127.0.0.1:{port}/v1")
        monkeypatch.setenv("FORGEBENCH_MODEL_PROVIDER", "live_http_protocol_harness")
        monkeypatch.setenv("FORGEBENCH_MODEL_NAME", "protocol-harness-v1")

        iso_mode = (
            IsolationMode.DOCKER_VM_ISOLATED
            if _docker_runner_ready()
            else IsolationMode.TRUSTED_LOCAL_SUBPROCESS
        )
        settings = load_settings(
            workspace_root=REPO_ROOT,
            data_dir=tmp_path / "data_live",
            runner_mode=iso_mode.value,
            model_mode="live",
        )
        svc = ApplicationService(settings=settings)

        git_dir, _ = materialize_fixture_repo(UNSEEN_ROOT / "ledger_core", tmp_path / "git_ledger")
        imp = svc.import_repository(str(git_dir), isolation_mode=iso_mode)
        repo_id = str(imp["repository"]["id"])  # type: ignore[index]

        run_res = svc.create_factory_run(
            FactoryRunConfig(
                repository_id=repo_id,
                count=1,
                categories=[TaskCategory.FEATURE],
                seed=42,
                replay_runs=2,
            )
        )
        assert run_res["counts"]["certified"] == 1  # type: ignore[index]
        task_summary = run_res["tasks"][0]  # type: ignore[index]
        task_id = str(task_summary["task_id"])
        assert task_summary["state"] == "CERTIFIED"

        # 1. Verify live HTTP calls respected T05 isolation AND dynamically triggered Arena round 1!
        roles_called = [c["role"] for c in recorded_calls]
        assert "architect" in roles_called
        assert "reference_a" in roles_called
        assert "reference_b" in roles_called
        assert roles_called.count("qa_author") == 2, (
            "Expected initial QA + dynamic Arena Round 1 repair call"
        )
        assert "holdout_qa" in roles_called
        assert "adversary" in roles_called

        # Architect saw target_sources; Ref A/B never saw QA or holdout; QA repair received repair_witness + current_qa_test_code!
        arch_call = next(c for c in recorded_calls if c["role"] == "architect")
        assert "target_sources" in arch_call["context_keys"]
        for ref_role in ("reference_a", "reference_b"):
            rc = next(c for c in recorded_calls if c["role"] == ref_role)
            assert "qa_test_code" not in rc["context_keys"]
            assert "holdout_tests" not in rc["context_keys"]
        qa_calls = [c for c in recorded_calls if c["role"] == "qa_author"]
        assert "repair_witness" not in qa_calls[0]["context_keys"]
        assert "repair_witness" in qa_calls[1]["context_keys"]
        assert "current_qa_test_code" in qa_calls[1]["context_keys"]
        # Confirm repair_witness had NO pre-baked repair_test_addition (100% dynamic synthesis!).
        assert "repair_test_addition" not in qa_calls[1]["ctx"]["repair_witness"]

        # 2. Evaluate two functionally passing candidates (clean minimal vs bloated over-engineered) on the unseen-repo task!
        from forgebench.quality.diff import build_unified_diff

        orig_journal = (git_dir / "src/ledger_core/journal.py").read_text(encoding="utf-8")
        clean_journal = orig_journal.rstrip() + "\n" + _LEDGER_CLEAN_METHOD
        clean_patch = build_unified_diff("src/ledger_core/journal.py", orig_journal, clean_journal)

        bloated_journal = (
            orig_journal.replace(
                "from dataclasses import dataclass\n",
                "from abc import ABC, abstractmethod\nfrom dataclasses import dataclass\n",
                1,
            )
            .replace(
                "class JournalService:",
                _LEDGER_BLOATED_CLASSES + "\n\nclass JournalService:",
                1,
            )
            .rstrip()
            + "\n"
            + _LEDGER_BLOATED_METHOD
        )
        bloated_patch = build_unified_diff(
            "src/ledger_core/journal.py", orig_journal, bloated_journal
        )

        clean_ev = svc.evaluate_candidate(
            task_id=task_id,
            task_version=1,
            patch_text=clean_patch,
            candidate_label="unseen_clean_minimal",
            run_performance=False,
        )
        bloated_ev = svc.evaluate_candidate(
            task_id=task_id,
            task_version=1,
            patch_text=bloated_patch,
            candidate_label="unseen_bloated_abstraction",
            run_performance=False,
        )
        assert clean_ev["evaluation"]["functional_status"] == "PASS"  # type: ignore[index]
        assert clean_ev["evaluation"]["quality_status"] == "PASS"  # type: ignore[index]
        assert bloated_ev["evaluation"]["functional_status"] == "PASS"  # type: ignore[index]
        assert bloated_ev["evaluation"]["quality_status"] == "REVIEW_REQUIRED"  # type: ignore[index]
        assert float(clean_ev["evaluation"]["composite_score"]) > float(  # type: ignore[index]
            bloated_ev["evaluation"]["composite_score"]  # type: ignore[index]
        )
        bloated_rules = {f["rule_id"] for f in bloated_ev["quality_report"]["findings"]}  # type: ignore[index]
        assert {"CQ06", "CQ07", "CQ22"}.issubset(bloated_rules)

        # 3. Export verified public bundle & replay 3x offline with zero model access!
        zbytes = svc.export_task_bundle(
            task_id=task_id, task_version=1, view="public", scope=AccessScope.PUBLIC
        )
        ok, errs = verify_bundle_zip(zbytes)
        assert ok is True and errs == []

        replay = svc.replay_task(task_id=task_id, task_version=1, runs=3)
        assert replay["replay"]["manifest_verified"] is True  # type: ignore[index]
        assert replay["replay"]["normalized_match"] is True  # type: ignore[index]
    finally:
        server.shutdown()


_LEDGER_CLEAN_METHOD = '''
    def reverse_entry(self, entry_id: str, *, memo: str | None = None) -> JournalEntry:
        """Create and post a balancing reversal entry for an existing entry_id once."""
        original = next((e for e in self._entries if e.entry_id == entry_id), None)
        if original is None:
            raise EntryBalanceError(f"Unknown journal entry: {entry_id}")
        marker = f"REVERSAL:{entry_id}"
        if any(e.memo.startswith(marker) for e in self._entries):
            raise EntryBalanceError(f"Journal entry already reversed: {entry_id}")
        reversed_lines = [
            PostingLine(
                account_code=line.account_code,
                debit_cents=line.credit_cents,
                credit_cents=line.debit_cents,
            )
            for line in original.lines
        ]
        final_memo = f"{marker} {memo.strip()}".strip() if memo else marker
        return self.post(final_memo, reversed_lines)
'''

_LEDGER_ALT_METHOD = '''
    def reverse_entry(self, entry_id: str, *, memo: str | None = None) -> JournalEntry:
        """Post an offsetting reversal entry swapping debits and credits."""
        target: JournalEntry | None = None
        prefix = f"REVERSAL:{entry_id}"
        for existing in self._entries:
            if existing.entry_id == entry_id:
                target = existing
            if existing.memo.startswith(prefix):
                raise EntryBalanceError(f"Entry {entry_id} has already been reversed")
        if target is None:
            raise EntryBalanceError(f"Entry not found: {entry_id}")
        swapped: list[PostingLine] = []
        for item in target.lines:
            swapped.append(
                PostingLine(
                    account_code=item.account_code,
                    debit_cents=item.credit_cents,
                    credit_cents=item.debit_cents,
                )
            )
        reason = f"{prefix} {memo.strip()}" if (memo and memo.strip()) else prefix
        return self.post(reason, swapped)
'''

_LEDGER_BLOATED_CLASSES = """

class ReversalStrategy(ABC):
    @abstractmethod
    def flip(self, lines: tuple[PostingLine, ...]) -> list[PostingLine]:
        raise NotImplementedError


class DefaultReversalStrategy(ReversalStrategy):
    def flip(self, lines: tuple[PostingLine, ...]) -> list[PostingLine]:
        return [
            PostingLine(
                account_code=ln.account_code,
                debit_cents=ln.credit_cents,
                credit_cents=ln.debit_cents,
            )
            for ln in lines
        ]


class ReversalStrategyAdapter:
    def __init__(self, strategy: ReversalStrategy) -> None:
        self._strategy = strategy

    def flip(self, lines: tuple[PostingLine, ...]) -> list[PostingLine]:
        return self._strategy.flip(lines)


class ReversalStrategyFactory:
    def build(self) -> ReversalStrategyAdapter:
        return ReversalStrategyAdapter(DefaultReversalStrategy())


class ReversalAuditEnvelope:
    def __init__(self, entry_id: str, memo: str | None) -> None:
        self.entry_id = entry_id
        self.memo = memo

    def label(self) -> str:
        prefix = f"REVERSAL:{self.entry_id}"
        return f"{prefix} {self.memo.strip()}".strip() if self.memo else prefix


def _forward_reversal_flip(adapter: ReversalStrategyAdapter, lines: tuple[PostingLine, ...]) -> list[PostingLine]:
    return adapter.flip(lines)
"""

_LEDGER_BLOATED_METHOD = """
    def reverse_entry(self, entry_id: str, *, memo: str | None = None) -> JournalEntry:
        original = next((e for e in self._entries if e.entry_id == entry_id), None)
        if original is None:
            raise EntryBalanceError(f"Unknown journal entry: {entry_id}")
        marker = f"REVERSAL:{entry_id}"
        if any(e.memo.startswith(marker) for e in self._entries):
            raise EntryBalanceError(f"Journal entry already reversed: {entry_id}")
        adapter = ReversalStrategyFactory().build()
        reversed_lines = _forward_reversal_flip(adapter, original.lines)
        envelope = ReversalAuditEnvelope(entry_id, memo)
        return self.post(envelope.label(), reversed_lines)
"""


def _build_live_role_response(role: str, ctx: dict[str, Any]) -> dict[str, Any]:
    if role == "architect":
        return {
            "family_id": "ledger-journal-reversal",
            "category": "feature",
            "difficulty_estimate": "medium",
            "base_commit": ctx["base_commit"],
            "objective": "Add JournalService.reverse_entry to post an offsetting double-entry reversal once per entry",
            "allowed_paths": ["src/ledger_core/journal.py"],
            "requirements": [
                {
                    "id": "R01",
                    "priority": "mandatory",
                    "behavior": "JournalService.reverse_entry(entry_id, memo=None) posts a new entry swapping debits and credits so affected account balances return to zero.",
                    "oracle": "JournalEntry returned and JournalService.balance_cents returns 0 for reversed accounts",
                    "evidence": ["src/ledger_core/journal.py:JournalService.post"],
                    "examples": [{"entry_id": "JE-00001", "balance_after": 0}],
                },
                {
                    "id": "R02",
                    "priority": "mandatory",
                    "behavior": "reverse_entry raises EntryBalanceError for unknown entry_id or if entry_id was already reversed, without appending entries.",
                    "oracle": "EntryBalanceError raised and list_entries length unchanged",
                    "evidence": ["src/ledger_core/journal.py:JournalService.list_entries"],
                    "examples": [],
                },
            ],
            "invariants": [
                {
                    "id": "I01",
                    "behavior": "Existing JournalService.post and balance_cents remain unchanged.",
                }
            ],
            "constraints": [
                {
                    "id": "C01",
                    "behavior": "Reversal memo begins with REVERSAL:<entry_id>.",
                    "kind": "compatibility",
                }
            ],
            "edge_cases": ["Reversing an unknown ID fails with EntryBalanceError."],
            "quality_policy": ctx["policy_hash"],
        }

    if role == "reference_a":
        return {
            "file_edits": [
                {
                    "path": "src/ledger_core/journal.py",
                    "old_text": "    def list_entries(self) -> list[JournalEntry]:\n        return list(self._entries)",
                    "new_text": (
                        "    def list_entries(self) -> list[JournalEntry]:\n        return list(self._entries)\n"
                        + _LEDGER_CLEAN_METHOD
                    ),
                }
            ],
            "rationale": "Direct double-entry reversal helper via structured file_edits",
        }

    if role == "reference_b":
        return {
            "file_edits": [
                {
                    "path": "src/ledger_core/journal.py",
                    "old_text": "    def list_entries(self) -> list[JournalEntry]:\n        return list(self._entries)",
                    "new_text": (
                        "    def list_entries(self) -> list[JournalEntry]:\n        return list(self._entries)\n"
                        + _LEDGER_ALT_METHOD
                    ),
                }
            ],
            "rationale": "Single-pass scan alternative reversal implementation",
        }

    if role == "reference_c":
        alt_c = (
            "\n    def reverse_entry(self, entry_id: str, *, memo: str | None = None) -> JournalEntry:\n"
            "        by_id = {entry.entry_id: entry for entry in self._entries}\n"
            "        if entry_id not in by_id:\n"
            '            raise EntryBalanceError(f"Missing entry: {entry_id}")\n'
            '        tag = f"REVERSAL:{entry_id}"\n'
            "        if any(entry.memo.startswith(tag) for entry in self._entries):\n"
            '            raise EntryBalanceError(f"Duplicate reversal: {entry_id}")\n'
            "        offsets = [\n"
            "            PostingLine(\n"
            "                account_code=ln.account_code,\n"
            "                debit_cents=ln.credit_cents,\n"
            "                credit_cents=ln.debit_cents,\n"
            "            )\n"
            "            for ln in by_id[entry_id].lines\n"
            "        ]\n"
            '        note = f"{tag} {memo.strip()}" if (memo and memo.strip()) else tag\n'
            "        return self.post(note, offsets)\n"
        )
        return {
            "file_edits": [
                {
                    "path": "src/ledger_core/journal.py",
                    "old_text": "    def list_entries(self) -> list[JournalEntry]:\n        return list(self._entries)",
                    "new_text": (
                        "    def list_entries(self) -> list[JournalEntry]:\n        return list(self._entries)\n"
                        + alt_c
                    ),
                }
            ],
            "rationale": "Index-map alternative reversal implementation for 3-reference CodeT voting",
        }

    if role == "qa_author":
        base_qa = '''"""Acceptance tests for ledger-journal-reversal."""

from __future__ import annotations

import pytest
from ledger_core.accounts import Account, AccountRegistry
from ledger_core.errors import EntryBalanceError
from ledger_core.journal import JournalService, PostingLine


def _make_svc() -> JournalService:
    reg = AccountRegistry()
    reg.register(Account("1000", "Cash", "ASSET"))
    reg.register(Account("4000", "Revenue", "REVENUE"))
    return JournalService(reg)


def test_r01_reverse_entry_zeros_balances() -> None:
    svc = _make_svc()
    orig = svc.post("Sale", [PostingLine("1000", debit_cents=5000), PostingLine("4000", credit_cents=5000)])
    rev = svc.reverse_entry(orig.entry_id, memo="refund")
    assert rev.memo == f"REVERSAL:{orig.entry_id} refund"
    assert svc.balance_cents("1000") == 0
    assert svc.balance_cents("4000") == 0


def test_r02_unknown_entry_rejected() -> None:
    svc = _make_svc()
    with pytest.raises(EntryBalanceError):
        svc.reverse_entry("JE-99999")
    assert svc.list_entries() == []
'''
        if "repair_witness" in ctx:
            # Dynamically extend current_qa_test_code to kill the surviving double-reversal mutant!
            repaired = (
                str(ctx["current_qa_test_code"]).rstrip()
                + """


def test_r02_duplicate_reversal_rejected() -> None:
    svc = _make_svc()
    orig = svc.post("Sale", [PostingLine("1000", debit_cents=1200), PostingLine("4000", credit_cents=1200)])
    svc.reverse_entry(orig.entry_id)
    before = len(svc.list_entries())
    with pytest.raises(EntryBalanceError):
        svc.reverse_entry(orig.entry_id)
    assert len(svc.list_entries()) == before
    assert svc.balance_cents("1000") == 0
"""
            )
            return {
                "test_path": "tests/test_generated_reversal.py",
                "test_code": repaired,
                "trace_matrix": {
                    "R01": ["test_r01_reverse_entry_zeros_balances"],
                    "R02": [
                        "test_r02_unknown_entry_rejected",
                        "test_r02_duplicate_reversal_rejected",
                    ],
                    "I01": ["test_r01_reverse_entry_zeros_balances"],
                    "C01": ["test_r01_reverse_entry_zeros_balances"],
                },
            }
        return {
            "test_path": "tests/test_generated_reversal.py",
            "test_code": base_qa,
            "trace_matrix": {
                "R01": ["test_r01_reverse_entry_zeros_balances"],
                "R02": ["test_r02_unknown_entry_rejected"],
                "I01": ["test_r01_reverse_entry_zeros_balances"],
                "C01": ["test_r01_reverse_entry_zeros_balances"],
            },
        }

    if role == "holdout_qa":
        return {
            "test_path": "tests/test_holdout_reversal.py",
            "test_code": '''"""Independent holdout tests for ledger-journal-reversal."""

from __future__ import annotations

import pytest
from ledger_core.accounts import Account, AccountRegistry
from ledger_core.errors import EntryBalanceError
from ledger_core.journal import JournalService, PostingLine


def test_holdout_multi_line_reversal_and_idempotency() -> None:
    reg = AccountRegistry()
    reg.register(Account("1000", "Cash", "ASSET"))
    reg.register(Account("4000", "Sales", "REVENUE"))
    reg.register(Account("2100", "TaxPayable", "LIABILITY"))
    svc = JournalService(reg)
    e = svc.post(
        "Taxed sale",
        [
            PostingLine("1000", debit_cents=1100),
            PostingLine("4000", credit_cents=1000),
            PostingLine("2100", credit_cents=100),
        ],
    )
    rev = svc.reverse_entry(e.entry_id)
    assert rev.memo == f"REVERSAL:{e.entry_id}"
    assert svc.balance_cents("1000") == 0
    assert svc.balance_cents("4000") == 0
    assert svc.balance_cents("2100") == 0
    with pytest.raises(EntryBalanceError):
        svc.reverse_entry(e.entry_id)
''',
            "trace_matrix": {},
        }

    if role == "adversary":
        return {
            "mutants": [
                {
                    "operator_name": "allow_duplicate_reversal",
                    "requirement_id": "R02",
                    "critical": True,
                    "path": "src/ledger_core/journal.py",
                    "description": "Skip duplicate reversal check (intentionally survives initial weak QA!)",
                    "find": "if any(e.memo.startswith(marker) for e in self._entries):",
                    "replace": "if False:",
                    "witness": "Calling reverse_entry twice succeeds and doubles offsetting postings instead of raising EntryBalanceError.",
                },
                {
                    "operator_name": "dont_swap_debit_credit",
                    "requirement_id": "R01",
                    "critical": True,
                    "path": "src/ledger_core/journal.py",
                    "description": "Repeat original debit/credit direction instead of swapping",
                    "find": "debit_cents=line.credit_cents,\n                credit_cents=line.debit_cents,",
                    "replace": "debit_cents=line.debit_cents,\n                credit_cents=line.credit_cents,",
                    "witness": "Account balances double instead of returning to zero.",
                },
                {
                    "operator_name": "drop_reversal_prefix",
                    "requirement_id": "C01",
                    "critical": True,
                    "path": "src/ledger_core/journal.py",
                    "description": "Omit REVERSAL:<entry_id> prefix from memo",
                    "find": 'marker = f"REVERSAL:{entry_id}"',
                    "replace": 'marker = "REV"',
                    "witness": "Reversal memo violates REVERSAL:<entry_id> constraint.",
                },
                {
                    "operator_name": "skip_unknown_check",
                    "requirement_id": "R02",
                    "critical": True,
                    "path": "src/ledger_core/journal.py",
                    "description": "Return silently instead of raising EntryBalanceError on unknown entry",
                    "find": 'raise EntryBalanceError(f"Unknown journal entry: {entry_id}")',
                    "replace": 'return JournalEntry(entry_id="JE-00000", memo="", lines=())',
                    "witness": "Unknown entry_id does not raise EntryBalanceError.",
                },
                {
                    "operator_name": "drop_custom_memo",
                    "requirement_id": "R01",
                    "critical": True,
                    "path": "src/ledger_core/journal.py",
                    "description": "Ignore caller memo parameter",
                    "find": 'final_memo = f"{marker} {memo.strip()}".strip() if memo else marker',
                    "replace": "final_memo = marker",
                    "witness": "Custom reversal memo text is dropped.",
                },
            ]
        }

    return {"approved": True, "notes": ["Verified"], "recommended_removals": []}
