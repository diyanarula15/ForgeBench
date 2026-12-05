# Research and references

Public sources consulted 2026-12-05. These motivate design decisions; they do not validate ForgeBench or establish universal quality thresholds. Recent preprints are provisional. No results from these studies are claimed as results of ForgeBench.

## Benchmarks and methods

- [SWE-bench](https://github.com/SWE-bench/SWE-bench): execution-based repository issue resolution. Adopt pinned base snapshots, patch evaluation and regression testing. Not the same as synthetic fresh feature generation.
- [SWE-smith](https://github.com/SWE-bench/SWE-smith): automated repository-derived task synthesis. Adopt reusable repository adapters and scalable generation; distinguish synthetic defects from historical issues.
- [FeatureBench](https://arxiv.org/abs/2602.10975): feature-oriented repository tasks and automated task derivation. Novelty must be validation/quality evidence, not feature generation alone.
- [FEA-Bench](https://arxiv.org/abs/2503.06680): incremental repository-level feature development. Supports choosing real codebase tasks over isolated functions.
- [EvalPlus](https://github.com/evalplus/evalplus) and [EvalPerf](https://evalplus.github.io/evalperf.html): stronger functional tests and efficiency evaluation. Use as optional external benchmarks, separately report results; performance workload methodology inspires ForgeBench's own repository-level workload protocol.
- [CodeSpec](https://arxiv.org/abs/2607.26777): executable architecture/behavior specification approach; relevant precedent for contract-based task design. Proposed ForgeBench contract schema is not copied from it.

## Code quality and excessive code

- [Refining ChatGPT-Generated Code: Characterizing and Mitigating Code Quality Issues](https://doi.org/10.1145/3643674): empirical study of 4,066 Java/Python programs, showing style and maintainability defects even for passing solutions. Motivates separate correctness and quality evaluation.
- [Don't Over-Engineer It: AI Coding Agents Write Too Much Code, and a Short Prompt Reduces It](https://arxiv.org/abs/2612.04613): December 2026 preprint reporting overengineering across 6,790 agent-task pairs. Motivates reference-relative size signal, not a universal ratio cutoff. ForgeBench's token-edit metric differs from the paper's metric and needs independent calibration.
- [TRIM: Reducing AI-Generated CodeSlop via Agent Trajectory Minimization](https://www.cs.columbia.edu/~junfeng/papers/trim/): treats unnecessary residual edits as a measurable issue. Inspires bounded reduction and regression verification; ForgeBench does not claim to implement the TRIM algorithm or reproduce reported results.
- [Evaluating Code Slop in Long-Horizon Coding Agents](https://arxiv.org/abs/2612.01914): recent preprint tracking unnecessary volume, complexity and maintainability over agent trajectories. Supports measuring deltas instead of only pass rate.
- [Debt Behind the AI Boom](https://arxiv.org/abs/2603.28592): static analysis before/after changes to attribute new issues. Adopt delta-based findings and preserve inherited repository issues.
- [Quality assurance of LLM-generated code: Addressing non-functional quality characteristics](https://www.sciencedirect.com/science/article/pii/S0164121226001184): correctness as prerequisite, then performance, security and maintainability evaluation. Adopt separate quality dimensions.
- [Echoes of AI](https://doi.org/10.1007/s10664-026-10889-1): downstream maintainability and duplication research. Evidence is nuanced, not proof all AI code is worse.
- [Google Engineering Practices: What to look for in a code review](https://google.github.io/eng-practices/review/reviewer/looking-for): design fit, complexity, test quality, meaningful comments and style. Core normative review standard.
- [Cursor deslop skill](https://github.com/cursor/plugins/blob/main/cursor-team-kit/skills/deslop/SKILL.md): practical cleanup of excessive comments, unnecessary defensive code, unsafe type casts and style drift. Contextual heuristics, not proof of AI authorship.
- [Anaconda: AI-Generated Code: How to Spot and Remove AI Slop](https://www.anaconda.com/blog/deslopping-ai-code): practical patterns including repeated comments/docstrings and duplicate sources of truth. Treat as engineering guidance, not peer-reviewed evidence.
- [Example community quality bar](https://github.com/BitterSecurity/Decepticon/blob/main/docs/QUALITY_BAR.md): practical example of em dash and decorative comment style guidance. User's no-em-dash preference is first-party style policy only; no evidence that punctuation establishes AI authorship.

## Tool documentation

- [Ruff rules](https://docs.astral.sh/ruff/rules/): deterministic lint checks, unused imports, complexity and suppression issues. Verify supported rule IDs against installed pinned version; no blind autofix of submissions.
- [Radon metrics](https://radon.readthedocs.io/en/stable/): cyclomatic complexity and code metrics. Maintainability Index is experimental; not a hard gate.
- [Vulture](https://github.com/jendrikseipp/vulture): probable dead code with known false positives. Combine with framework-aware evidence and human review.
- [SonarQube metric definitions](https://docs.sonarsource.com/sonarqube-server/2025.6/user-guide/code-metrics/metrics-definition): maintainability, duplication, complexity and quality gates. ForgeBench need not deploy SonarQube for MVP.
- [Coverage.py branch coverage](https://coverage.readthedocs.io/en/7.13.5/branch.html): branch opportunities beyond statement coverage. Coverage does not prove tests assert meaningful behavior.
- [Hypothesis](https://hypothesis.readthedocs.io/en/latest/): property-based testing; use seeded replay and persisted counterexamples.
- [Docker rootless mode](https://docs.docker.com/engine/security/rootless/): part of defense in depth; not sufficient alone for malicious multi-tenant workloads.

## Evidence limits

The proposed quality weights, ratios 1.5/2.0, thresholds, mutation targets and experiment sample sizes are engineering starting points. They are not validated by the cited studies as optimal for ForgeBench. Code length alone cannot measure clean code. No finite test suite establishes general correctness. Separate LLM sessions can share correlated biases. Static analyzers and semantic reviewers can produce false positives. Model freshness cannot prove no contamination. Performance requires controlled workloads. Public benchmark licenses and repo commits must be confirmed before actual dataset collection. Use independent holdout and human audit where possible; publish observed failures and uncertainty.
