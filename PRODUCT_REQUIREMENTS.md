# Product requirements

## 1. Problem and users

Coding benchmarks often focus on passing tests, despite weak tests, underspecified requirements and unnecessary changes. ForgeBench builds fresh, realistic tasks from existing software, checks the validity of the tests themselves, then assesses whether an AI implementation is correct and proportionate. Primary users: benchmark researchers, coding-agent developers, engineering teams evaluating agents on their repositories, and maintainers reviewing generated reference solutions.

Success story: import a shopping backend, discover a missing promotion capability, generate a fully specified task, prove original code cannot satisfy it, accept two independent solutions, catch a mutant accepting expired codes, detect a correct but bloated patch, then export an independently runnable challenge.

## 2. Functional requirements

| ID | Priority | Requirement and observable acceptance |
|---|---|---|
| P01 | P0 | Import a local Git snapshot or allowlisted HTTPS public repo; pin immutable commit; reject unsupported or unsafe inputs with reason. |
| P02 | P0 | Discover packaging, source roots, pytest command, dependencies and existing tests; baseline must build and pass in a fresh environment. |
| P03 | P0 | Extract actual files/symbols, imports, calls where resolvable and test references; record uncertainties, not invented edges. |
| P04 | P0 | Configure batch count, categories, approximate difficulty, seed, token/time budget, quality policy and execution limits. |
| P05 | P0 | Generate structured contracts and public statements with repository evidence, observable requirements, examples, edge cases and preserved behavior. |
| P06 | P0 | Independently generate reference A, reference B and tests from the same contract; log allowed input hashes and provenance. |
| P07 | P0 | Verify baseline, reference patches, regression preservation and requirement coverage; reject or repair tasks with evidence. |
| P08 | P0 | Generate deterministic AST and semantic mutants; report survivors, equivalent/inconclusive mutants and targeted test improvements. |
| P09 | P0 | Evaluate clean-code rules, implementation size relative to validated references, scope and complexity for reference and candidate patches. |
| P10 | P0 | Detect near-duplicates, preserve category distribution and record difficulty estimates separately from measured difficulty. |
| P11 | P0 | Publish immutable task bundles and certificates with artifact hashes, policy, test outcomes, exact environment and limitations. |
| P12 | P0 | Evaluate external patch against fresh base using immutable tests, with correctness and quality separated; no candidate modification by evaluator. |
| P13 | P0 | Replay frozen artifacts without model access; verify hashes and compare canonical outcomes. |
| P14 | P0 | CLI supports import, generate, inspect, evaluate, replay, export and experiment. UI supports these core flows with progress and error details. |
| P15 | P0 | Export JSON/JSONL/CSV, public-only task zip and operator-only evaluator zip; explicit separation. |
| P16 | P1 | Counterexample Arena with bounded test strengthening and independently frozen holdout evaluation. |
| P17 | P1 | Performance workloads with resource limits, repeatable fixture data and timing statistics; optional per task. |
| P18 | P1 | Task DNA variants with explicit behavioral differences; group identifiers for split isolation. |
| P19 | P1 | Patch-removal experiments and evidence-backed simplification suggestions; never silently modify evaluated submission. |
| P20 | P1 | Evaluation comparisons across models, agents, policies and task families, with sample size and uncertainty. |
| P21 | P2 | Additional language adapters, living tasks, concurrency workloads, stronger untrusted multi-tenant execution and CI integration. |

P0 is a complete demonstrable product. P1 delivers the primary research differentiators at greater depth. At least deterministic mutant checking and minimality rules are P0; do not defer the entire quality engine.

## 3. Task catalogue

Initial categories: feature addition, bug repair, input validation, API evolution, persistence changes and refactoring with behavioral equivalence plus explicit structural goals. Bug tasks can be synthesized by applying a verified defect to a known-good base, then reverting/fixing it; record original and mutated commits. Avoid presenting these as naturally occurring bugs. Refactoring tasks require a distinct declared observable or structural oracle; ordinary baseline-fails-functional-test logic does not apply. Defer generic refactors until structural checks are supported; do not count them in initial certification targets.

Difficulty dimensions: dependency spread, interfaces affected, state transitions, mandatory requirement count, edge conditions, algorithmic complexity. Label as estimated easy/medium/hard. Do not equate patch length with difficulty. Calibrate using independent solver outcomes after task freeze.

## 4. Quality contract

A certified task means the collected checks satisfy a versioned policy. It is not proof that no unknown defect remains. Report assurance level, mutation denominator, coverage mapping and reviewer status. A candidate may be functionally correct but quality-review-required. A style warning never reverses functional correctness. Reject test tampering, invalid patches and newly confirmed critical defects; do not penalize inherited issues or different legitimate designs.

## 5. Out of scope

Training models, detecting whether code is AI-written, arbitrary full-repository rewrites, automatic publishing of private source, external network-dependent tests, unrestricted arbitrary-code multi-tenant hosting, production cloud deployment, all languages from day one, claiming formal correctness for arbitrary software. No simulated backend or fake metrics in a final demo. Recorded LLM traces are allowed when explicitly marked replay.

## 6. Product success targets (unmeasured)

Three independently licensed repositories, 30 proposed tasks, at least 15 certified tasks, at least five supported task categories, 100% mandatory requirement-to-test mapping, both references passing and no regressions, all critical eligible mutants killed, at least 90% overall eligible mutation kill rate, five reproducible clean runs, separate quality evaluation on clean and bloated variants. Retain all rejection denominators; targets do not justify suppressing failures.

## 7. Demo script (4-5 minutes)

Import repo and show evidence-linked graph (30s). Generate discount task and open contract (40s). Show original failing new behavior and both references passing (40s). Reveal an expired-code mutant surviving, strengthen tests, rerun and reject it (50s). Compare correct minimal versus correct bloated patch, inspect precise findings and reference-relative size (50s). Show certificate, export and replay; finish with real batch-level diversity and validation metrics (40s). Use frozen completed runs for expensive work and execute one small live replay. Label recorded versus live events.
