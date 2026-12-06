export interface HealthReport {
  status: 'ok' | 'degraded';
  version: string;
  python_version: string;
  db_ok: boolean;
  artifact_dir: string;
  artifact_store_ok: boolean;
  runner_mode: string;
  runner_available: boolean;
  docker_available: boolean;
  model_mode: 'recorded' | 'live';
  live_model_configured: boolean;
  default_policy_id: string;
  default_policy_hash: string;
  remediation: string[];
}

export interface PolicyItem {
  policy_id: string;
  policy_hash: string;
  path: string;
  policy: Record<string, unknown>;
}

export interface RepositoryRecord {
  id: string;
  name: string;
  canonical_source: string;
  source_kind: string;
  commit_sha: string;
  tree_hash: string;
  license: string;
  adapter: string;
  source_roots: string[];
  import_status: 'READY' | 'BASELINE_FAILED' | 'UNSUPPORTED' | 'ERROR';
  env_id: string | null;
  snapshot_artifact_hash: string | null;
  graph_artifact_hash: string | null;
  baseline_report_hash: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
}

export interface SymbolNode {
  symbol_id: string;
  kind: 'module' | 'class' | 'function' | 'method';
  name: string;
  qualified_name: string;
  path: string;
  line_start: number;
  line_end: number;
  is_test: boolean;
  is_public: boolean;
  signature: string;
  decorators: string[];
  has_docstring: boolean;
  executable_lines: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  kind: 'imports' | 'calls' | 'tests' | 'inherits';
  confidence: 'resolved' | 'uncertain';
  path: string;
  line: number;
  evidence: string;
}

export interface RepositoryGraph {
  graph_hash: string;
  files: string[];
  test_files: string[];
  symbols: SymbolNode[];
  edges: GraphEdge[];
  uncertainties: Array<{ kind?: string; path?: string; line?: number; detail?: string }>;
  conventions: {
    layout: string;
    error_classes: string[];
    test_framework: string;
    docstring_coverage_ratio: number;
    avg_function_lines: number;
    uses_type_annotations: boolean;
    uses_dataclasses: boolean;
  };
}

export interface RunSummary {
  id: string;
  repository_id: string;
  config_hash: string;
  config: Record<string, unknown>;
  policy_id: string;
  policy_hash: string;
  state: string;
  counts: {
    attempted: number;
    certified: number;
    rejected: number;
    quarantined: number;
    infra_error: number;
  };
  budget: { max_tokens?: number; max_cost_usd?: number; max_calls?: number };
  usage: { used_tokens?: number; used_cost_usd?: number; used_calls?: number };
  cancel_requested: boolean;
  created_at: string;
  updated_at: string;
  tasks?: Array<{
    task_id: string;
    version: number;
    family_id: string;
    category: string;
    difficulty_estimate: string;
    state: string;
    certificate_hash: string | null;
    comparator_tokens: number | null;
    repair_rounds: number;
  }>;
}

export interface RunEvent {
  run_id: string;
  seq: number;
  stage: string;
  status: string;
  message: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface GateOutcome {
  gate_id: string;
  name: string;
  status: 'PASS' | 'FAIL' | 'NOT_APPLICABLE' | 'INCOMPLETE';
  summary: string;
  evidence_hashes: string[];
  details: Record<string, unknown>;
}

export interface TaskSummary {
  task_id: string;
  version: number;
  run_id: string | null;
  family_id: string;
  repository_id: string;
  category: string;
  difficulty_estimate: string;
  objective: string;
  contract_hash: string;
  state: string;
  assurance_level: string;
  policy_id: string;
  policy_hash: string;
  certificate_hash: string | null;
  repair_rounds: number;
  comparator_tokens: number | null;
  summary: Record<string, unknown>;
  created_at: string;
}

export interface QualityFinding {
  finding_id: string;
  db_finding_id?: string;
  rule_id: string;
  severity: 'block' | 'review' | 'warn' | 'info';
  path: string;
  symbol: string;
  line_start: number;
  line_end: number;
  observed_value: string;
  comparator: string;
  evidence: string;
  suggested_remedy: string;
  disposition: string;
  confidence: string;
  provenance: string;
}

export interface MinimalityMetrics {
  production_semantic_edits: number;
  test_semantic_edits: number;
  doc_line_edits: number;
  config_line_edits: number;
  migration_semantic_edits: number;
  raw_added_lines: number;
  raw_deleted_lines: number;
  raw_churn_lines: number;
  formatting_only_churn_fraction: number;
  changed_files_count: number;
  reference_comparator: number | null;
  reference_median: number | null;
  reference_min: number | null;
  reference_max: number | null;
  ratio_to_comparator: number | null;
  ratio_status: 'green' | 'advisory' | 'review' | 'not_applicable';
}

export interface ScoreComponent {
  name: string;
  weight: number;
  value: number | null;
  status: 'applicable' | 'not_applicable' | 'unavailable';
  reason: string;
}

export interface QualityReport {
  policy_id: string;
  policy_hash: string;
  profile: string;
  status: 'PASS' | 'REVIEW_REQUIRED' | 'FAIL' | 'INCOMPLETE';
  composite_score: number | null;
  applicability_mask: Record<string, string>;
  applicable_weight_sum: number;
  components: ScoreComponent[];
  minimality: MinimalityMetrics;
  findings: QualityFinding[];
  introduced_findings_count: number;
  resolved_findings_count: number;
  unchanged_inherited_count: number;
  style_only_findings_count: number;
  tool_versions: Record<string, string>;
  unavailable_tools: string[];
}

export interface MutantRecord {
  id: string;
  operator_kind: string;
  operator_name: string;
  requirement_id: string;
  critical: boolean;
  path: string;
  line_start: number;
  description: string;
  status: 'KILLED' | 'SURVIVED' | 'INVALID' | 'EQUIVALENT' | 'INCONCLUSIVE';
  eligible: boolean;
  witness_summary: string;
  killing_tests: string[];
}

export interface TaskVersionDetail {
  scope: 'public' | 'operator';
  task: TaskSummary;
  contract: {
    family_id: string;
    category: string;
    difficulty_estimate: string;
    base_commit: string;
    objective: string;
    allowed_paths: string[];
    requirements: Array<{
      id: string;
      priority: string;
      behavior: string;
      oracle: string;
      evidence: string[];
    }>;
    invariants: Array<{ id: string; behavior: string; oracle: string }>;
    constraints: Array<{ id: string; behavior: string; kind: string }>;
  } | null;
  statement: string | null;
  visible_tests: string | null;
  holdout_tests?: string | null;
  reference_a_patch?: string | null;
  reference_b_patch?: string | null;
  trace_matrix?: Record<string, string[]>;
  quality_ref_a?: QualityReport | null;
  quality_ref_b?: QualityReport | null;
  mutants?: MutantRecord[];
  findings?: QualityFinding[];
  certificate?: Record<string, unknown> | null;
  public_certificate?: Record<string, unknown> | null;
  artifact_hashes: Record<string, string>;
}

export interface CandidateEvaluationSummary {
  id: string;
  candidate_label: string;
  functional_status: string;
  quality_status: string;
  visible_passed?: boolean | null;
  holdout_passed?: boolean | null;
  visible_only_pass?: boolean;
  rankable: boolean;
  composite_score: number | null;
  applicability_mask: Record<string, string>;
  result_hash: string;
  created_at: string;
}

export interface CandidateEvaluationDetail {
  evaluation: {
    id: string;
    task_id: string;
    task_version: number;
    candidate_label: string;
    candidate_patch_hash: string;
    policy_hash: string;
    isolation_mode: string;
    assurance_label: string;
    functional_status: string;
    quality_status: string;
    visible_passed?: boolean | null;
    holdout_passed?: boolean | null;
    visible_only_pass?: boolean;
    rankable: boolean;
    composite_score: number | null;
    applicability_mask: Record<string, string>;
    performance: {
      applicable: boolean;
      status: string;
      reason: string;
      slowdown_ratio: number | null;
      candidate_median_ms: number | null;
      reference_median_ms: number | null;
      cv: number | null;
    };
    reduction_suggestions?: Array<{
      rule_id: string;
      path: string;
      symbol: string;
      tokens_saved: number;
      reason: string;
      caveat: string;
    }>;
  };
  quality_report: QualityReport | null;
}

export interface ReplayReport {
  id: string;
  task_id: string;
  task_version: number;
  requested_runs: number;
  manifest_verified: boolean;
  manifest_errors: string[];
  normalized_match: boolean;
  isolation_mode: string;
  assurance_label: string;
  policy_hash: string;
  runs: Array<{
    run_index: number;
    base_outcomes: Record<string, string>;
    reference_outcomes: Record<string, Record<string, string>>;
    duration_seconds: number;
    canonical_outcome_hash: string;
  }>;
  timing_min_seconds: number | null;
  timing_median_seconds: number | null;
  timing_max_seconds: number | null;
}

export interface ExperimentSummary {
  id: string;
  name: string;
  kind: string;
  config_hash: string;
  status: string;
  report_hash: string;
  created_at: string;
}

export interface ExperimentDetail extends ExperimentSummary {
  policy_id: string;
  policy_hash: string;
  model_mode: string;
  runner_mode: string;
  wall_seconds: number;
  results: Record<string, unknown>;
  caveats: string[];
}

export interface HarborMutantDetail {
  index: number;
  operator: string;
  path: string;
  line: number;
  status: string;
  description: string;
}

export interface HarborPackageRecord {
  task_id: string;
  title: string;
  target_file: string;
  category: string;
  difficulty: string;
  base_commit: string;
  harbor_status: 'HARBOR_VALIDATED' | 'HARBOR_UNVALIDATED';
  forgebench_certification_status: string;
  repair_rounds: number;
  fail_to_pass: string[];
  pass_to_pass: string[];
  nop_reward: number | null;
  oracle_reward: number | null;
  nop_wall_seconds: number | null;
  oracle_wall_seconds: number | null;
  regression_passed_count: number | null;
  nop_feature_passed: number | null;
  oracle_feature_passed: number | null;
  mutation_killed: number | null;
  mutation_eligible: number | null;
  mutation_kill_rate: number | null;
  quality_status: string | null;
  quality_score: number | null;
  semantic_edits: number | null;
  finding_ids: string[];
  mutant_details: HarborMutantDetail[];
  instruction_md: string;
  task_toml: string;
  dockerfile: string;
  test_feature_py: string;
  solution_patch?: string;
  solve_sh?: string;
}

export interface HarborRejectedAttempt {
  task_id: string;
  target_file: string;
  title: string;
  status: string;
  repair_rounds: number;
  reason: string;
}

export interface HarborSuiteReport {
  available: boolean;
  scope: 'public' | 'operator';
  data_provenance?: string;
  repository?: string;
  base_commit?: string;
  license?: string;
  model_name?: string;
  ast_summary?: {
    files_count: number;
    test_files_count: number;
    symbols_count: number;
    edges_count: number;
  };
  telemetry_summary?: {
    total_calls: number;
    total_tokens_in: number;
    total_tokens_out: number;
    mean_latency_ms: number;
  };
  counts?: {
    proposals: number;
    validated: number;
    rejected: number;
    feature_tests: number;
    mutants_killed: number;
    mutants_eligible: number;
  };
  packages?: HarborPackageRecord[];
  rejected_attempts?: HarborRejectedAttempt[];
}
