"""Harbor verifier script computing exact Track 1 reward without XML or runtime installs."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

TESTS_DIR = Path("/tests")
LOGS_DIR = Path("/logs/verifier")
WORK_DIR = Path("/tmp/forgebench_verifier_tests")

CONFTEST_SRC = """
import json
from pathlib import Path

_OUTCOMES = {}

def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when in ("setup", "teardown") and report.failed):
        prev = _OUTCOMES.get(report.nodeid)
        if prev != "failed":
            _OUTCOMES[report.nodeid] = report.outcome

def pytest_sessionfinish(session, exitstatus):
    out = getattr(session.config.option, "fb_outcome_file", None)
    if out:
        Path(out).write_text(json.dumps(_OUTCOMES, indent=2), encoding="utf-8")

def pytest_addoption(parser):
    parser.addoption("--fb-outcome-file", action="store", default=None)
"""


def run_pytest(
    targets: list[str], outcome_path: Path, cwd: Path, plugin_dir: Path | None
) -> tuple[int, dict[str, str], str]:
    cmd = [sys.executable, "-m", "pytest", "-q", "-o", "addopts=-m 'not stress'"]
    if plugin_dir is not None:
        cmd.extend(["-p", "fb_outcome_plugin", f"--fb-outcome-file={outcome_path}"])
    cmd.extend(targets)
    env = dict(**__import__("os").environ)
    if plugin_dir is not None:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{plugin_dir}:{existing}" if existing else str(plugin_dir)
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, env=env)
    outcomes: dict[str, str] = {}
    if outcome_path.is_file():
        outcomes = json.loads(outcome_path.read_text(encoding="utf-8"))
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return proc.returncode, outcomes, combined[-6000:]


def main() -> int:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    (WORK_DIR / "fb_outcome_plugin.py").write_text(CONFTEST_SRC, encoding="utf-8")
    feature_copy = WORK_DIR / "test_feature.py"
    shutil.copy2(TESTS_DIR / "test_feature.py", feature_copy)

    fail_to_pass: list[str] = json.loads(
        (TESTS_DIR / "fail_to_pass.json").read_text(encoding="utf-8")
    )
    pass_to_pass: list[str] = json.loads(
        (TESTS_DIR / "pass_to_pass.json").read_text(encoding="utf-8")
    )

    reg_rc, reg_outcomes, reg_tail = run_pytest(
        pass_to_pass,
        LOGS_DIR / "regression_outcomes.json",
        Path("/app"),
        WORK_DIR,
    )
    reg_failed = [k for k, v in reg_outcomes.items() if v != "passed" and v != "skipped"]
    reg_passed = [k for k, v in reg_outcomes.items() if v == "passed"]

    feat_rc, feat_outcomes, feat_tail = run_pytest(
        [str(feature_copy)],
        LOGS_DIR / "feature_outcomes.json",
        Path("/app"),
        WORK_DIR,
    )

    matched_feature_passed = 0
    feature_status: dict[str, str] = {}
    for expected_id in fail_to_pass:
        suffix = expected_id.split("::", 1)[-1]
        matched_outcome = "failed"
        for nodeid, outcome in feat_outcomes.items():
            if nodeid.endswith(f"::{suffix}") or nodeid == expected_id:
                matched_outcome = outcome
                break
        feature_status[expected_id] = matched_outcome
        if matched_outcome == "passed":
            matched_feature_passed += 1

    total_feature = len(fail_to_pass)
    if reg_rc != 0 or len(reg_failed) > 0 or len(reg_passed) == 0:
        reward = 0.0
    elif total_feature > 0 and matched_feature_passed == total_feature and feat_rc == 0:
        reward = 1.0
    elif total_feature > 0:
        reward = round(matched_feature_passed / total_feature, 4)
    else:
        reward = 0.0

    (LOGS_DIR / "reward.txt").write_text(f"{reward}\n", encoding="utf-8")
    summary = {
        "reward": reward,
        "regression_exit_code": reg_rc,
        "regression_passed_count": len(reg_passed),
        "regression_failed_count": len(reg_failed),
        "regression_failed_ids": reg_failed[:20],
        "feature_exit_code": feat_rc,
        "feature_passed_count": matched_feature_passed,
        "feature_total_count": total_feature,
        "feature_status": feature_status,
        "regression_log_tail": reg_tail,
        "feature_log_tail": feat_tail,
    }
    (LOGS_DIR / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "reward": reward,
                "feature_passed": matched_feature_passed,
                "feature_total": total_feature,
                "regression_passed": len(reg_passed),
                "regression_failed": len(reg_failed),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
