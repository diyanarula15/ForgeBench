"""Phase 9E (P0.6): Independent fairness and defective-task admission audit across BOTH E1 arms."""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
from pathlib import Path

from fixtures.materialize import materialize_fixture_repo
from forgebench.config import AccessScope, load_settings
from forgebench.domain.models import EnvironmentSpec, GateStatus, TaskContract
from forgebench.evaluation.mutation import check_g08_strength, evaluate_mutants
from forgebench.factory.contracts import validate_contract_against_graph
from forgebench.factory.diversity import (
    TaskFingerprint,
    check_g11_diversity,
    compute_task_fingerprint,
)
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.factory.recorded_catalog import lookup_recorded_blueprint
from forgebench.model_gateway import SemanticMutantProposal
from forgebench.quality.diff import apply_patch_safely
from forgebench.service import ApplicationService
from runner.protocol import ExecutionRequest, ResourceLimits

REPO_ROOT = Path(__file__).resolve().parents[1]


def _extract_opportunity_id(det: dict[str, object]) -> str:
    task_obj = det.get("task")
    if isinstance(task_obj, dict):
        summary = task_obj.get("summary")
        if isinstance(summary, dict):
            return str(summary.get("opportunity_id", ""))
    return ""


def _parse_semantic_mutants(raw: object) -> list[SemanticMutantProposal]:
    if not isinstance(raw, list):
        return []
    out: list[SemanticMutantProposal] = []
    for item in raw:
        if isinstance(item, dict):
            out.append(SemanticMutantProposal.model_validate(item))
    return out


def _audit_arm_tasks(
    *,
    arm_name: str,
    svc: ApplicationService,
    repo_name: str,
    repo_id: str,
    repo_dir: Path,
    env_spec: EnvironmentSpec,
    run_tasks: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Independently audit EVERY task produced by an arm using the exact same oracle."""
    graph = svc.get_repository_graph(repo_id)
    policy = svc.default_policy
    seen_fps: list[TaskFingerprint] = []
    audited_rows: list[dict[str, object]] = []

    for task in run_tasks:
        tid = str(task["task_id"])
        admitted = task["state"] == "CERTIFIED"
        det = svc.get_task_version(tid, 1, scope=AccessScope.OPERATOR)
        contract = TaskContract.model_validate(det["contract"])
        opp_id = _extract_opportunity_id(det)

        # 1. Independent AST contract symbol validation
        c_val = validate_contract_against_graph(contract, graph)
        contract_valid = c_val.valid

        # 2. Independent diversity duplicate check across the arm's task sequence
        fp = compute_task_fingerprint(tid, contract)
        g11 = check_g11_diversity(fp, seen_fps, policy)
        is_duplicate = g11.status == GateStatus.FAIL
        if contract_valid and not is_duplicate:
            seen_fps.append(fp)

        # 3. Independent visible + holdout + mutation oracle on this arm's actual published QA suite
        visible_refs_passed: bool | None = None
        holdout_passed: bool | None = None
        mutation_passed: bool | None = None
        mutation_score: float | None = None
        defects: list[str] = []

        if not contract_valid:
            defects.append("invalid_contract_evidence")
        if is_duplicate:
            defects.append("near_duplicate_task")

        bp = lookup_recorded_blueprint(
            opp_id,
            snapshot_dir=repo_dir,
            base_commit=contract.base_commit,
            policy_hash=policy.policy_hash(),
        )
        if contract_valid and bp is not None and "reference_a" in bp:
            vis_obj = det.get("visible_tests")
            actual_qa_code = (
                vis_obj if isinstance(vis_obj, str) and vis_obj else str(bp["qa_test_code"])
            )
            qa_path = str(bp["qa_test_path"])
            holdout_path = str(bp["holdout_test_path"])
            holdout_code = str(bp["holdout_test_code"])
            ref_a = str(bp["reference_a"])
            ref_b = str(bp["reference_b"])

            with tempfile.TemporaryDirectory(prefix="fb_audit_") as td:
                base_dir = Path(td) / "base"
                shutil.copytree(
                    repo_dir, base_dir, ignore=shutil.ignore_patterns(".git", "__pycache__")
                )
                if contract.mutated_base_patch:
                    apply_patch_safely(
                        base_dir, contract.mutated_base_patch, allow_test_edits=False
                    )

                limits = ResourceLimits(
                    timeout_seconds=15, memory_mb=512, cpu_count=1, pid_limit=64
                )

                # Check BOTH independent reference implementations against visible QA and frozen holdout
                vis_ok_all = True
                hold_ok_all = True
                for ref_label, rpatch in (("ref_a", ref_a), ("ref_b", ref_b)):
                    vrep, _ = svc.runner_client.run_and_record(
                        ExecutionRequest(
                            snapshot_dir=base_dir,
                            test_argv=[env_spec.test_argv[0], "-m", "pytest", qa_path],
                            patch_text=rpatch,
                            extra_files={qa_path: actual_qa_code},
                            allowed_patch_paths=contract.allowed_paths,
                            limits=limits,
                            isolation_mode=env_spec.isolation_mode,
                        ),
                        role=f"independent_audit_visible_{ref_label}",
                        task_id=None,
                        task_version=None,
                    )
                    if vrep.exit_code != 0 or vrep.failed_count > 0 or vrep.error_count > 0:
                        vis_ok_all = False

                    hrep, _ = svc.runner_client.run_and_record(
                        ExecutionRequest(
                            snapshot_dir=base_dir,
                            test_argv=[env_spec.test_argv[0], "-m", "pytest", holdout_path],
                            patch_text=rpatch,
                            extra_files={holdout_path: holdout_code},
                            allowed_patch_paths=contract.allowed_paths,
                            limits=limits,
                            isolation_mode=env_spec.isolation_mode,
                        ),
                        role=f"independent_audit_holdout_{ref_label}",
                        task_id=None,
                        task_version=None,
                    )
                    if hrep.exit_code != 0 or hrep.failed_count > 0 or hrep.error_count > 0:
                        hold_ok_all = False

                visible_refs_passed = vis_ok_all
                holdout_passed = hold_ok_all
                if not vis_ok_all:
                    defects.append("independent_reference_visible_disagreement")
                if not hold_ok_all:
                    defects.append("independent_holdout_failed")

                # Independent mutation audit against THIS arm's actual published visible QA suite
                sems = _parse_semantic_mutants(bp.get("semantic_mutants"))
                mut_records, _ = evaluate_mutants(
                    task_id=tid,
                    task_version=1,
                    base_snapshot_dir=base_dir,
                    ref_a_patch=ref_a,
                    qa_test_path=qa_path,
                    qa_test_code=actual_qa_code,
                    contract=contract,
                    semantic_proposals=sems,
                    env_spec=env_spec,
                    runner_client=svc.runner_client,
                    policy=policy,
                    db=svc.db,
                )
                g08 = check_g08_strength(mut_records, policy)
                mutation_passed = g08.status == GateStatus.PASS
                elig = [m for m in mut_records if m.eligible]
                killed = [m for m in elig if m.status.value == "KILLED"]
                mutation_score = round(len(killed) / len(elig), 4) if elig else 0.0
                if not mutation_passed:
                    defects.append("weak_suite_failed_mutation_audit")

        truly_defective = bool(defects)
        if admitted and not truly_defective:
            verdict = "true_accept"
        elif admitted and truly_defective:
            verdict = "false_accept_defective"
        elif (not admitted) and truly_defective:
            verdict = "true_reject"
        else:
            verdict = "false_reject_valid"

        audited_rows.append(
            {
                "arm": arm_name,
                "repo": repo_name,
                "family_id": contract.family_id,
                "opportunity_id": opp_id,
                "arm_state": str(task["state"]),
                "admitted": admitted,
                "contract_valid": contract_valid,
                "is_duplicate": is_duplicate,
                "visible_refs_passed": visible_refs_passed,
                "holdout_passed": holdout_passed,
                "mutation_passed": mutation_passed,
                "mutation_score": mutation_score,
                "independent_defects": defects,
                "truly_defective": truly_defective,
                "audit_verdict": verdict,
            }
        )
    return audited_rows


def run_fairness_audit(export_dir: Path) -> dict[str, object]:
    repos = ("shop_api", "taskflow", "textkit")
    all_rows: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="fb_phase9e_") as td:
        tp = Path(td)
        for arm_name, is_control in (("single_pass_control", True), ("full_factory", False)):
            svc = ApplicationService(
                settings=load_settings(workspace_root=REPO_ROOT, data_dir=tp / f"db_{arm_name}")
            )
            for rname in repos:
                rdir, _ = materialize_fixture_repo(
                    REPO_ROOT / "fixtures/repos" / rname, tp / f"{arm_name}_{rname}"
                )
                imp = svc.import_repository(str(rdir))
                repo_obj = imp["repository"]
                assert isinstance(repo_obj, dict)
                rid = str(repo_obj["id"])
                env_spec = EnvironmentSpec.model_validate(imp["environment"])
                cfg = (
                    FactoryRunConfig(
                        repository_id=rid,
                        count=10,
                        seed=42,
                        replay_runs=1,
                        enable_reference_b=False,
                        enable_mutation=False,
                        enable_arena=False,
                        enable_holdout=False,
                        enable_quality=False,
                        enable_diversity=False,
                    )
                    if is_control
                    else FactoryRunConfig(repository_id=rid, count=10, seed=42, replay_runs=1)
                )
                run_res = svc.create_factory_run(cfg)
                tasks_list = run_res["tasks"]
                assert isinstance(tasks_list, list)
                all_rows.extend(
                    _audit_arm_tasks(
                        arm_name=arm_name,
                        svc=svc,
                        repo_name=rname,
                        repo_id=rid,
                        repo_dir=rdir,
                        env_spec=env_spec,
                        run_tasks=tasks_list,
                    )
                )

    def _summarize(arm: str) -> dict[str, object]:
        rows = [r for r in all_rows if r["arm"] == arm]
        ta = sum(1 for r in rows if r["audit_verdict"] == "true_accept")
        fa = sum(1 for r in rows if r["audit_verdict"] == "false_accept_defective")
        tr = sum(1 for r in rows if r["audit_verdict"] == "true_reject")
        fr = sum(1 for r in rows if r["audit_verdict"] == "false_reject_valid")
        admitted = ta + fa
        rejected = tr + fr
        return {
            "proposed": len(rows),
            "admitted": admitted,
            "rejected_or_quarantined": rejected,
            "true_accepts": ta,
            "defective_admitted": fa,
            "defective_admission_rate": round(fa / max(1, admitted), 4),
            "true_rejects": tr,
            "false_rejects": fr,
            "false_rejection_rate": round(fr / max(1, ta + fr), 4),
            "defective_admitted_tasks": [
                {
                    "repo": r["repo"],
                    "family_id": r["family_id"],
                    "opportunity_id": r["opportunity_id"],
                    "defects": r["independent_defects"],
                }
                for r in rows
                if r["audit_verdict"] == "false_accept_defective"
            ],
            "false_rejected_tasks": [
                {
                    "repo": r["repo"],
                    "family_id": r["family_id"],
                    "opportunity_id": r["opportunity_id"],
                }
                for r in rows
                if r["audit_verdict"] == "false_reject_valid"
            ],
        }

    report: dict[str, object] = {
        "experiment": "phase9e_independent_fairness_audit",
        "repos": list(repos),
        "single_pass_control": _summarize("single_pass_control"),
        "full_factory": _summarize("full_factory"),
        "rows": all_rows,
    }
    export_dir.mkdir(parents=True, exist_ok=True)
    (export_dir / "phase9e_fairness_audit.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    with (export_dir / "phase9e_fairness_audit.jsonl").open("w", encoding="utf-8") as jf:
        for r in all_rows:
            jf.write(json.dumps(r, sort_keys=True) + "\n")
    fieldnames = list(all_rows[0].keys())
    with (export_dir / "phase9e_fairness_audit.csv").open("w", encoding="utf-8", newline="") as cf:
        w = csv.DictWriter(cf, fieldnames=fieldnames)
        w.writeheader()
        for r in all_rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, list) else v) for k, v in r.items()})
    return report


if __name__ == "__main__":
    out = run_fairness_audit(REPO_ROOT / "experiments" / "results")
    print(
        json.dumps(
            {
                "single_pass_control": out["single_pass_control"],
                "full_factory": out["full_factory"],
            },
            indent=2,
        )
    )
