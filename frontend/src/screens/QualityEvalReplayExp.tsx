import React, { useEffect, useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type {
  CandidateEvaluationDetail,
  CandidateEvaluationSummary,
  ExperimentDetail,
  ExperimentSummary,
  QualityReport,
  ReplayReport,
  TaskSummary,
} from '../api/types';
import { DataTable, MetricValue, StatusLabel } from '../components/CorePrimitives';
import { FindingPanel } from '../components/InspectionComponents';

function RatioBar({ ratio, comparator }: { ratio: number | null; comparator: number | null }) {
  if (ratio === null || comparator === null) {
    return <div className="meta-text">Minimality ratio: Not Applicable (no positive reference comparator)</div>;
  }
  const pct = Math.min(100, (ratio / 3.0) * 100);
  const color =
    ratio <= 1.5
      ? 'var(--fb-navy)'
      : ratio <= 2.0
        ? 'var(--fb-navy-light)'
        : 'var(--fb-orange)';
  return (
    <div>
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', gap: 8, fontSize: 15 }}>
        <span className="mono">
          Semantic edit ratio: <strong>{ratio.toFixed(2)}x</strong> (comparator B = {comparator} tokens)
        </span>
        <span className="meta-text">Policy thresholds: 1.5x advisory, 2.0x review (not absolute quality)</span>
      </div>
      <div className="ratio-bar-track" role="img" aria-label={`Minimality ratio ${ratio.toFixed(2)}x`}>
        <div className="ratio-bar-fill" style={{ width: `${pct}%`, background: color }} />
        <div className="ratio-marker" style={{ left: `${(1.0 / 3.0) * 100}%` }} title="Reference comparator 1.0x" />
        <div className="ratio-marker" style={{ left: `${(1.5 / 3.0) * 100}%` }} title="Policy advisory 1.5x" />
        <div className="ratio-marker" style={{ left: `${(2.0 / 3.0) * 100}%` }} title="Policy review 2.0x" />
      </div>
      <div className="meta-text mono" style={{ display: 'flex', justifyContent: 'space-between' }}>
        <span>0.0x</span>
        <span>1.0x Ref</span>
        <span>1.5x Adv</span>
        <span>2.0x Rev</span>
        <span>3.0x+</span>
      </div>
    </div>
  );
}

export function QualityInspectorScreen({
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
  const activeTaskId = taskId || tasks[0]?.task_id || '';
  const activeVersion = version || 1;
  const [evals, setEvals] = useState<CandidateEvaluationSummary[]>([]);
  const [selectedEvalId, setSelectedEvalId] = useState('');
  const [evalDetail, setEvalDetail] = useState<CandidateEvaluationDetail | null>(null);
  const [refQuality, setRefQuality] = useState<QualityReport | null>(null);
  const [showRaw, setShowRaw] = useState(false);

  useEffect(() => {
    if (!activeTaskId) return;
    client.listEvaluations(activeTaskId, activeVersion).then((res) => {
      setEvals(res.items);
      if (res.items.length > 0) {
        setSelectedEvalId(res.items[0].id);
      } else {
        setSelectedEvalId('');
        setEvalDetail(null);
      }
    }).catch(() => setEvals([]));

    client.getTaskVersion(activeTaskId, activeVersion).then((d) => {
      setRefQuality(d.quality_ref_a || null);
    }).catch(() => setRefQuality(null));
  }, [client, activeTaskId, activeVersion]);

  useEffect(() => {
    if (!selectedEvalId) return;
    client.getEvaluation(selectedEvalId).then(setEvalDetail).catch(() => setEvalDetail(null));
  }, [client, selectedEvalId]);

  const activeReport: QualityReport | null = evalDetail?.quality_report || refQuality;

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Quality Inspector</h1>
          <div className="meta-text">
            Correctness is non-compensatory. Semantic edit ratios, raw churn, applicability masks, and evidence findings.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <select className="select mono" style={{ width: 220 }} value={activeTaskId} onChange={(e) => onSelectTask(e.target.value, 1)}>
            {tasks.map((t) => (
              <option key={t.task_id} value={t.task_id}>{t.family_id}</option>
            ))}
          </select>
          {evals.length > 0 ? (
            <select className="select mono" style={{ width: 200 }} value={selectedEvalId} onChange={(e) => setSelectedEvalId(e.target.value)}>
              {evals.map((ev) => (
                <option key={ev.id} value={ev.id}>{ev.candidate_label} ({ev.functional_status})</option>
              ))}
            </select>
          ) : null}
        </div>
      </div>

      {evalDetail ? (
        <div className="panel">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12 }}>
              <strong>1. Functional Status (Prerequisite):</strong>
              <StatusLabel status={evalDetail.evaluation.functional_status} />
              {evalDetail.evaluation.visible_only_pass ? (
                <StatusLabel status="VISIBLE_ONLY_PASS" />
              ) : null}
              <span className="meta-text">
                {evalDetail.evaluation.visible_only_pass
                  ? 'Passed visible tests only (failed hidden holdout); excluded from ranking'
                  : evalDetail.evaluation.rankable
                    ? 'Eligible for ranking'
                    : 'Excluded from ranking'}
              </span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <strong>2. Quality Status (Separate):</strong>
              <StatusLabel status={evalDetail.evaluation.quality_status} />
              <span className="mono">
                Composite: {evalDetail.evaluation.composite_score ?? 'N/A'} (applicable weight sum: {activeReport?.applicable_weight_sum ?? 0})
              </span>
            </div>
          </div>
        </div>
      ) : null}

      {activeReport ? (
        <>
          <div className="panel">
            <RatioBar
              ratio={activeReport.minimality.ratio_to_comparator}
              comparator={activeReport.minimality.reference_comparator}
            />
            <div className="grid-4" style={{ marginTop: 12 }}>
              <MetricValue label="Production Semantic Edits" value={activeReport.minimality.production_semantic_edits} sublabel="python_token_diff_v1" />
              <MetricValue label="Raw Line Churn (+ / -)" value={`+${activeReport.minimality.raw_added_lines} / -${activeReport.minimality.raw_deleted_lines}`} sublabel={`Total ${activeReport.minimality.raw_churn_lines} lines`} />
              <MetricValue label="Composite Score" value={activeReport.composite_score} sublabel={`Weight sum: ${activeReport.applicable_weight_sum}`} />
              <MetricValue label="Inherited Unchanged" value={activeReport.unchanged_inherited_count} sublabel={`Introduced: ${activeReport.introduced_findings_count}`} />
            </div>
          </div>

          <div className="panel">
            <div className="section-header" style={{ marginBottom: 8 }}>
              <strong>Score Components & Applicability Mask</strong>
              <button type="button" className="btn btn-sm" onClick={() => setShowRaw((s) => !s)}>
                {showRaw ? 'Hide raw metrics JSON' : 'Expand raw metrics JSON'}
              </button>
            </div>
            <DataTable
              caption="Quality score components"
              rows={activeReport.components}
              getRowKey={(c) => c.name}
              columns={[
                { key: 'n', header: 'Component', render: (c) => <span className="mono">{c.name}</span> },
                { key: 'w', header: 'Weight', render: (c) => <span className="mono">{c.weight}</span> },
                { key: 'st', header: 'Applicability', render: (c) => <StatusLabel status={c.status} /> },
                { key: 'v', header: 'Normalized (0..1)', render: (c) => <span className="mono">{c.value ?? 'N/A'}</span> },
                { key: 'r', header: 'Reason', render: (c) => <span className="meta-text">{c.reason || '-'}</span> },
              ]}
            />
            {showRaw ? (
              <pre className="diff-box mono" style={{ padding: 10, marginTop: 10, maxHeight: 240 }}>
                {JSON.stringify(activeReport, null, 2)}
              </pre>
            ) : null}
          </div>

          <div className="panel">
            <strong>Findings ({activeReport.findings.length})</strong>
            <div style={{ marginTop: 8 }}>
              <FindingPanel findings={activeReport.findings} />
            </div>
          </div>
        </>
      ) : (
        <div className="panel meta-text">No quality report available for this task yet.</div>
      )}
    </div>
  );
}

export function EvaluationLabScreen({
  client,
  tasks,
  onInspectQuality,
}: {
  client: ForgeBenchApiClient;
  tasks: TaskSummary[];
  onInspectQuality: (taskId: string, version: number) => void;
}) {
  const certified = tasks.filter((t) => t.state === 'CERTIFIED');
  const [taskId, setTaskId] = useState(certified[0]?.task_id || '');
  const [label, setLabel] = useState('candidate-v1');
  const [patchText, setPatchText] = useState('');
  const [includeReduction, setIncludeReduction] = useState(false);
  const [evals, setEvals] = useState<CandidateEvaluationSummary[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!taskId && certified.length > 0) setTaskId(certified[0].task_id);
  }, [taskId, certified]);

  useEffect(() => {
    if (!taskId) return;
    client.listEvaluations(taskId, 1).then((r) => setEvals(r.items)).catch(() => setEvals([]));
  }, [client, taskId]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!taskId || !patchText.trim()) return;
    setSubmitting(true);
    setError('');
    try {
      await client.evaluateCandidate(taskId, 1, {
        candidate_label: label.trim() || 'candidate',
        patch_text: patchText,
        include_reduction: includeReduction,
        run_performance: false,
      });
      const updated = await client.listEvaluations(taskId, 1);
      setEvals(updated.items);
      setPatchText('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Evaluation failed');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Evaluation Lab</h1>
          <div className="meta-text">
            Submit immutable unified diffs against certified tasks. Invalid or failing patches are never ranked.
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="panel">
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <select className="select mono" aria-label="Target certified task" value={taskId} onChange={(e) => setTaskId(e.target.value)}>
              {certified.length === 0 ? <option value="">No certified tasks</option> : null}
              {certified.map((t) => (
                <option key={t.task_id} value={t.task_id}>{t.family_id} v{t.version}</option>
              ))}
            </select>
            <input className="input" aria-label="Candidate label" placeholder="Candidate identifier" value={label} onChange={(e) => setLabel(e.target.value)} />
            <textarea
              className="textarea"
              aria-label="Unified diff patch"
              placeholder="Paste unified diff (diff --git a/... b/...)"
              value={patchText}
              onChange={(e) => setPatchText(e.target.value)}
            />
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 15 }}>
              <input type="checkbox" checked={includeReduction} onChange={(e) => setIncludeReduction(e.target.checked)} />
              <span>Compute hypothetical reduction suggestions (operator view only; never alters patch)</span>
            </label>
            {error ? <div className="error-banner">{error}</div> : null}
            <button type="submit" className="btn btn-primary" disabled={submitting || !taskId}>
              {submitting ? 'Evaluating...' : 'Evaluate Patch'}
            </button>
          </form>
        </div>

        <div className="panel">
          <div className="section-header" style={{ marginBottom: 8 }}>
            <strong>Same-Task Candidate Comparison</strong>
            {taskId ? (
              <button type="button" className="btn btn-sm" onClick={() => onInspectQuality(taskId, 1)}>
                Inspect Quality Details
              </button>
            ) : null}
          </div>
          <DataTable
            caption="Candidate evaluations"
            rows={evals}
            emptyMessage="No candidate patches evaluated for this task yet."
            getRowKey={(ev) => ev.id}
            columns={[
              { key: 'lbl', header: 'Candidate', render: (ev) => <span className="mono">{ev.candidate_label}</span> },
              {
                key: 'fn',
                header: 'Functional',
                render: (ev) => (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                    <StatusLabel status={ev.functional_status} />
                    {ev.visible_only_pass ? (
                      <span className="status-pill status-warn" title="Passed visible tests but failed hidden holdout">
                        Visible-only
                      </span>
                    ) : null}
                  </div>
                ),
              },
              { key: 'ql', header: 'Quality', render: (ev) => <StatusLabel status={ev.quality_status} /> },
              { key: 'sc', header: 'Score', render: (ev) => <span className="mono">{ev.rankable && ev.composite_score !== null ? ev.composite_score : 'Unranked'}</span> },
            ]}
          />
        </div>
      </div>
    </div>
  );
}

export function ReplayInspectorScreen({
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
  const certified = tasks.filter((t) => t.state === 'CERTIFIED');
  const activeTaskId = taskId || certified[0]?.task_id || '';
  const activeVersion = version || 1;
  const [runs, setRuns] = useState(5);
  const [running, setRunning] = useState(false);
  const [report, setReport] = useState<ReplayReport | null>(null);
  const [error, setError] = useState('');

  async function runReplay() {
    if (!activeTaskId) return;
    setRunning(true);
    setError('');
    try {
      const res = await client.replayTask(activeTaskId, activeVersion, runs);
      setReport(res.replay);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Replay failed');
    } finally {
      setRunning(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Replay Inspector</h1>
          <div className="meta-text">
            Offline frozen artifact replay without model calls. Verifies SHA-256 hashes before executing.
          </div>
        </div>
      </div>

      <div className="panel" style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
        <select className="select mono" style={{ width: 260 }} value={activeTaskId} onChange={(e) => onSelectTask(e.target.value, 1)}>
          {certified.length === 0 ? <option value="">No certified tasks</option> : null}
          {certified.map((t) => (
            <option key={t.task_id} value={t.task_id}>{t.family_id} v{t.version}</option>
          ))}
        </select>
        <input type="number" min={1} max={10} className="input mono" style={{ width: 90 }} value={runs} onChange={(e) => setRuns(Number(e.target.value))} />
        <button type="button" className="btn btn-primary" disabled={running || !activeTaskId} onClick={() => void runReplay()}>
          {running ? 'Replaying offline...' : `Run ${runs} Clean Replays`}
        </button>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      {report ? (
        <div className="panel">
          <div className="grid-4" style={{ marginBottom: 14 }}>
            <MetricValue label="Manifest Integrity" value={report.manifest_verified ? 'VERIFIED' : 'TAMPERED'} />
            <MetricValue label="Normalized Match" value={report.normalized_match ? 'EXACT MATCH' : 'DIVERGENT'} />
            <MetricValue label="Assurance Mode" value={report.assurance_label} />
            <MetricValue
              label="Timing Min / Med / Max (s)"
              value={report.timing_median_seconds !== null ? `${report.timing_min_seconds} / ${report.timing_median_seconds} / ${report.timing_max_seconds}` : 'N/A'}
            />
          </div>

          {report.manifest_errors.length > 0 ? (
            <div className="error-banner">{report.manifest_errors.join('; ')}</div>
          ) : null}

          <DataTable
            caption="Replay run matrix"
            rows={report.runs}
            getRowKey={(r) => String(r.run_index)}
            columns={[
              { key: 'i', header: 'Run #', render: (r) => <span className="mono">{r.run_index}</span> },
              { key: 'h', header: 'Canonical Outcome Hash', render: (r) => <span className="mono">{r.canonical_outcome_hash.slice(0, 20)}</span> },
              { key: 'd', header: 'Wall Time (s)', render: (r) => <span className="mono">{r.duration_seconds}</span> },
            ]}
          />
        </div>
      ) : (
        <div className="panel meta-text">Select a certified task and execute an offline replay to inspect repeatability.</div>
      )}
    </div>
  );
}

export function ExperimentLabScreen({ client }: { client: ForgeBenchApiClient }) {
  const [list, setList] = useState<ExperimentSummary[]>([]);
  const [selected, setSelected] = useState<ExperimentDetail | null>(null);
  const [kind, setKind] = useState<'E1' | 'E2' | 'E3' | 'E4' | 'E5'>('E2');
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');

  async function loadList() {
    try {
      const res = await client.listExperiments();
      setList(res.items);
      if (res.items.length > 0 && !selected) {
        const det = await client.getExperiment(res.items[0].id);
        setSelected(det);
      }
    } catch {
      setList([]);
    }
  }

  useEffect(() => {
    void loadList();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client]);

  async function handleRun() {
    setRunning(true);
    setError('');
    try {
      const res = await client.runExperiment({
        name: `Pilot ${kind}`,
        kind,
        tasks_per_repo: kind === 'E1' || kind === 'E3' ? 4 : 10,
        replay_runs: 3,
        bundles_to_replay: 2,
      });
      setSelected(res);
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Experiment failed');
    } finally {
      setRunning(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Experiment Lab (E1-E5)</h1>
          <div className="meta-text">
            Measured preregistered experiments only. Empty states report no evidence yet, never simulated data.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <select className="select mono" style={{ width: 120 }} value={kind} onChange={(e) => setKind(e.target.value as 'E1' | 'E2' | 'E3' | 'E4' | 'E5')}>
            <option value="E1">E1 Factory</option>
            <option value="E2">E2 Quality</option>
            <option value="E3">E3 Ablations</option>
            <option value="E4">E4 Agents</option>
            <option value="E5">E5 Replay</option>
          </select>
          <button type="button" className="btn btn-primary" disabled={running} onClick={() => void handleRun()}>
            {running ? 'Running experiment...' : `Run ${kind}`}
          </button>
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      <div className="grid-2">
        <div className="panel">
          <strong>Recorded Experiment Runs ({list.length})</strong>
          <DataTable
            caption="Recorded experiments"
            rows={list}
            emptyMessage="No evidence yet. Run E1-E5 via CLI or button above."
            getRowKey={(x) => x.id}
            columns={[
              {
                key: 'k',
                header: 'Kind',
                render: (x) => (
                  <button
                    type="button"
                    className="btn btn-sm mono"
                    onClick={() => {
                      void client.getExperiment(x.id).then(setSelected);
                    }}
                  >
                    {x.kind}: {x.name}
                  </button>
                ),
              },
              { key: 'st', header: 'Status', render: (x) => <StatusLabel status={x.status} /> },
              { key: 'at', header: 'Timestamp', render: (x) => <span className="meta-text mono">{x.created_at}</span> },
            ]}
          />
        </div>

        <div className="panel">
          <strong>Observed Measured Results</strong>
          {selected ? (
            <div style={{ marginTop: 8 }}>
              <div className="fb-meta-strip mono" style={{ marginBottom: 10 }}>
                <span>{selected.kind}</span>
                <span>policy {selected.policy_id}</span>
                <span>mode {selected.model_mode}</span>
                <span>wall {selected.wall_seconds}s</span>
              </div>
              <pre className="diff-box mono" style={{ padding: 10, maxHeight: 360 }}>
                {JSON.stringify(selected.results, null, 2)}
              </pre>
              {selected.caveats.length > 0 ? (
                <div className="meta-text" style={{ marginTop: 8 }}>
                  <strong>Caveats:</strong> {selected.caveats.join(' ')}
                </div>
              ) : null}
            </div>
          ) : (
            <div className="meta-text" style={{ marginTop: 8 }}>No evidence yet.</div>
          )}
        </div>
      </div>
    </div>
  );
}
