# Code quality and minimality standard

Applies to ForgeBench itself, generated reference implementations, generated tests and evaluated candidate patches. Evaluate introduced changes relative to the pinned base. Preserve repository conventions and public behavior. Do not force existing third-party source to conform to our style. A code-quality report is not an AI-authorship detector.

## 1. Decision model

BLOCK: confirmed critical correctness/security/integrity violation or explicit mandatory policy violation. REVIEW: concrete possible maintainability or scope issue requiring evidence and disposition. WARN: advisory style or metric signal. INFO: measurement only. A finding contains rule/version, severity, base/candidate path and span, symbol, observed value, comparator, evidence, suggested remedy, confidence, provenance and status. Dispositions: confirmed, false_positive, justified_exception, resolved, inconclusive. Never turn absence of evidence into a passed check. Waivers scoped to rule, path/symbol, reason, owner, evidence, expiry or task version. Hard integrity/correctness gates cannot be waived. A valid project exception (e.g., generated migration) must be declared before evaluation. Rules and weights frozen per task. No post hoc change to favor a model.

## 2. Rule catalogue

| ID | Pattern and detector | Default decision / caveat |
|---|---|---|
| CQ01 | Unrequested behavioral changes: contract-to-diff mapping and differential regression | BLOCK if confirmed violation; REVIEW if scope uncertain |
| CQ02 | Candidate changes evaluator, hidden tests, scoring config or baseline tests without authorization: trusted path diff | BLOCK |
| CQ03 | Added unresolved references, syntax errors, verified type errors: compile, Ruff and repository type checker | BLOCK for build/correctness; no new blanket ignores |
| CQ04 | Unused imports/locals: Ruff F401/F841; AST usage | REVIEW, confirmed first-party lint errors block CI; allow reexports and side-effect imports with evidence |
| CQ05 | Dead/unreachable code: AST control flow, Vulture, call/coverage corroboration | REVIEW; reflection, plugin registration and public entrypoints exempt with evidence |
| CQ06 | Unnecessary wrapper, one-use pass-through helper, identity adapter: call graph, AST and reduction | REVIEW; named abstractions can clarify intent, enable DI or isolate boundary |
| CQ07 | Speculative interfaces, singleton factory, unused strategy/registry/feature flags: graph, contract and usage | REVIEW; legitimate architectural seams allowed |
| CQ08 | Duplicate business rules/constants: normalized AST and token windows across changed and adjacent code | REVIEW; do not collapse distinct domains or readable test cases |
| CQ09 | Redundant condition/type checks: CFG/type information, trusted caller contracts and behavior tests | REVIEW; validate untrusted boundaries and invariants, never remove required defenses |
| CQ10 | Bare except, swallowed exception, catch-all returning success: Ruff E722/BLE001 and AST | BLOCK for confirmed corruption or silent failure; REVIEW otherwise; outer error boundaries legitimate |
| CQ11 | Gratuitous exception nesting or logging: exception count per changed symbol, local norms | REVIEW, not a fixed ban |
| CQ12 | `Any`, `cast`, blanket type ignores, `noqa` or suppression to bypass issues: AST and token diff | REVIEW; BLOCK for explicit suppression of mandatory checks; valid dynamic API adapters allowed |
| CQ13 | Overly complex functions: Radon CC, nesting, branch delta; cognitive complexity optional with pinned implementation | REVIEW when new/worsened symbol CC >10 or nesting >4; no forced splitting |
| CQ14 | Oversized function/module: executable lines and local distribution | REVIEW when function >60 executable lines or patch size >2x validated baseline; no arbitrary file cap |
| CQ15 | Unnecessary files and scope spread: changed paths mapped to requirements and actual dependencies | REVIEW; BLOCK unauthorized paths after scope declared; migrations and required docs allowed |
| CQ16 | New dependencies without need: lock/manifest diff, import usage, rationale, security scan | REVIEW; BLOCK unapproved dependency or confirmed critical vulnerability |
| CQ17 | Dead placeholders, empty implementations, TODOs masking required behavior, dummy success | BLOCK when mandatory behavior missing; review deliberate abstract methods |
| CQ18 | Hardcoded examples, test/environment detection or hidden grader exploitation | BLOCK when confirmed; use black-box inputs, mutation and holdout tests |
| CQ19 | Redundant comments/docstrings restating syntax, excessive comment density: tokenize, comparison to neighboring style, reviewer | WARN or REVIEW for obvious repetitive blocks; comments about why, units, invariants and API contracts encouraged |
| CQ20 | Em dash (U+2014), decorative emoji/banners and excessive section dividers in newly authored prose: Unicode scanner over comments/docstrings/first-party docs | WARN for external candidates by default; BLOCK first-party style CI for confirmed new em dash outside exclusions; no global character ban |
| CQ21 | Generic machine-like filler, claims such as production-ready/robust without evidence: prose patterns and audit | WARN; not an authorship signal. Never penalize meaningful prose simply for word choice |
| CQ22 | Excessive patch size or gratuitous reformat: token edits plus raw churn ratio, scope analysis | REVIEW above thresholds; no reward for minification |
| CQ23 | Repeated configuration sources or state ownership: dependency analysis and contract mapping | REVIEW; BLOCK confirmed inconsistent required behavior |
| CQ24 | Backward-compatibility shims not requested: call-site and version evidence | REVIEW; preserve real compatibility requirements |
| CQ25 | Security flaws: static scanner and validated witnesses, secret scan, dependency advisory snapshot | BLOCK confirmed critical issues or credential disclosure; triage ambiguous alerts |
| CQ26 | Inefficient algorithm, repeated I/O, unbounded caches or N+1 queries: calibrated workloads, complexity evidence | REVIEW by default; BLOCK violation of published performance constraint |
| CQ27 | Global mutable state, non-deterministic clocks/randomness, flaky tests | BLOCK for reproducibility/contract failure; REVIEW otherwise; inject clock only when needed |
| CQ28 | Empty/tautological assertions, tests mocking behavior under test, broad expected exceptions: AST + mutation testing | BLOCK confirmed ineffective mandatory acceptance checks; REVIEW weak tests |
| CQ29 | Excessive documentation, repeated summaries, unrequested README proliferation | WARN or REVIEW if scope; docs necessary for changed user-facing behavior encouraged |
| CQ30 | Style drift: formatter, naming, error patterns and idioms relative to repo | WARN for candidate; first-party formatter mandatory; avoid rewriting entire file |
| CQ31 | Magic numbers, excessive parameters, repeated conversions or flags: AST plus contract and local conventions | REVIEW, not blanket prohibition; useful constants and parameter objects only when warranted |
| CQ32 | Compatibility/security regression due to simplification | BLOCK; re-run full relevant baseline, independent tests and holdout after changes |

## 3. Implementing detectors

Use Python tokenize to identify true comments and AST module/class/function docstring spans. Only scan changed spans of prose. Exclude fixture data, source literals (including Unicode output), URLs where relevant, quoted legal text, copied license headers, third-party and generated files declared by trusted adapter. For markdown scan prose outside fenced/inline code and verbatim excerpts. A literal U+2014 is not equivalent to two hyphens. First-party style rule uses only new authored prose; existing files unchanged. Emoji/density/phrase checks advisory, no punctuation-based inference of authorship. Avoid false positives in multilingual content. First-party comments explain nonobvious decisions, not obvious assignments. No requirement to add comments merely to satisfy density.

Ruff: use pinned version and verified rule IDs (F, B, E722, BLE001, C901, SIM, RET, PGH003 where supported). Honor existing repo configuration in candidate mode, but trusted policy scanner and report cannot be disabled by candidate edits. Run formatter check, never auto-format submitted patches. Radon CC measured on touched/new symbols before and after. AST/token clone scanner normalize local names cautiously, retain literal values and operators, compare windows of >=30 semantic tokens; overlap dedup by spans. Flag new duplicate regions; ignore test parametrization duplication only when justified. Vulture at high confidence is evidence, not proof; callbacks and dynamic dispatch may be legitimate. For mypy/Pyright use existing config and compare new errors. For JS/TS future adapter use ESLint, tsc, equivalent metrics, no universal Python thresholds.

Scope audit: map each modified production symbol/file to R/I/C or necessary integration, mark unlinked as review; check import graph and public surface. Reviewer receives patch, contract, repo conventions, evidence and asks for specific removable change, not generic critique. No LLM-only BLOCK for subjective quality. Validate reviewer spans against source and store prompt/output hash. No candidate identity/provider in reviewer prompt. Record tool versions and unavailable tools. Static baseline findings attributed with rule, symbol and normalized message fingerprint, not raw line number shifts. Report introduced, resolved and unchanged findings separately. New errors are delta, not total repository errors.

## 4. Patch reduction and proportionality

An optional reduction engine proposes removal of unlinked hunks, unused wrappers or duplicated branches. Apply one candidate reduction in a disposable workspace; rerun visible/repair acceptance, full regression, contract invariants, static/security checks, and compare performance where required. Freeze reduced candidate before holdout; do not adapt to holdout outcomes. Keep reduction only if required behavior and maintainability preserved under observed checks. Record hashes, reason, before/after token edits and test evidence. Bounded group/hunk search (default 3 attempts in P0/P1 pilot, configurable). Passing finite tests is evidence of possible redundancy, not proof of semantic equivalence; audit public API and meaningful error handling. Never remove input validation just because a finite suite doesn't exercise it. Never modify evaluated patch; report hypothetical reduced patch privately only if requested.

## 5. First-party coding conventions

Prefer existing functions and data models over new layers. Explicit dependency boundaries, typed inputs/results, small cohesive modules and predictable errors. No unnecessary agent framework, repository/service/interface triples, redundant adapters, universal helper modules or repeated serialization logic. Dependency additions must explain why stdlib/current dependency is insufficient. Functions have descriptive domain names, not `process_data` or `manager` unless context makes meaning clear. Use early returns where they improve clarity, not at expense of safety. Do not use one-liners to game LOC. Comments and docs explain why, non-obvious constraints and usage. No em dashes in newly authored first-party prose; no emoji banners or promotional filler. Don't add changelog sections, phase reports or multiple README files for a simple code change unless requested. Tests focus on observable outcomes and realistic edge cases. Preserve semantic test data including Unicode. All new functionality has a clear owner module and a test. Run formatting, lint, type checks where configured, relevant tests and baseline comparison. Never silence rules to meet gates.

## 6. Quality finding example (illustrative)

```json
{
  "rule_id": "CQ06",
  "severity": "review",
  "path": "src/shop/pricing.py",
  "symbol": "DiscountCalculatorAdapter.apply",
  "line_start": 42,
  "line_end": 47,
  "evidence": "Only call forwards unchanged arguments to existing calculate_discount",
  "contract_ids": ["R01"],
  "disposition": "unresolved",
  "confidence": "heuristic"
}
```

Quality status is PASS, REVIEW_REQUIRED, FAIL or INCOMPLETE. A task certificate requires all mandatory rules executed, no BLOCK, all REVIEW dispositions resolved, and at least one approved proportionate reference. Candidate report preserves functional status even when quality fails. See benchmark specification for exact metrics and aggregation.
