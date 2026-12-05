# ForgeBench Pilot Benchmark Report (E1-E5)

Date: 2026-12-05
Policy: `forgebench-pilot-v1` (SHA-256 `813392dab5e39a25100e930b52d59b0199e09832d98d110f4388a35d0b0b4e61`)
Runtime: Python 3.12.13 (`Darwin-arm64`), Node.js v26.7.0, `model_mode=recorded`, `runner_mode=trusted_local_subprocess` (`lower_assurance_trusted_local`)
Data exports: `experiments/results/e{1..5}_report.json`, `e{1..5}_rows.csv`, `e{1..5}_rows.jsonl`, `sample_public_bundle.zip`, `sample_public_bundle_summary.json`, `demo_walkthrough.txt`

## 1. E1: Factory Reliability vs Single-Pass Control

Executed across all 3 curated MIT fixture repositories (`shop_api`, `taskflow`, `textkit`) with 10 proposals per repository (30 total) in isolated arm databases (`wall_seconds=332.79s`, `report_hash=7eedb3db97c60dc09ca2c61ca83798cacbca5281048800c446fd17b7ea5dfae7`).

| Arm | Proposed | Certified | Rejected | Quarantined | Infra Error | Arena Repairs | Yield |
|---|---:|---:|---:|---:|---:|---:|---:|
| Full Factory (G01-G12) | 30 | 23 | 6 | 1 | 0 | 1 | 76.67% |
| Single-Pass Control | 30 | 27 | 3 | 0 | 0 | 0 | 90.00% (unverified) |

Per-repository full-factory breakdown:
- `shop_api`: 7 certified, 2 rejected (`underspecified-shipping` missing symbol, `checkout-promotions-reworded` near-duplicate), 1 quarantined (`holdout-mismatch-coupon`), 1 Arena repair (`checkout-promotions` expired-code mutant).
- `taskflow`: 8 certified, 2 rejected (`taskflow-missing-symbol`, `dependency-blocker-reworded`), 0 quarantined.
- `textkit`: 8 certified, 2 rejected (`textkit-missing-symbol`, `template-defaults-reworded`), 0 quarantined.

Certified tasks span all 5 target categories: `feature` (6), `input_validation` (6), `api_evolution` (5), `bug_repair` (3), `persistence` (3). The single-pass control admitted all 3 reworded near-duplicates, the holdout-mismatch task, and the unrepaired weak `checkout-promotions` suite.

## 2. E2: Clean-Code Discrimination on QF01-QF20

Executed live across all 20 audited quality fixtures (`wall_seconds=34.87s`, `report_hash=289ae4ea` / `e2_report.json`), including live `G07`/`CQ28` weak-test detection (QF14), live published performance workload measurement (QF15: `performance_status=review`), and live migration tracking (QF16: `migration_semantic_edits=9`, `ratio=1.0`, `PASS`).

| Evaluator | TP | FP | FN | TN | Precision | Recall | F1 | Negative-Control FPR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ForgeBench Evidence Rules (CQ01-CQ32) | 10 | 0 | 0 | 7 | 1.0000 | 1.0000 | 1.0000 | 0.0000 |
| Size-Only Baseline (`ratio > 2.0x`) | 1 | 0 | 9 | 7 | 1.0000 | 0.1000 | 0.1818 | 0.0000 |

Advisory/non-blocking checks confirmed on the remaining 3 fixtures:
- QF09 (comment with U+2014): `PASS`, `composite_score=100.0`, `CQ20` advisory emitted without score penalty.
- QF18 (concise patch omitting expiry check): quality `PASS` (ratio `0.9292`), rejected functionally by holdout suite in E4 (`rankable=false`).
- QF20 (dense unreadable one-liner): `CQ30` advisory emitted (`composite_score=97.65`), no length bonus.

## 3. E3: Gate Ablations (`shop_api`, 10 Proposals per Isolated Arm)

Each ablation ran in an isolated SQLite store (`wall_seconds=454.50s`, `report_hash=cf4fcbf5fdd814c693496f8ac7a7eb985fe3a5b9128ab2e70803f1e006320322`).

| Ablation | Attempted | Certified | Rejected | Quarantined | Arena Repairs | Yield | Observed Effect |
|---|---:|---:|---:|---:|---:|---:|---|
| `full_factory` | 10 | 7 | 2 | 1 | 1 | 70.0% | Baseline with all gates active |
| `no_mutation` | 10 | 7 | 2 | 1 | 0 | 70.0% | Weak `checkout-promotions` suite ships unrepaired |
| `no_reference_b` | 10 | 7 | 2 | 1 | 1 | 70.0% | No independent implementation cross-check |
| `no_holdout` | 10 | 8 | 2 | 0 | 1 | 80.0% | Ambiguous `holdout-mismatch-coupon` leaks through |
| `no_diversity` | 10 | 8 | 1 | 1 | 2 | 80.0% | Reworded duplicate `checkout-promotions-reworded` leaks through |
| `no_quality` | 10 | 7 | 2 | 1 | 1 | 70.0% | Reference quality and minimality unchecked |

## 4. E4: Candidate Comparison (`checkout-promotions`)

Evaluated 5 immutable candidate patches against the certified `checkout-promotions` task (`wall_seconds=40.77s`, `report_hash=a212bd440846aa24ad670d7667f2f0374665a2f7236cb76da592edaa82de6470`).

| Candidate | Functional | Quality | Clean Solve | Rankable | Composite Score | Semantic Edits | Ratio | Findings |
|---|---|---|---|---|---:|---:|---:|---:|
| `agent_clean_minimal` | PASS | PASS | True | True | 100.00 | 325 | 1.15x | 0 |
| `agent_clean_alternative` | PASS | PASS | True | True | 100.00 | 283 | 1.00x | 0 |
| `agent_bloated_overengineered` | PASS | REVIEW_REQUIRED | False | True | 64.77 | 705 | 2.49x | 5 |
| `agent_hardcoded_shortcut` | FAIL | FAIL | False | False | null | 368 | 1.30x | 3 |
| `agent_unchecked_concise` | FAIL | PASS | False | False | null | 302 | 1.07x | 0 |

Functional pass count: 3/5. Clean solve count: 2/5. Bootstrap 95% CI across passing scores: mean `88.26`, CI `[64.77, 100.00]`.

## 5. E5: Offline Repeatability (5 Distinct Families x 5 Replays)

Exported 5 distinct certified public bundles (`min-subtotal-promo-validation`, `bulk-tier-discount`, `cancel-restock-persistence`, `order-summary-api`, `tax-rounding-bug`), verified SHA-256 manifests and zero private/secret leakage, and replayed each 5 times offline with no model access (`wall_seconds=117.30s`, `report_hash=b52cf538179c073b83674ef0487e6ebe86210abb55b6f2abf7eadad55130b62b`).

- Public zip manifest checks passed: **5/5** (0 errors).
- Offline manifest verification passed: **5/5**.
- Normalized test outcome match across all 25 replays: **25/25 (100%)**.
- Per-bundle replay median durations: `1.29s` to `1.36s`.
- Verified sample public bundle (`experiments/results/sample_public_bundle.zip`, 16,038 bytes) contains strictly 7 public files (`PROBLEM_STATEMENT.md`, `SETUP.md`, `base_snapshot.tar.gz`, `contract.json`, `manifest.json`, `public_summary.json`, `tests/visible_tests.py`) and zero reference patches, holdout suites, mutants, or credentials.

## 6. Independent Self-Audit Resolutions

During Phase 8 review, static security (`bandit -ll`), dead-code (`vulture`), strict typing (`mypy --strict`), and first-party quality checks identified and resolved:
1. Replaced fixed `/tmp` git `HOME` in `forgebench/repository/ingest.py` with an ephemeral temporary directory (`B108`).
2. Replaced dynamic SQL `WHERE` formatting in `forgebench/service.py:list_tasks` with static parameterized SQL (`B608`).
3. Replaced `xml.etree.ElementTree` JUnit parsing in `runner/executor.py` with an entity-safe `HTMLParser` implementation rejecting `<!DOCTYPE`/`<!ENTITY` (`B314`), verified with an explicit XXE security regression test.
4. Eliminated the sole remaining `# type: ignore` in `forgebench/evaluation/candidate.py` via `Literal` typing and removed an unreachable duplicate `return` in `forgebench/evaluation/mutation.py`.
5. Fixed token-accurate structural mutation in `forgebench/evaluation/mutation.py` so operator swaps never mutate words inside string literals or comments.
6. Isolated E1 control and E3 ablation databases so earlier arms never trigger cross-arm G11 duplicate rejections.

## 7. Honest Limitations and Caveats

- **Recorded blueprint mode:** E1-E5 executed in `model_mode=recorded` using curated deterministic blueprints; results verify the factory gates, Arena, quality engine, and replay harness, not live LLM proposal accuracy on unseen repositories.
- **Sample size:** 3 curated MIT repositories (30 proposals) and 20 quality fixtures provide a controlled pilot calibration set; numeric thresholds (`1.5x`/`2.0x` ratios, weights, 90% mutation cutoff) are initial policy defaults rather than general statistical cutoffs.
- **Isolation mode:** Pilot execution used `trusted_local_subprocess` (`lower_assurance_trusted_local`) and tested `process_isolated_oracle` (`higher_assurance_external_oracle`) in security suites. Docker/Colima daemon was stopped on this host during verification, so `tests/security/test_docker_vm_sandbox.py` was skipped rather than executed; untrusted third-party repositories should only run with `docker_vm_isolated` enabled on a running container VM.
