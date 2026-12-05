# ForgeBench Phase 10: External Validity and Production Proof Report

Date: 2026-12-06
Overall Phase 10 Status: **BLOCKED (10A, 10C, 10D blocked on missing live LLM API credentials; 10B, 10E, 10F infrastructure, 10G packaging/tests completed and verified)**
Policy: `forgebench-pilot-v1` (SHA-256 `813392dab5e39a25100e930b52d59b0199e09832d98d110f4388a35d0b0b4e61`)
Runtime: Python 3.12.13 (`Darwin-arm64`), Node.js v26.7.0, Colima Docker VM (`Docker 29.5.2`, `linux/aarch64`, image `forgebench-runner:py312`), Headless Chromium (Playwright)
Artifacts:
- Provenance manifest: `experiments/external_repos_manifest.json`
- Phase 10B exports: `experiments/results/phase10b_external_repos.{json,csv,jsonl}`
- Phase 10E exports: `experiments/results/phase10e_fresh_quality_holdout.{json,csv,jsonl}`
- Phase 10F exports: `experiments/results/phase10f_operational_benchmarks.{json,csv}`

Per Phase 10 completion criteria, Phase 10 is NOT marked complete until genuine external LLM execution (10A), autonomous task generation (10C), and multi-model coding-agent comparison (10D) execute against real provider credentials. No model outputs, benchmark metrics, or local scripted HTTP stand-ins were fabricated to claim completion.

## 1. Subphase Status Matrix

| Subphase | Deliverable | Status | Measured Evidence / Blocker |
|---|---|---|---|
| **10A** | Genuine LLM execution & provider observability | **BLOCKED (execution)** / Hardening complete | Added `latency_ms`, `retry_count`, bounded transient HTTP 429/5xx retries, and provider-reported `usage.cost` capture in `forgebench/model_gateway.py` (unit-tested). Live remote execution **BLOCKED**: zero provider API keys configured (`FORGEBENCH_MODEL_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `AI_GATEWAY_API_KEY` all unset; `vercel ai-gateway api-keys list` returned 0 keys; no `ollama`/`vllm`/`llama-server` installed). |
| **10B** | 3 independently maintained public GitHub Python repos | **COMPLETED** | Imported & commit-pinned `hukkin/tomli`, `astanin/python-tabulate`, and `more-itertools/more-itertools` (all MIT) inside `docker_vm_isolated`; **1,116/1,116 upstream pytest tests passed**, 15 pure-AST opportunities discovered across 5 categories, 0 repo-specific production code. |
| **10C** | Autonomous live-LLM generation of 15 fresh challenges | **BLOCKED** | Runner `experiments/run_live_llm_pilot.py --mode 10c` wired to `experiments/external_repos_manifest.json` and fails closed with `status=BLOCKED` (exit code 2) until `FORGEBENCH_MODEL_API_KEY` is exported. |
| **10D** | 3 real coding models compared on 10 certified tasks | **BLOCKED** | Runner `experiments/run_live_llm_pilot.py --mode 10d` records every required metric (`outcome_category`, `functional_pass`, `clean_solve`, `semantic_edit_volume`, `proportionality_index`, `quality_score` only when passing, `cq_violations`, `regression_failures`, `tokens_in/out`, `cost_usd`, `latency_ms`, `retry_count`, `response_hash`, `peak_rss_kb`); fails closed (`status=BLOCKED`, exit code 2) without live API key. |
| **10E** | Fresh independent quality holdout + `CQ13` investigation | **COMPLETED (static audit)** / Reference audit **BLOCKED** with 10C | Kept Phase 9C 64-patch holdout 100% frozen (SHA-256 unchanged). Implemented principled `CQ13` flat entry validation guard distinction; evaluated untuned on a brand-new 30-patch holdout on the 3 external GitHub repos: **TP=15, FP=4, FN=0, TN=11 (Recall 1.0000, Precision 0.7895, F1 0.8824)** vs size-only F1 0.4000. Honest failure analysis documented in Section 4. |
| **10F** | Measured operational benchmarks (latency, memory, storage) | **PARTIAL (infra complete; LLM cost BLOCKED)** | Measured real import, AST graph, opportunity discovery, 15 cold Docker VM replays (5x per external repo, 100% exact match), storage growth (`2.50 MB`), and peak RSS (`117.4 MB`). LLM calls/cost per certified task remain **BLOCKED** pending 10A/10C. |
| **10G** | Reproducible dev deps, expanded frontend tests, final verification | **COMPLETED** | Added `[project.optional-dependencies] dev` (`pytest`, `mypy`, `playwright`) in `pyproject.toml` + `./setup.sh --dev`; expanded frontend Vitest suite from 1 to **8 behavioral tests** alongside full 11-screen headless Chromium E2E; verified all static, security, unit, Docker VM, and browser suites. |

## 2. Real-World Bugs Uncovered by Testing Independent Public GitHub Repos

Running ForgeBench against `hukkin/tomli`, `astanin/python-tabulate`, and `more-itertools/more-itertools` immediately surfaced two real-world repository-intelligence defects that synthetic fixture repositories had hidden:

1. **Singular `test/` directory misclassified as production code (`forgebench/repository/graph.py`)**: `python-tabulate` places its test suite under `test/` (singular) rather than `tests/`. Previously `graph.py` checked only `"tests" in Path(rel).parts`, causing `test/common.py` to be marked `is_test=False` and selected as a production target module! Fixed generally to classify `test/`, `tests/`, and `conftest.py` as test modules.
2. **Substantive package `__init__.py` excluded from opportunity discovery (`forgebench/factory/opportunities.py`)**: `python-tabulate` implements its core library directly inside `tabulate/__init__.py` (2,900 lines). Previously `opportunities.py` unconditionally skipped `__init__.py` whenever any other `.py` file existed, ignoring `tabulate/__init__.py` and falling back to auxiliary scripts. Updated to exclude only re-export-only `__init__.py` modules (zero defined public symbols) and auxiliary directories (`scripts/`, `docs/`, `benchmark/`, `fuzzer/`, `profiler/`, `examples/`, `setup.py`). After the fix, all 5 opportunities on `python-tabulate` cleanly target `tabulate/__init__.py`.

## 3. Phase 10B: Independently Maintained Public GitHub Repositories

All three repositories were cloned over allowlisted HTTPS (`github.com`), commit-pinned, verified inside `--network=none`, `--read-only`, `--cap-drop=ALL`, UID 65534 Docker VM (`forgebench-runner:py312`), and recorded in `experiments/external_repos_manifest.json`:

| Repository | Domain | License | Pinned Commit SHA | Tree SHA-256 (prefix) | Upstream Tests Passed (Docker VM) | AST Files / Symbols / Edges | Primary Opportunity Target |
|---|---|---|---|---|---:|---|---|
| `hukkin/tomli` | Configuration & TOML Parsing | MIT | `43a86ade8b795c6ef9b4ec53372a607cd1ed426f` | `c31a8f25d64d` | 17 / 17 | 1,010 / 91 / 134 | `src/tomli/_parser.py` |
| `astanin/python-tabulate` | CLI & Table Formatting | MIT | `268615a5c27dc40e5c22454c07b44d5c50410da0` | `634ca5a3bd94` | 323 / 323 | 26 / 477 / 557 | `tabulate/__init__.py` |
| `more-itertools/more-itertools` | Functional Iterator Algorithms | MIT | `2fcba76555fe5dec0ccccc6b30e6dda584b288d2` | `02507238446f` | 776 / 776 | 39 / 1,255 / 163 | `more_itertools/more.py` |

Note on external repository probing: during 10B selection, 5 other public repos (`pallets/itsdangerous`, `python-semver/python-semver`, `python-humanize/humanize`, `jaraco/inflect`, `pallets/click`) failed baseline collection inside the offline `forgebench-runner:py312` image because their upstream test suites require extra third-party test plugins/packages (`freezegun`, `pytest-cov`, etc.) absent from the offline runner image. Supporting arbitrary third-party wheel caches per repo remains a documented operational prerequisite for repositories with non-stdlib test dependencies.

## 4. Phase 10E: Fresh Quality Holdout on External Repos and Principled `CQ13` Evaluation

### 4.1 Holdout Provenance and Freeze Integrity

- **Frozen Phase 9C holdout (`experiments/blind_clean_code_holdout.py`)**: Unmodified (`git diff` empty; SHA-256 `61f3...` recorded in `phase10e_fresh_quality_holdout.json`). Labels for Phase 9C were authored by the ForgeBench coding agent in Phase 9C and frozen at commit `63bb9d7`.
- **Fresh Phase 10E holdout (`experiments/run_phase10_external_validation.py`)**: 30 brand-new patches (15 defects `E10P01`-`E10P15` + 15 clean controls `E10N01`-`E10N15`) authored against the 3 independent upstream GitHub codebases (`tomli`, `python-tabulate`, `more-itertools`). Authored and frozen on `2026-12-06` by the evaluation agent (`independent_human_annotator: false`; third-party human annotation remains recommended for external publication).

### 4.2 Principled General `CQ13` Improvement (No Special-Casing)

In `forgebench/quality/static.py`, `run_radon_complexity_and_size_delta` now distinguishes up to 2 flat top-level entry validation guards (`if <simple_cond>: raise ...` with no `else`/`elif`, no nested block, no comprehensions/lambdas, no >2-clause boolean ops, placed before any loop/`try`, with zero added nesting depth on an existing function) from unnecessary branching complexity. New high-CC functions (`prev_cc == 0`), `if/elif/else` chains, nested branches, increased nesting depth, and >2 stacked guards continue to trigger `CQ13`.

### 4.3 Measured Untuned Results on Fresh 30-Patch External-Repo Holdout

| Evaluator | TP | FP | FN | TN | Precision | Recall | F1 | False Positive Rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ForgeBench Evidence Rules (untuned on 10E) | 15 | 4 | 0 | 11 | 0.7895 | 1.0000 | 0.8824 | 0.2667 |
| Size-Only Baseline (`ratio > 2.0x`) | 4 | 1 | 11 | 14 | 0.8000 | 0.2667 | 0.4000 | 0.0667 |

### 4.4 Honest Analysis of Observed False Positives (Retained Untuned)

The fresh external-repo holdout succeeded in doing what a good holdout should do: it confirmed **100% defect recall (15/15)** AND exposed 3 genuine real-world static-rule edge behaviors on legacy open-source codebases:

1. **Single-clause flat guards passed (`E10N01`, `E10N02`, `E10N05` had zero `CQ13` findings)**, confirming `CQ13` no longer falsely penalized single-condition boundary guards on `tomli.loads()` (CC=12) or `tabulate.tabulate()` (CC=62).
2. **Compound `and`/`or` entry guards (`E10N03` on `collapse()`, `E10N04` on `is_prime()`)**: Radon adds `+2` McCabe CC for a 2-operand boolean guard (`if levels is not None and levels < 0: raise ...`), whereas our flat guard credit subtracted `1` per `ast.If`, leaving a net `+1` CC delta above `max_cc=10`. A future v2 policy should credit the actual simple boolean guard delta (up to 2) rather than a fixed `1`.
3. **Inherited giant upstream function (`E10N05` on `tabulate()`, >300 executable lines)**: `CQ13` passed cleanly, but `CQ14` (`exec_lines > 60 and exec_lines > prev_lines`) fired on a 2-line addition to an already 300-line upstream function. Future policy v2 should gate `CQ14` on a minimum added-line delta (e.g., `delta_lines >= 15`) when modifying an already-oversized inherited function.
4. **Small-comparator ratio instability (`E10N07` on `tomli/_re.py`)**: Because the reference comparator was a 20-token 1-liner, a clean 41-token validation helper produced `ratio = 2.05x > 2.0x` (`CQ22`). Future policy v2 should apply an additive token floor (`max(comparator, 40)` or `abs_delta >= 30`) before flagging `CQ22` on tiny functions.

## 5. Phase 10F: Measured Operational Benchmarks (Docker VM)

Measured uncontended in `docker_vm_isolated` (`forgebench-runner:py312`) across all 3 external public GitHub repositories (`experiments/results/phase10f_operational_benchmarks.json`):

| Repository | Upstream Tests | Import + Baseline Wall (s) | AST Graph (s) | Opp. Discovery (s) | Docker Replay Min / Med / Max (s) | 5x Exact Match | Artifact Delta (KB) | Snapshot Archive (KB) |
|---|---:|---:|---:|---:|---|---:|---:|---:|
| `tomli` | 17 | 5.113 | 0.112 | 0.0004 | 2.374 / 2.431 / 2.475 | 5/5 (100%) | 205.2 | 76.7 |
| `python-tabulate` | 323 | 8.318 | 0.168 | 0.0005 | 7.465 / 7.602 / 7.841 | 5/5 (100%) | 439.4 | 71.7 |
| `more-itertools` | 776 | 28.426 | 0.598 | 0.0005 | 27.192 / 28.279 / 28.679 | 5/5 (100%) | 764.5 | 145.0 |

- Total SQLite + CAS store footprint after importing 3 real GitHub repos and executing 15 Docker VM replays: **2.50 MB** (`2,504,136` bytes).
- Host control-plane peak RSS memory: **117.4 MB** (`117,424,128` bytes).
- **Principal bottleneck observed**: Cold Docker container startup plus full upstream pytest execution accounts for **>96%** of non-LLM execution latency (`2.43s` to `28.28s` per run vs `0.11s`-`0.60s` AST analysis and `0.0005s` opportunity selection).
- **Blocked LLM operational metrics**: `model_calls_per_certified_task`, `cost_per_certified_task_usd`, and live `generation_latency` are explicitly **BLOCKED** until genuine provider credentials are supplied.

## 6. How to Unblock 10A, 10C, and 10D Immediately

Export a real OpenAI-compatible API key (e.g., OpenAI, OpenRouter, or Vercel AI Gateway `https://ai-gateway.vercel.sh/v1`) and run:

```sh
export FORGEBENCH_MODEL_API_KEY="your-real-key"
export FORGEBENCH_MODEL_BASE_URL="https://api.openai.com/v1"

# 10C: Autonomous live task generation across the 3 pinned external GitHub repos (15 proposals)
.venv/bin/python experiments/run_live_llm_pilot.py \
  --mode 10c \
  --models gpt-4o \
  --repos-manifest experiments/external_repos_manifest.json \
  --tasks 15 \
  --isolation docker_vm_isolated

# 10D: Comparative 3-model evaluation on 10 certified tasks under identical constraints
.venv/bin/python experiments/run_live_llm_pilot.py \
  --mode 10d \
  --models model-a,model-b,model-c \
  --tasks 10 \
  --isolation docker_vm_isolated
```
