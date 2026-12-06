import type {
  CandidateEvaluationDetail,
  CandidateEvaluationSummary,
  ExperimentDetail,
  ExperimentSummary,
  HarborSuiteReport,
  HealthReport,
  PolicyItem,
  ReplayReport,
  RepositoryGraph,
  RepositoryRecord,
  RunEvent,
  RunSummary,
  TaskSummary,
  TaskVersionDetail,
} from './types';

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly requestId: string;

  constructor(code: string, message: string, status: number, requestId = '') {
    super(message);
    this.code = code;
    this.status = status;
    this.requestId = requestId;
  }
}

export class ForgeBenchApiClient {
  private baseUrl: string;
  private operatorToken: string;

  constructor(baseUrl = '', operatorToken = '') {
    this.baseUrl = baseUrl.replace(/\/$/, '');
    this.operatorToken = operatorToken;
  }

  setOperatorToken(token: string): void {
    this.operatorToken = token.trim();
  }

  getOperatorToken(): string {
    return this.operatorToken;
  }

  private headers(extra?: Record<string, string>): HeadersInit {
    const h: Record<string, string> = { ...extra };
    if (this.operatorToken) {
      h['X-ForgeBench-Operator-Token'] = this.operatorToken;
    }
    return h;
  }

  private async requestJson<T>(path: string, init?: RequestInit): Promise<T> {
    const resp = await fetch(`${this.baseUrl}${path}`, {
      ...init,
      headers: this.headers(init?.headers as Record<string, string> | undefined),
    });
    if (!resp.ok) {
      let code = 'HTTP_ERROR';
      let msg = `Request failed (${resp.status})`;
      let reqId = '';
      try {
        const errBody = (await resp.json()) as { code?: string; message?: string; request_id?: string };
        if (errBody.code) code = errBody.code;
        if (errBody.message) msg = errBody.message;
        if (errBody.request_id) reqId = errBody.request_id;
      } catch {
        // Use HTTP status fallback when response is not JSON.
      }
      throw new ApiError(code, msg, resp.status, reqId);
    }
    return (await resp.json()) as T;
  }

  getHealth(): Promise<HealthReport> {
    return this.requestJson<HealthReport>('/v1/health');
  }

  getPolicies(): Promise<{ items: PolicyItem[] }> {
    return this.requestJson<{ items: PolicyItem[] }>('/v1/policies');
  }

  listRepositories(): Promise<{ items: RepositoryRecord[] }> {
    return this.requestJson<{ items: RepositoryRecord[] }>('/v1/repositories');
  }

  importRepository(body: { source: string; commit?: string }): Promise<{
    repository: RepositoryRecord;
    environment: Record<string, unknown> | null;
    baseline: Record<string, unknown> | null;
  }> {
    return this.requestJson('/v1/repositories', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  getRepository(id: string): Promise<{
    repository: RepositoryRecord;
    environment: Record<string, unknown> | null;
    baseline: Record<string, unknown> | null;
  }> {
    return this.requestJson(`/v1/repositories/${encodeURIComponent(id)}`);
  }

  getRepositoryGraph(id: string): Promise<RepositoryGraph> {
    return this.requestJson<RepositoryGraph>(`/v1/repositories/${encodeURIComponent(id)}/graph`);
  }

  listRuns(): Promise<{ items: RunSummary[] }> {
    return this.requestJson<{ items: RunSummary[] }>('/v1/runs');
  }

  createRun(body: {
    repository_id: string;
    count: number;
    categories: string[];
    seed: number;
    max_tokens: number;
    max_cost_usd: number;
    replay_runs?: number;
    run_async?: boolean;
  }): Promise<{ run_id: string; state: string; tasks?: unknown[] }> {
    return this.requestJson('/v1/runs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  getRun(runId: string): Promise<RunSummary> {
    return this.requestJson<RunSummary>(`/v1/runs/${encodeURIComponent(runId)}`);
  }

  cancelRun(runId: string): Promise<{ run_id: string; cancel_requested: boolean }> {
    return this.requestJson(`/v1/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' });
  }

  getRunEvents(runId: string, afterSeq = 0): Promise<{ run_id: string; after: number; items: RunEvent[] }> {
    return this.requestJson(`/v1/runs/${encodeURIComponent(runId)}/events?after=${afterSeq}&format=json`);
  }

  listTasks(params?: {
    run_id?: string;
    repository_id?: string;
    state?: string;
    category?: string;
  }): Promise<{ items: TaskSummary[] }> {
    const q = new URLSearchParams();
    if (params?.run_id) q.set('run_id', params.run_id);
    if (params?.repository_id) q.set('repository_id', params.repository_id);
    if (params?.state) q.set('state', params.state);
    if (params?.category) q.set('category', params.category);
    const qs = q.toString() ? `?${q.toString()}` : '';
    return this.requestJson<{ items: TaskSummary[] }>(`/v1/tasks${qs}`);
  }

  getTaskVersion(taskId: string, version: number): Promise<TaskVersionDetail> {
    return this.requestJson<TaskVersionDetail>(
      `/v1/tasks/${encodeURIComponent(taskId)}/versions/${version}`,
    );
  }

  createWaiver(
    taskId: string,
    version: number,
    findingId: string,
    body: { reason: string; owner: string },
  ): Promise<Record<string, unknown>> {
    return this.requestJson(
      `/v1/tasks/${encodeURIComponent(taskId)}/versions/${version}/findings/${encodeURIComponent(findingId)}/waiver`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      },
    );
  }

  listEvaluations(taskId: string, version: number): Promise<{ items: CandidateEvaluationSummary[] }> {
    return this.requestJson(
      `/v1/tasks/${encodeURIComponent(taskId)}/versions/${version}/evaluations`,
    );
  }

  evaluateCandidate(
    taskId: string,
    version: number,
    body: {
      candidate_label: string;
      patch_text: string;
      include_reduction?: boolean;
      run_performance?: boolean;
    },
  ): Promise<CandidateEvaluationDetail> {
    return this.requestJson(
      `/v1/tasks/${encodeURIComponent(taskId)}/versions/${version}/evaluations`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      },
    );
  }

  getEvaluation(evaluationId: string): Promise<CandidateEvaluationDetail> {
    return this.requestJson<CandidateEvaluationDetail>(
      `/v1/evaluations/${encodeURIComponent(evaluationId)}`,
    );
  }

  replayTask(taskId: string, version: number, runs = 5): Promise<{ replay: ReplayReport }> {
    return this.requestJson(
      `/v1/tasks/${encodeURIComponent(taskId)}/versions/${version}/replays`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ runs }),
      },
    );
  }

  async getArtifactText(sha256: string): Promise<string> {
    const resp = await fetch(`${this.baseUrl}/v1/artifacts/${encodeURIComponent(sha256)}`, {
      headers: this.headers(),
    });
    if (!resp.ok) {
      throw new ApiError('ARTIFACT_ERROR', `Unable to read artifact (${resp.status})`, resp.status);
    }
    return resp.text();
  }

  async downloadTaskExport(taskId: string, version: number, view: 'public' | 'operator'): Promise<Blob> {
    const resp = await fetch(
      `${this.baseUrl}/v1/tasks/${encodeURIComponent(taskId)}/versions/${version}/export?view=${view}`,
      { headers: this.headers() },
    );
    if (!resp.ok) {
      throw new ApiError('EXPORT_ERROR', `Export denied or failed (${resp.status})`, resp.status);
    }
    return resp.blob();
  }

  async downloadDataset(fmt: 'jsonl' | 'csv', view: 'public' | 'operator'): Promise<string> {
    const resp = await fetch(`${this.baseUrl}/v1/datasets/export?fmt=${fmt}&view=${view}`, {
      headers: this.headers(),
    });
    if (!resp.ok) {
      throw new ApiError('EXPORT_ERROR', `Dataset export failed (${resp.status})`, resp.status);
    }
    return resp.text();
  }

  listExperiments(): Promise<{ items: ExperimentSummary[] }> {
    return this.requestJson<{ items: ExperimentSummary[] }>('/v1/experiments');
  }

  runExperiment(body: {
    name: string;
    kind: 'E1' | 'E2' | 'E3' | 'E4' | 'E5';
    tasks_per_repo?: number;
    replay_runs?: number;
    bundles_to_replay?: number;
    seed?: number;
  }): Promise<ExperimentDetail> {
    return this.requestJson<ExperimentDetail>('/v1/experiments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  getExperiment(id: string): Promise<ExperimentDetail> {
    return this.requestJson<ExperimentDetail>(`/v1/experiments/${encodeURIComponent(id)}`);
  }

  getHarborSuite(): Promise<HarborSuiteReport> {
    return this.requestJson<HarborSuiteReport>('/v1/harbor/suite');
  }
}
