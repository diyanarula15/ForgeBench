import { useEffect, useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type { GateOutcome, TaskSummary, TaskVersionDetail } from '../api/types';
import {
  DataTable,
  DiffViewer,
  EvidenceLink,
  MetricValue,
  StatusLabel,
} from '../components/CorePrimitives';
import {
  FindingPanel,
  MutantSummaryBar,
  RequirementMatrix,
} from '../components/InspectionComponents';

export function TaskInspectorScreen({
  client,
  taskId,
  version,
  tasks,
  onSelectTask,
  onOpenArena,
  onOpenQuality,
  onOpenReplay,
}: {
  client: ForgeBenchApiClient;
  taskId: string;
  version: number;
  tasks: TaskSummary[];
  onSelectTask: (taskId: string, version: number) => void;
  onOpenArena: () => void;
  onOpenQuality: () => void;
  onOpenReplay: () => void;
}) {
  const activeTaskId = taskId || tasks[0]?.task_id || '';
  const activeVersion = version || tasks[0]?.version || 1;
  const [detail, setDetail] = useState<TaskVersionDetail | null>(null);
  const [tab, setTab] = useState<string>('statement');
  const [error, setError] = useState('');
  const [exportMsg, setExportMsg] = useState('');

  async function reload() {
    if (!activeTaskId) return;
    setError('');
    try {
      const d = await client.getTaskVersion(activeTaskId, activeVersion);
      setDetail(d);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load task');
    }
  }

  useEffect(() => {
    void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, activeTaskId, activeVersion]);

  async function handleExport(view: 'public' | 'operator') {
    if (!activeTaskId) return;
    setExportMsg('');
    setError('');
    try {
      const blob = await client.downloadTaskExport(activeTaskId, activeVersion, view);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `forgebench-${activeTaskId.slice(0, 8)}-v${activeVersion}-${view}.zip`;
      a.click();
      URL.revokeObjectURL(url);
      setExportMsg(`Exported ${view} bundle (${blob.size} bytes).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Export failed');
    }
  }

  const gates = (detail?.task.summary?.gates as GateOutcome[] | undefined) || [];

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Task Inspector</h1>
          <div className="meta-text">
            Versioned contract, requirement traceability, gates G01-G12, and scope-separated exports.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <select
            className="select mono"
            aria-label="Select task"
            style={{ width: 260 }}
            value={activeTaskId}
            onChange={(e) => {
              const found = tasks.find((t) => t.task_id === e.target.value);
              onSelectTask(e.target.value, found?.version || 1);
            }}
          >
            {tasks.length === 0 ? <option value="">No tasks yet</option> : null}
            {tasks.map((t) => (
              <option key={`${t.task_id}-${t.version}`} value={t.task_id}>
                {t.family_id} v{t.version} [{t.state}]
              </option>
            ))}
          </select>
          <button type="button" className="btn btn-sm btn-primary" disabled={!activeTaskId} onClick={() => handleExport('public')}>
            Export Public Zip
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={!activeTaskId || detail?.scope !== 'operator'}
            title={detail?.scope !== 'operator' ? 'Operator token required' : 'Export operator bundle'}
            onClick={() => handleExport('operator')}
          >
            Export Operator Zip
          </button>
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}
      {exportMsg ? <div className="panel meta-text">{exportMsg}</div> : null}

      {detail ? (
        <>
          <div className="panel">
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', justifyContent: 'space-between' }}>
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <strong style={{ fontSize: 16 }}>{detail.task.objective}</strong>
                  <StatusLabel status={detail.task.state} />
                </div>
                <div className="meta-text mono" style={{ marginTop: 4 }}>
                  {detail.task.family_id} | v{detail.task.version} | {detail.task.category} | est. {detail.task.difficulty_estimate} | scope: {detail.scope} | assurance: {detail.task.assurance_level}
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <button type="button" className="btn btn-sm" onClick={onOpenArena}>Open Arena</button>
                <button type="button" className="btn btn-sm" onClick={onOpenQuality}>Open Quality</button>
                <button type="button" className="btn btn-sm" onClick={onOpenReplay}>Open Replay</button>
              </div>
            </div>
          </div>

          <div className="tabs" role="tablist">
            {[
              ['statement', 'Statement & Contract'],
              ['gates', `Gates (${gates.length})`],
              ['references', 'References A / B'],
              ['tests', 'Tests & Matrix'],
              ['mutants', 'Mutation'],
              ['quality', 'Quality Findings'],
            ].map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={tab === key}
                className={`btn btn-sm ${tab === key ? 'btn-primary' : ''}`}
                onClick={() => setTab(key)}
              >
                {label}
              </button>
            ))}
          </div>

          {tab === 'statement' ? (
            <div className="grid-2">
              <div className="panel">
                <strong>Compiled Public Statement</strong>
                <pre className="diff-box mono" style={{ padding: 12, whiteSpace: 'pre-wrap', marginTop: 8 }}>
                  {detail.statement || 'Unavailable'}
                </pre>
              </div>
              <div className="panel">
                <strong>Artifact Hashes ({detail.scope} view)</strong>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 8 }}>
                  {Object.entries(detail.artifact_hashes).map(([role, sha]) => (
                    <EvidenceLink key={role} sha256={sha} label={`${role}: ${sha.slice(0, 8)}`} client={client} />
                  ))}
                </div>
              </div>
            </div>
          ) : null}

          {tab === 'gates' ? (
            <div className="panel">
              <DataTable
                caption="Certification gates G01 to G12"
                rows={gates}
                getRowKey={(g) => g.gate_id}
                columns={[
                  { key: 'id', header: 'Gate', render: (g) => <span className="mono">{g.gate_id} {g.name}</span> },
                  { key: 'status', header: 'Status', render: (g) => <StatusLabel status={g.status} /> },
                  { key: 'sum', header: 'Summary', render: (g) => g.summary },
                  {
                    key: 'ev',
                    header: 'Evidence',
                    render: (g) => (
                      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                        {g.evidence_hashes.slice(0, 2).map((h) => (
                          <EvidenceLink key={h} sha256={h} client={client} />
                        ))}
                      </div>
                    ),
                  },
                ]}
              />
            </div>
          ) : null}

          {tab === 'references' ? (
            detail.scope === 'operator' ? (
              <div className="grid-2">
                <div className="panel">
                  <DiffViewer title="Reference A Patch" diffText={detail.reference_a_patch || ''} />
                </div>
                <div className="panel">
                  <DiffViewer title="Reference B Patch" diffText={detail.reference_b_patch || ''} />
                </div>
              </div>
            ) : (
              <div className="panel meta-text">
                Reference patches are hidden in public scope. Provide an operator token in the top bar to inspect references.
              </div>
            )
          ) : null}

          {tab === 'tests' ? (
            <div className="panel">
              <RequirementMatrix detail={detail} />
              <div style={{ marginTop: 14 }}>
                <DiffViewer title="Visible Acceptance Tests" diffText={detail.visible_tests || ''} />
              </div>
              {detail.scope === 'operator' && detail.holdout_tests ? (
                <DiffViewer title="Frozen Holdout Suite (Operator Only)" diffText={detail.holdout_tests} />
              ) : null}
            </div>
          ) : null}

          {tab === 'mutants' ? (
            detail.scope === 'operator' && detail.mutants ? (
              <div className="panel">
                <MutantSummaryBar mutants={detail.mutants} />
                <DataTable
                  caption="Mutant outcomes"
                  rows={detail.mutants}
                  getRowKey={(m) => m.id}
                  columns={[
                    { key: 'op', header: 'Operator', render: (m) => <span className="mono">{m.operator_name} ({m.operator_kind})</span> },
                    { key: 'req', header: 'Req', render: (m) => <span className="mono">{m.requirement_id}{m.critical ? ' *' : ''}</span> },
                    { key: 'st', header: 'Status', render: (m) => <StatusLabel status={m.status} /> },
                    { key: 'desc', header: 'Witness / Description', render: (m) => <div>{m.description}<div className="meta-text">{m.witness_summary}</div></div> },
                  ]}
                />
              </div>
            ) : (
              <div className="panel meta-text">Mutation reports require operator scope.</div>
            )
          ) : null}

          {tab === 'quality' ? (
            <div className="panel">
              <FindingPanel
                findings={detail.findings || []}
                canWaive={detail.scope === 'operator'}
                taskId={detail.task.task_id}
                taskVersion={detail.task.version}
                client={client}
                onWaived={() => void reload()}
              />
            </div>
          ) : null}
        </>
      ) : (
        <div className="panel meta-text">No task selected yet.</div>
      )}
    </div>
  );
}

export function ArenaScreen({
  client,
  taskId,
  version,
  tasks,
  onSelectTask,
}: {
  client: ForgeBenchApiClient;
  taskId: string;
  version: number;
  tasks: TaskSummary[];
  onSelectTask: (taskId: string, version: number) => void;
}) {
  const activeTaskId = taskId || tasks.find((t) => t.repair_rounds > 0)?.task_id || tasks[0]?.task_id || '';
  const activeVersion = version || 1;
  const [detail, setDetail] = useState<TaskVersionDetail | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!activeTaskId) return;
    client
      .getTaskVersion(activeTaskId, activeVersion)
      .then(setDetail)
      .catch((e) => setError(e instanceof Error ? e.message : 'Unable to load Arena'));
  }, [client, activeTaskId, activeVersion]);

  const arenaHistory = (detail?.task.summary?.arena_history as Array<{
    round: number;
    operator_name: string;
    requirement_id: string;
    witness: string;
    before_mutation_summary?: { killed: number; eligible: number; mutation_score: number | null };
    after_mutation_summary?: { killed: number; eligible: number; mutation_score: number | null };
    added_test_diff: string;
  }> | undefined) || [];

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Counterexample Arena</h1>
          <div className="meta-text">
            Surviving mutants, violating witnesses, targeted visible test additions, and before/after kill rates.
          </div>
        </div>
        <select
          className="select mono"
          aria-label="Select task for Arena"
          style={{ width: 280 }}
          value={activeTaskId}
          onChange={(e) => onSelectTask(e.target.value, 1)}
        >
          {tasks.map((t) => (
            <option key={t.task_id} value={t.task_id}>
              {t.family_id} (repairs: {t.repair_rounds})
            </option>
          ))}
        </select>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      {detail?.scope !== 'operator' ? (
        <div className="panel meta-text">
          Counterexample Arena mutant patches and repair history require operator access token.
        </div>
      ) : arenaHistory.length === 0 ? (
        <div className="panel meta-text">
          No Arena repair rounds were triggered for this task (initial visible suite already met mutation gate or mutation was disabled).
        </div>
      ) : (
        arenaHistory.map((round) => (
          <div key={round.round} className="panel">
            <div className="section-header" style={{ marginBottom: 12 }}>
              <strong>Arena Round #{round.round}: {round.operator_name} ({round.requirement_id})</strong>
              <StatusLabel status="KILLED" />
            </div>
            <div className="grid-3">
              <div>
                <strong className="meta-text">Defective Mutant & Requirement</strong>
                <div className="mono" style={{ marginTop: 6 }}>{round.operator_name}</div>
                <div className="meta-text">Target requirement: {round.requirement_id}</div>
              </div>
              <div>
                <strong className="meta-text">Violating Witness</strong>
                <div style={{ marginTop: 6 }}>{round.witness}</div>
              </div>
              <div>
                <strong className="meta-text">Before vs After Kill Score</strong>
                <div className="mono" style={{ marginTop: 6 }}>
                  Before: {round.before_mutation_summary?.killed ?? 0}/{round.before_mutation_summary?.eligible ?? 0} ({round.before_mutation_summary?.mutation_score ?? 'N/A'})
                </div>
                <div className="mono" style={{ color: 'var(--status-pass)' }}>
                  After: {round.after_mutation_summary?.killed ?? 0}/{round.after_mutation_summary?.eligible ?? 0} ({round.after_mutation_summary?.mutation_score ?? 'N/A'})
                </div>
              </div>
            </div>
            <div style={{ marginTop: 12 }}>
              <DiffViewer title="Added Behavioral Assertion Diff" diffText={round.added_test_diff} />
            </div>
          </div>
        ))
      )}
    </div>
  );
}

export function LibraryScreen({
  client,
  tasks,
  onInspectTask,
}: {
  client: ForgeBenchApiClient;
  tasks: TaskSummary[];
  onInspectTask: (taskId: string, version: number) => void;
}) {
  const [stateFilter, setStateFilter] = useState('ALL');
  const [catFilter, setCatFilter] = useState('ALL');
  const [exportNote, setExportNote] = useState('');

  const filtered = tasks.filter((t) => {
    if (stateFilter !== 'ALL' && t.state !== stateFilter) return false;
    if (catFilter !== 'ALL' && t.category !== catFilter) return false;
    return true;
  });

  async function handleDatasetExport(fmt: 'jsonl' | 'csv') {
    const content = await client.downloadDataset(fmt, 'public');
    const blob = new Blob([content], { type: fmt === 'jsonl' ? 'application/x-ndjson' : 'text/csv' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `forgebench-public-tasks.${fmt}`;
    a.click();
    URL.revokeObjectURL(url);
    setExportNote(`Exported public ${fmt.toUpperCase()} dataset (${filtered.length} filtered tasks visible).`);
  }

  const certifiedCount = tasks.filter((t) => t.state === 'CERTIFIED').length;
  const quarantinedCount = tasks.filter((t) => t.state === 'QUARANTINED').length;
  const rejectedCount = tasks.filter((t) => t.state === 'REJECTED').length;

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Benchmark Library</h1>
          <div className="meta-text">Filter certified, quarantined, and rejected task versions; export public datasets.</div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="btn btn-sm" onClick={() => void handleDatasetExport('jsonl')}>
            Export Public JSONL
          </button>
          <button type="button" className="btn btn-sm" onClick={() => void handleDatasetExport('csv')}>
            Export Public CSV
          </button>
        </div>
      </div>

      <div className="grid-4" style={{ marginBottom: 14 }}>
        <MetricValue label="Total Tasks" value={tasks.length} />
        <MetricValue label="Certified" value={certifiedCount} />
        <MetricValue label="Quarantined" value={quarantinedCount} />
        <MetricValue label="Rejected" value={rejectedCount} />
      </div>

      {exportNote ? <div className="panel meta-text">{exportNote}</div> : null}

      <div className="panel">
        <div style={{ display: 'flex', gap: 10, marginBottom: 12, flexWrap: 'wrap' }}>
          <select className="select" style={{ width: 180 }} value={stateFilter} onChange={(e) => setStateFilter(e.target.value)}>
            <option value="ALL">All states</option>
            <option value="CERTIFIED">CERTIFIED</option>
            <option value="QUARANTINED">QUARANTINED</option>
            <option value="REJECTED">REJECTED</option>
          </select>
          <select className="select" style={{ width: 180 }} value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
            <option value="ALL">All categories</option>
            <option value="feature">feature</option>
            <option value="input_validation">input_validation</option>
            <option value="bug_repair">bug_repair</option>
            <option value="api_evolution">api_evolution</option>
            <option value="persistence">persistence</option>
          </select>
        </div>

        <DataTable
          caption="Benchmark task library"
          rows={filtered}
          emptyMessage="No tasks match current filters."
          getRowKey={(t) => `${t.task_id}-${t.version}`}
          columns={[
            {
              key: 'fam',
              header: 'Family',
              render: (t) => (
                <button type="button" className="btn btn-sm mono" onClick={() => onInspectTask(t.task_id, t.version)}>
                  {t.family_id} v{t.version}
                </button>
              ),
            },
            { key: 'cat', header: 'Category', render: (t) => <span className="mono">{t.category}</span> },
            { key: 'diff', header: 'Est. Difficulty', render: (t) => t.difficulty_estimate },
            { key: 'state', header: 'State', render: (t) => <StatusLabel status={t.state} /> },
            { key: 'comp', header: 'Comparator B', render: (t) => <span className="mono">{t.comparator_tokens ?? 'N/A'}</span> },
            { key: 'pol', header: 'Policy', render: (t) => <span className="mono">{t.policy_id}</span> },
          ]}
        />
      </div>
    </div>
  );
}
