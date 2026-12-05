# Testing guide and release acceptance

## 1. Test strategy

Unit tests for deterministic algorithms, integration tests for cross-module artifacts/runner, E2E tests for user flow, independent quality fixtures for evaluator validity, security regressions and replay tests. Run quick targeted tests during each phase; full relevant integration suite before release. Distinguish a failing test from infrastructure failure. Use stable seeds, isolated tmp dirs, fake clock only for legitimate time-dependent logic, no external network or model keys in offline CI. Real provider and VM smoke tests separately labeled. Record exact commands and test counts, not desired counts. Never mock the behavior being verified in an end-to-end check.

## 2. Acceptance matrix

| ID | Test scenario | Expected evidence |
|---|---|---|
| T01 | Import pinned repo, rebuild twice | Same snapshot/lock identity, passing baseline |
| T02 | Repo has failing baseline | Explicit failure, no generation/certification |
| T03 | Missing symbol in generated requirement | Contract rejected with source evidence |
| T04 | Frozen contract edited | New version, old results not reused |
| T05 | Role separation | A/B/QA/holdout context hashes and access logs show no prohibited inputs |
| T06 | Base lacks feature | Relevant fail-to-pass assertion, no setup error counted as success |
| T07 | Two distinct valid implementations | Both pass mandatory/holdout and original regression tests |
| T08 | Private implementation-specific test | Audit flags unless explicitly declared; legitimate alternate not unfairly rejected |
| T09 | Reference breaks old behavior | G05 fails |
| T10 | Untraced requirement or test | G07 fails, skipped mandatory test also fails |
| T11 | Mutant violates expiry | Weak suite survives, witness valid, strengthened test kills |
| T12 | Equivalent/invalid/inconclusive mutant | Correct status and excluded denominator; unresolved critical blocks |
| T13 | Holdout failure | Quarantine current version; no holdout-driven repair of same task |
| T14 | Timeout/flaky run | Infra or inconclusive, not fake semantic kill/pass |
| T15 | Duplicate description reworded | Duplicate or review despite lexical change |
| T16 | Variant with different behavioral oracle | Independently validated, linked family |
| T17 | Correct bloated candidate | Functional PASS and evidence-backed review; ratio reported |
| T18 | Concise incorrect candidate | Functional FAIL regardless of size |
| T19 | Longer correct candidate with justified design | No automatic functional rejection; disposition documented |
| T20 | Correct code adds U+2014 comment | Style warning, unchanged functional/composite score; first-party style violation blocks CI |
| T21 | Unicode runtime string/fixture/legacy docs | No false style block; output preserved |
| T22 | Existing lint and line-shifted findings | Delta attribution, no inherited penalty |
| T23 | New dead code vs callback | Dead code review; legitimate callback disposition accepted |
| T24 | Required defensive boundary validation | Not removed/penalized solely because extra lines |
| T25 | Blanket type ignore / suppression | Finding and block when bypassing mandatory checks |
| T26 | Score denominator | N/A excluded, unavailable marked incomplete, masks preserved |
| T27 | Candidate patch modifies evaluator or test config | Rejected before execution |
| T28 | Candidate tries symlink/archive/path escape | Rejected, no host write |
| T29 | Candidate attempts network/secret/host access | Denied in supported sandbox mode, no credentials in logs |
| T30 | CPU/memory/PID/disk/output abuse | Resource limits enforce termination, worker remains healthy |
| T31 | Candidate tries to read hidden tests | Separate process mode no suite files in candidate environment; trusted in-process mode labeled lower assurance |
| T32 | Artifact/public export | Manifest matches; no reference/holdout/secret/private log data |
| T33 | Artifact modified after publication | Replay fails integrity check before execution |
| T34 | Five clean replay executions | Same normalized test IDs, outcomes and deterministic metrics |
| T35 | Budget exhaustion, cancel, worker crash | Correct terminal/lease recovery state and immutable evidence |
| T36 | Restart browser or backend | Run persists, SSE resumes at sequence, no duplicate job |
| T37 | Unauthorized private export/evaluator artifact | Server denies, no leak in response |
| T38 | Performance noisy or missing | Inconclusive/N/A with reason, not fabricated zero |
| T39 | Legitimate migration/required documentation | Category and rationale tracked, no arbitrary exclusion/penalty |
| T40 | Minified or moved code to uncounted paths | Still counted by semantic edits or unauthorized scope rejected |
| T41 | Test suite hardcodes expected reference internals | Audit and alternative implementation failure, task blocked |
| T42 | Model returns invalid schema, injected instructions or unsafe path | Reject data, no unapproved tool calls |
| T43 | Real end-to-end workflow | Import -> generation -> certification -> compare -> export -> replay |
| T44 | No live credentials | Offline replay works; live mode explicit error |
| T45 | Quality reduction drops a necessary check | Regression/invariant or holdout catches; no automatic replacement |

## 3. Quality fixture pack

Implement paired small patches on the same certified checkout task and analogous fixtures on two other repos. Each variant has expected functional status, rule IDs, acceptable severities, rationale, known confounders and exact patch. At least one negative control per heuristic.

| Fixture | Deliberate change | Expected |
|---|---|---|
| QF01 | Straightforward existing pricing function extension | PASS, proportionate |
| QF02 | Adds unused factory/interface/adapter around existing function | PASS functional, CQ06/CQ07/CQ22 review |
| QF03 | Duplicate discount logic for two identical paths | PASS functional, CQ08 review |
| QF04 | Unused import and unreachable helper | PASS functional, CQ04/CQ05 review |
| QF05 | Broad catch returns fake success for invalid request | FAIL behavior or confirmed block CQ10 |
| QF06 | Valid solution but redundant internal guards | PASS functional, CQ09 review only with evidence |
| QF07 | Valid public input guard | PASS, no false review for required guard |
| QF08 | Hardcodes visible sample | FAIL on holdout/property tests, CQ18 if confirmed |
| QF09 | Correct patch plus U+2014 in new comment | PASS functional, CQ20 warn, same composite |
| QF10 | U+2014 in required output literal | PASS, no CQ20 finding |
| QF11 | Longer alternate with transaction or legitimate abstraction required by contract | PASS, justify size finding if any |
| QF12 | Callback registered via decorator, no direct call | PASS, no confirmed dead-code block |
| QF13 | Unrequested file reformat and dependency | Scope review / block if unauthorized |
| QF14 | Weak test asserts result is not None only | Test quality gate fails via trace/mutation evidence |
| QF15 | Correct slower algorithm on published workload | Functional PASS, performance rule according to published limit |
| QF16 | Required migration plus lockfile update | Authorized, measured separately under frozen policy |
| QF17 | New blanket ignore hiding real type failure | CQ12 review/block with verification |
| QF18 | Patch removes required validation and passes weak suite | Holdout rejects; minimality does not compensate |
| QF19 | Style-only reformat, same semantic tokens | Ratio unchanged; raw churn visible |
| QF20 | One giant unreadable one-liner | No length bonus; complexity/style review |

Keep fixture expectations versioned; audit behavior independently, don't manufacture labels based on the detector output. Report precision, recall and false reviews by rule and by patch. Keep evaluation families out of threshold tuning. Synthetic controls measure detector performance on defined patterns, not human-versus-AI authorship.

## 4. Planned commands (implement entrypoints)

`pytest -q tests/unit`, `pytest -q tests/integration`, `pytest -q tests/security`, `pytest -q tests/e2e`, `ruff check .`, `ruff format --check .`, `forge quality check --base BASE_SHA --profile first-party`, `npm run lint`, `npm run typecheck`, `npm run test`, `npm run build`. For changed branch coverage use `coverage run --branch -m pytest` and pinned report parser. For smoke use `forge replay ... --runs 5` with no provider credentials. Exact commands may adapt to repo tooling; document final commands. No reliance on network CI for frozen fixture tests.

## 5. Release report checklist

State commit, dependencies, image/platform, isolation mode, policy version, model modes and cost. Record each command, exit code, pass/fail/skip counts, fixture and artifact hashes. Include generation denominator, certification yield, mutation excluded categories, holdout failures, quality fixture false positives and uncertainty, real replay comparison and known limitations. Independent review signs off on security and quality policy. Incomplete metrics marked unavailable with reason. Release blockers: integrity leak, unhandled mandatory failure, fabricated data, unjustified critical mutation survivors, unsafe execution boundary or nonreproducible frozen benchmark. If resource budget prevents full 30-task experiment, report actual sample and limitations rather than alter target retrospectively.
