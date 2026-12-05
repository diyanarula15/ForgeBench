# Implementation plan

Build a complete vertical slice before expanding. Each phase has an explicit scope and exit gate. Proposed effort is relative, not a promised schedule. Use one source of truth for contracts and policies; prefer simple deterministic code over agent orchestration frameworks. Use higher-capability models for architecture, oracle reasoning, independent code review and ambiguous bugs; lower-cost models for routine formatting or bounded generation only when outputs are validated. No blind trust in either.

## Phase 0: Foundation and project rules

Deliverables: initialize repo, README, AGENTS.md, pinned Python/Node tooling, dependency lock, CI, config schema, sample policy, minimal CLI/API health, artifact store and migration baseline. Set up disposable VM/runner threat boundary before executing third-party code. Choose three small licensed fixture repos or develop original fixtures with clear provenance; freeze commits and test commands. No placeholder modules for future phases. Acceptance: one command builds and tests project, no credentials committed, missing config fails clearly, policy validated and hashed, CI checks changed first-party prose and lint. Owner: foundation/backend.

## Phase 1: Repository ingestion and execution

Implement safe snapshot import, path validation, dependency preparation, runner adapter, resource limits, baseline test parsing and deterministic manifests. Test a known passing and failing repo plus unsupported configuration. Use trusted fixtures before public imports. Acceptance: pinned repo builds and baseline tests reproduce, path traversal/network/timeout tests pass, API cannot directly invoke arbitrary shell. Expose logs safely. Owner: runner/backend; security review independent.

## Phase 2: Repository intelligence and contracts

Implement Python AST graph, source evidence, test relationships, repo conventions, opportunity selector and strict contract schema. Implement model adapter with recorded fixture mode and real provider config. Contract generator, statement compiler, validity/duplicate prefilter and trace IDs. Acceptance: at least three categories on one fixture, impossible paths rejected, same frozen graph deterministic, contract examples validated, no model access to secrets. Owner: factory.

## Phase 3: Reference generation and functional validation

Implement role-specific prompts, separate contexts and workspaces, patch apply, QA and holdout freeze, independent A/B, baseline fail-to-pass and regression gates. CLI generation end-to-end for one task, persistent job state/events, budget limits. Acceptance: two nonidentical approved references pass, unchanged base fails intended new test, regression IDs unchanged, intentionally underspecified contract quarantined, hidden suite not in candidate view. Owner: factory + evaluator; test author independent of reference author.

## Phase 4: Test strength and Counterexample Arena

Implement deterministic mutant generation, semantic mutant role, eligibility witnesses, classifications and mutation report. Add Hypothesis for supported invariants. Repair loop only uses visible/repair tests, version invalidation, held-out evaluation. Acceptance: expired-discount mutant survives weak suite, new test catches it, both references still pass, critical mutant/low denominator blocks certification, equivalent/invalid mutants not treated as kills, budget exhaustion recorded. Owner: evaluator.

## Phase 5: Clean-code and minimality engine (core differentiator)

Implement diff/profile classification, semantic token edit metric, raw churn, reference comparator frozen before candidates, delta lint/complexity, AST rules, comment scanner, duplication, scope mapping, evidence findings, waiver policy and score/applicability. Implement first-party lint/prose CI. Build audited quality fixture pairs and optional bounded reduction. Acceptance: correct bloated patch flagged without functional failure; smaller hardcoded solution rejected by tests; legitimate longer solution not functionally rejected; required boundary validation, Unicode literal and inherited lint not false-blocked; new first-party U+2014 in prose caught; stable score and findings across replay; rules can't be disabled by patch. Owner: quality engine, independent calibration reviewer.

## Phase 6: Certification, diversity, export, evaluator

Implement mandatory gates, immutable artifact publication, duplicate comparison, policy-aware certificate, public/operator exports, candidate patch endpoint, evaluator status separation and replay. Acceptance: no gate bypass, hidden/reference artifacts absent from public bundle, tampered manifests rejected, candidate grading does not modify original patch, five replays agree on normalized outcomes, duplicate family variants identified. Owner: backend/evaluator.

## Phase 7: Dashboard

Build typed client and key UI screens in DESIGN_PLAN. Start with import, create run, live events, task inspector, quality comparison, library/export, replay. Arena and experiment view use existing service endpoints, not separate logic. Acceptance: full walkthrough from sample import to evaluation/replay, refresh reconnect, cancellation, errors, accessibility, private routes protected. Owner: frontend; API contract agreed before parallel work.

## Phase 8: Benchmark execution and final audit

Freeze experiment configs, task/repo split, policy and references. Generate 30 candidates if resources permit, validate targets, collect E1-E5 experiments with actual measured results, compare controls, annotate false positives and limitations. Run independent code review focused on unnecessary abstractions, duplicate logic, error paths, secrets, sandbox and leakage; resolve or document. Produce demo recording, measured CSV/JSONL, short report, README, setup steps and artifact examples. Acceptance: real evidence, reproducible setup on clean machine, all release-blocking tests pass, no fake metrics, report sample-size/infra caveats. Owner: experiments and independent audit.

## Parallelization plan

Backend foundation owns contracts and interfaces. Runner work and repository analyzer may start once snapshot and runner contracts frozen. Quality team can independently implement AST/diff fixtures after policy schema frozen, then integrate after reference generation. Frontend starts against versioned API fixtures after Phase 3 contracts, but mock data must be removed/labeled for release. Test and review owner independently designs acceptance and malicious fixtures. Avoid simultaneous edits to shared contracts and migrations; coordinate ownership. Do not create redundant implementations just for parallelism.

## Phase prompt template

Read README, AGENTS.md and phase-specific spec. Inspect current repo and existing patterns. Implement only phase deliverables, reuse existing components, minimize patch scope. Plan changed files and tests before edits. Do not add speculative dependencies, abstractions, unused flags, excessive comments or unrequested documentation. Preserve behavior, no em dashes in new first-party prose. Execute targeted tests and new phase acceptance gates; run broader relevant integration checks once at integration boundary. Report actual commands, results, failures, changed files, evidence and remaining blockers. Never fake pass results, rewrite policies to pass, or commit secrets. Stop on unresolved security boundary and report. Do not claim completion until gate evidence exists.

## Suggested first prompt (Phase 0 only)

Implement the project foundation from the attached ForgeBench docs. Create the minimum functional Python package, CLI/API health, typed policy loader, SQLite migration and content-addressed artifact store with atomic writes and verification. Set up pinned dependency workflow, tests, first-party lint/prose checking, sample config and README quickstart. Establish runner interface and threat boundary, but do not execute arbitrary repositories, implement LLM generation, frontend screens or speculative modules yet. Use a disposable test fixture. Test policy validation, hash stability, artifact integrity and persistence. Follow AGENTS.md. Report commands and actual evidence against Phase 0 criteria.
