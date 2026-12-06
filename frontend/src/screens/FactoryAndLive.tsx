import React, { useEffect, useRef, useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type { PolicyItem, RepositoryRecord, RunEvent, RunSummary } from '../api/types';
import { DataTable, MetricValue, RunStage, StatusLabel } from '../components/CorePrimitives';
import { LogViewer, PolicyPreview } from '../components/InspectionComponents';

const ALL_CATEGORIES = ['feature', 'input_validation', 'bug_repair', 'api_evolution', 'persistence'];

export function FactoryConfigScreen({
  client,
  repos,
  policies,
  modelMode,
  onRunCreated,
}: {
  client: ForgeBenchApiClient;
  repos: RepositoryRecord[];
  policies: PolicyItem[];
  modelMode: string;
  onRunCreated: (runId: string) => void;
}) {
  const readyRepos = repos.filter((r) => r.import_status === 'READY');
  const [repoId, setRepoId] = useState(readyRepos[0]?.id || '');
  const [count, setCount] = useState(6);
  const [categories, setCategories] = useState<string[]>(ALL_CATEGORIES);
  const [seed, setSeed] = useState(42);
  const [maxTokens, setMaxTokens] = useState(250000);
  const [maxCost, setMaxCost] = useState(5.0);
  const [replayRuns, setReplayRuns] = useState(2);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!repoId && readyRepos.length > 0) {
      setRepoId(readyRepos[0].id);
    }
  }, [repoId, readyRepos]);

  function toggleCategory(cat: string) {
    setCategories((prev) => (prev.includes(cat) ? prev.filter((c) => c !== cat) : [...prev, cat]));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!repoId) {
      setError('Select a verified READY repository before creating a factory run.');
      return;
    }
    setSubmitting(true);
    setError('');
    try {
      const res = await client.createRun({
        repository_id: repoId,
        count,
        categories,
        seed,
        max_tokens: maxTokens,
        max_cost_usd: maxCost,
        replay_runs: replayRuns,
        run_async: true,
      });
      onRunCreated(res.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to start factory run');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Factory Configuration</h1>
          <div className="meta-text">
            Model mode: <strong className="mono">{modelMode}</strong>. Estimated resource usage is approximate, not exact.
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="panel">
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div>
              <label htmlFor="fc-repo" className="meta-text">Pinned Repository Snapshot</label>
              <select id="fc-repo" className="select" value={repoId} onChange={(e) => setRepoId(e.target.value)}>
                {readyRepos.length === 0 ? <option value="">No READY repositories</option> : null}
                {readyRepos.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} ({r.commit_sha.slice(0, 7)})
                  </option>
                ))}
              </select>
            </div>

            <div className="grid-2">
              <div>
                <label htmlFor="fc-count" className="meta-text">Task Count</label>
                <input
                  id="fc-count"
                  type="number"
                  min={1}
                  max={20}
                  className="input mono"
                  value={count}
                  onChange={(e) => setCount(Number(e.target.value))}
                />
              </div>
              <div>
                <label htmlFor="fc-seed" className="meta-text">Deterministic Seed</label>
                <input
                  id="fc-seed"
                  type="number"
                  className="input mono"
                  value={seed}
                  onChange={(e) => setSeed(Number(e.target.value))}
                />
              </div>
            </div>

            <div>
              <div className="meta-text" style={{ marginBottom: 6 }}>Target Categories</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
                {ALL_CATEGORIES.map((cat) => (
                  <label key={cat} style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 15 }}>
                    <input
                      type="checkbox"
                      checked={categories.includes(cat)}
                      onChange={() => toggleCategory(cat)}
                    />
                    <span className="mono">{cat}</span>
                  </label>
                ))}
              </div>
            </div>

            <div>
              <button type="button" className="btn btn-sm" onClick={() => setShowAdvanced((s) => !s)}>
                {showAdvanced ? 'Hide advanced budget & replay limits' : 'Show advanced budget & replay limits'}
              </button>
            </div>

            {showAdvanced ? (
              <div className="grid-3">
                <div>
                  <label htmlFor="fc-tokens" className="meta-text">Max Tokens Ceiling</label>
                  <input id="fc-tokens" type="number" className="input mono" value={maxTokens} onChange={(e) => setMaxTokens(Number(e.target.value))} />
                </div>
                <div>
                  <label htmlFor="fc-cost" className="meta-text">Max Cost (USD)</label>
                  <input id="fc-cost" type="number" step="0.5" className="input mono" value={maxCost} onChange={(e) => setMaxCost(Number(e.target.value))} />
                </div>
                <div>
                  <label htmlFor="fc-replay" className="meta-text">G10 Replay Count</label>
                  <input id="fc-replay" type="number" min={1} max={10} className="input mono" value={replayRuns} onChange={(e) => setReplayRuns(Number(e.target.value))} />
                </div>
              </div>
            ) : null}

            {error ? <div className="error-banner">{error}</div> : null}

            <button type="submit" className="btn btn-primary" disabled={submitting || readyRepos.length === 0}>
              {submitting ? 'Launching run...' : 'Launch Factory Run'}
            </button>
          </form>
        </div>

        <PolicyPreview policy={policies[0] || null} />
      </div>
    </div>
  );
}

export function LiveFactoryScreen({
  client,
  runId,
  runs,
  onSelectRun,
  onInspectTask,
  onRunFinished,
}: {
  client: ForgeBenchApiClient;
  runId: string;
  runs: RunSummary[];
  onSelectRun: (id: string) => void;
  onInspectTask: (taskId: string, version: number) => void;
  onRunFinished?: () => void | Promise<void>;
}) {
  const activeRunId = runId || runs[0]?.id || '';
  const [run, setRun] = useState<RunSummary | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [error, setError] = useState('');
  const lastSeqRef = useRef(0);

  useEffect(() => {
    if (!activeRunId) {
      setRun(null);
      setEvents([]);
      return;
    }
    lastSeqRef.current = 0;
    setEvents([]);
    let active = true;
    let notifiedTerminal = false;

    async function poll() {
      try {
        const [r, ev] = await Promise.all([
          client.getRun(activeRunId),
          client.getRunEvents(activeRunId, lastSeqRef.current),
        ]);
        if (!active) return;
        setRun(r);
        if (
          !notifiedTerminal &&
          (r.state === 'COMPLETED' || r.state === 'FAILED' || r.state === 'CANCELLED' || r.state === 'PARTIAL')
        ) {
          notifiedTerminal = true;
          onRunFinished?.();
        }
        if (ev.items.length > 0) {
          lastSeqRef.current = ev.items[ev.items.length - 1].seq;
          setEvents((prev) => [...prev, ...ev.items]);
        }
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : 'Unable to load run');
      }
    }

    void poll();
    const timer = window.setInterval(() => {
      void poll();
    }, 1500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [client, activeRunId, onRunFinished]);

  async function handleCancel() {
    if (!activeRunId) return;
    try {
      await client.cancelRun(activeRunId);
      const updated = await client.getRun(activeRunId);
      setRun(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cancel failed');
    }
  }

  const latestStage = events.length > 0 ? events[events.length - 1].stage : 'queued';

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Live Factory</h1>
          <div className="meta-text">Persistent run progress, event sequence resume, and explicit rejection counts.</div>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <select
            className="select mono"
            aria-label="Select run"
            style={{ width: 240 }}
            value={activeRunId}
            onChange={(e) => onSelectRun(e.target.value)}
          >
            {runs.length === 0 ? <option value="">No runs yet</option> : null}
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.id.slice(0, 8)} ({r.state})
              </option>
            ))}
          </select>
          {run && (run.state === 'QUEUED' || run.state === 'RUNNING') ? (
            <button type="button" className="btn" onClick={handleCancel}>
              Cancel Run
            </button>
          ) : null}
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      {run ? (
        <>
          <div className="grid-4" style={{ marginBottom: 16 }}>
            <MetricValue label="Attempted" value={run.counts.attempted} sublabel={`Run state: ${run.state}`} />
            <MetricValue label="Certified" value={run.counts.certified} sublabel="All mandatory gates passed" />
            <MetricValue label="Rejected / Quarantined" value={`${run.counts.rejected} / ${run.counts.quarantined}`} sublabel="Retained in denominator" />
            <MetricValue label="Infrastructure Errors" value={run.counts.infra_error} sublabel={`Tokens used: ${run.usage.used_tokens ?? 0}`} />
          </div>

          <div className="panel">
            <RunStage currentStage={latestStage} state={run.state} />
          </div>

          <div className="panel">
            <strong>Generated Tasks ({run.tasks?.length || 0})</strong>
            <DataTable
              caption="Factory run tasks"
              rows={run.tasks || []}
              emptyMessage="Waiting for first task proposal..."
              getRowKey={(t) => `${t.task_id}-${t.version}`}
              columns={[
                {
                  key: 'family',
                  header: 'Family',
                  render: (t) => (
                    <button type="button" className="btn btn-sm mono" onClick={() => onInspectTask(t.task_id, t.version)}>
                      {t.family_id}
                    </button>
                  ),
                },
                { key: 'cat', header: 'Category', render: (t) => <span className="mono">{t.category}</span> },
                { key: 'state', header: 'State', render: (t) => <StatusLabel status={t.state} /> },
                { key: 'arena', header: 'Arena Rounds', render: (t) => <span className="mono">{t.repair_rounds}</span> },
                { key: 'comp', header: 'Comparator Tokens', render: (t) => <span className="mono">{t.comparator_tokens ?? 'N/A'}</span> },
              ]}
            />
          </div>

          <div className="panel">
            <strong>Execution Event Stream (seq resume enabled)</strong>
            <div style={{ marginTop: 8 }}>
              <LogViewer events={events} />
            </div>
          </div>
        </>
      ) : (
        <div className="panel meta-text">No factory run selected yet. Create a run in Factory Configuration.</div>
      )}
    </div>
  );
}
