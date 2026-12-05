# Application flow

## 1. First-time setup

Operator starts `./setup.sh` and `./start.sh` (implement scripts with explicit prerequisites, no auto-download/run of arbitrary repo code). Local dashboard shows runner availability, artifact directory, model mode (live or recorded), no keys in browser. Missing prerequisites receive clear remediation. Recorded mode is explicitly labelled and uses immutable known fixtures; replay works without provider. Live generation requires configured model credentials, accessible only in control plane. Import sample repository or supply local path through CLI / approved public URL through UI. Do not accept arbitrary host paths from unauthenticated clients.

## 2. Import and inspect

Repository screen: source, license, commit selector resolved to SHA, supported adapter, import/build status and baseline test report. User can inspect graph with source evidence, test associations and unknown edges. Failed setup shows precise error classification and safe logs. Cannot generate certified tasks from unsupported or failing baseline. Re-import creates new snapshot; no silent movement of commit.

## 3. Create factory run

Select repo snapshot, task count, categories, estimated difficulty, budget, seed, policy and isolation mode. Defaults 6 tasks, 5 categories where supported, mixed difficulty, policy v1. Show estimated resource usage as estimate, not exact. Require a per-run token/cost ceiling for live model calls; display recorded fixture mode if selected. Submit creates persistent run ID and navigates to Live Factory. Run progresses via events, refresh restores state. Show current stage, attempted/certified/rejected counts, wall and budget consumption. Cancel stops new jobs and active execution; confirmed artifacts remain inspectable. Resume infrastructure failure only from valid cache with exact hashes; a requirement edit creates new version.

## 4. Inspect task and Arena

Select task to see contract and actual requirement IDs with repository links. Tabs: statement, repository impact, references, tests, quality, mutation, replay. Candidate mode sees public subset only. Operator compares A and B diffs, exact test outcomes, coverage map, quality finding spans. Arena shows original survivor, intended violated requirement, witness, proposed added test, validation results before/after. Holdout outcomes visible only to authorized operator after freeze, never to generation/repair or evaluation agent. A failed gate shows reason, repair attempt and version history. Manual waiver only for allowed review findings with recorded rationale; no override of integrity or correctness. Quarantined artifacts never appear as certified. A task is published only after all applicable gates pass.

## 5. Candidate evaluation

Choose certified task and policy version. Download public bundle or run an integrated agent adapter. Patch upload preview shows base identity, allowed paths and size. Evaluate asynchronously; candidate patch immutable. Display functional status first, then quality status, score with applicable denominator, ratio, scope, complexity, security and optional performance. Correct-but-bloated is functional PASS / quality REVIEW_REQUIRED or FAIL as appropriate. Wrong-but-short is functional FAIL and not ranked. Show actual changed lines with rules, evidence and exemptions; no red/yellow merely because code uses Unicode. Compare candidates only for the same task and frozen policy. User can export structured report, not hidden test data in public mode. Suggest potential simplification only in operator view; separate candidate revision and re-evaluation.

## 6. Benchmark library and replay

Filter task library by repo, category, estimated difficulty, family, status and quality score. Distinguish certified vs quarantined. Export public or operator bundle explicitly, default public. Replay Inspector verifies manifest and executes exact version five times or configured count. Show normalized result consistency, performance variance, policy/image identity and failed integrity checks. Mark lower-assurance trusted/in-process mode. Frozen replay never invokes LLM. Experiment Lab: choose preregistered experiment config and split, compare control/full/ablation runs, display sample size, exclusions and actual observed results. Empty states should say no evidence yet; never pre-fill production metrics with mock values.

## 7. Error paths

| Condition | UX behavior |
|---|---|
| No model key | replay remains available; live generation disabled with config instruction |
| Runner unavailable | no false progress, explicit health error |
| Baseline fails | show diagnostic, block generation until new verified snapshot |
| Reference fails / mutant survives | show stage and repair history, no certification |
| Ambiguous quality finding | review queue with evidence, no automatic fail for stylistic heuristics |
| Unsupported language | report adapter limitation, preserve import metadata |
| Browser reload | reconnect using run ID and last sequence |
| Patch invalid or forbidden | reject before execution and show safe path/rule reason |
| Budget exhausted | quarantine unfinished tasks and expose partial evidence |
| Replay tamper/hash mismatch | block and identify mismatch without executing |
| Export unauthorized | deny on server; no private data in response |
