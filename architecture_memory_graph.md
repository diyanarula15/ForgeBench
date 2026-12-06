# ForgeBench Connected Architecture and Memory Graph

Single source of truth for modules, schemas, interfaces, gates, rules, endpoints, UI views, fixtures, Harbor integration, and acceptance tests. Consult and update this graph before adding any file, helper, model, route, or component so nothing is duplicated.

## 1. End-to-End System Connectivity Graph

```mermaid
flowchart TD
  subgraph Entrypoints
    CLI["forgebench/cli.py (Argparse CLI + harbor subcommands)"]
    API["forgebench/api/app.py (FastAPI /v1)"]
    UI["frontend/ (React 19 + TS + Vite: Forge/ReportCard/Class + Control Plane)"]
  end

  subgraph CoreService["Shared Application Control Plane"]
    SVC["forgebench/service.py (ApplicationService)"]
    CFG["forgebench/config.py (Settings & Policy Loader)"]
    DOM["forgebench/domain/ (Pydantic Models, Redaction & Canonical JSON)"]
  end

  subgraph Persistence["Durable Storage Layer"]
    DB["forgebench/persistence/db.py (SQLite WAL + Migrations)"]
    ART["forgebench/persistence/artifacts.py (CAS Blob Store + Visibility)"]
    QUE["forgebench/persistence/queue.py (Jobs, Leases, Events, Idempotency)"]
  end

  subgraph RepoIntel["Repository Intelligence"]
    ING["forgebench/repository/ingest.py (Safe Snapshot & Git Pin)"]
    ADP["forgebench/repository/python_adapter.py (Pytest & Env Discovery)"]
    GRP["forgebench/repository/graph.py (Python AST Graph & Symbol Slicing)"]
  end

  subgraph Factory["Task Factory & Orchestration"]
    MDL["forgebench/model_gateway.py (ModelClient, Budget, FileEdit Compiler)"]
    OPP["forgebench/factory/opportunities.py (Git History + AST Gap Discovery)"]
    CON["forgebench/factory/contracts.py (Contract & Statement Compiler)"]
    PIP["forgebench/factory/pipeline.py (G01-G12 State Machine & CodeT Voting)"]
    DIV["forgebench/factory/diversity.py (Behavioral Task DNA & Vendi Score)"]
    HPIP["forgebench/factory/harbor_pipeline.py (Harbor v0.25 Factory & Repair)"]
  end

  subgraph Execution["Isolated Execution & Export Boundary"]
    RCL["forgebench/evaluation/runner_client.py (Runner Protocol Client)"]
    RSRV["runner/executor.py (Docker VM / Subprocess / External Oracle)"]
    EVAL["forgebench/evaluation/validator.py (Gates G01-G07 & AST Audit)"]
    MUT["forgebench/evaluation/mutation.py (AST/Semantic Mutants, Diff Fuzzing, G08)"]
    CAND["forgebench/evaluation/candidate.py (Candidate Grading, Perf, Replay)"]
    EXP["forgebench/evaluation/bundle.py (Public/Operator Zip, G12 & Certs)"]
    HAR["forgebench/evaluation/harbor.py (Harbor v0.25 Export, Docker Run & Loader)"]
    CAL["forgebench/evaluation/calibration.py (IRT Calibration & Memorization Control)"]
    EXPT["forgebench/evaluation/experiments.py (E1-E5 Runner & Stats)"]
  end

  subgraph QualityEngine["Clean-Code & Minimality Engine"]
    DIFF["forgebench/quality/diff.py (Semantic Token Diff & Safe Patch Apply)"]
    STAT["forgebench/quality/static.py (Ruff, Radon, Vulture, AST, Prose)"]
    RULES["forgebench/quality/rules.py (CQ01-CQ32 Evaluators & Scope)"]
    SCORE["forgebench/quality/scoring.py (Composite Score, G09 & Waivers)"]
    RED["forgebench/quality/reduction.py (Delta-Debugging & Bounded Reduction)"]
  end

  UI --> API
  API --> SVC
  CLI --> SVC
  CLI --> HPIP
  CLI --> HAR
  SVC --> CFG
  SVC --> DOM
  SVC --> DB
  SVC --> ART
  SVC --> QUE
  SVC --> ING
  SVC --> ADP
  SVC --> GRP
  SVC --> PIP
  SVC --> CAND
  SVC --> EXP
  SVC --> HAR
  SVC --> EXPT
  PIP --> MDL
  PIP --> OPP
  PIP --> CON
  PIP --> DIV
  PIP --> EVAL
  PIP --> MUT
  PIP --> SCORE
  PIP --> RED
  HPIP --> GRP
  HPIP --> MDL
  HPIP --> EVAL
  HPIP --> DIFF
  HPIP --> HAR
  HPIP --> RCL
  HAR --> MUT
  HAR --> SCORE
  HAR --> DIFF
  HAR --> RCL
  EVAL --> RCL
  MUT --> RCL
  CAND --> RCL
  RED --> RCL
  RCL --> RSRV
  SCORE --> DIFF
  SCORE --> STAT
  SCORE --> RULES
  CAND --> SCORE
  CAND --> RED
  EXPT --> CAL
```

## 2. Canonical Shared Primitives (Reuse Only, Never Duplicate)

| Capability | Single Owner Module | Public Symbols | Consumers |
|---|---|---|---|
| Canonical JSON & SHA-256 hashing | `forgebench/domain/canonical.py` | `canonical_json_bytes`, `sha256_bytes`, `sha256_json`, `sha256_file` | ArtifactStore, PolicyLoader, Contracts, Manifests, Certificates, Replay, Idempotency, HarborPipeline |
| Runtime configuration & access scope | `forgebench/config.py` | `Settings`, `AccessScope`, `load_settings` | CLI, API, Service, RunnerClient, ModelGateway |
| Policy schema & loader | `forgebench/domain/policy.py` | `QualityPolicy`, `load_policy`, `policy_hash` | Service, QualityEngine, Validator, HarborPipeline, API `/v1/policies` |
| Structured errors & codes | `forgebench/domain/errors.py` | `ForgeBenchError`, `ErrorCode` | All backend modules, API exception handler, CLI exit codes |
| Domain models | `forgebench/domain/models.py` | `RepositoryRecord`, `EnvironmentSpec`, `TaskContract`, `RequirementSpec`, `ExecutionReport`, `QualityFinding`, `QualityReport`, `MutantRecord`, `TaskCertificate`, `CandidateEvaluation`, `ReplayReport`, `ExperimentReport` | All layers |
| AST graph & symbol-scoped slicing | `forgebench/repository/graph.py` | `analyze_repository`, `extract_symbol_scoped_source`, `RepositoryGraph`, `SymbolNode` | Service, Opportunities, Pipeline, HarborPipeline |
| Model budget, JSON extraction, edit compiler & test AST filter | `forgebench/model_gateway.py` | `ModelClient`, `ModelBudget`, `FileEdit`, `_extract_json_content`, `_compile_file_edits_to_diff`, `_validate_generated_test_ast`, `_parse_retry_after_seconds` | Pipeline, HarborPipeline, Experiments |
| Safe path & diff parsing | `forgebench/quality/diff.py` | `parse_unified_diff`, `validate_patch_paths`, `apply_patch_safely`, `build_unified_diff`, `classify_path`, `semantic_token_diff` | Ingest, Pipeline, CandidateEvaluator, QualityEngine, Reduction, Harbor, HarborPipeline |
| Secret & PII redaction | `forgebench/domain/redaction.py` | `redact_text`, `redact_mapping`, `scan_secrets` | ModelGateway, HarborPipeline, RunnerClient, EventLog, BundleExport, CQ25 |
| AST structural mutation & quality scoring | `forgebench/evaluation/mutation.py`, `forgebench/quality/scoring.py` | `generate_ast_structural_mutants`, `check_g08_strength`, `QualityEvaluator`, `check_g09_quality` | Pipeline, Harbor |
| SQLite connection, CAS artifacts & durable queue | `forgebench/persistence/{db,artifacts,queue}.py` | `Database`, `ArtifactStore`, `JobQueue`, `EventLog`, `IdempotencyStore` | ApplicationService, Pipeline, Evaluation, API |

## 3. SQLite Schema Graph (16 Tables, Foreign Keys ON, WAL Mode)

| Table | Primary Key | Foreign Keys | Key Purpose |
|---|---|---|---|
| `schema_migrations` | `version` | - | Ordered applied migration history |
| `repositories` | `id` | - | Imported snapshot metadata, pinned commit, tree hash, license, status |
| `environments` | `id` | `repository_id -> repositories(id)` | Frozen env manifest, image/python digest, lock hash, test argv, baseline report hash |
| `runs` | `id` | `repository_id -> repositories(id)` | Factory run config, policy hash, state, counts, budget, cancellation, lease |
| `jobs` | `id` | `run_id -> runs(id)` | Persistent step queue with lease_until, attempt, idempotency_key, error_code |
| `tasks` | `(id, version)` | `run_id -> runs(id)`, `repository_id -> repositories(id)`, `env_id -> environments(id)` | Task lifecycle state machine, family_id, category, difficulty_estimate, contract_hash, certificate_hash |
| `artifacts` | `sha256` | - | Content-addressed blob metadata, relative storage key, byte_size, visibility (`public`/`operator`/`private_holdout`), media_type |
| `task_artifacts` | `(task_id, task_version, role, artifact_hash)` | `tasks`, `artifacts` | Provenance link from task version + role to immutable artifact hash |
| `executions` | `id` | `tasks`, `environments` | Runner execution record, isolation mode, patch/suite hashes, limits, outcome, report_hash |
| `quality_findings` | `id` | `tasks`, `evaluations` | Rule CQ01-CQ32 findings with path, span, symbol, evidence, disposition |
| `waivers` | `id` | `quality_findings` | Audited waiver scoped to rule, path/symbol, reason, owner, evidence, task_version |
| `mutations` | `id` | `tasks` | Structural/semantic mutants, requirement_id, status (`KILLED`/`SURVIVED`/`INVALID`/`EQUIVALENT`/`INCONCLUSIVE`), witness, killing tests |
| `evaluations` | `id` | `tasks` | Candidate patch grading, functional_status, quality_status, visible_only_pass, score, applicability_mask, result_hash |
| `replays` | `id` | `tasks` | Multi-run frozen replay verification, manifest_ok, normalized_match, per-run hashes |
| `experiments` | `id` | - | Preregistered E1-E5 experiment definitions, splits, measured outcomes, report_hash |
| `events` | `(run_id, seq)` | `runs(id)` | Monotonic event stream for SSE reconnect and polling |
| `idempotency_keys` | `(scope, key)` | - | Request body hash + stored response for idempotent POST conflict detection |

## 4. API <-> CLI <-> ApplicationService <-> UI Matrix

| Capability | ApplicationService / Module Method | HTTP Route (`/v1`) | CLI Command | UI Screen |
|---|---|---|---|---|
| Health & readiness | `service.health()` | `GET /v1/health` | `forge health` | Global Bar / Overview |
| List/inspect policies | `service.list_policies()`, `get_policy(id)` | `GET /v1/policies` | `forge policy inspect` | Factory Config, PolicyPreview |
| Import repository | `service.import_repository(...)` | `POST /v1/repositories` (202) | `forge repo add PATH_OR_URL` | Overview, Repository Explorer |
| List/inspect repository | `service.list_repositories()`, `get_repository(id)` | `GET /v1/repositories`, `GET /v1/repositories/{id}` | `forge repo list`, `forge repo inspect ID` | Overview, Repository Explorer |
| Repository graph | `service.get_repository_graph(id)` | `GET /v1/repositories/{id}/graph` | `forge repo graph ID` | Repository Explorer, Forge Story |
| Create factory run | `service.create_factory_run(...)` | `POST /v1/runs` (202) | `forge generate --concurrency N ...` | Factory Configuration |
| List/get/cancel run | `service.list_runs()`, `get_run(id)`, `cancel_run(id)` | `GET /v1/runs`, `GET /v1/runs/{id}`, `POST /v1/runs/{id}/cancel` | - | Overview, Live Factory |
| Live events | `service.get_run_events(run_id, after)` | `GET /v1/runs/{id}/events?after=seq` (SSE + JSON) | - | Live Factory |
| List/inspect tasks | `service.list_tasks(...)`, `get_task_version(id, v)` | `GET /v1/tasks`, `GET /v1/tasks/{id}/versions/{v}` | `forge task list`, `forge task inspect ID --version V` | Benchmark Library, Task Inspector, Arena |
| Harbor v0.25 suite & artifacts | `service.get_harbor_suite(scope)` -> `harbor.load_harbor_suite_report` | `GET /v1/harbor/suite` | `forge harbor generate`, `forge harbor validate TASK_DIR --out-dir DIR [--repo-dir REPO]` | Forge Story, Overview, Benchmark Library (Harbor Inspector) |
| Inspect scoped artifact | `service.get_artifact(sha256, scope)` | `GET /v1/artifacts/{sha256}` | - | EvidenceLink across views |
| Waive review finding | `service.waive_finding(...)` | `POST /v1/tasks/{id}/versions/{v}/findings/{fid}/waiver` | - | Quality Inspector, Task Inspector |
| Evaluate candidate patch | `service.evaluate_candidate(...)`, `get_evaluation(id)`, `list_evaluations(task, v)` | `POST /v1/tasks/{id}/versions/{v}/evaluations`, `GET /v1/evaluations/{id}`, `GET /v1/tasks/{id}/versions/{v}/evaluations` | `forge evaluate ID --version V --patch FILE` | Evaluation Lab, Quality Inspector, Report card, The class |
| Replay frozen task | `service.replay_task(...)`, `get_replay(id)` | `POST /v1/tasks/{id}/versions/{v}/replays`, `GET /v1/replays/{id}` | `forge replay ID --version V --runs 5` | Replay Inspector |
| Export public/operator zip | `service.export_task_bundle(id, v, view, scope)` | `GET /v1/tasks/{id}/versions/{v}/export?view=public|operator` | `forge export ID --version V --view public --out FILE` | Benchmark Library, Task Inspector |
| First-party lint | `service.check_first_party_quality(...)` | - | `forge quality check --base SHA --profile first-party` | CI / CLI |
| Experiments E1-E5 | `service.run_experiment_file(...)`, `list_experiments()`, `get_experiment(id)` | `POST /v1/experiments`, `GET /v1/experiments`, `GET /v1/experiments/{id}` | `forge experiment run FILE` | Experiment Lab |

## 5. Certification Status Boundary (Harbor-Validated vs ForgeBench-Certified)

- **ForgeBench-Certified (`CERTIFIED`)**: Requires passing all applicable canonical gates `G01-G12` against the frozen policy (`policies/default.yaml`): pinned environment (`G01`), verified baseline (`G02`), meaningful fail-to-pass (`G03`), `>= 2` independent structurally non-isomorphic references passing visible + frozen holdout (`G04`/`G06`), zero baseline regressions (`G05`), 100% execution-backed mandatory traceability (`G07`), `>= 5` eligible mutants and `>= 90%` kill rate with 0 critical survivors (`G08`), zero BLOCK/unresolved REVIEW quality findings (`G09`), 5x clean offline replay agreement (`G10`), Behavioral Task DNA uniqueness (`G11`), and CAS artifact/holdout integrity (`G12`).
- **Harbor-Validated (`HARBOR_VALIDATED`)**: Requires a standardized Harbor v0.25.x 5-part package (`task.toml`, `instruction.md`, `environment/Dockerfile`, `solution/{patch.diff,solve.sh}`, `tests/{test.sh,evaluate.py,test_feature.py,fail_to_pass.json,pass_to_pass.json}`) verified in Docker via official Harbor CLI (`harbor run -a nop -> reward 0.0`, `harbor run -a oracle -> reward 1.0`, zero regression failures). Harbor-validated packages use a single reference patch and no frozen holdout/G10 replay, and are displayed in the UI explicitly as `HARBOR_VALIDATED` (`NOT_FORGEBENCH_CERTIFIED`) rather than conflated with G01-G12 certification.

## 6. Certification Gates (G01-G12) Connectivity

| Gate | Owner Function | Inputs | Blocking Condition |
|---|---|---|---|
| G01 environment | `validator.check_g01_environment` | `EnvironmentSpec` | Unpinned env or unknown runner failure |
| G02 baseline | `validator.check_g02_baseline` | Baseline `ExecutionReport` | Baseline fails or zero tests collected |
| G03 necessity | `validator.check_g03_necessity` | Base + new acceptance tests | No semantic fail-to-pass failure (setup/import errors rejected unless declared missing public symbol) |
| G04 solvability | `validator.check_g04_solvability` | Ref A & Ref B reports on visible + holdout | Fewer than `min_independent_references` (2) pass all mandatory + holdout tests |
| G05 regression | `validator.check_g05_regression` | Baseline IDs vs Ref A/B IDs | Any regression or missing/skipped baseline test ID |
| G06 fairness | `validator.check_g06_fairness` | Test AST + Ref A/B diffs + Auditor verdict | Private symbol assertion undeclared in contract, alpha-renamed AST isomorphism, or auditor rejection |
| G07 traceability | `validator.check_g07_traceability` | Contract R/I/C + trace matrix + executed tests + mutants | Coverage < 1.0, untraced/weak/skipped mandatory test, or unverified targeted requirement |
| G08 strength | `mutation.check_g08_strength` | `MutantRecord` set | Eligible < 5, kill rate < 0.90, any surviving or unresolved critical mutant |
| G09 quality | `scoring.check_g09_quality` | Ref A/B `QualityReport`s | Any BLOCK, any unresolved REVIEW without valid waiver, no proportionate reference |
| G10 stability | `validator.check_g10_stability` | 5 clean replay reports | Any divergence in normalized test IDs/outcomes for base or Ref A/B |
| G11 diversity | `diversity.check_g11_diversity` | Behavioral Task DNA corpus fingerprints | Exact/family/lexical/patch/mutant near-duplicate without distinct behavioral oracle |
| G12 integrity | `bundle.check_g12_integrity` | Artifact hashes & visibilities | Hash mismatch, secret leak, missing holdout freeze |

## 7. Quality Rules (CQ01-CQ32) -> Detector -> Score Component -> Fixtures

| Rule(s) | Detector Owner | Score Component | Covered Fixtures |
|---|---|---|---|
| CQ01 | `rules.check_scope_and_behavior` | Scope / Conditional BLOCK | QF13 |
| CQ02 | `diff.validate_patch_paths` | Hard Integrity BLOCK | T27 |
| CQ03 | `static.run_compile_and_ruff` | Conditional BLOCK | QF05, T25 |
| CQ04 | `static.run_ruff_and_ast_unused` | Maintainability | QF04 |
| CQ05 | `static.run_dead_code_detector` | Maintainability | QF04, QF12, T23 |
| CQ06 | `rules.check_unnecessary_wrappers` | Maintainability | QF02 |
| CQ07 | `rules.check_speculative_abstractions` | Maintainability | QF02 |
| CQ08 | `static.detect_token_clones` | Duplication (10) | QF03 |
| CQ09 | `rules.check_redundant_guards` | Maintainability | QF06, QF07, T24 |
| CQ10 | `static.check_exception_handling` | Maintainability / BLOCK | QF05 |
| CQ11 | `rules.check_exception_nesting` | Maintainability | QF05 |
| CQ12 | `static.check_type_suppressions` | Maintainability / BLOCK | QF17, T25 |
| CQ13 | `static.run_radon_complexity_and_size_delta` | Complexity (15) | QF20 |
| CQ14 | `static.run_radon_complexity_and_size_delta` | Maintainability | QF11 |
| CQ15 | `rules.check_scope_and_behavior` | Scope (15) | QF13, T40 |
| CQ16 | `rules.check_dependency_changes` | Maintainability / BLOCK | QF13, QF16, T39 |
| CQ17 | `static.check_placeholders_todos` | Conditional BLOCK | T42 |
| CQ18 | `rules.check_hardcoding_and_tampering` | Hard Integrity BLOCK | QF08, T18 |
| CQ19 | `static.scan_comments_and_prose` | Maintainability | QF02 |
| CQ20 | `static.scan_comments_and_prose` | Reported Separately (not in composite) | QF09, QF10, T20, T21 |
| CQ21 | `static.scan_comments_and_prose` | Maintainability | QF09 |
| CQ22 | `diff.compute_minimality_metrics` | Minimality (25) | QF01, QF02, QF19, T17 |
| CQ23 | `rules.check_duplicate_config_state` | Maintainability | QF03 |
| CQ24 | `rules.check_compat_shims` | Maintainability | QF02 |
| CQ25 | `static.scan_security_issues` | Non-compensatory Security Gate | T29 |
| CQ26 | `candidate.evaluate_performance` | Separate Performance Track | QF15, T38 |
| CQ27 | `static.check_nondeterminism` | Maintainability / BLOCK | T14 |
| CQ28 | `rules.check_test_quality` | Test Quality (15) | QF14, T10, T41 |
| CQ29 | `rules.check_doc_proliferation` | Maintainability | QF13, QF16 |
| CQ30 | `static.check_style_drift` | Maintainability | QF19, QF20 |
| CQ31 | `rules.check_magic_numbers_and_params` | Maintainability | QF20 |
| CQ32 | `reduction.verify_reduction_safety` | Conditional BLOCK | QF18, T45 |

## 8. Curated Fixture Repositories

1. `fixtures/repos/shop_api` (MIT commerce backend)
2. `fixtures/repos/taskflow` (MIT project/task manager)
3. `fixtures/repos/textkit` (MIT utility library)
4. `fixtures/repos/broken_baseline` (failing baseline regression fixture for T02)
5. `fixtures/repos/unsupported_lang` (unsupported language fixture)
Plus 3 unseen MIT repos in `experiments/unseen_repos/{ledger_core,cronparse,kvcache}` and 4 pinned public GitHub repositories (`hukkin/tomli`, `astanin/python-tabulate`, `more-itertools/more-itertools`, and `pallets/click@cf19179`).

## 9. Phase & Integration Build Progress Tracker

- [x] Phases 0-8: Foundation, repository ingestion & Python AST graph, G01-G12 factory state machine, AST/semantic mutation & Counterexample Arena, CQ01-CQ32 quality engine, immutable certificates/exports/replay, React dashboard, and E1-E5 measured pilot runs.
- [x] Phase 9 (9A-9H): Unseen-repo live generalization, Docker VM sandbox isolation (`8/8` security tests), 64-patch blind quality holdout, multi-model runner, fairness audit, headless Chromium browser E2E, and 10-point architecture audit.
- [x] Phase 10 (10A-10G) + Post-Audit Remediation + Live Yield Recovery:
  - Fixed security, durable queue/lease recovery, honest cost accounting (`cost_source="unavailable"`), `G06` alpha-renaming isomorphism, Behavioral Task DNA + Vendi Score, 3-reference CodeT voting, 18+ AST mutation operators, differential Hypothesis probing, delta-debugging reference minimization, and `visible_only_pass`.
  - Yield recovery certified **3/3** independent public MIT GitHub repositories (`hukkin/tomli`, `astanin/python-tabulate`, `more-itertools/more-itertools`; `3/14` families = `21.43%`, all 12/12 G01-G12 gates PASS, 20/20 eligible mutants killed, `15/15` independent 5x offline Docker replays, Vendi `2.923/3`, zero leakage).
- [x] Harbor v0.25.0 Track 1 Integration & Final Submission Integrity Audit:
  - Preserved all 5 Docker-validated `pallets/click@cf19179` Harbor task packages (`18` proposals, `5` Harbor-validated with `nop=0.0`/`oracle=1.0`, `13` rejected, `26` feature tests, `16/20` feature-only / `18/20` with packaged regressions / `19/20` with full 2,372-test Click suite AST mutants killed, Vendi `4.869/5`).
  - Refactored `forgebench/factory/harbor_pipeline.py` to reuse canonical `ModelBudget`, `_extract_json_content`, `FileEdit`, `_compile_file_edits_to_diff`, `_validate_generated_test_ast`, `_parse_retry_after_seconds`, `extract_symbol_scoped_source`, `scan_secrets`, and `find_weak_or_tautological_tests`; removed Click-specific hardcoded module/test lists and fixed the `deduped[:6]` regression truncation and `--resume` telemetry overwrite bugs.
  - Added scoped `GET /v1/harbor/suite` API route and `service.get_harbor_suite` (hiding `solution/patch.diff` and mutant details in public scope); integrated Harbor packages and explicit `Demonstration data` / `Recorded benchmark data` / `Recorded live Harbor run` / `Live results` provenance badges into the warm-paper/navy/orange frontend without adding extra screens.
  - Aligned `hackathon/TECHNICAL_EXPLANATION.md`, `hackathon/VIDEO_DEMO_STORYBOARD.md`, `README.md`, and `pyproject.toml` with empirical verification evidence and clean terminology boundaries.
- [x] Final Submission Hardening & Artifact Freeze (v2 packages + Docker VM isolation + Deck + Clean Submission):
  - Routed Harbor `_filter_baseline_passing_targets`, `_preflight_verify_task`, and `run_harbor_mutation_and_quality` through canonical `RunnerClient.execute_ephemeral` (`docker_vm_isolated` default with `forgebench-runner:py312`; `trusted_local_subprocess` blocked unless explicit `allow_trusted_local=True` opt-in with `RuntimeWarning`), verified by Docker VM security regressions.
  - Upgraded 3 targeted Harbor packages to `v2` (preserving all original v1 packages, runs, hashes, and rejected proposal `click-formatting-dl-custom-indent` separately in `hackathon/audit_evidence/`): `click-group-command-alias-support` v2 (+1 R04 alias-vs-command test, killing `core.py:1823` `or -> and`), `click-utils-lazy-file-context-manager-support` v2 (expanded `pass_to_pass.json` from 17 to `2,086` tests across 40 upstream Click files including `tests/test_basic.py::test_file_lazy_mode`), and `click-parser-stop-on-first-argument` v2 (early `continue`/`return` flattening resolving `CQ13` nesting `5 -> 3` to `100.0 PASS` without weakening CQ13).
  - Revalidated all 3 upgraded packages in official Harbor v0.25.0 Docker (`nop = 0.0`, `oracle = 1.0`, `0` regression failures). Final v2 aggregates (v1 reported separately): `18` proposals, `5` Harbor-validated (`NOT_FORGEBENCH_CERTIFIED`), `13` rejected, `27` F2P (v1: `26`), `17/20` (85.0%) feature-only AST kills (v1: `16/20`), `20/20` (100.0%) packaged-regression & full-Click AST kills (v1: `18/20` pkg, `19/20` full), `5/5` CQ01-CQ32 `PASS` mean `100.0` (v1: `4 PASS / 1 REVIEW`, `97.5`).
  - Regenerated 10-slide `hackathon/ForgeBench_Innodata_Hackathon_Deck.pdf` with portable reproducible scripts (`hackathon/deck/{capture_ui_shots,build_deck_pdf}.py`), visually inspected all 10 slides, and prepared clean submission bundle in `hackathon/submission/`.
