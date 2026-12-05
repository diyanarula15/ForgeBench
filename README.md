# ForgeBench | Implementation document set

Version 1.0 · 2026-12-05 · Proposed specification, not an implemented system.

ForgeBench manufactures repository-specific coding challenges, validates their behavioral tests against competing implementations, and evaluates submitted patches for correctness, engineering quality, minimality and reproducibility. It is a task factory first, a benchmark evaluator second. Neither an LLM reviewer nor a line count can certify correctness.

## Read in this order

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
| [quality_policy.yaml](quality_policy.yaml) | Proposed machine-readable policy defaults; implement a validated loader |

## Decisions already made for the MVP

- Python 3.11+ target repositories with pytest, Git and a reproducible dependency environment. Start with local/sample repositories and an allowlisted public repository importer; expand language support via adapters later.
- Python/FastAPI modular monolith, SQLite, a persistent worker, content-addressed artifacts, React/TypeScript frontend. CLI first so the UI never becomes the only execution path.
- Deterministic state machine orchestrates narrowly scoped LLM calls. A provider-neutral adapter supports recorded fixtures and real model calls. Offline replay never requires an LLM.
- Independently authored implementations, test suites, mutants and holdout tests. Frozen artifacts are replayable; fresh LLM generation is not guaranteed to be identical.
- Quality gate distinguishes hard failures, review-required findings and warnings. Correctness is non-compensatory. Minimum size is not maximum quality. No AI-authorship detection claims.
- No em dashes in new first-party prose/comments by default. Preserve existing external source, meaningful literal values, Unicode identifiers and test data. Never rewrite a candidate's patch silently.
- Numeric limits are initial engineering defaults, not established scientific cutoffs. Freeze policy per benchmark version and calibrate before claiming generality.

## Definition of done

A developer can import a real repository, create a batch of distinct tasks, observe why some are rejected, inspect the complete public/evaluator artifacts for certified tasks, evaluate both clean and deliberately bloated correct patches, replay frozen artifacts in clean environments, and export measured experiment results. Every quality finding has a rule, source location, evidence and severity. No simulated metrics may appear as actual results.

All files in this set are design specifications. No runtime implementation, empirical benchmark result, provider credential, container image or finished UI is included.
