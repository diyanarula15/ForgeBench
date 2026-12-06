# ForgeBench Track 1 Technical Explanation

- **Competition**: Innodata AI Hackathon, Track 1 (Coding Task Factory)
- **Team Name**: PunjabiAgye oye
- **Team Leader**: Diya Narula
- **Target Starter Repository**: `https://github.com/pallets/click`
- **Pinned Starting Commit**: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (Release tag `8.5.1`)
- **Repository License**: `BSD-3-Clause`
- **Harbor Framework Version**: `harbor==0.25.0`
- **Container Runtime**: Docker `29.5.2` (`python:3.12-slim` for Harbor tasks; `forgebench-runner:py312` for RunnerClient Docker VM isolation)

---

## 1. System Overview and Design Decisions

ForgeBench is an automated repository-to-benchmark factory that takes a pinned Git commit of a real open-source Python repository and manufactures Harbor v0.25.x containerized feature-development task packages. Rather than hand-authoring static prompts, ForgeBench performs static AST graph analysis, assigns independent subsystem targets, runs three context-isolated LLM roles with bounded role-targeted repair inside isolated Docker VM sandboxes (`RunnerClient`), validates every exported task inside Docker through the official Harbor CLI (`nop` and `oracle` matrices), and runs Docker-isolated AST structural mutation testing alongside ForgeBench's 32-rule clean-code evaluator.

### Key Architectural Choices

1. **AST-Guided Subsystem Selection (`forgebench/repository/graph.py` + `forgebench/factory/harbor_pipeline.py`)**
   - `analyze_repository` parses all Python files in the pinned checkout (`179` files, `59` test files, `1,454` symbols, `1,136` call/import edges on `pallets/click@cf19179`).
   - `_select_distinct_module_targets` excludes non-library paths (`examples/`, `docs/`, `tests/`, `scripts/`, `benchmark/`) and ranks core package modules by public symbol density and focus (`6KB-55KB`).
   - At most one task is exported per library module, enforcing structural task diversity (`Vendi Score = 4.869 / 5`, max pairwise Behavioral DNA similarity `0.1986`).

2. **Strict Three-Role Isolation (Zero Patch Leakage to QA)**
   - **Feature Architect**: Receives AST-scoped module context (`extract_symbol_scoped_source`) and public symbol metadata to design an upstream-absent feature specification (`instruction.md`) with numbered behavioral requirements (`R01`..`R05`), edge cases, and backward-compatibility guarantees. Bug-fix proposals are prohibited.
   - **Reference Engineer**: Receives `instruction.md` and the target file source to emit exact anchor-verified `FileEdit` operations compiled through canonical `_compile_file_edits_to_diff` into `solution/patch.diff`.
   - **Independent QA Test Author**: Receives only `instruction.md` and the unmodified baseline `target_file`. It never sees `solution/patch.diff`, preventing circular tests coupled to implementation quirks.

3. **Isolated Preflight, Mutation, and Bounded Role-Targeted Repair**
   - `_filter_baseline_passing_targets`, `_preflight_verify_task`, and `run_harbor_mutation_and_quality` route all untrusted repository and generated-code pytest execution through canonical `RunnerClient.execute_ephemeral` (`forgebench/evaluation/runner_client.py` -> `runner/executor.py`).
   - Default isolation mode is `docker_vm_isolated` (`forgebench-runner:py312`, `--network=none`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, UID `65534:65534`, PID/memory/log caps, timeout `docker rm -f` cleanup, stripped host credentials).
   - Lower-assurance `trusted_local_subprocess` execution is rejected unless the caller passes explicit `allow_trusted_local=True` (`--isolation-mode trusted_local_subprocess --allow-trusted-local`), which emits `RuntimeWarning` (`LOWER-ASSURANCE MODE`) and records `isolation_warning` in structured outputs.
   - Preflight failures route to the responsible role for at most `3` repair rounds (baseline/collection/weak-test issues to QA; oracle/regression failures to Reference Engineer). Unresolved candidates are marked `REJECTED` and logged in `factory_report.json`.

4. **Harbor v0.25.0 Standard 5-Part Package Layout (`forgebench/evaluation/harbor.py`)**
   - Every exported package contains the 5 required Harbor v0.25.x components:
     - `task.toml`: `schema_version = "1.4"`, `[metadata]` (40-char `base_commit`, `repository`, `license`, `author_name`, `category`, `difficulty`, plus `package_version` / `supersedes_tree_sha256` on v2 revisions), `[verifier]`, `[agent]`, `[environment]`.
     - `instruction.md`: Self-contained engineering specification (only file visible to evaluated agents).
     - `environment/Dockerfile`: `python:3.12-slim` with `git`, `less`, `TERM=xterm`, cloning `pallets/click` at exact `base_commit`, installing pinned `flit-core==3.12.0`, `pytest==8.4.1`, and `pip install --no-build-isolation --no-deps -e .`.
     - `solution/patch.diff` and executable `solution/solve.sh`: Applies the unified diff cleanly via `git apply --check` and `git apply`.
     - `tests/test.sh`, `tests/evaluate.py`, `tests/test_feature.py`, `tests/fail_to_pass.json`, `tests/pass_to_pass.json`.
   - `tests/evaluate.py` implements the exact Track 1 reward formula via an in-container pytest hook plugin (`fb_outcome_plugin.py`, zero runtime installs, zero XML parsing):
     - If any test in `pass_to_pass.json` fails (or zero regression tests execute), `reward = 0.0`.
     - Else if all `fail_to_pass.json` tests pass and pytest exits `0`, `reward = 1.0`.
     - Else `reward = round(matched_feature_passed / total_feature, 4)`.
     - Writes `/logs/verifier/reward.txt` and `/logs/verifier/results.json`.

---

## 2. Core Assumptions, Reused Components, and Declared Tools

### Core Assumptions
- Target repositories build and pass their upstream test suite offline once dependencies are baked into `environment/Dockerfile`.
- Evaluation and mutation containers have zero access to API keys, host credentials, or outbound network during test verification.
- Validated tasks must exhibit strict `0.0 -> 1.0` reward separation between `nop` and `oracle` runs inside Docker.

### Reused First-Party ForgeBench Components
- `forgebench/repository/graph.py`: Python stdlib AST symbol/call/test graph (`analyze_repository`, `extract_symbol_scoped_source`).
- `forgebench/model_gateway.py`: `ModelBudget`, `FileEdit`, `_compile_file_edits_to_diff`, `_extract_json_content`, `_parse_retry_after_seconds`, `_validate_generated_test_ast`.
- `forgebench/domain/redaction.py`: `scan_secrets` blocking prompt secret leakage.
- `forgebench/evaluation/runner_client.py` + `runner/executor.py`: `RunnerClient` and `RestrictedRunner` Docker VM isolation.
- `forgebench/evaluation/validator.py`: `find_weak_or_tautological_tests` and `find_private_symbol_assertions`.
- `forgebench/evaluation/mutation.py`: Deterministic AST structural mutation generator (`generate_ast_structural_mutants`, 18+ operators on modified reference lines).
- `forgebench/quality/scoring.py` + `policies/default.yaml`: 32-rule clean-code and minimality engine (`CQ01`-`CQ32`).
- `frontend/`: React 19 + TypeScript interactive web interface (Forge walkthrough, Report card, The class, and 11-view Control plane wired to scoped `GET /v1/harbor/suite`).

### Declared Models, Cost Telemetry, and External Tools
- **LLM Model**: `gemini-3.1-flash-lite` accessed via an OpenAI-compatible HTTP endpoint configured solely through environment variables (`FORGEBENCH_MODEL_BASE_URL`, `FORGEBENCH_MODEL_API_KEY`). No credentials are committed to source code, containers, or submission artifacts.
- **Cost Telemetry**: The provider endpoint (Google AI Studio OpenAI-compatible API) omits `usage.cost` in responses. ForgeBench therefore records `cost_source = "unavailable"` rather than guessing dollar spend. Recorded token usage in `llm_telemetry.jsonl` (covering the final 9-call `--resume` pass) is `54,187` input tokens and `5,698` output tokens (`59,885` total tokens, mean latency `2,770.58 ms`). Offline Docker validation and mutation auditing incur `$0.00` API cost.
- **External Tools**: Python `3.12`, Harbor CLI `0.25.0`, Docker `29.5.2`, `pytest` (`8.4.1` in Harbor images, `9.0.2` in `forgebench-runner:py312`), `flit-core 3.12.0`, `httpx`, `pydantic v2`, `fastapi`, `ruff`, `mypy`, `radon`, `bandit`, Playwright (UI verification and reproducible PDF deck rendering).

---

## 3. Task Variation Strategy (5 Substantively Distinct Click Tasks)

All five tasks target distinct subsystems inside `src/click/` at `pallets/click@cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`, introduce net-new opt-in behavior absent upstream, preserve backward compatibility, and contain zero bug-fix tasks:

| # | Task ID | Final Ver | Target Module | Behavioral Feature Introduced | Distinct Subsystem Domain |
|---|---|---|---|---|---|
| 1 | `click-exception-exit-code-override` | `v1` | `src/click/exceptions.py` | Optional `exit_code: int \| None = None` on `ClickException.__init__` allowing per-instance runtime exit-code overrides (including `0`) while preserving class defaults and subclass inheritance. | Exception hierarchy and CLI exit signaling |
| 2 | `click-group-command-alias-support` | `v2` | `src/click/core.py` | Optional `aliases: Sequence[str] \| None = None` on `Group.add_command` with alias-to-primary resolution in `get_command`/`resolve_command`, conflict `ValueError` checks, help-list exclusion in `list_commands`, and `to_info_dict` serialization. | Subcommand dispatch, conflict validation, and metadata serialization |
| 3 | `click-parser-stop-on-first-argument` | `v2` | `src/click/parser.py` | Optional `stop_on_first_argument: bool = False` on `_OptionParser.__init__` that halts option scanning at the first positional token (taking precedence over `allow_interspersed_args`) and preserves `--` termination semantics. | Command-line tokenizer and option parser state machine |
| 4 | `click-shell-completion-metadata-filtering` | `v1` | `src/click/shell_completion.py` | Optional `filter_metadata: dict[str, Any] \| None = None` on `ShellComplete.get_completions` filtering `CompletionItem._info` entries prior to formatting. | Shell autocompletion pipeline and item filtering |
| 5 | `click-utils-lazy-file-context-manager-support` | `v2` | `src/click/utils.py` | Optional `ensure_open: bool = False` on `_LazyFile.__init__` that eagerly invokes `self.open()` during initialization, propagates errors immediately, populates `_f`, and preserves `should_close` handling including `'-'` streams. | Lazy file wrapper and I/O resource lifecycle |

---

## 4. Measured Validation Evidence (Original v1 and Hardened v2 Reported Separately)

Original v1 validated packages, Docker trial logs, and reports are preserved unchanged under `hackathon/audit_evidence/superseded_v1/`. All final submitted packages are stored identically in `hackathon/tasks/` and `hackathon/submission/tasks/` with canonical SHA-256 tree hashes recorded in `hackathon/audit_evidence/v1_vs_v2_manifest.json`.

### 4.1 Official Harbor v0.25.0 Docker Validation Matrix (Final Submitted Versions)

Executed inside isolated Docker containers using the exact official Innodata commands:

- `harbor run -p <task_dir> -a nop -k 1 -o <out_dir>/nop --no-delete -y`
- `harbor run -p <task_dir> -a oracle -k 1 -o <out_dir>/oracle --no-delete -y`

| Task ID | Ver | Final Tree SHA-256 (16-char) | F2P Tests | Harbor `nop` Reward (Wall s) | `nop` Feature / Reg Pass | Harbor `oracle` Reward (Wall s) | `oracle` Feature / Reg Pass | Validated |
|---|---|---|---:|---:|---|---:|---|---|
| `click-exception-exit-code-override` | `v1` | `1c8eb8b6c03a0add` | 5 | `0.0` (73.76s) | `0/5` feat, `1,036` reg (`0` fail) | `1.0` (52.00s) | `5/5` feat, `1,036` reg (`0` fail) | `PASS` |
| `click-group-command-alias-support` | `v2` | `e04cf7c5c70fd922` | 7 | `0.0` (20.72s) | `0/7` feat, `1,035` reg (`0` fail) | `1.0` (20.23s) | `7/7` feat, `1,035` reg (`0` fail) | `PASS` |
| `click-parser-stop-on-first-argument` | `v2` | `1b9a6f0b54f92fb0` | 5 | `0.0` (20.60s) | `0/5` feat, `1,042` reg (`0` fail) | `1.0` (20.03s) | `5/5` feat, `1,042` reg (`0` fail) | `PASS` |
| `click-shell-completion-metadata-filtering` | `v1` | `27581281368b3743` | 4 | `0.0` (56.43s) | `0/4` feat, `1,093` reg (`0` fail) | `1.0` (47.99s) | `4/4` feat, `1,093` reg (`0` fail) | `PASS` |
| `click-utils-lazy-file-context-manager-support` | `v2` | `dfbd287bb589c9d5` | 6 | `0.0` (22.85s) | `0/6` feat, `2,086` reg (`0` fail) | `1.0` (22.95s) | `6/6` feat, `2,086` reg (`0` fail) | `PASS` |
| **Final v2 Aggregate** | **2 v1 + 3 v2** | - | **27** | **5 / 5 = `0.0`** | **0 / 27 feat pass on base** | **5 / 5 = `1.0`** | **27 / 27 feat pass, 0 reg fail** | **5 / 5 PASS** |
| *Original v1 Aggregate (Archived)* | *5 v1* | *see manifest* | *26* | *5 / 5 = `0.0`* | *0 / 26 feat pass on base* | *5 / 5 = `1.0`* | *26 / 26 feat pass (`utils`: 17 reg)* | *5 / 5 PASS* |

### 4.2 Docker VM AST Structural Mutation Testing and Clean-Code Audit (`CQ01`-`CQ32`)

All five final packages were audited inside `docker_vm_isolated` (`forgebench-runner:py312`, `--network=none --read-only --cap-drop=ALL UID 65534`) via `run_harbor_mutation_and_quality`. Feature-only, packaged-regression, and full upstream Click suite detection rates are reported strictly separately, alongside original v1 measurements:

| Task ID | Ver | Feature-Only Kills (v1 -> Final) | Packaged-Reg Kills (v1 -> Final) | Full Click Suite Kills (`2,372` tests) | Quality Status (v1 -> Final) | Quality Score (v1 -> Final) | Semantic Edits (v1 -> Final) | Findings |
|---|---|---|---|---|---|---:|---:|---|
| `click-exception-exit-code-override` | `v1` | `1/1` -> `1/1` (100.0%) | `1/1` -> `1/1` (100.0%) | `1/1` (100.0%) | `PASS` -> `PASS` | `100.0` -> `100.0` | `49` -> `49` | None |
| `click-group-command-alias-support` | `v2` | `10/12` -> `11/12` (91.7%) | `11/12` -> `12/12` (100.0%) | `12/12` (100.0%) | `PASS` -> `PASS` | `100.0` -> `100.0` | `175` -> `175` | None |
| `click-parser-stop-on-first-argument` | `v2` | `1/1` -> `1/1` (100.0%) | `1/1` -> `1/1` (100.0%) | `1/1` (100.0%) | `REVIEW_REQUIRED` -> `PASS` | `87.5` -> `100.0` | `43` -> `47` | None (v1 `CQ13` resolved via early `continue`/`return`) |
| `click-shell-completion-metadata-filtering` | `v1` | `3/4` -> `3/4` (75.0%) | `4/4` -> `4/4` (100.0%) | `4/4` (100.0%) | `PASS` -> `PASS` | `100.0` -> `100.0` | `65` -> `65` | None |
| `click-utils-lazy-file-context-manager-support` | `v2` | `1/2` -> `1/2` (50.0%) | `1/2` -> `2/2` (100.0%) | `2/2` (100.0%) | `PASS` -> `PASS` | `100.0` -> `100.0` | `24` -> `24` | None |
| **Original v1 Total (Archived)** | `v1` | **`16 / 20` (80.0%)** | **`18 / 20` (90.0%)** | **`19 / 20` (95.0%)** | **4 PASS / 1 REVIEW** | **Mean `97.5`** | **356** | 1 (`CQ13`) |
| **Final v2 Total (Submitted)** | `v1/v2` | **`17 / 20` (85.0%)** | **`20 / 20` (100.0%)** | **`20 / 20` (100.0%)** | **5 PASS / 0 REVIEW** | **Mean `100.0`** | **360** | **0** |

### 4.3 Official Harbor v0.25.0 and Innodata Track 1 Compliance Verification

1. **`harbor lint` Exit Code and `[shared-verifier]` Investigation**:
   - Executing bare `.venv/bin/harbor lint <task_dir>` exits with code **`1`** on all 5 packages (we do NOT report `harbor lint` as passing when exit code is 1).
   - Every package produces exactly one finding: `task.toml [shared-verifier] Verifier shares the agent sandbox; set verifier.environment_mode = "separate", including shared step overrides.`
   - Executing `.venv/bin/harbor lint --ignore shared-verifier <task_dir>` exits **`0`** on all 5 packages, verifying that all other 14 of 15 default Harbor v0.25.0 lint rules pass cleanly (`invalid-task-config`, `unknown-config-field`, `invalid-task-files`, `artifact-log-overlap`, `overlapping-artifacts`, `compose-*`, `unpinned-python-dependency`, `verifier-runtime-install`, `verifier-network-download`, `agent-image-test-leak`).
   - **Permissibility under Official Innodata Requirements**: The official *Innodata AI Hackathon Participant Guide & Technical Specifications* (*Task Package Specification & Harbor Interface*, *Task Package Directory Structure*, and *Validation Matrix & Automated Grading*) specifies:
     - Harbor `0.25.x` (`pip install "harbor==0.25.*"`).
     - Exactly 5 core components in each task directory: `instruction.md`, `solution/` (code patch), `tests/` (new feature tests, existing regression list, `fail_to_pass.json`, `pass_to_pass.json`, test runner), `environment/` (a single `Dockerfile` building the repository at the recorded 40-char `base_commit`), and `task.toml` (repository, `base_commit`, license).
     - Validation via `harbor run -p <task_dir> -a nop -k 1 -o <out_dir> --no-delete -y` (`reward = 0.0`) and `harbor run -p <task_dir> -a oracle -k 1 -o <out_dir> --no-delete -y` (`reward = 1.0`).
   - In Harbor `0.25.0` (`harbor/trial/single_step.py`), `verifier.environment_mode = "separate"` discards the agent container's `/app` filesystem and launches a fresh container restoring only declared `artifacts`. Because Innodata Track 1 tasks apply `solution/patch.diff` directly to `/app` via `solution/solve.sh` and evaluate `/app` via `tests/test.sh` inside the single `environment/Dockerfile` image, Harbor's shared-verifier layout is the exact mechanism required for standard Track 1 `nop`/`oracle` grading, and the `[shared-verifier]` lint advisory is permitted by the Track 1 specification.
2. **Compulsory Deliverable Checklist**:
   - Starter repository: `pallets/click` (official Track 1 starter repo), pinned at release tag `8.5.1` (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`), `BSD-3-Clause`.
   - Final task count: `5` distinct feature-development packages (zero bug-fix tasks).
   - Clean submission separation: `hackathon/submission/` holds only the 5 final packages, pipeline source pointers/instructions, validation evidence for the 5 final tasks, PDF deck + reproducible scripts, and documentation; rejected proposals and superseded v1 packages/runs are segregated under `hackathon/audit_evidence/`.

---

## 5. Documented Failure Cases, Pipeline Fixes, and Targeted Hardening Revisions

### 5.1 Auto-Rejected Candidate Proposals (13 Logged in `factory_report.json`)
Across the full factory run, 18 total candidate attempts were executed (`13` rejected, `5` exported):
- **Oracle test mismatches (9 proposals)**: `click-add-pass-meta-key-default`, `click-utils-atomic-write-context`, `click-parser-stop-at-option-feature`, `click-termui-prompt-timeout`, `click-bool-custom-states` (2 attempts), `click-group-command-aliasing`, `click-decorator-alias-support`, `click-utils-lazyfile-context-manager-support`.
- **Upstream regression breakage (1 proposal)**: `click-helpformatter-custom-indentation-char`.
- **Non-unique edit anchor (1 proposal)**: `click-termui-prompt-validator-callback`.
- **Strict baseline `nop=0.0` gate rejections (2 proposals)**: `click-decorator-alias-support` (2nd run) and `click-formatting-dl-custom-indent` (whose raw rejection run is archived separately in `hackathon/audit_evidence/rejected_proposals/`).

### 5.2 Engineering Defects Discovered and Fixed in Pipeline Code
1. **Minimal container dependency gap (`test_echo_via_pager.py`)**: Added `less` and `ENV TERM=xterm` to `_build_dockerfile` and baseline-passing filtering via `_filter_baseline_passing_targets`.
2. **Host pytest plugin shadowing**: Added `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` and `TERM=xterm` inside canonical `runner/executor.py`.
3. **Timeout enforcement**: Handled via `RunnerClient` `ResourceLimits` with `docker rm -f` cleanup on container timeout.
4. **Preflight `-q` / `-v` flag ordering defect**: Fixed in `_preflight_verify_task` by inspecting structured JUnit `ExecutionReport.test_outcomes` (`passed_count > 0` fails the `nop` gate).
5. **Regression manifest truncation & `--resume` overwrite**: Fixed `_discover_regression_targets` (separate submodule and core budgets so `test_<stem>/` directories never truncate core suites) and fixed `--resume` preserving prior telemetry and validations.
6. **Execution isolation closure**: Routed `_filter_baseline_passing_targets`, `_preflight_verify_task`, and `run_harbor_mutation_and_quality` through canonical `RunnerClient` (`docker_vm_isolated` default; `trusted_local_subprocess` requires explicit `allow_trusted_local=True` opt-in with `RuntimeWarning`).

### 5.3 Documented Package Revisions (v1 -> v2)
- **Original v1 generation interventions (archived in `hackathon/audit_evidence/superseded_v1/`)**: Three v1 tasks (`click-exception-exit-code-override`, `click-group-command-alias-support`, `click-shell-completion-metadata-filtering`) had baseline-passing backward-compatibility test functions pruned after Harbor Docker exposed the `-q`/`-v` preflight bug; `click-utils-lazy-file-context-manager-support` was regenerated end-to-end under the fixed preflight gate.
- **Targeted v2 submission hardening revisions (original v1 packages and hashes preserved intact)**:
  1. `click-group-command-alias-support` (`v1 -> v2`, `eee4251cb67d5ded -> e04cf7c5c70fd922`): Added one minimal behavioral test (`test_alias_conflicts_with_existing_command_name`) explicitly required by `R04` (*"conflicts with an existing command name"*), closing the surviving `or -> and` mutant at `src/click/core.py:1823` (`10/12 -> 11/12` feature-only, `11/12 -> 12/12` packaged-regression). `instruction.md`, `solution/patch.diff`, and existing 6 tests remained unchanged.
  2. `click-utils-lazy-file-context-manager-support` (`v1 -> v2`, `3855453abb90ba4c -> dfbd287bb589c9d5`): Expanded `pass_to_pass.json` from the accidentally truncated 6 files (`17` tests) to 40 sandbox-compatible upstream Click test files (`2,086` tests, including `tests/test_basic.py::test_file_lazy_mode`), closing the `ensure_open: False -> True` mutant in packaged regressions (`1/2 -> 2/2`). Three upstream files are excluded with technical justification: `test_echo_via_pager.py` (fails standalone due to lazy `_termui_impl`), `test_deprecations.py` (requires editable `.dist-info` absent in PYTHONPATH-only Docker VM), and `test_termui.py` (executes temp binary blocked by `noexec` `/tmp`). All 42 non-pager files (`2,372` tests) pass in full upstream verification.
  3. `click-parser-stop-on-first-argument` (`v1 -> v2`, `33378a072fa54e1a -> 1b9a6f0b54f92fb0`): Flattened `_OptionParser._process_args_for_options` using early `continue` and `return` to separate option dispatch from positional handling, resolving `CQ13` nesting (`5 -> 3 <= 4`) to `PASS (100.0)` without weakening CQ13 and verified against all `2,372` upstream Click tests (`0` failed) and official Harbor Docker `nop=0.0`/`oracle=1.0`.

---

## 6. Remaining Limitations and Honest Caveats

1. **Terminology Boundary (Harbor-Validated vs ForgeBench G01-G12 Certified)**:
   - All five packages under `hackathon/tasks/` and `hackathon/submission/tasks/` are **Harbor-validated** (`HARBOR_VALIDATED`, `nop = 0.0`, `oracle = 1.0` inside Docker). They are **not** canonical ForgeBench `G01-G12` certified tasks: Harbor packages use a single reference patch (`solution/patch.diff`), no independent Reference B or frozen holdout suite (`G04`/`G06` unavailable), no formal requirement-to-test matrix (`G07` unavailable), no 5x cold replay (`G10` unavailable), no CAS holdout bundle (`G12` unavailable), and 4 of 5 tasks have fewer than 5 AST structural mutants (`G08` requires `>= 5` eligible; note `click-group-command-alias-support` v2 now passes canonical G08 on both feature-only `11/12` and packaged-regression `12/12`, and all 5 packages pass canonical `G09` at `100.0 PASS`). Full canonical G01-G12 certification is demonstrated separately in `experiments/results/PHASE10_EXTERNAL_VALIDITY_REPORT.md` (`3/3` independent MIT repos certified).
2. **Remaining Requirement-to-Test Scope Nuances in Unchanged v1 Packages**:
   - `click-shell-completion-metadata-filtering` (`v1`): `instruction.md` mentions top-level `shell_complete(..., *, filter_metadata=None)` (`R05`), while `patch.diff` and `test_feature.py` cover `ShellComplete.get_completions` only.
   - Three feature-only AST mutants remain caught by packaged regressions (`20/20` = `100%`) rather than `test_feature.py` alone (`17/20` = `85%`): `core.py:2131` (`+ -> -` in `NoSuchCommand` possibilities), `shell_completion.py:369` (`return completions -> return None`), and `utils.py:127` (`ensure_open: False -> True` default).
3. **Telemetry Scope**:
   - `hackathon/llm_telemetry.jsonl` reflects the final `--resume` pass (`9` calls, `59,885` tokens) due to the pre-fix `--resume` overwrite; all `18` candidate attempts are preserved in `hackathon/factory_report.json`.
4. **Harbor Lint Exit Code**:
   - Bare `harbor lint` exits `1` on all 5 packages due solely to Harbor v0.25's `[shared-verifier]` rule (`--ignore shared-verifier` exits `0`).

---

## 7. Exact Reproduction Instructions

### Prerequisites
- Python `3.12+` with virtualenv (`.venv`), Docker daemon running, Git installed, `harbor==0.25.0` installed, and `forgebench-runner:py312` image built (`docker build -t forgebench-runner:py312 runner/`).
- Set `FORGEBENCH_MODEL_BASE_URL` and `FORGEBENCH_MODEL_API_KEY` only for live LLM task generation; Docker validation, mutation auditing, pitch deck rendering, and all tests run 100% offline with zero API calls.

### 1. Validate Any Submitted Harbor Package Directly with Harbor v0.25.0 in Docker
```bash
# Baseline check (expected reward: 0.0)
.venv/bin/harbor run   -p hackathon/submission/tasks/click-group-command-alias-support   -a nop -k 1 -o /tmp/harbor-nop --no-delete -y

# Oracle check (expected reward: 1.0)
.venv/bin/harbor run   -p hackathon/submission/tasks/click-group-command-alias-support   -a oracle -k 1 -o /tmp/harbor-oracle --no-delete -y

# Validate + Docker VM AST mutation & CQ01-CQ32 audit via ForgeBench CLI
git clone https://github.com/pallets/click.git /tmp/pallets-click
git -C /tmp/pallets-click checkout cf19179e8e2fd54c601378cec9e0d21bb12b6fb1

.venv/bin/forge harbor validate   hackathon/submission/tasks/click-group-command-alias-support   --out-dir /tmp/harbor-validate   --repo-dir /tmp/pallets-click
```

### 2. Generate a Fresh 5-Task Harbor Suite from `pallets/click@8.5.1`
```bash
.venv/bin/forge harbor generate   --repo-dir /tmp/pallets-click   --out-dir /tmp/harbor-repro   --count 5   --model gemini-3.1-flash-lite
```

### 3. Rebuild the 10-Slide Pitch Deck PDF from Live UI + Recorded Evidence
```bash
.venv/bin/python hackathon/deck/capture_ui_shots.py
.venv/bin/python hackathon/deck/build_deck_pdf.py
```

### 4. Run Verification Checks and Web Interface
```bash
.venv/bin/pytest -q tests/unit/test_harbor_exporter.py tests/security/test_docker_vm_sandbox.py
.venv/bin/forge quality check --profile first-party
.venv/bin/forge serve --host 127.0.0.1 --port 8010
```
