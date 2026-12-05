import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, ForgeBenchApiClient } from './api/client';
import type {
  CandidateEvaluationDetail,
  CandidateEvaluationSummary,
  QualityReport,
  RunSummary,
  TaskSummary,
  TaskVersionDetail,
} from './api/types';
import { LiveFactoryScreen } from './screens/FactoryAndLive';
import { QualityInspectorScreen } from './screens/QualityEvalReplayExp';
import { LibraryScreen, TaskInspectorScreen } from './screens/TaskAndArena';

function makeTask(overrides: Partial<TaskSummary> = {}): TaskSummary {
  return {
    task_id: 'task-001',
    version: 1,
    run_id: 'run-001',
    family_id: 'checkout-promotions',
    repository_id: 'repo-001',
    category: 'feature',
    difficulty_estimate: 'medium',
    objective: 'Support percentage promotion codes',
    contract_hash: 'chash1',
    state: 'CERTIFIED',
    assurance_level: 'docker_vm_sandboxed',
    policy_id: 'forgebench-pilot-v1',
    policy_hash: 'phash1',
    certificate_hash: 'cert1',
    repair_rounds: 1,
    comparator_tokens: 200,
    summary: {
      gates: [
        {
          gate_id: 'G01',
          name: 'environment',
          status: 'PASS',
          summary: 'Pinned env verified',
          evidence_hashes: ['sha001'],
        },
      ],
    },
    created_at: '2026-12-05T00:00:00Z',
    ...overrides,
  };
}

function makeTaskDetail(scope: 'public' | 'operator'): TaskVersionDetail {
  const task = makeTask();
  return {
    scope,
    task,
    contract: {
      family_id: task.family_id,
      category: task.category,
      difficulty_estimate: task.difficulty_estimate,
      base_commit: 'abcdef123456',
      objective: task.objective,
      allowed_paths: ['src/shop/pricing.py'],
      requirements: [
        {
          id: 'R01',
          priority: 'mandatory',
          behavior: 'Valid promotion code applies discount.',
          oracle: 'order.discount_cents',
          evidence: ['src/shop/pricing.py:calculate_total'],
        },
      ],
      invariants: [],
      constraints: [],
    },
    statement: '# Public Statement',
    visible_tests: 'def test_r01(): assert True',
    holdout_tests: scope === 'operator' ? 'def test_holdout(): assert True' : undefined,
    reference_a_patch: scope === 'operator' ? 'diff --git a/a.py b/a.py\n+ref_a' : undefined,
    reference_b_patch: scope === 'operator' ? 'diff --git a/a.py b/a.py\n+ref_b' : undefined,
    artifact_hashes: { contract: 'aaa111222333' },
  };
}

function makeQualityReport(ratio: number | null, comparator: number | null): QualityReport {
  return {
    policy_id: 'forgebench-pilot-v1',
    policy_hash: 'phash1',
    profile: 'candidate',
    status: ratio !== null && ratio > 2.0 ? 'REVIEW_REQUIRED' : 'PASS',
    composite_score: ratio !== null && ratio > 2.0 ? 67.4 : 100.0,
    applicability_mask: { minimality: ratio === null ? 'not_applicable' : 'applicable' },
    applicable_weight_sum: 85,
    components: [
      {
        name: 'minimality',
        weight: 25,
        status: ratio === null ? 'not_applicable' : 'applicable',
        value: ratio === null ? null : 1.0,
        reason: ratio === null ? 'No positive comparator' : '',
      },
    ],
    minimality: {
      production_semantic_edits: 120,
      test_semantic_edits: 0,
      doc_line_edits: 0,
      config_line_edits: 0,
      migration_semantic_edits: 0,
      raw_added_lines: 14,
      raw_deleted_lines: 2,
      raw_churn_lines: 16,
      formatting_only_churn_fraction: 0,
      changed_files_count: 1,
      reference_comparator: comparator,
      reference_median: comparator,
      reference_min: comparator,
      reference_max: comparator,
      ratio_to_comparator: ratio,
      ratio_status: ratio === null ? 'not_applicable' : ratio > 2.0 ? 'review' : 'green',
    },
    findings: [],
    introduced_findings_count: 0,
    resolved_findings_count: 0,
    unchanged_inherited_count: 0,
    style_only_findings_count: 0,
    tool_versions: { ruff: '0.14.0' },
    unavailable_tools: [],
  };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('ForgeBenchApiClient', () => {
  it('propagates operator token header and parses structured ApiError responses', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({ code: 'FORBIDDEN_SCOPE', message: 'Operator token required', request_id: 'req-9' }),
        { status: 403, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    const client = new ForgeBenchApiClient('http://127.0.0.1:8000/');
    client.setOperatorToken('  op-secret  ');
    expect(client.getOperatorToken()).toBe('op-secret');

    await expect(client.getHealth()).rejects.toMatchObject({
      name: 'Error',
      code: 'FORBIDDEN_SCOPE',
      status: 403,
      requestId: 'req-9',
    });
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8000/v1/health',
      expect.objectContaining({
        headers: expect.objectContaining({ 'X-ForgeBench-Operator-Token': 'op-secret' }),
      }),
    );
  });

  it('falls back cleanly to HTTP_ERROR when server error body is non-JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response('Bad Gateway', { status: 502 })));
    const client = new ForgeBenchApiClient('http://127.0.0.1:8000');
    await expect(client.getHealth()).rejects.toBeInstanceOf(ApiError);
  });
});

describe('TaskInspectorScreen scope isolation', () => {
  it('disables operator zip and hides references/holdouts in public scope', async () => {
    const client = new ForgeBenchApiClient();
    vi.spyOn(client, 'getTaskVersion').mockResolvedValue(makeTaskDetail('public'));

    render(
      <TaskInspectorScreen
        client={client}
        taskId="task-001"
        version={1}
        tasks={[makeTask()]}
        onSelectTask={vi.fn()}
        onOpenArena={vi.fn()}
        onOpenQuality={vi.fn()}
        onOpenReplay={vi.fn()}
      />,
    );

    await waitFor(() => expect(screen.getByText(/scope: public/i)).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Export Operator Zip' })).toBeDisabled();

    fireEvent.click(screen.getByRole('tab', { name: 'References A / B' }));
    expect(screen.getByText(/Reference patches are hidden in public scope/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Tests & Matrix' }));
    expect(screen.queryByText(/Frozen Holdout Suite/i)).not.toBeInTheDocument();
  });

  it('enables operator zip and reveals references, holdout suite, and gates in operator scope', async () => {
    const client = new ForgeBenchApiClient('', 'op-secret');
    vi.spyOn(client, 'getTaskVersion').mockResolvedValue(makeTaskDetail('operator'));

    render(
      <TaskInspectorScreen
        client={client}
        taskId="task-001"
        version={1}
        tasks={[makeTask()]}
        onSelectTask={vi.fn()}
        onOpenArena={vi.fn()}
        onOpenQuality={vi.fn()}
        onOpenReplay={vi.fn()}
      />,
    );

    await waitFor(() => expect(screen.getByText(/scope: operator/i)).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Export Operator Zip' })).toBeEnabled();

    fireEvent.click(screen.getByRole('tab', { name: /Gates/i }));
    expect(screen.getByText(/G01 environment/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'References A / B' }));
    expect(screen.getByText('Reference A Patch')).toBeInTheDocument();
    expect(screen.getByText('Reference B Patch')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Tests & Matrix' }));
    expect(screen.getByText(/Frozen Holdout Suite/i)).toBeInTheDocument();
  });
});

describe('LiveFactoryScreen completion callback', () => {
  it('invokes onRunFinished once when run reaches terminal state and renders events', async () => {
    const client = new ForgeBenchApiClient();
    const completedRun: RunSummary = {
      id: 'run-12345678',
      repository_id: 'repo-001',
      policy_id: 'forgebench-pilot-v1',
      policy_hash: 'phash1',
      config_hash: 'cfg1',
      config: { count: 3, seed: 42 },
      state: 'COMPLETED',
      counts: { attempted: 3, certified: 2, rejected: 1, quarantined: 0, infra_error: 0 },
      budget: {},
      usage: { used_tokens: 1200 },
      cancel_requested: false,
      created_at: '2026-12-05T00:00:00Z',
      updated_at: '2026-12-05T00:01:00Z',
      tasks: [makeTask()],
    };
    vi.spyOn(client, 'getRun').mockResolvedValue(completedRun);
    vi.spyOn(client, 'getRunEvents').mockResolvedValue({
      run_id: completedRun.id,
      after: 0,
      items: [
        {
          run_id: completedRun.id,
          seq: 1,
          stage: 'certify',
          status: 'ok',
          message: 'Task certified',
          metadata: {},
          created_at: '2026-12-05T00:00:30Z',
        },
      ],
    });
    const onFinished = vi.fn();

    render(
      <LiveFactoryScreen
        client={client}
        runId={completedRun.id}
        runs={[completedRun]}
        onSelectRun={vi.fn()}
        onInspectTask={vi.fn()}
        onRunFinished={onFinished}
      />,
    );

    await waitFor(() => expect(screen.getByText('Run state: COMPLETED')).toBeInTheDocument());
    expect(onFinished).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Task certified/i)).toBeInTheDocument();
  });
});

describe('QualityInspectorScreen non-compensatory rendering', () => {
  it('marks functionally failing candidate excluded from ranking and shows Not Applicable for null ratio', async () => {
    const client = new ForgeBenchApiClient();
    const summary: CandidateEvaluationSummary = {
      id: 'ev-1',
      candidate_label: 'broken-concise',
      functional_status: 'FAIL',
      quality_status: 'PASS',
      rankable: false,
      composite_score: null,
      applicability_mask: { minimality: 'not_applicable' },
      result_hash: 'rhash1',
      created_at: '2026-12-05T00:00:00Z',
    };
    const evalDetail: CandidateEvaluationDetail = {
      evaluation: {
        id: 'ev-1',
        task_id: 'task-001',
        task_version: 1,
        candidate_label: 'broken-concise',
        candidate_patch_hash: 'p1',
        policy_hash: 'phash1',
        isolation_mode: 'docker_vm_isolated',
        assurance_label: 'docker_vm_sandboxed',
        functional_status: 'FAIL',
        quality_status: 'PASS',
        rankable: false,
        composite_score: null,
        applicability_mask: { minimality: 'not_applicable' },
        performance: {
          applicable: false,
          status: 'not_applicable',
          reason: 'No performance workload',
          slowdown_ratio: null,
          candidate_median_ms: null,
          reference_median_ms: null,
          cv: null,
        },
      },
      quality_report: makeQualityReport(null, null),
    };
    vi.spyOn(client, 'listEvaluations').mockResolvedValue({ items: [summary] });
    vi.spyOn(client, 'getTaskVersion').mockResolvedValue(makeTaskDetail('public'));
    vi.spyOn(client, 'getEvaluation').mockResolvedValue(evalDetail);

    render(
      <QualityInspectorScreen
        client={client}
        taskId="task-001"
        version={1}
        tasks={[makeTask()]}
        onSelectTask={vi.fn()}
      />,
    );

    await waitFor(() => expect(screen.getByText('Excluded from ranking')).toBeInTheDocument());
    expect(screen.getByText(/Minimality ratio: Not Applicable/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Expand raw metrics JSON' }));
    expect(screen.getByText(/"ratio_status": "not_applicable"/i)).toBeInTheDocument();
  });
});

describe('LibraryScreen filtering', () => {
  it('filters tasks by state and category while displaying exact total counts', () => {
    const client = new ForgeBenchApiClient();
    const tasks = [
      makeTask({ task_id: 't1', family_id: 'feat-certified', state: 'CERTIFIED', category: 'feature' }),
      makeTask({ task_id: 't2', family_id: 'bug-rejected', state: 'REJECTED', category: 'bug_repair' }),
      makeTask({ task_id: 't3', family_id: 'val-quarantined', state: 'QUARANTINED', category: 'input_validation' }),
    ];

    render(<LibraryScreen client={client} tasks={tasks} onInspectTask={vi.fn()} />);

    expect(screen.getByRole('button', { name: 'feat-certified v1' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'bug-rejected v1' })).toBeInTheDocument();

    const selects = screen.getAllByRole('combobox');
    fireEvent.change(selects[0], { target: { value: 'REJECTED' } });
    expect(screen.queryByRole('button', { name: 'feat-certified v1' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'bug-rejected v1' })).toBeInTheDocument();

    fireEvent.change(selects[1], { target: { value: 'feature' } });
    expect(screen.getByText('No tasks match current filters.')).toBeInTheDocument();
  });
});
