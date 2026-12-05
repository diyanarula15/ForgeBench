# UI and interaction design

## 1. Principles

Developer-tool clarity, not an AI chatbot or decorative industrial metaphor. Functionality first. Make evidence inspectable in one click. Distinguish functional pass, quality review, certification and infrastructure errors. Never show a quality score as a guarantee. Avoid gratuitous animations, over-large hero typography, fake terminal output and excessive cards. Use the same visual language throughout.

## 2. Visual system

Dark-first with optional light theme; neutral charcoal canvas (#11151C), panel (#1C232D), divider (#303844), text (#E2E8F0), secondary text (#94A3B8), teal accent (#5EEAD4). Semantic success, warning, error use labeled icons as well as color; verify contrast in both themes, avoid red/green only. Sans-serif system/Inter-style font, monospace for code and numbers, 14px base text, 12px metadata, 20-24px section titles. 8px spacing grid, subtle radii 6-10px, no gradients by default. Compact top navigation and sidebar; 44px touch targets for primary interactions, keyboard focus visible. No gratuitous em dash, emoji or promotional filler in UI copy.

## 3. Screens

| Screen | Layout and priorities |
|---|---|
| Home | Recent runs, repository readiness and primary Create run; actual metrics only |
| Repository Explorer | Left file tree/filter, central dependency graph, right symbol/evidence panel; accessible table fallback; uncertain edges dashed |
| Factory configuration | Single form with categories, difficulty, budget, policy and validation preview; advanced limits collapsed |
| Live Factory | Top attempted/certified/rejected/infra counts, horizontal stage status, task table, expandable execution events; no made-up percentage progress |
| Task Inspector | Header version/status/assurance mode; requirement table, side-by-side code diffs, test matrix, per-gate evidence |
| Counterexample Arena | Left defective patch and requirement, center witness and test diff, right before/after results; traceable repair history |
| Quality Inspector | Functional status above quality status; reference range and semantic edit ratio; filterable findings with code location, severity, disposition; raw metrics expandable |
| Benchmark Library | Table with filters and multi-select public export, version and family grouping |
| Evaluation Lab | Same-task candidate comparison, report status, minimality/complexity charts and cost; no score for invalid runs |
| Replay Inspector | Manifest checks, run matrix, normalized results and separate timing variability |
| Experiment Lab | Control/full/ablation tables, sample counts, uncertainty, CSV export and clear missing data |

## 4. Key visualization rules

Use token edit ratio as horizontal bars relative to reference baseline 1.0, with advisory at 1.5 and review at 2.0. Label thresholds as policy, not absolute quality. Show separate raw added/deleted lines; do not render net lines as minimality. Requirement-test matrix has rows R/I/C and columns baseline, reference A/B, holdout and mutants. Every cell links to evidence, not a decorative check. Mutation view separates killed, survived, invalid, equivalent and inconclusive; denominator shown. Quality cards show score applicability and unresolved findings. Benchmark comparisons report all tasks, not just success. Use code diff viewer with line numbers, wrap toggle, syntax highlight, selection and text fallback. Graph visualization must never imply certainty for unresolved dynamic calls.

## 5. Components and data

Shared `StatusLabel`, `EvidenceLink`, `MetricValue`, `DataTable`, `DiffViewer`, `RunStage`, `RequirementMatrix`, `FindingPanel`, `PolicyPreview`, `LogViewer`. Only introduce reusable component after actual reuse or clear boundary; don't create wrapper around each HTML tag. Use typed API client and server state cache, no duplicate data truth in UI. SSE sequence reconnect, polling fallback; loading states and real errors; no optimistic certification. Redact logs, escape untrusted code/markdown, no raw HTML. Disable unauthorized export client-side as convenience but enforce server-side. Support desktop first, responsive tablet/mobile stacked panels. Keyboard navigable and screen-reader labels for tables and charts. Reduced-motion preference respected.

## 6. UI acceptance

A first-time user imports a sample and generates a task without reading internal docs. Any metric can be traced to raw report in two interactions. Rejected vs infrastructure failures visibly differ. Browser refresh preserves run. Same task A/B comparison aligns metrics and policy. Private test data absent in candidate network response. Empty dashboard has honest state. All UI metrics sourced from API; screenshots/demo fixtures labeled illustrative until backed by recorded run.
