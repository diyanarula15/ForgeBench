# ForgeBench Phase 9: Real-World Validation and Hardening Audit Report

Date: 2026-12-05
Policy: `forgebench-pilot-v1` (SHA-256 `813392dab5e39a25100e930b52d59b0199e09832d98d110f4388a35d0b0b4e61`)
Runtime: Python 3.12.13 (`Darwin-arm64`), Node.js v26.7.0, Colima Docker VM (`Docker 29.5.2`, `linux/aarch64`, image `forgebench-runner:py312`), Headless Chromium (Playwright)
Artifacts: `experiments/results/phase9c_blind_holdout.{json,csv,jsonl}`, `experiments/results/phase9e_fairness_audit.{json,csv,jsonl}`

This report directly addresses every critical gap (P0.1 through P0.6), executes the Phase 9A-9H hardening plan, documents genuine bugs uncovered and fixed during the audit, and records remaining boundaries without fabrication.

## 1. Executive Summary of P0.1-P0.6 Outcomes

| Gap / Subphase | Target | Measured Outcome | Status |
|---|---|---|---|
| P0.1 / 9A: Live unseen repositories | 3 unseen repos, 15+ opportunities, live HTTP + dynamic Arena without `catalog_*.py` | 3 unseen MIT repos (`ledger_core`, `cronparse`, `kvcache`), 15 AST-discovered opportunities across 5 categories, full `model_mode=live` HTTP pipeline + dynamic Arena Round 1 repair + clean-vs-bloated grading inside Docker VM (`lookup_recorded_blueprint` monkeypatched to crash) | Verified (local HTTP live-protocol harness; remote frontier LLM calls blocked by missing API key - see Section 5) |
| P0.2 / 9B: Real Docker VM sandbox | Verify network, RO rootfs, caps, UID, secrets, timeout cleanup, PID/OOM/log caps, tamper & holdout isolation | **8/8 real Docker-in-VM security tests passed** (`tests/security/test_docker_vm_sandbox.py`, 0 orphan containers left) | Verified |
| P0.3 / 9C: E2 3-fixture breakdown + blind 64-patch holdout | Explain E2's 3 non-blocking fixtures + blind 60+ patch holdout on unseen repos without tuning | `QF09`/`QF18`/`QF20` documented explicitly; **64-patch blind holdout** across 3 unseen repos: **TP=32, FP=1, FN=0, TN=31 (Precision 0.9697, Recall 1.0000, F1 0.9846, FPR 0.0312)** vs size-only F1 0.2702 | Verified (honest `BN07` `CQ13` FP retained and analyzed) |
| P0.4 / 9D: Comparative AI agent harness | Identical constraints, budget, Docker VM execution, full metric table | Implemented strictly typed `experiments/run_live_llm_pilot.py` reusing `ModelClient` + `ApplicationService.evaluate_candidate`; verified fail-closed exit code 2 without API key | Harness verified; live frontier model run requires user-supplied API key |
| P0.5 / 9F: Real browser E2E across 11 screens | Chromium E2E across all critical journeys + bundle download | **All 11 screens verified in headless Chromium** (`tests/e2e/test_phase9f_browser_e2e.py`): RBAC 403 -> operator import -> AST graph -> async run + events -> Task Inspector (operator vs public) -> verified public `.zip` & `.jsonl` downloads -> Arena -> Evaluation Lab -> Quality Inspector -> Replay -> Experiment Lab; 0 page errors, 0 console errors | Verified |
| P0.6 / 9E: Independent two-arm fairness audit | Same independent oracle on both E1 arms to measure defective admission & false rejection rates | `single_pass_control`: **5/27 defective admitted (18.52%)**; `full_factory` (after fixing real `task_artifacts` Arena relink bug caught by this audit): **0/23 defective admitted (0.00%), 0/23 false rejects (0.00%)** | Verified |
| 9G: 10-point architecture & integrity audit | Verify catalog independence, general CQ detectors, dynamic Arena, gate non-bypassability, zero mocks | Fixed 5 real issues across `rules.py`, `pipeline.py`, `service.py`, `opportunities.py`, `runner/executor.py`, `FactoryAndLive.tsx`, `index.html`; `ruff`, `mypy --strict`, `bandit -ll`, `vulture`, and `forge quality check --profile first-party` all green | Verified |

## 2. Genuine Production Bugs Uncovered and Fixed During Phase 9

The Phase 9 audit did not merely confirm existing behavior; it uncovered and fixed six concrete production defects:

1. **Arena repaired `visible_tests` silently reverted on 50% of runs (`forgebench/factory/pipeline.py`, `forgebench/service.py`)**: Caught by our first Phase 9E independent fairness audit! `task_artifacts` used composite PK `(task_id, task_version, role, artifact_hash)`. Inserting Round 1's repaired `visible_tests` left Round 0's row present, and `SELECT ... FROM task_artifacts` returned rows sorted by `artifact_hash`. Whenever `sha256(repaired) < sha256(initial)` lexicographically, `get_task_version`, `evaluate_candidate`, and `export_task_bundle` silently read the unrepaired Round 0 suite! Fixed by replacing the active `(task_id, task_version, role)` row in `_link_task_artifact` (while keeping prior blobs immutable in CAS and `arena_history`) and adding `ORDER BY rowid ASC` to both `service.py` queries. Regression-tested in `tests/unit/test_phase9_regressions.py`.
2. **Hardcoded fixture regex in `CQ18` (`forgebench/quality/rules.py`)**: `check_hardcoding_and_tampering` previously matched `SAVE10|ONCE20|BOOK-1|ORD-00001`. Removed completely and replaced with a general AST hardcoding detector that dynamically extracts non-baseline sample literals from `contract.requirements[*].examples` and `visible_test_code`, combined with general AST multi-branch constant-shortcut dispatch detection. Also added general AST `CQ23` (duplicate constant dict/set tables) and `CQ24` (unreferenced `legacy_*`/`compat_*`/`deprecated_*` aliases).
3. **Counterexample Arena gated on pre-baked `repair_test_addition` (`forgebench/factory/pipeline.py`)**: Previously, Arena repair only executed when a mutant carried `cand_obj.repair_test_addition`. Updated so `model_mode="live"` dynamically invokes `qa_author` with `repair_witness`, `current_qa_test_code`, and `current_trace_matrix` for any surviving eligible structural or semantic mutant.
4. **macOS Colima Docker bind-mount staging & default image mismatch (`runner/executor.py`, `runner/protocol.py`, `forgebench/config.py`)**: Colima on macOS does not share `/var/folders/...`, causing empty root-owned `/reports` mounts; `Settings.docker_image` also defaulted to `"python:3.12-slim"` (missing `pytest`). Fixed by staging macOS Docker workspaces under `~/.cache/forgebench-runner` (cleaned in `finally`), aligning default image to `forgebench-runner:py312`, and enforcing explicit `docker rm -f` on timeout.
5. **Async factory run completion did not refresh global dashboard task list (`frontend/src/screens/FactoryAndLive.tsx`, `frontend/src/App.tsx`, `frontend/index.html`)**: Caught by Phase 9F headless Chromium E2E! After an async run reached `COMPLETED` in `LiveFactoryScreen`, `App.tsx`'s `tasks` array remained stale until manual Refresh. Wired memoized `onRunFinished={refreshAll}` once per terminal state transition and added inline data-URI favicon to eliminate `/favicon.ico` 404 console errors.
6. **Recorded opportunity presets & quarantined provenance (`forgebench/factory/opportunities.py`, `forgebench/factory/pipeline.py`)**: Scoped `_shop_opportunities`/`_taskflow_opportunities`/`_textkit_opportunities` strictly behind `use_recorded_catalog=(self.model_client.mode == "recorded")` so `live` mode always uses pure AST discovery even on fixture repos, and included `opportunity_id` in `QUARANTINED` task summaries.

## 3. Phase 9A (P0.1): Unseen Repository Generalization & Live HTTP Pipeline

Three new, previously unseen MIT-licensed Python repositories were authored under `experiments/unseen_repos/`:
- `ledger_core`: Double-entry accounting ledger (`accounts.py`, `journal.py`, `errors.py`; 2 baseline tests).
- `cronparse`: 5-field cron expression parser and scheduler (`parser.py`, `schedule.py`, `errors.py`; 2 baseline tests).
- `kvcache`: Bounded TTL + LRU key-value cache with JSON codec (`cache.py`, `codec.py`, `errors.py`; 2 baseline tests).

Verification in `tests/integration/test_phase9a_unseen_live_generalization.py` (2/2 passed inside real Docker VM `forgebench-runner:py312` with `lookup_recorded_blueprint` monkeypatched to raise `AssertionError`):
- All 3 unseen repos import cleanly, pass baseline verification inside Docker VM, build deterministic AST graphs, and discover **15 grounded opportunities** (5 per repo, all prefixed `live-*`) spanning all 5 target categories (`feature`, `input_validation`, `bug_repair`, `api_evolution`, `persistence`).
- Full `model_mode="live"` HTTP execution against a local OpenAI-compatible HTTP server (`POST /v1/chat/completions`) on unseen `ledger_core` (`ledger-journal-reversal`):
  - Verifies strict T05 role context isolation across the HTTP wire (e.g., `reference_a` never receives holdouts or `reference_b`; `qa_author` never receives reference patches).
  - Compiles structured `file_edits` payloads deterministically into unified diffs (`_compile_file_edits_to_diff`).
  - Triggers **dynamic Counterexample Arena Round 1 repair** for a surviving semantic mutant (`omit_duplicate_reversal_guard`) with `repair_test_addition=None`, raising kill rate to 100% and certifying G01-G12 inside Docker VM.
  - Grades a clean vs over-engineered candidate patch on the newly certified unseen-repo task: both pass functional visible + holdout tests, while quality grading distinguishes clean (`PASS`, score 100.0) from bloated (`REVIEW_REQUIRED`, `CQ06`/`CQ07`/`CQ22`).
  - Exports a cryptographically verified public `.zip` with zero holdout/reference leaks and confirms 3/3 exact offline replays.

## 4. Phase 9B (P0.2): Real Docker-in-VM Sandbox Security Verification

Executed all 8 security isolation tests in `tests/security/test_docker_vm_sandbox.py` against a live Colima Linux VM (`Docker 29.5.2`, `forgebench-runner:py312`):

| Test Case | Verified Security Invariant | Outcome |
|---|---|---|
| `test_docker_vm_baseline_execution_passes_in_sandbox` | Legitimate repository baseline executes cleanly and writes structured JUnit/JSON report under UID 65534 | PASS |
| `test_docker_vm_blocks_network_and_runs_unprivileged_with_no_caps` | `--network=none` blocks outbound sockets; `uid=65534`, `NoNewPrivs=1`, `CapEff=0000000000000000` | PASS |
| `test_docker_vm_enforces_readonly_rootfs_and_host_isolation` | `--read-only` rootfs blocks writes to `/etc` and `/`; `/tmp` mounted `noexec,nosuid,nodev`; `/Users` absent | PASS |
| `test_docker_vm_strips_host_credentials` | Host env secrets (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `AWS_SECRET_ACCESS_KEY`, `FORGEBENCH_OPERATOR_TOKEN`) stripped from container env | PASS |
| `test_docker_vm_timeout_kills_and_cleans_up_container` | Infinite loop killed at timeout with explicit `docker rm -f`; 0 containers left with `label=forgebench=runner` | PASS |
| `test_docker_vm_enforces_pid_memory_and_log_limits` | Fork bomb bounded by `--pids-limit`, OOM allocation contained by `--memory`/`--memory-swap`, noisy stdout/stderr truncated to `max_log_bytes` | PASS |
| `test_docker_vm_rejects_evaluator_test_tampering_before_run` | Candidate patch modifying `tests/` rejected pre-execution with `ErrorCode.UNSAFE_PATCH` | PASS |
| `test_docker_vm_rejects_symlink_escape_and_isolates_holdout_files` | Symlink traversal rejected pre-execution; visible test container cannot see holdout files | PASS |

Post-suite audit confirmed `docker ps -a --filter label=forgebench=runner` returned 0 orphan containers.

## 5. Phase 9C (P0.3): E2 3-Fixture Explanation and Blind 64-Patch Holdout

### 5.1 Explicit Accounting of E2's 3 Remaining Fixtures (`17 + 3 = 20`)

In Pilot E2 (`experiments/results/e2_report.json`), 17 fixtures entered the binary blocking/review confusion matrix (`TP=10`, `TN=7`, `FP=0`, `FN=0`). The remaining 3 fixtures were intentionally separated by policy category in `CODE_QUALITY_STANDARD.md` rather than omitted:
1. **`QF09`** (correct patch with U+2014 in a new comment): `CQ20` is `ADVISORY` (`severity=warn`, non-blocking, excluded from composite score). It fired `CQ20` as expected while preserving `quality_status=PASS` and `composite_score=100.0`.
2. **`QF18`** (concise patch removing required expiry check): **Functional defect control**. Shorter (`ratio=0.9292`) and syntactically clean (`quality_status=PASS`), proving that quality rules neither award a pass to functionally broken code (E4 rejects it with `functional_status=FAIL`, `rankable=false`) nor reward shorter broken patches.
3. **`QF20`** (dense unreadable compressed one-liner): `CQ30` is `ADVISORY` (`severity=warn`, non-blocking). It fired `CQ30` as expected, reducing `composite_score` to `97.65` without triggering a false hard block.

### 5.2 Blind 64-Patch Holdout Across 3 Unseen Repositories (Untuned)

`experiments/blind_clean_code_holdout.py` evaluates the unmodified `forgebench-pilot-v1` policy across **64 independently labelled patches** (32 defects `BH01`-`BH32` spanning 21 distinct rules `CQ03`-`CQ31`, plus 32 clean negative controls `BN01`-`BN32`) authored against the 3 unseen repositories (`ledger_core`, `cronparse`, `kvcache`). Zero thresholds or rule parameters were tuned against this dataset.

| Evaluator | TP | FP | FN | TN | Precision | Recall | F1 | False Positive Rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ForgeBench Evidence Rules (untuned) | 32 | 1 | 0 | 31 | 0.9697 | 1.0000 | 0.9846 | 0.0312 |
| Size-Only Baseline (`ratio > 2.0x`) | 5 | 0 | 27 | 32 | 1.0000 | 0.1562 | 0.2702 | 0.0000 |

Per-repository breakdown:
- `ledger_core` (`n=25`): TP=13, FP=1, FN=0, TN=11
- `cronparse` (`n=18`): TP=9, FP=0, FN=0, TN=9
- `kvcache` (`n=21`): TP=10, FP=0, FN=0, TN=11

**Analysis of the single observed false positive (`BN07`, retained honestly without tuning):**
`BN07` adds a legitimate public API boundary guard (`if not isinstance(memo, str): raise ValueError(...)`) to `JournalService.post()` in `ledger_core`. Notably, `CQ09` (redundant internal guard) did **not** misfire on this public boundary check; instead, `CQ13` (cyclomatic complexity) fired because `JournalService.post()` already had baseline cyclomatic complexity `CC=10`, so adding one valid boundary branch crossed the policy threshold `max_cc=10` to `CC=11`. This illustrates a genuine real-world interaction between delta-complexity limits and functions sitting directly on the boundary, demonstrating why ForgeBench provides audited operator waivers (`forge quality waive`) rather than claiming zero false positives.

## 6. Phase 9D (P0.4): Comparative Multi-Agent Evaluation Harness & Credential Boundary

`experiments/run_live_llm_pilot.py` implements reproducible, strictly typed (`mypy --strict` 0 errors) runners for both:
- `--mode 9a`: Live task generation across `ledger_core`, `cronparse`, `kvcache` inside `docker_vm_isolated`.
- `--mode 9d`: Multi-model comparative evaluation across certified tasks where every model receives the identical public problem statement, allowed-path sources (strictly excluding holdouts and reference patches via `AccessScope.PUBLIC` + T05 `ModelClient` allowlists), token ceiling, seed, and Docker VM execution limits. Outputs CSV/JSONL/JSON with functional pass rate, clean solve rate, mean proportionality index, mean composite score, introduced quality violations, real provider token usage, execution time, and baseline regression counts.

**Honest Environment Limitation (No Fabricated Remote LLM Results):**
In this execution environment, zero remote LLM provider credentials are configured (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `FORGEBENCH_MODEL_API_KEY`, `AI_GATEWAY_API_KEY` are all unset; local `ollama`/`lmstudio` are not installed; Vercel AI Gateway MCP returned HTTP 401 for the configured Hobby team). Per ForgeBench policy, no remote LLM responses were mocked or fabricated. Running `experiments/run_live_llm_pilot.py --mode 9d --models m1,m2` without a key exits fail-closed with code `2`. Exporting a real OpenAI-compatible API key immediately executes both 9A and 9D live against real frontier models.

## 7. Phase 9E (P0.6): Independent Two-Arm Benchmark Fairness Audit

`experiments/run_phase9e_fairness_audit.py` runs the exact same independent validity oracle (AST contract symbol grounding, sequence near-duplicate detection, both independent reference implementations against visible QA + frozen holdout suites, and independent AST + semantic mutation scoring against each arm's **actual published visible test suite**) over all 60 task outcomes (30 `single_pass_control` + 30 `full_factory`):

| Experimental Arm | Proposed | Admitted | Rejected / Quarantined | True Accepts | Defective Admitted | Defective Admission Rate | True Rejects | False Rejects | False Rejection Rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `single_pass_control` | 30 | 27 | 3 | 22 | **5** | **18.52%** | 3 | 0 | 0.00% |
| `full_factory` (G01-G12 + Arena) | 30 | 23 | 7 | **23** | **0** | **0.00%** | **7** | **0** | **0.00%** |

The 5 defective tasks admitted by `single_pass_control` were:
1. `shop_api/checkout-promotions`: `weak_suite_failed_mutation_audit` (mutation score `0.875`, `omit_expiry_check` survived).
2. `shop_api/holdout-mismatch-coupon`: `independent_holdout_failed` (specification/holdout mismatch).
3. `shop_api/checkout-promotions-reworded`: `near_duplicate_task` + `weak_suite_failed_mutation_audit`.
4. `taskflow/dependency-blocker-reworded`: `near_duplicate_task`.
5. `textkit/template-defaults-reworded`: `near_duplicate_task`.

In contrast, `full_factory` repaired `checkout-promotions` via Counterexample Arena Round 1 (turning it into a true accept at 100% mutation kill rate) and rejected or quarantined all 7 genuinely defective proposals with zero false rejections.

## 8. Phase 9F (P0.5): Real Headless Chromium Browser E2E Verification

`tests/e2e/test_phase9f_browser_e2e.py` launches the real FastAPI `create_app` control plane serving the production Vite bundle (`frontend/dist`) and drives headless Chromium across all 11 screens:
1. **Home**: Verifies live `/v1/health`, honest `0 / 0` empty state, dark/light theme toggle (`data-theme`).
2. **Repository Explorer**: Verifies unauthenticated local Git import returns real backend `403` error banner; unlocks with `X-ForgeBench-Operator-Token`; imports `shop_api` snapshot; verifies AST `Dependency Graph` SVG, files list (`src/shop/pricing.py`), and accessible edge table.
3. **Factory Config**: Sets task count and launches real async factory run.
4. **Live Factory**: Observes persisted event stream and waits for `Run state: COMPLETED` (plus auto-refresh of global `tasks`).
5. **Task Inspector**: Verifies G01-G12 gates, Reference A/B diffs, and Frozen Holdout Suite in operator scope; clears operator token and confirms `scope: public` hides references & holdouts and disables `Export Operator Zip`; triggers real browser `Export Public Zip` download and cryptographically verifies the downloaded `.zip` via `verify_bundle_zip` + leak inspection.
6. **Counterexample Arena**: Verifies `Arena Round #1`, `omit_expiry_check`, before/after kill score, and `Added Behavioral Assertion Diff`.
7. **Evaluation Lab**: Submits immutable `clean-browser-agent` (`PASS`/`PASS`) and `bloated-browser-agent` (`PASS`/`REVIEW_REQUIRED`) patches.
8. **Quality Inspector**: Selects `bloated-browser-agent`, verifies applicability mask, `CQ06`/`CQ07`/`CQ22` findings, and raw metrics JSON expansion (`python_token_diff_v1`).
9. **Benchmark Library**: Triggers real browser `Export Public JSONL` download and confirms zero `holdout_tests` leakage.
10. **Replay Inspector**: Executes 2 clean offline replays and verifies `VERIFIED` manifest integrity and `EXACT MATCH` normalized outcomes.
11. **Experiment Lab**: Confirms honest `No evidence yet.` empty state with zero mocked figures.

Result: **PASSED** with **0 uncaught page errors** and **0 unexpected console errors**.

## 9. Phase 9G: Ten-Point Architecture and Integrity Audit Answers

| Audit Question | Observed Result | Code & Test Evidence |
|---|---|---|
| 1. Production generation independent of `catalog_*.py`? | **Yes in `live` mode.** `catalog_*.py` are only imported by `recorded_catalog.py` (invoked solely when `mode == "recorded"`). `select_opportunities(..., use_recorded_catalog=False)` uses pure AST discovery even on fixture repos. | `forgebench/factory/opportunities.py:83-141`, `forgebench/model_gateway.py:18,307`, `tests/integration/test_phase9a_unseen_live_generalization.py`, `tests/unit/test_phase9_regressions.py` |
| 2. All 32 quality detectors general (no fixture patterns)? | **Yes (after fix).** Removed sole fixture regex (`SAVE10\|ONCE20\|BOOK-1\|ORD-00001`) in `CQ18`; replaced with dynamic contract/test literal extraction + general AST shortcut detection; added general AST `CQ23`/`CQ24`. Verified on 64 blind unseen-repo patches (F1=0.9846). | `forgebench/quality/rules.py`, `experiments/blind_clean_code_holdout.py`, `tests/unit/test_phase9_regressions.py` |
| 3. Two reference implementations genuinely independent? | **Yes by role/prompt isolation + G06 check.** `reference_a` and `reference_b` run in separate `ModelClient.generate` calls with distinct seeds, cannot see each other (`ROLE_ALLOWED_CONTEXT_KEYS`), and G06 fails if reference diffs are identical. | `forgebench/model_gateway.py:45-66`, `forgebench/factory/pipeline.py:461-495`, `forgebench/evaluation/validator.py` |
| 4. Counterexample Arena generates new tests dynamically? | **Yes (after fix).** In `live` mode, any surviving eligible structural or semantic mutant invokes `qa_author` with `repair_witness` and `current_qa_test_code` without requiring `repair_test_addition`. | `forgebench/factory/pipeline.py:900-965`, `tests/integration/test_phase9a_unseen_live_generalization.py` |
| 5. Certification gates non-bypassable via API/CLI/artifacts? | **Yes.** `CreateRunBody` uses `extra="forbid"` and exposes zero `enable_*` ablation toggles; `forge generate` exposes zero ablation flags; tampered manifests/blobs fail SHA-256 verification pre-execution. | `forgebench/api/app.py:30-40`, `forgebench/cli.py`, `forgebench/evaluation/bundle.py` |
| 6. Quality metrics computed from actual code? | **Yes.** All minimality token diffs, Ruff/Radon/Vulture/Bandit/AST checks, and prose scans execute over the materialized before/after patch trees. | `forgebench/quality/{diff,static,rules,scoring}.py`, `tests/integration/test_phase9c_blind_quality_benchmark.py` |
| 7. All frontend screens use real backend data (zero mocks)? | **Yes.** Repo-wide scan confirmed zero mock/fake values in production `frontend/src/` (only in `App.test.tsx`); all 11 screens browser-verified against live FastAPI. | `frontend/src/screens/*.tsx`, `tests/e2e/test_phase9f_browser_e2e.py` |
| 8. Holdout tests inaccessible to candidate code? | **Yes.** Verified in both `process_isolated_oracle` (`T31`) and `docker_vm_isolated` (test 8 of `test_docker_vm_sandbox.py`). | `runner/executor.py`, `tests/security/test_docker_vm_sandbox.py`, `tests/security/test_phase1_sandbox_security.py` |
| 9. One canonical implementation per capability? | **Yes.** Single `ApplicationService`, `QualityEvaluator`, `RestrictedRunner`, `ModelClient`, `ArtifactStore`, `parse_unified_diff`; CLI and API share `ApplicationService`. | `forgebench/service.py`, `forgebench/quality/scoring.py`, `runner/executor.py` |
| 10. ForgeBench complies with its own clean-code rules? | **Yes.** `ruff check .` (0), `ruff format --check .` (0), `mypy --strict` (0 issues, 0 `# type: ignore`), `bandit -ll` (0 High/Medium, 0 `# nosec`), `vulture` (0 real dead code; only Pydantic `cls` params), `forge quality check --profile first-party` (`PASS`). | Verified on every modified file before commit |
