# ForgeBench

Version 1.0 · 2026-12-05 · Implemented local control plane, restricted runner, clean-code evaluator, and dashboard.

ForgeBench manufactures repository-specific coding challenges, validates their behavioral tests against competing implementations, and evaluates submitted patches for correctness, engineering quality, minimality and reproducibility. It is a task factory first, a benchmark evaluator second. Neither an LLM reviewer nor a line count can certify correctness.

## Quickstart

Prerequisites: Python 3.11+ (tested on Python 3.12.13), Git, Node.js 20+ (optional for the web dashboard), and optional Docker/Colima VM for `docker_vm_isolated` mode.

```sh
./setup.sh
./start.sh
```

- API control plane: `http://127.0.0.1:8000/v1/health`
- Web dashboard: `http://127.0.0.1:5173`
- Default model mode is `recorded` (deterministic fixture blueprints; zero API keys required). Set `FORGEBENCH_MODEL_MODE=live` and `FORGEBENCH_MODEL_API_KEY` to call an OpenAI-compatible provider. Offline replay never invokes a model.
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

## Pilot Benchmark Results

Measured E1-E5 outputs, CSV/JSONL exports, verified public bundle sample, CLI demo transcript, and limitations are recorded in [experiments/results/REPORT.md](experiments/results/REPORT.md).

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
- **Execution boundary:** `runner/` supports `trusted_local_subprocess` (explicitly labeled `lower_assurance_trusted_local`), `process_isolated_oracle` (`higher_assurance_external_oracle`, keeping hidden oracles outside candidate workspaces), and `docker_vm_isolated` (`docker_vm_sandboxed` using `runner/Dockerfile`, `--network=none`, `--read-only`, `--cap-drop=ALL`, and unprivileged UID 65534).
- **Policy & calibration limits:** Numeric ratios (`1.5x` advisory, `2.0x` review), weights, and mutation targets are frozen per task as initial engineering defaults, not universal scientific cutoffs. Certification means collected checks passed a versioned policy, not formal proof of defect absence.
