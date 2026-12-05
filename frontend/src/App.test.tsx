import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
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
  return client;
}

describe('ForgeBench Dashboard', () => {
  it('renders honest empty state, switches screens/themes, and enforces public scope notice', async () => {
    const client = buildStubClient();
    render(<App apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByText('Control Plane Overview')).toBeInTheDocument();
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

    fireEvent.click(screen.getByRole('button', { name: /Toggle color theme/i }));
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
  });
});
