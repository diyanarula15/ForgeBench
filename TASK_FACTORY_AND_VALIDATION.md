# Task factory and validation protocol

## 1. Contract format

Use a strict Pydantic schema and canonical serialization. Sample below is illustrative; file paths and symbols must come from actual repository evidence.

```yaml
schema_version: 1
family_id: checkout-promotions
category: feature
base_commit: PINNED_SHA
objective: Apply promotional codes to checkout
allowed_paths: [src/shop/pricing.py, src/shop/checkout.py]
requirements:
  - id: R01
    priority: mandatory
    behavior: Valid 10 percent code reduces eligible subtotal by 10 percent.
    oracle: public checkout total
    evidence: [src/shop/pricing.py:calculate_total]
    examples: [{input: subtotal_1000_cents, expected: 900_cents}]
  - id: R02
    priority: mandatory
    behavior: Expired codes fail with the documented error and no state mutation.
    oracle: public error and persisted order state
  - id: R03
    priority: mandatory
    behavior: A single-use code cannot be redeemed twice.
    oracle: two sequential checkout calls and persisted state
invariants:
  - id: I01
    behavior: Checkout without a code behaves as before.
constraints:
  - id: C01
    behavior: Preserve existing public checkout interface except optional code parameter.
    kind: compatibility
non_goals: [new promotion admin UI, concurrent redemption guarantees]
quality_policy: POLICY_HASH
```

Actual contract must specify input ranges, currency rounding, clock boundary, error format, persistence and exact meaning of single use; if no requirement covers behavior, tests may not impose it. IDs unique, paths normalized, no conflicting rules, explicit observable oracle or structural rule, references point to existing symbol/line. Freeze contract before reference generation; revisions increment version and invalidate downstream artifacts. Generate statement deterministically from structured fields with optional prose refinement; validate no omitted or added behavior.

## 2. Repository intelligence and task proposals

Parse AST, map definitions, imports, routes and model/schema declarations supported by adapter, static call edges only when resolvable, connect test names through imports or observed coverage. Assign edge confidence and file/line evidence. Record conventions (module layout, error types, naming, local complexity/comment profiles). Rank opportunity candidates by evidence, specificity, bounded scope, likely testability and diversity deficit. The model proposes a contract against selected context; reject nonexistent paths, pre-existing feature, broad speculative refactors, unsupported dependencies or ambiguous requirements. Use deterministic candidate ordering and tie-breakers. For fresh features, compare against known existing behavior. For synthetic bugs, preserve clean snapshot, verify injected fault and define mutated base. Use repo-level selection quotas and family IDs.

## 3. Role separation and budgets

| Role | Allowed input | Output |
|---|---|---|
| Architect | snapshot, graph, policy, constraints | contract |
| Reference A/B | same frozen base and contract, visible tests if offered; no hidden tests, no other reference | independent patch |
| QA author | base, contract, test conventions; no reference patches | acceptance tests + trace matrix |
| Holdout QA | base, contract; no repair-loop tests or references initially | separate frozen holdout suite |
| Adversary | contract, selected reference and repair-visible tests | isolated defect mutants with predicted violated IDs |
| Auditor | frozen artifacts, reports, independent evidence | structured findings and repair recommendation |

Use separate model sessions and workspaces, different seeds or providers when available, provenance manifest. Same model can still have correlated mistakes; distinct contexts do not guarantee statistical independence. No role may modify baseline tests or hidden holdout after freeze without new version. Default per candidate: at most 2 repair rounds, 2 attempts per reference, 20 eligible mutant target, 3 patch-reduction attempts groups for MVP; run config sets token/time/cost ceilings and max parallelism. Budget exhaustion -> quarantined with reason. Model schema retries count against budget. Record all attempts, including rejected outputs.

## 4. State machine

`IMPORTED -> BASELINE_VERIFIED -> PROPOSED -> CONTRACT_FROZEN -> ARTIFACTS_GENERATED -> VALIDATING -> CERTIFIED`.

Validation may enter `REPAIRING`, producing versioned artifacts and re-entering validation. Terminal `REJECTED`, `QUARANTINED`, `CANCELLED`, `INFRA_ERROR` are separate. A task with incomplete or ambiguous evidence is not certified. Run state aggregates task terminal counts, including infrastructure errors. Explicit state transitions, compare-and-set update, no state skipping. Cache only on exact input/artifact/environment/policy hashes. Repair changes invalidate dependent results, including quality and diversity fingerprints. Holdout is never exposed in repair loop; if it fails, quarantine current version, optionally start new version with new independent holdout and record previous failure.

## 5. Certification gates (all mandatory unless explicitly not applicable)

| Gate | Condition | Evidence |
|---|---|---|
| G01 environment | reproducible build, known runner mode | env manifest, logs |
| G02 baseline | existing tests pass and collected IDs match baseline | original report |
| G03 necessity | at least one new relevant behavioral test fails on unchanged base for intended reason, not missing setup; for declared refactor use structural oracle | fail-to-pass tests, classification |
| G04 solvability | A and B independently pass all mandatory new and holdout tests | per-reference reports |
| G05 regression | all pre-existing tests still pass, no hidden deselection | test ID delta |
| G06 fairness | no private symbol/implementation assertions unless published as requirement; alternative accepted; inspect reference diversity | audit findings |
| G07 traceability | every mandatory R/I/C testable requirement covered by meaningful assertion and observed execution; no untraced mandatory tests | matrix |
| G08 strength | eligible mutation score >=90%, all critical eligible mutants killed, minimum 5 eligible including coverage of critical behavior; target 20 | mutant report |
| G09 quality | references meet hard quality gates; review findings resolved with evidence/waiver; at least one approved proportionate reference | quality report |
| G10 stability | five fresh runs agree on test IDs and outcomes for base and both references; mutant results verified at least twice for ambiguous/timeouts | replay reports |
| G11 diversity | no unresolved duplicate, task family/variant recorded | fingerprint report |
| G12 integrity | bundle hashes and visibility verified; no secrets; holdout frozen | manifest |

Meaningful failure: expected semantic assertion failure or documented missing public feature; compilation or import crash due to broken generated test is invalid unless the exact missing public interface is a declared requirement and the remaining suite still executes. Infrastructure failures never count as mutant kills or functional failures. For bug repair the mutated baseline fails and clean reference passes. Track pass-to-pass existing tests and fail-to-pass new tests. Baseline may pass invariant tests; require only relevant change tests to fail. A reference cannot edit original or hidden suites. Detect pytest skips/xfail/collection changes. Test suite cannot depend on implementation-specific private paths except where contract explicitly requires them.

## 6. Mutation and counterexample engine

Structural operators: comparison boundary swaps, boolean connector changes, arithmetic operator/constant changes, branch deletion, return mutation. Semantic operators: omit expiry check, bypass authorization, skip persistence update, ignore rounding rule, accept invalid input, break backward compatibility, hardcode examples. Each mutant isolated against approved reference A, with intended requirement ID, patch hash and independent witness or reasoning. Validate syntax/build, run baseline/acceptance; mutant is eligible only with demonstrated violation of contract, ideally witness produced by independent oracle/test. Status KILLED, SURVIVED, INVALID (build or setup broken), EQUIVALENT (documented equivalence), INCONCLUSIVE (unproved equivalence or unstable). Mutation denominator = killed + survived eligible; report all excluded counts. No labeling all survivors equivalent. If unresolved critical mutant or insufficient eligible evidence, fail gate. Report per-requirement mutation coverage.

Counterexample Arena: choose survivor -> independent critic gives smallest violating input/state -> QA translates into behavior assertion -> auditor checks trace and public specification -> rerun A, B, baseline and mutants -> freeze stronger suite. Do not change expected result to match A; if A/B disagree, inspect contract and oracle, then repair or quarantine. Property-based tests with fixed replay seeds and persisted failing examples; vary input shapes and operation sequences. Do not use only A as oracle; derive simple independent spec calculation for suitable tasks. Reserve holdout tests from repair and reduction search. Tests are themselves checked for tautologies, empty assertions, excessive mocking, fixed examples, copied implementation and flaky external dependencies.

## 7. Diversity and export

Fingerprint: normalized contract fields, affected symbols, operation type, invariants, optional text embedding (provider/version pinned), AST diff shape. Compare candidate against existing corpus on same base; flag same category + same behavior signature, or high semantic and symbol overlap. Initial review thresholds Jaccard symbols >=0.70 and text token similarity >=0.80, exact canonical signature always duplicate; embeddings optional. Do not treat threshold as proof of difference. Variants need changed behavioral oracle, not renamed entities. Hold out whole task families and repositories in calibration/evaluation splits where possible.

Public bundle: base snapshot or fetch instruction with commit, problem statement, contract, visible tests, setup instructions, public manifest. Operator bundle: reference patches, full tests, holdout, mutation patches, quality reports, logs, reproduction manifest, cert. Separate zip generation allowlists, inspect filenames and bytes for leaks; no hidden hash/log detail that reveals answers in candidate view. Operator certificate includes policy version, gate outcomes, numerator/denominator, known limitations, artifact hashes and timestamp. Export format versioned JSONL with task_id, base commit, problem_statement, category, difficulty_estimate, public artifact hashes; evaluator-only fields in separate dataset. Replays run exact frozen artifacts, never regenerate on demand.
