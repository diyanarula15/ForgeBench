import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ForgeBenchApiClient } from './api/client';
import { App } from './App';

function buildStubClient(): ForgeBenchApiClient {
  const client = new ForgeBenchApiClient('http://127.0.0.1:8000');
  vi.spyOn(client, 'getHealth').mockResolvedValue({
    status: 'ok',
    version: '0.1.0',
    python_version: '3.12.13',
    db_ok: true,
    artifact_dir: '/tmp/artifacts',
    artifact_store_ok: true,
    runner_mode: 'trusted_local_subprocess',
    runner_available: true,
    docker_available: false,
    model_mode: 'recorded',
    live_model_configured: false,
    default_policy_id: 'forgebench-pilot-v1',
    default_policy_hash: 'abc1234567890000',
    remediation: [],
  });
  vi.spyOn(client, 'getPolicies').mockResolvedValue({
    items: [
      {
        policy_id: 'forgebench-pilot-v1',
        policy_hash: 'abc1234567890000',
        path: 'policies/default.yaml',
        policy: { schema_version: 1 },
      },
    ],
  });
  vi.spyOn(client, 'listRepositories').mockResolvedValue({ items: [] });
  vi.spyOn(client, 'listRuns').mockResolvedValue({ items: [] });
  vi.spyOn(client, 'listTasks').mockResolvedValue({
    items: [
      {
        task_id: 't-1',
        version: 1,
        run_id: 'r-1',
        family_id: 'checkout-promotions',
        repository_id: 'repo-1',
        category: 'feature',
        difficulty_estimate: 'medium',
        objective: 'Apply promo codes',
        contract_hash: 'c1',
        state: 'CERTIFIED',
        assurance_level: 'lower_assurance_trusted_local',
        policy_id: 'forgebench-pilot-v1',
        policy_hash: 'abc1234567890000',
        certificate_hash: 'cert1',
        repair_rounds: 1,
        comparator_tokens: 180,
        summary: { gates: [] },
        created_at: '2026-12-05T00:00:00Z',
      },
    ],
  });
  vi.spyOn(client, 'getTaskVersion').mockResolvedValue({
    scope: 'public',
    task: {
      task_id: 't-1',
      version: 1,
      run_id: 'r-1',
      family_id: 'checkout-promotions',
      repository_id: 'repo-1',
      category: 'feature',
      difficulty_estimate: 'medium',
      objective: 'Apply promo codes',
      contract_hash: 'c1',
      state: 'CERTIFIED',
      assurance_level: 'lower_assurance_trusted_local',
      policy_id: 'forgebench-pilot-v1',
      policy_hash: 'abc1234567890000',
      certificate_hash: 'cert1',
      repair_rounds: 1,
      comparator_tokens: 180,
      summary: { gates: [] },
      created_at: '2026-12-05T00:00:00Z',
    },
    contract: {
      family_id: 'checkout-promotions',
      category: 'feature',
      difficulty_estimate: 'medium',
      base_commit: 'abcdef1',
      objective: 'Apply promo codes',
      allowed_paths: ['src/shop/pricing.py'],
      requirements: [
        {
          id: 'R01',
          priority: 'mandatory',
          behavior: 'Valid code applies percentage discount.',
          oracle: 'order.discount_cents',
          evidence: ['src/shop/pricing.py:calculate_total'],
        },
      ],
      invariants: [],
      constraints: [],
    },
    statement: '# Task: Apply promo codes',
    visible_tests: 'def test_r01(): assert True',
    artifact_hashes: { contract: 'aaa111222333444555' },
  });
  vi.spyOn(client, 'listEvaluations').mockResolvedValue({ items: [] });
  vi.spyOn(client, 'listExperiments').mockResolvedValue({ items: [] });
  vi.spyOn(client, 'getHarborSuite').mockResolvedValue({ available: false, scope: 'public' });
  return client;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.location.hash = '';
});

describe('ForgeBench Application', () => {
  it('runs the Forge story, validates GitHub links, and jumps between steps', async () => {
    const client = buildStubClient();
    render(<App apiClient={client} />);

    expect(screen.getByRole('heading', { name: 'Hand the bot a repo.' })).toBeInTheDocument();

    const repoField = screen.getByLabelText('paste a GitHub repo');
    fireEvent.focus(repoField);
    expect(screen.getByRole('button', { name: 'Play' })).toHaveAttribute('aria-pressed', 'true');

    fireEvent.change(repoField, { target: { value: 'not-a-repo' } });
    fireEvent.click(screen.getByRole('button', { name: 'Forge it' }));
    expect(screen.getByRole('alert')).toHaveTextContent(/That does not look like a GitHub repo link/i);
    expect(repoField).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(repoField, { target: { value: 'https://github.com/acme/billing-api.git' } });
    fireEvent.click(screen.getByRole('button', { name: 'Forge it' }));

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'It opens the repo.' })).toBeInTheDocument();
    });
    expect(screen.getByText('acme / billing-api')).toBeInTheDocument();
    expect(screen.getByText('github.com/acme/billing-api')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Grade' }));
    expect(screen.getByRole('heading', { name: 'Then the teacher grades it.' })).toBeInTheDocument();
    expect(screen.getByText('CORRECT')).toBeInTheDocument();
    expect(screen.getByText('nobody needs this wrapper')).toBeInTheDocument();
  });

  it('switches Report card students and Class ranking modes accurately', async () => {
    const client = buildStubClient();
    render(<App apiClient={client} />);

    fireEvent.click(screen.getByRole('button', { name: 'Report card' }));
    expect(screen.getByRole('heading', { name: 'Report card' })).toBeInTheDocument();
    expect(screen.getByText('CLEAN SOLVE')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Model B' }));
    expect(screen.getByText('3 cuts')).toBeInTheDocument();
    expect(screen.getByText('WORKS, TRIM IT')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Model C' }));
    expect(screen.getByText('not graded')).toBeInTheDocument();
    expect(screen.getByText('TRY AGAIN')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'The class' }));
    expect(screen.getByRole('heading', { name: 'The class' })).toBeInTheDocument();
    expect(screen.getByText('who passed my hidden tests?')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Model comparison scores' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Is it clean?' }));
    expect(screen.getByText('and who wrote it neatly?')).toBeInTheDocument();
    expect(screen.getByText('neatest code here')).toBeInTheDocument();
  });

  it('opens Control plane with honest empty states and public scope enforcement', async () => {
    const client = buildStubClient();
    render(<App apiClient={client} />);

    fireEvent.click(screen.getByRole('button', { name: 'Control plane' }));

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Control Plane Overview' })).toBeInTheDocument();
    });
    expect(screen.getByText(/No repositories imported yet/i)).toBeInTheDocument();
    expect(screen.getAllByText('0 / 0')).toHaveLength(2);

    fireEvent.click(screen.getByRole('button', { name: /Task Inspector/i }));
    await waitFor(() => {
      expect(screen.getByText('Apply promo codes')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('tab', { name: /References A \/ B/i }));
    expect(screen.getByText(/Reference patches are hidden in public scope/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Experiment Lab/i }));
    await waitFor(() => {
      expect(screen.getByText('Experiment Lab (E1-E5)')).toBeInTheDocument();
    });
    expect(screen.getAllByText(/No evidence yet/i).length).toBeGreaterThanOrEqual(2);
  });

  it('preserves URL hash routing and deep links across navigation and refresh', async () => {
    window.location.hash = '#/workbench/task-inspector?task=t-1&v=1';
    const client = buildStubClient();
    render(<App apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Task Inspector' })).toHaveAttribute('aria-current', 'page');
      expect(window.location.hash).toBe('#/workbench/task-inspector?task=t-1&v=1');
    });

    fireEvent.click(screen.getByRole('button', { name: 'Report card' }));
    await waitFor(() => {
      expect(window.location.hash).toContain('#/report-card');
    });
  });

  it('shows accurate local-runner copy, full Runner Mode, and visible-only pass indicator', async () => {
    const client = buildStubClient();
    vi.spyOn(client, 'listEvaluations').mockResolvedValue({
      items: [
        {
          id: 'ev-1',
          candidate_label: 'overfit-model',
          functional_status: 'FAIL',
          quality_status: 'PASS',
          visible_passed: true,
          holdout_passed: false,
          visible_only_pass: true,
          rankable: false,
          composite_score: null,
          applicability_mask: {},
          result_hash: 'h1',
          created_at: '2026-12-06T00:00:00Z',
        },
      ],
    });
    render(<App apiClient={client} />);

    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    await waitFor(() => {
      expect(screen.getByText(/trusted local mode/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/isolated external oracle/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Control plane' }));
    await waitFor(() => {
      expect(screen.getByText('Local subprocess')).toBeInTheDocument();
      expect(screen.getByText(/trusted_local_subprocess · Available/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Evaluation Lab' }));
    await waitFor(() => {
      expect(screen.getByText('overfit-model')).toBeInTheDocument();
      expect(screen.getByText('Visible-only')).toBeInTheDocument();
    });
  });

  it('renders recorded Harbor v0.25 suite in Forge and Benchmark Library with public scope isolation', async () => {
    const client = buildStubClient();
    vi.spyOn(client, 'getHarborSuite').mockResolvedValue({
      available: true,
      scope: 'public',
      data_provenance: 'recorded_live_harbor_run',
      repository: 'https://github.com/pallets/click',
      base_commit: 'cf19179e8e2fd54c601378cec9e0d21bb12b6fb1',
      license: 'BSD-3-Clause',
      model_name: 'gemini-3.1-flash-lite',
      counts: {
        proposals: 18,
        validated: 5,
        rejected: 13,
        feature_tests: 26,
        mutants_killed: 16,
        mutants_eligible: 20,
      },
      packages: [
        {
          task_id: 'click-exception-exit-code-override',
          title: 'Add Custom Exit Code Support to ClickException',
          target_file: 'src/click/exceptions.py',
          category: 'api_evolution',
          difficulty: 'medium',
          base_commit: 'cf19179e8e2fd54c601378cec9e0d21bb12b6fb1',
          harbor_status: 'HARBOR_VALIDATED',
          forgebench_certification_status: 'NOT_FORGEBENCH_CERTIFIED',
          repair_rounds: 1,
          fail_to_pass: ['tests/test_feature.py::test_click_exception_exit_code_override'],
          pass_to_pass: ['tests/test_basic.py'],
          nop_reward: 0.0,
          oracle_reward: 1.0,
          nop_wall_seconds: 73.76,
          oracle_wall_seconds: 52.0,
          regression_passed_count: 1036,
          nop_feature_passed: 0,
          oracle_feature_passed: 5,
          mutation_killed: 1,
          mutation_eligible: 1,
          mutation_kill_rate: 1.0,
          quality_status: 'PASS',
          quality_score: 100.0,
          semantic_edits: 49,
          finding_ids: [],
          mutant_details: [],
          instruction_md: '### Overview\nAdd exit_code override.',
          task_toml: 'schema_version = "1.4"',
          dockerfile: 'FROM python:3.12-slim',
          test_feature_py: 'def test_click_exception_exit_code_override(): assert True',
        },
      ],
      rejected_attempts: [
        {
          task_id: 'click-formatting-dl-custom-indent',
          target_file: 'src/click/formatting.py',
          title: 'Add Custom Indentation Support to HelpFormatter.write_dl',
          status: 'REJECTED',
          repair_rounds: 1,
          reason: 'Rejected during strict nop=0.0 audit',
        },
      ],
    });
    render(<App apiClient={client} />);

    const harborPill = await screen.findByRole('button', { name: /Harbor Click suite/i });
    fireEvent.click(harborPill);
    expect(screen.getByText('Recorded live Harbor run')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Inspect Harbor packages' }));
    await waitFor(() => {
      expect(screen.getByText(/Harbor v0.25 Validated Packages/i)).toBeInTheDocument();
    });
    expect(screen.getByText('HARBOR_VALIDATED')).toBeInTheDocument();
    expect(screen.getByText(/NOT_FORGEBENCH_CERTIFIED/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'solution/patch.diff' }));
    expect(screen.getByText(/hidden in public scope/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Show 13 rejected proposals/i }));
    expect(screen.getByText('click-formatting-dl-custom-indent')).toBeInTheDocument();
  });
});
