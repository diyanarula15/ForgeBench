# Technical requirements and architecture

## 1. Boundaries and stack

Python 3.11+ (pin an exact supported minor/patch for releases), FastAPI/Pydantic, pytest, SQLite WAL, Git, Python ast/tokenize, NetworkX only if graph algorithms need it, Ruff, coverage.py, Hypothesis, Radon, optional Vulture and a pinned static security scanner. React + TypeScript with an existing component system; Vite; use SVG or a graph library only where interactive graphs require it. Docker in a dedicated disposable VM for local evaluation. Do not expose Docker to the API or candidate. Provider-specific SDKs behind one ModelClient interface; use a lightweight HTTP client or SDK as needed, not a full agent framework by default.

```mermaid
flowchart TD
  CLI[CLI] --> S[Application service]
  UI[Web dashboard] --> API[FastAPI]
  API --> S
  S --> DB[(SQLite)]
  S --> Q[Persistent job queue]
  Q --> W[Orchestrator worker]
  W --> A[Repository analyzer]
  W --> C[Contract and generation]
  C --> M[Model gateway]
  W --> V[Validation and quality]
  V --> R[Restricted runner service]
  R --> VM[Disposable execution VM]
  W --> O[Content addressed artifact store]
  V --> O
  W --> DB
```

The API is a control plane; runner owns execution, never a general shell endpoint. In MVP, queue is SQLite-backed single worker with leases and bounded subprocess concurrency. Only add Redis or external workers after measurement. CLI and web use the same application services; no duplicate orchestration.

## 2. Suggested tree (do not create empty placeholder modules)

```text
forgebench/
  api/                 # HTTP contracts and auth
  cli.py               # thin command entry point
  domain/              # validated task, policy and evidence models
  factory/             # planning, role prompts, pipeline states
  repository/          # ingest, baseline, source graph, adapters
  evaluation/          # runner client, tests, mutation, candidate evaluation
  quality/             # diff, static metrics, rules, review, scoring
  persistence/         # SQLite and artifact storage
  model_gateway.py     # provider interface and recorded mode
runner/                # independently restricted execution boundary
frontend/              # React + TypeScript
policies/              # versioned default and repository overrides
fixtures/              # small licensed repositories and deterministic traces
experiments/           # scripts, preregistration and frozen inputs
tests/                 # unit, integration, E2E and security regression
```

Start with cohesive modules; split a module only when responsibility or dependency boundaries justify it. No abstract factory for a single implementation, no pass-through wrappers, no speculative providers.

## 3. Data records

All ids UUIDs or content hashes; database migrations committed. Foreign keys enabled. JSON fields validated by typed models. Binary artifacts outside SQLite. Important tables:

| Record | Key fields |
|---|---|
| repositories | id, canonical source, commit, tree hash, license, source roots, import status |
| environments | id, image digest, platform, lock hash, adapter version, test argv, limits, baseline report |
| runs | id, repository id, config hash, policy hash, state, counts, timestamps, budget, lease |
| jobs | id, run/task id, step, attempt, state, lease_until, idempotency_key, error code |
| tasks | id, family id, version, base/env ids, contract hash, state, certificate hash |
| artifacts | sha256, type, relative storage key, byte size, visibility, creation time |
| task_artifacts | task id, role, artifact hash |
| executions | id, task/version, patch hash, suite hash, env id, seed, limits, outcome, report hash |
| quality_findings | evaluation id, rule id/version, severity, path, symbol/span, evidence hash, status |
| mutations | task version, mutant hash, requirement id, status, proof/evidence, killing tests |
| evaluations | id, task version, candidate hash, harness version, functional status, quality status, score, result hash |
| events | run id, monotonic seq, stage, status, timestamp, redacted metadata |
| waivers | id, finding id, task/version, rule id, path/symbol, reason, owner, evidence hash, created_at |
| replays | id, task/version, requested runs, manifest ok, normalized match, result hash, created_at |
| experiments | id, name, kind (E1-E5), config hash, status, report hash, created_at |
| idempotency_keys | scope, key, request hash, response status, response body json, created_at |

Blob write: hash raw bytes, write temp file, fsync/atomic rename, then commit metadata. On crash orphaned blobs can be garbage collected after retention. Never overwrite by filename; canonical JSON serialized with sorted keys and fixed separators, UTF-8, no NaN, versioned canonicalizer. Hash paths and bytes in a manifest; use signatures only if actually implemented with key management. Hashes detect changes, not publisher authenticity.

## 4. Interfaces

| Interface | Contract |
|---|---|
| RepositoryAdapter | inspect(snapshot), build_spec(), baseline(), discover_tests(), source_profile() |
| ModelClient | generate(role, schema, allowed_context, budget, request_id) -> validated artifact + provenance |
| Runner | execute(frozen_env, snapshot, patch, suite, limits, seed) -> structured report |
| Rule | evaluate(base_profile, patch_profile, contract, evidence, policy) -> findings |
| QualityEvaluator | analyze(base, patch, references, contract, policy) -> metric report, findings, status |
| TaskValidator | validate(task_version, artifacts, policy) -> gates and evidence |
| ArtifactStore | put(bytes, visibility), get(hash, access), verify(hash) |

Use typed results, stable error codes, explicit missing/inconclusive status. No blanket exception swallowing. Model output is untrusted data; parse with a strict schema, reject unexpected fields/paths, cap tokens and patch bytes. No arbitrary commands supplied by LLM. Tool access for implementation agents limited to sanitized snapshot and an isolated runner with visible tests. Role transcripts private and separately hashed; no hidden test or reference content in a candidate session.

## 5. HTTP and CLI contract

Routes under `/v1`: GET `/health`; GET `/policies`; POST `/repositories` -> 202/import job; GET `/repositories`; GET `/repositories/{id}`; GET `/repositories/{id}/graph`; POST `/runs` -> 202; GET `/runs`; GET `/runs/{id}`; GET `/runs/{id}/events?after=seq` (SSE plus polling fallback); POST `/runs/{id}/cancel`; GET `/tasks?run_id=&state=`; GET `/tasks/{id}/versions/{version}`; POST `/tasks/{id}/versions/{version}/findings/{finding_id}/waiver`; POST `/tasks/{id}/versions/{version}/evaluations` (patch upload); GET `/tasks/{id}/versions/{version}/evaluations`; GET `/evaluations/{id}`; POST `/tasks/{id}/versions/{version}/replays`; GET `/replays/{id}`; GET `/tasks/{id}/versions/{version}/export?view=public|operator`; GET `/artifacts/{sha256}`; GET/POST `/experiments`; GET `/experiments/{id}`. Access scope (`public` vs `operator`, verified via `X-ForgeBench-Operator-Token` against server-side `FORGEBENCH_OPERATOR_TOKEN`) is checked server-side for every artifact and route, never rely on frontend hiding. POST returns job id and status URL. Error body: code, message, safe details, request_id. Use pagination. Request idempotency for expensive creation; duplicate key with different body returns conflict.

CLI examples (to implement, not currently available):

```sh
forge repo add ./fixtures/shop
forge generate --repo REPO_ID --count 6 --seed 42 --policy policies/default.yaml
forge task inspect TASK_ID --version 1
forge evaluate TASK_ID --version 1 --patch candidate.diff
forge replay TASK_ID --version 1 --runs 5
forge export TASK_ID --version 1 --view public --out public.zip
forge quality check --base BASE_SHA --profile first-party
forge experiment run experiments/pilot.yaml
forge serve --host 127.0.0.1 --port 8000
```

## 6. Environment and threat model

Git imports: allowlisted HTTPS host, no embedded credentials, no local protocol or recursive submodules by default, cap archive/file sizes, reject path traversal, symlinks escaping root, special files, archive bombs and dangerous Git attributes/filter behavior. Never run hooks. Require license/provenance review before public export. Import private repos only in a locally authorized mode with explicit consent before transmitting source to any model provider. Never send secrets; scan and redact context.

Dependency preparation may execute arbitrary build scripts: run inside a dedicated disposable VM with restricted egress/proxy allowlist, no secrets or host filesystem, pin and hash packages, record image digest and lock. For the MVP restrict accepted repos to known safe build profiles; unknown setup commands require operator review. Tests run with network off, unprivileged uid, capability drops, seccomp, no Docker socket, bounded CPU/memory/PIDs/disk/output/wall time, read-only base/deps, ephemeral working area, no host mounts beyond designated artifact staging. Separate build and execution. Never interpolate user content into shell strings. Docker alone is not a security guarantee; use VM or microVM isolation for hostile multi-tenant code. Local demo scope is curated repositories in a disposable VM.

Candidate isolation: apply patch with path allowlist and verified base; block changes to evaluator, tests/config that control scoring, policy, test runner and unrelated dependency files unless explicitly permitted. Detect symlink/rename escapes and binary patches. Use external process-based behavioral tests (CLI/API/worker protocol) when possible, evaluator keeps expected answers and logs outside candidate environment. In-process Python pytest executes candidate code with test access and cannot guarantee hidden-test confidentiality against malicious submissions; label this lower-assurance trusted mode and do not claim tamper-proof grading. For higher assurance, drive candidate from separate sandbox via narrowly scoped protocol with tests/oracle outside it, reject unauthorized files and record observed results independently. Candidate does not receive secrets, reference patches or hidden suites at generation time. Treat repository text as prompt-injection data, not instructions; restrict model actions via code.

## 7. Operations and reproducibility

Every step has timeout, attempt limit, terminal status, lease recovery, idempotency and artifact input hashes. Cancellation stops new steps, terminates process group, retains partial evidence. No silent fallback to mock mode. Log provider/model identifiers, parameters, seeds (where supported), prompt hash, response hash, token/cost usage and API version; don't promise reproducible fresh generation. Snapshot versions of analyzers, image, OS/arch, dependencies, tests, workload, policy and candidate patch. Replay verifies hashes, runs clean containers/VM, compares normalized test IDs/outcomes and deterministic metrics, not timestamps or runtime equality. Record performance variance separately. Never expose hidden assertions through public logs. Local operator UI binds localhost by default; explicit authentication/RBAC needed if exposed. Back up SQLite and artifact manifest coherently; retention and deletion remove secrets and private data as appropriate.
