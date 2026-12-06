# ForgeBench

**Automated repository-to-benchmark task factory that turns any pinned Git commit into Docker-validated Harbor v0.25.0 coding challenges, with AST mutation strength proofing and 32-rule clean-code grading.**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-003D5C?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Harbor v0.25.0](https://img.shields.io/badge/Harbor-v0.25.0-FF6600?style=flat-square)](hackathon/submission/README.md)
[![Docker VM Isolated](https://img.shields.io/badge/Execution-Docker%20VM%20Isolated-003D5C?style=flat-square&logo=docker&logoColor=white)](runner/Dockerfile)
[![Click Suite 5/5 Validated](https://img.shields.io/badge/pallets%2Fclick-5%2F5%20Harbor--Validated-003D5C?style=flat-square)](hackathon/factory_report.json)
[![Quality Engine CQ01-CQ32](https://img.shields.io/badge/Clean--Code-CQ01--CQ32-FF6600?style=flat-square)](CODE_QUALITY_STANDARD.md)

<p align="center">
  <img src="hackathon/deck/shots/forge-step5-grade.png" alt="ForgeBench interactive interface showing automated repo inspection, live behavioral test generation, and line-level clean-code grading" width="90%" />
</p>

<p align="center">
  <em>Interactive ForgeBench walkthrough, Report card grader, and Control plane workbench wired to live Harbor v0.25.0 packages.</em>
</p>

---

## How ForgeBench Works

Static coding benchmarks leak into training data, accept shortcut solutions when tests are weak, and ignore bloated patches that barely pass. ForgeBench addresses all three in one automated pipeline:

1. **AST Repository Mapping (`forgebench/repository/graph.py`):** Parses a pinned Git commit into a module, symbol, and test graph and selects distinct library subsystems with zero bug-fix shortcuts.
2. **Three-Role Isolated Generation (`forgebench/factory/harbor_pipeline.py`):** Separates the Feature Architect, Reference Engineer, and independent QA Test Author (zero patch leakage to QA), backed by bounded role-targeted repair inside hardened `RunnerClient` Docker VM sandboxes (`--network=none`, `--read-only`, `--cap-drop=ALL`, UID `65534`).
3. **Harbor v0.25.0 Container Validation (`forgebench/evaluation/harbor.py`):** Exports standardized 5-part Harbor packages (`task.toml`, `instruction.md`, `environment/Dockerfile`, `solution/`, `tests/`) and validates `nop = 0.0` and `oracle = 1.0` inside Docker.
4. **Mutation Proofing & Clean-Code Audit (`forgebench/evaluation/mutation.py`, `forgebench/quality/`):** Injects deterministic AST faults to verify test strength and grades passing solutions across 32 static, AST, and token-minimality rules (`CQ01`-`CQ32`).

| Report Card (Line-Level Bloat Detection) | Control Plane (Scoped Harbor & Runner Workbench) |
|---|---|
| ![ForgeBench Report Card](hackathon/deck/shots/report-card-model-b.png) | ![ForgeBench Control Plane](hackathon/deck/shots/control-plane-overview.png) |

---

## Quick-Start & Installation

**Prerequisites:** Python `3.11+` (tested on `3.12`), Git, Docker daemon, and Node.js `20+` (for the web dashboard).

```bash
# 1. Clone the repository
git clone https://github.com/diyanarula15/ForgeBench.git
cd ForgeBench

# 2. Create virtualenv and install ForgeBench (add --dev for pytest, mypy, playwright)
./setup.sh --dev

# 3. Build the hardened unprivileged Docker VM runner image
docker build -t forgebench-runner:py312 runner/

# 4. Launch the FastAPI control plane (port 8000) and React web UI (port 5173)
./start.sh
```

- **Web Dashboard:** `http://127.0.0.1:5173`
- **API Health Endpoint:** `http://127.0.0.1:8000/v1/health`
- **Offline Default:** Runs in `recorded` mode with zero API keys required. For live task generation against arbitrary repositories, export `FORGEBENCH_MODEL_BASE_URL` and `FORGEBENCH_MODEL_API_KEY`.
- **Scope Protection:** Operator endpoints (reference patches, holdout suites, waivers, operator exports) require `X-ForgeBench-Operator-Token` matching `FORGEBENCH_OPERATOR_TOKEN`.

---

## Usage Examples

### 1. Validate a Submitted Harbor v0.25.0 Task Package in Docker

```bash
# Baseline check (expected reward: 0.0; feature tests fail, upstream regressions pass)
.venv/bin/harbor run   -p hackathon/submission/tasks/click-group-command-alias-support   -a nop -k 1 -o /tmp/harbor-nop --no-delete -y

# Oracle check (expected reward: 1.0; all feature and upstream regression tests pass)
.venv/bin/harbor run   -p hackathon/submission/tasks/click-group-command-alias-support   -a oracle -k 1 -o /tmp/harbor-oracle --no-delete -y
```

### 2. Generate and Audit a Fresh Harbor Task Suite

```bash
# Pin the starter repository at release 8.5.1
git clone https://github.com/pallets/click.git /tmp/pallets-click
git -C /tmp/pallets-click checkout cf19179e8e2fd54c601378cec9e0d21bb12b6fb1

# Run the automated 5-task Harbor factory (uses docker_vm_isolated by default)
.venv/bin/forge harbor generate   --repo-dir /tmp/pallets-click   --out-dir /tmp/harbor-repro   --count 5   --model gemini-3.1-flash-lite

# Validate a package and run Docker VM AST mutation + CQ01-CQ32 quality audit
.venv/bin/forge harbor validate   hackathon/submission/tasks/click-group-command-alias-support   --out-dir /tmp/harbor-validate   --repo-dir /tmp/pallets-click
```

### 3. Run Canonical G01-G12 Factory, Evaluation, and Replay CLI

```bash
.venv/bin/forge health
.venv/bin/forge repo add /path/to/git-repo
.venv/bin/forge generate --repo REPO_ID --count 6 --seed 42 --policy policies/default.yaml
.venv/bin/forge evaluate TASK_ID --version 1 --patch candidate.diff --label candidate-a
.venv/bin/forge replay TASK_ID --version 1 --runs 5
.venv/bin/forge quality check --profile first-party
```

### 4. Rebuild the 10-Slide Pitch Deck PDF

```bash
.venv/bin/python hackathon/deck/capture_ui_shots.py
.venv/bin/python hackathon/deck/build_deck_pdf.py
```

---

## Measured Results & Key Artifacts

Harbor-validated tasks (`HARBOR_VALIDATED`) and full canonical `G01-G12` certified tasks (`CERTIFIED`) are tracked strictly separately:

- **Innodata Track 1 Harbor Suite (`pallets/click@cf19179`, `8.5.1`):** `18` proposals evaluated, `13` auto-rejected, **`5 / 5` Harbor-validated** (`nop = 0.0`, `oracle = 1.0`, `0` regression failures). Final v2 suite has `27` pure fail-to-pass feature tests (`v1`: `26`), kills `17/20` (`85%`) AST structural mutants on feature tests alone (`v1`: `16/20`) and `20/20` (`100%`) with packaged and full-Click regressions (`v1`: `18/20` packaged, `19/20` full), and scores **`5/5 PASS`** (`100.0` mean) on `CQ01`-`CQ32` (`v1`: `4 PASS / 1 REVIEW`, `97.5`).
- **Canonical `G01-G12` External Validity Suite (Separate):** `3 / 3` independent public MIT GitHub repositories certified (`hukkin/tomli`, `astanin/python-tabulate`, `more-itertools/more-itertools`; all 12/12 gates PASS, `20/20` eligible mutants killed, `15/15` 5x offline Docker replays), plus 40 multi-model Docker VM candidate evaluations.

| Artifact | Path |
|---|---|
| Clean Track 1 Submission Bundle | [hackathon/submission/README.md](hackathon/submission/README.md) |
| Technical Explanation & Compliance Audit | [hackathon/TECHNICAL_EXPLANATION.md](hackathon/TECHNICAL_EXPLANATION.md) |
| 10-Slide Pitch Deck PDF | [hackathon/ForgeBench_Innodata_Hackathon_Deck.pdf](hackathon/ForgeBench_Innodata_Hackathon_Deck.pdf) |
| Video Demo Storyboard | [hackathon/VIDEO_DEMO_STORYBOARD.md](hackathon/VIDEO_DEMO_STORYBOARD.md) |
| Validation Report & CSV | [hackathon/factory_report.json](hackathon/factory_report.json), [hackathon/validation_summary.csv](hackathon/validation_summary.csv) |
| Archived v1 & Rejected Proposal Audit Trail | [hackathon/audit_evidence/v1_vs_v2_manifest.json](hackathon/audit_evidence/v1_vs_v2_manifest.json) |
| Architecture Memory Graph | [architecture_memory_graph.md](architecture_memory_graph.md) |
| Canonical External Validity Report | [experiments/results/PHASE10_EXTERNAL_VALIDITY_REPORT.md](experiments/results/PHASE10_EXTERNAL_VALIDITY_REPORT.md) |
| Core Specifications | [PRODUCT_REQUIREMENTS.md](PRODUCT_REQUIREMENTS.md), [TECHNICAL_REQUIREMENTS.md](TECHNICAL_REQUIREMENTS.md), [CODE_QUALITY_STANDARD.md](CODE_QUALITY_STANDARD.md), [BENCHMARK_SPECIFICATION.md](BENCHMARK_SPECIFICATION.md) |

---

## Contributing & License

### Contributing

Contributions that preserve strict isolation boundaries, behavioral test quality, and frozen policy integrity are welcome. Before opening a pull request, run the full local verification suite:

```bash
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy forgebench runner
.venv/bin/bandit -q -r forgebench runner -ll
.venv/bin/forge quality check --profile first-party
.venv/bin/pytest -q tests/unit tests/security
(cd frontend && npm run lint && npm run typecheck && npm run test)
```

Please follow [CODE_QUALITY_STANDARD.md](CODE_QUALITY_STANDARD.md) when submitting code or policy updates. Any change to a frozen benchmark task package must create a new version while archiving prior versions and hashes.

### License

Developed by Team **PunjabiAgye oye** (Team Leader: **Diya Narula**) for the Innodata AI Hackathon, Track 1. Target starter repository [`pallets/click`](https://github.com/pallets/click) is licensed under the `BSD-3-Clause` license; generated task packages record full repository provenance and licensing in each package's `task.toml`.
