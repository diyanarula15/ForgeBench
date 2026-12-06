# ForgeBench

Version 1.1 · 2026-12-05 · Implemented local control plane, Docker VM / isolated runner, clean-code evaluator, and verified 11-screen dashboard.

ForgeBench manufactures repository-specific coding challenges, validates their behavioral tests against competing implementations, and evaluates submitted patches for correctness, engineering quality, minimality and reproducibility. It is a task factory first, a benchmark evaluator second. Neither an LLM reviewer nor a line count can certify correctness.

## Quickstart

Prerequisites: Python 3.11+ (tested on Python 3.12.13), Git, Node.js 20+ (optional for the web dashboard), and Docker/Colima VM for `docker_vm_isolated` mode.

```sh
./setup.sh           # add --dev to install pytest, mypy, and playwright for browser E2E
./start.sh
```

- API control plane: `http://127.0.0.1:8000/v1/health`
- Web dashboard: `http://127.0.0.1:5173`
- Default model mode is `recorded` (deterministic fixture blueprints; zero API keys required). Set `FORGEBENCH_MODEL_MODE=live`, `FORGEBENCH_MODEL_BASE_URL`, and `FORGEBENCH_MODEL_API_KEY` to call an OpenAI-compatible provider on arbitrary unseen repositories with zero recorded blueprint fallback. Offline replay never invokes a model.
- Operator endpoints (local filesystem import, reference patches, holdout suites, waivers, operator zip export) require `X-ForgeBench-Operator-Token` matching `FORGEBENCH_OPERATOR_TOKEN`.

## CLI Workflow

```sh
.venv/bin/forge health
.venv/bin/forge policy inspect
.venv/bin/forge repo add /path/to/git-repo
.venv/bin/forge generate --repo REPO_ID --count 6 --seed 42 --policy policies/default.yaml
.venv/bin/forge task inspect TASK_ID --version 1 --view public
.venv/bin/forge evaluate TASK_ID --version 1 --patch candidate.diff --label candidate-a
.venv/bin/forge replay TASK_ID --version 1 --runs 5
.venv/bin/forge export TASK_ID --version 1 --view public --out public.zip
.venv/bin/forge quality check --base HEAD~1 --profile first-party
.venv/bin/forge experiment run experiments/e2_clean_code.yaml
```

## Live LLM Multi-Agent Pilots (Unseen Repos & Model Comparison)

When an OpenAI-compatible API key is exported in `FORGEBENCH_MODEL_API_KEY`, run live unseen-repository generation (Phase 9A) or multi-model comparative patch evaluation (Phase 9D) inside Docker VM isolation:

```sh
# 10C: Live task generation across 3 pinned external public GitHub repos (15 proposals)
.venv/bin/python experiments/run_live_llm_pilot.py \
  --mode 10c --models gpt-4o --repos-manifest experiments/external_repos_manifest.json \
  --tasks 15 --base-url https://api.openai.com/v1 --isolation docker_vm_isolated

# 10D: Comparative 3-model evaluation on 10 certified tasks under identical constraints
.venv/bin/python experiments/run_live_llm_pilot.py \
  --mode 10d --models model-a,model-b,model-c --tasks 10 \
  --base-url https://api.openai.com/v1 --isolation docker_vm_isolated
```

The runner fails closed (exit code 2) if the configured API key environment variable is unset and never synthesizes remote model outputs.

## Verification Commands

```sh
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy forgebench runner
.venv/bin/bandit -q -r forgebench runner -ll
.venv/bin/forge quality check --profile first-party
.venv/bin/pytest -q tests/unit tests/integration tests/security tests/e2e
(cd frontend && npm run lint && npm run typecheck && npm run test && npm run build)
```

## Benchmark Results and Hardening Audit

- Pilot E1-E5 outputs, CSV/JSONL exports, verified public bundle sample, and CLI transcript: [experiments/results/REPORT.md](experiments/results/REPORT.md).
- Real-world validation and hardening audit (Phase 9A-9H: 3 unseen repositories + live HTTP/dynamic Arena, 8/8 real Docker VM sandbox isolation tests, 64-patch blind clean-code holdout, independent two-arm fairness audit, real headless Chromium browser E2E across all 11 screens, and 10-point architecture audit): [experiments/results/PHASE9_AUDIT_REPORT.md](experiments/results/PHASE9_AUDIT_REPORT.md).
- External validity and live yield recovery report (Phase 10A-10G + v2 + yield recovery: 264 completed remote calls across real Google AI Studio models, 3 pinned public MIT repos `tomli`/`python-tabulate`/`more-itertools`, historical 0/15 v1 and 0/9 v2 preserved alongside 3/3 repos certified in yield recovery with all 12/12 G01-G12 gates PASS and 15/15 offline 5x Docker replays, 4-model x 10-task = 40 Docker VM candidate evaluations, fresh 30-patch external quality holdout, and measured operational benchmarks): [experiments/results/PHASE10_EXTERNAL_VALIDITY_REPORT.md](experiments/results/PHASE10_EXTERNAL_VALIDITY_REPORT.md) and [experiments/external_repos_manifest.json](experiments/external_repos_manifest.json).
- Harbor v0.25.0 automated task factory suite on `pallets/click@cf19179` (`18` proposals, `5` Harbor-validated packages with `nop=0.0` / `oracle=1.0`, `13` rejected proposals; final v2: `27` feature tests, `17/20` feature-only and `20/20` packaged-regression & full-Click AST mutants killed, `5/5` CQ01-CQ32 PASS mean `100.0`; archived v1 baseline: `26` feature tests, `16/20` feature-only / `18/20` packaged / `19/20` full, `4 PASS / 1 REVIEW`; tracked separately from full G01-G12 ForgeBench certification): [hackathon/submission/README.md](hackathon/submission/README.md), [hackathon/TECHNICAL_EXPLANATION.md](hackathon/TECHNICAL_EXPLANATION.md), [hackathon/factory_report.json](hackathon/factory_report.json), and `forge harbor generate` / `forge harbor validate`.

## Specification Document Set

| Document | Purpose |
|---|---|
| [PRODUCT_REQUIREMENTS.md](PRODUCT_REQUIREMENTS.md) | Scope, users, deliverables, features and acceptance criteria |
| [TECHNICAL_REQUIREMENTS.md](TECHNICAL_REQUIREMENTS.md) | Architecture, storage, interfaces, sandbox and contracts |
| [TASK_FACTORY_AND_VALIDATION.md](TASK_FACTORY_AND_VALIDATION.md) | Generation, independent implementations, test verification and publication |
| [CODE_QUALITY_STANDARD.md](CODE_QUALITY_STANDARD.md) | Clean-code policy, anti-pattern catalogue and decision rules |
| [BENCHMARK_SPECIFICATION.md](BENCHMARK_SPECIFICATION.md) | Minimality, quality scoring, calibration, experiments and reporting |
| [APP_FLOW.md](APP_FLOW.md) | User workflows, task lifecycle and evaluation flow |
| [DESIGN_PLAN.md](DESIGN_PLAN.md) | UI hierarchy, interaction and visual system |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | Ordered phases, ownership, exit criteria and implementation prompts |
| [TESTING_GUIDE.md](TESTING_GUIDE.md) | Test matrix, fixtures, attack simulations and acceptance checks |
| [RESEARCH_AND_REFERENCES.md](RESEARCH_AND_REFERENCES.md) | Public sources, rationale and evidence limitations |
| [AGENTS.md](AGENTS.md) | Mandatory instructions for coding agents developing ForgeBench |
| [quality_policy.yaml](quality_policy.yaml) | Authoritative default policy (mirrored in `policies/default.yaml` and verified identical in tests) |

## Architecture and Isolation Notes

- **Control plane & CLI:** Python/FastAPI modular monolith (`forgebench/`), SQLite WAL with foreign keys, persistent job queue/event stream, and SHA-256 content-addressed artifacts. CLI and HTTP API share `ApplicationService`.
- **Execution boundary:** `runner/` supports `trusted_local_subprocess` (`lower_assurance_trusted_local`), `process_isolated_oracle` (`higher_assurance_external_oracle`, keeping hidden oracles outside candidate workspaces), and `docker_vm_isolated` (`docker_vm_sandboxed` using `runner/Dockerfile` -> `forgebench-runner:py312`, `--network=none`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, unprivileged UID 65534, PID/memory/log caps, and forced container cleanup on timeout).
- **Policy & calibration limits:** Numeric ratios (`1.5x` advisory, `2.0x` review), weights, and mutation targets are frozen per task as initial engineering defaults, not universal scientific cutoffs. Certification means collected checks passed a versioned policy, not formal proof of defect absence.
