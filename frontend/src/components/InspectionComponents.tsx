import { useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type {
  MutantRecord,
  PolicyItem,
  QualityFinding,
  RunEvent,
  TaskVersionDetail,
} from '../api/types';
import { StatusLabel } from './CorePrimitives';

export function RequirementMatrix({ detail }: { detail: TaskVersionDetail }) {
  const contract = detail.contract;
  if (!contract) {
    return <div className="meta-text">Contract unavailable.</div>;
  }
  const trace = detail.trace_matrix || {};
  const mutants = detail.mutants || [];
  const rows = [
    ...contract.requirements.map((r) => ({ id: r.id, kind: r.priority, behavior: r.behavior })),
    ...contract.invariants.map((i) => ({ id: i.id, kind: 'invariant', behavior: i.behavior })),
    ...contract.constraints.map((c) => ({ id: c.id, kind: c.kind, behavior: c.behavior })),
  ];

  return (
    <table className="data-table" aria-label="Requirement traceability matrix">
      <thead>
        <tr>
          <th scope="col">ID</th>
          <th scope="col">Kind</th>
          <th scope="col">Specification</th>
          <th scope="col">Mapped Tests</th>
          <th scope="col">Mutants (Killed / Eligible)</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const tests = trace[row.id] || [];
          const relMutants = mutants.filter((m) => m.requirement_id === row.id);
          const killed = relMutants.filter((m) => m.status === 'KILLED' && m.eligible).length;
          const eligible = relMutants.filter((m) => m.eligible).length;
          return (
            <tr key={row.id}>
              <td className="mono">{row.id}</td>
              <td>{row.kind}</td>
              <td>{row.behavior}</td>
              <td className="mono">{tests.length > 0 ? tests.join(', ') : 'Not shown in public scope'}</td>
              <td className="mono">
                {detail.scope === 'operator' ? `${killed} / ${eligible}` : 'Operator only'}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function FindingPanel({
  findings,
  canWaive = false,
  taskId,
  taskVersion,
  client,
  onWaived,
}: {
  findings: QualityFinding[];
  canWaive?: boolean;
  taskId?: string;
  taskVersion?: number;
  client?: ForgeBenchApiClient;
  onWaived?: () => void;
}) {
  const [severityFilter, setSeverityFilter] = useState<string>('all');
  const [waivingId, setWaivingId] = useState<string | null>(null);
  const [reason, setReason] = useState('');
  const [owner, setOwner] = useState('');
  const [err, setErr] = useState('');

  const visible = severityFilter === 'all'
    ? findings
    : findings.filter((f) => f.severity === severityFilter);

  async function submitWaiver(dbFindingId: string) {
    if (!client || !taskId || !taskVersion) return;
    setErr('');
    try {
      await client.createWaiver(taskId, taskVersion, dbFindingId, { reason, owner });
      setWaivingId(null);
      setReason('');
      setOwner('');
      onWaived?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Failed to create waiver');
    }
  }

  return (
    <div>
      <div className="tabs">
        {['all', 'block', 'review', 'warn', 'info'].map((sev) => (
          <button
            key={sev}
            type="button"
            className={`btn btn-sm ${severityFilter === sev ? 'btn-primary' : ''}`}
            onClick={() => setSeverityFilter(sev)}
          >
            {sev.toUpperCase()}
          </button>
        ))}
      </div>
      {err ? <div className="error-banner">{err}</div> : null}
      {visible.length === 0 ? (
        <div className="meta-text">No findings in this filter.</div>
      ) : (
        <table className="data-table" aria-label="Quality findings">
          <thead>
            <tr>
              <th scope="col">Rule</th>
              <th scope="col">Severity</th>
              <th scope="col">Location</th>
              <th scope="col">Evidence & Remedy</th>
              <th scope="col">Disposition</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((f) => (
              <tr key={f.finding_id}>
                <td className="mono">{f.rule_id}</td>
                <td><StatusLabel status={f.severity} /></td>
                <td className="mono">
                  {f.path}:{f.line_start}
                  {f.symbol ? <div className="meta-text">{f.symbol}</div> : null}
                </td>
                <td>
                  <div>{f.evidence}</div>
                  {f.suggested_remedy ? (
                    <div className="meta-text">Remedy: {f.suggested_remedy}</div>
                  ) : null}
                </td>
                <td>
                  <div className="mono">{f.disposition}</div>
                  {canWaive && f.severity === 'review' && f.db_finding_id && f.disposition === 'unresolved' ? (
                    waivingId === f.db_finding_id ? (
                      <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <input
                          className="input"
                          placeholder="Reviewer owner"
                          value={owner}
                          onChange={(e) => setOwner(e.target.value)}
                        />
                        <input
                          className="input"
                          placeholder="Waiver rationale"
                          value={reason}
                          onChange={(e) => setReason(e.target.value)}
                        />
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          onClick={() => submitWaiver(f.db_finding_id!)}
                        >
                          Save waiver
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ marginTop: 4 }}
                        onClick={() => setWaivingId(f.db_finding_id!)}
                      >
                        Record waiver
                      </button>
                    )
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function PolicyPreview({ policy }: { policy: PolicyItem | null }) {
  if (!policy) {
    return <div className="meta-text">No policy loaded.</div>;
  }
  return (
    <div className="panel" style={{ marginBottom: 0 }}>
      <div className="section-header" style={{ marginBottom: 8 }}>
        <strong>Policy: {policy.policy_id}</strong>
        <span className="meta-text mono">sha256: {policy.policy_hash.slice(0, 16)}</span>
      </div>
      <div className="meta-text" style={{ marginBottom: 8 }}>
        Source: <span className="mono">{policy.path}</span> (initial engineering defaults, frozen per task)
      </div>
      <pre className="diff-box mono" style={{ padding: 10, maxHeight: 220, margin: 0 }}>
        {JSON.stringify(policy.policy, null, 2)}
      </pre>
    </div>
  );
}

export function LogViewer({ events }: { events: RunEvent[] }) {
  if (events.length === 0) {
    return <div className="meta-text">No execution events recorded yet.</div>;
  }
  return (
    <div className="diff-box mono" style={{ padding: 14 }} role="log" aria-label="Execution events">
      {events.map((ev) => (
        <div key={ev.seq} style={{ marginBottom: 8 }}>
          <span style={{ color: 'var(--fb-code-meta)' }}>#{ev.seq} [{ev.created_at}]</span>{' '}
          <strong style={{ color: 'var(--fb-orange)' }}>{ev.stage}</strong>{' '}
          <span>({ev.status})</span>: {ev.message}
        </div>
      ))}
    </div>
  );
}

export function MutantSummaryBar({ mutants }: { mutants: MutantRecord[] }) {
  const killed = mutants.filter((m) => m.status === 'KILLED' && m.eligible).length;
  const survived = mutants.filter((m) => m.status === 'SURVIVED' && m.eligible).length;
  const invalid = mutants.filter((m) => m.status === 'INVALID').length;
  const equiv = mutants.filter((m) => m.status === 'EQUIVALENT').length;
  const inc = mutants.filter((m) => m.status === 'INCONCLUSIVE').length;
  const denom = killed + survived;
  const rate = denom > 0 ? `${((killed / denom) * 100).toFixed(1)}%` : 'N/A';

  return (
    <div className="grid-4" style={{ marginBottom: 16 }}>
      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="meta-text" style={{ fontWeight: 600 }}>Eligible Kill Rate</div>
        <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: 'var(--fb-navy)', marginTop: 4 }}>{killed} / {denom} ({rate})</div>
      </div>
      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="meta-text" style={{ fontWeight: 600 }}>Survived Eligible</div>
        <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: 'var(--fb-navy)', marginTop: 4 }}>{survived}</div>
      </div>
      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="meta-text" style={{ fontWeight: 600 }}>Excluded (Invalid / Equiv)</div>
        <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: 'var(--fb-navy)', marginTop: 4 }}>{invalid} / {equiv}</div>
      </div>
      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="meta-text" style={{ fontWeight: 600 }}>Inconclusive</div>
        <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: 'var(--fb-navy)', marginTop: 4 }}>{inc}</div>
      </div>
    </div>
  );
}
