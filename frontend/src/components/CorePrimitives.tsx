import React, { useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileCode2,
  Info,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import type { ForgeBenchApiClient } from '../api/client';

export function StatusLabel({ status }: { status: string }) {
  const norm = status.toUpperCase();
  if (norm === 'CERTIFIED' || norm === 'HARBOR_VALIDATED' || norm === 'PASS' || norm === 'READY' || norm === 'COMPLETED' || norm === 'KILLED' || norm === 'OK') {
    return (
      <span className="status-pill status-pass">
        <CheckCircle2 size={14} aria-hidden="true" />
        <span>{status}</span>
      </span>
    );
  }
  if (norm === 'REVIEW_REQUIRED' || norm === 'REVIEW' || norm === 'WARN' || norm === 'ADVISORY' || norm === 'QUARANTINED' || norm === 'INCONCLUSIVE' || norm === 'REPAIRING') {
    return (
      <span className="status-pill status-warn">
        <AlertTriangle size={14} aria-hidden="true" />
        <span>{status}</span>
      </span>
    );
  }
  if (norm === 'FAIL' || norm === 'BLOCK' || norm === 'REJECTED' || norm === 'SURVIVED' || norm === 'INVALID_PATCH' || norm === 'BASELINE_FAILED' || norm === 'INFRA_ERROR' || norm === 'FAILED') {
    const isInfra = norm === 'INFRA_ERROR' || norm === 'FAILED';
    return (
      <span className="status-pill status-fail">
        {isInfra ? <ShieldAlert size={14} aria-hidden="true" /> : <XCircle size={14} aria-hidden="true" />}
        <span>{status}</span>
      </span>
    );
  }
  if (norm === 'RUNNING' || norm === 'QUEUED' || norm === 'VALIDATING') {
    return (
      <span className="status-pill status-info">
        <Clock size={14} aria-hidden="true" />
        <span>{status}</span>
      </span>
    );
  }
  return (
    <span className="status-pill status-info">
      <Info size={14} aria-hidden="true" />
      <span>{status}</span>
    </span>
  );
}

export function MetricValue({
  label,
  value,
  sublabel,
}: {
  label: string;
  value: string | number | null | undefined;
  sublabel?: string;
}) {
  const display = value === null || value === undefined || value === '' ? 'Unavailable' : String(value);
  const compact = display.length > 16;
  return (
    <div className="fb-stat-item">
      <div className="meta-text" style={{ fontWeight: 600 }}>{label}</div>
      <div
        className={`fb-stat-item__value ${compact ? 'fb-stat-item__value--compact' : ''}`.trim()}
        title={display}
      >
        {display}
      </div>
      {sublabel ? (
        <div className="meta-text fb-stat-item__sub">
          {sublabel}
        </div>
      ) : null}
    </div>
  );
}

export function EvidenceLink({
  sha256,
  label,
  client,
}: {
  sha256: string;
  label?: string;
  client: ForgeBenchApiClient;
}) {
  const [open, setOpen] = useState(false);
  const [content, setContent] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [loading, setLoading] = useState(false);

  async function handleOpen() {
    setOpen(true);
    setLoading(true);
    setError('');
    try {
      const text = await client.getArtifactText(sha256);
      setContent(text);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load artifact');
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <button type="button" className="btn btn-sm mono" onClick={handleOpen}>
        <FileCode2 size={13} aria-hidden="true" />
        <span>{label || sha256.slice(0, 12)}</span>
      </button>
      {open ? (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={`Artifact ${sha256}`}>
          <div className="modal-card">
            <div className="section-header" style={{ marginBottom: 10 }}>
              <div>
                <strong>{label || 'Artifact Evidence'}</strong>
                <div className="meta-text mono">sha256: {sha256}</div>
              </div>
              <button type="button" className="btn btn-sm" onClick={() => setOpen(false)}>
                Close
              </button>
            </div>
            {loading ? <div className="meta-text">Loading artifact...</div> : null}
            {error ? <div className="error-banner">{error}</div> : null}
            {!loading && !error ? (
              <pre className="diff-box mono" style={{ padding: 12, margin: 0, whiteSpace: 'pre-wrap' }}>
                {content}
              </pre>
            ) : null}
          </div>
        </div>
      ) : null}
    </>
  );
}

export interface ColumnDef<T> {
  key: string;
  header: string;
  render: (row: T) => React.ReactNode;
}

export function DataTable<T>({
  caption,
  rows,
  columns,
  emptyMessage = 'No evidence yet.',
  getRowKey,
}: {
  caption: string;
  rows: T[];
  columns: ColumnDef<T>[];
  emptyMessage?: string;
  getRowKey: (row: T, idx: number) => string;
}) {
  if (rows.length === 0) {
    return <div className="meta-text" style={{ padding: '12px 0' }}>{emptyMessage}</div>;
  }
  return (
    <table className="data-table" aria-label={caption}>
      <thead>
        <tr>
          {columns.map((col) => (
            <th key={col.key} scope="col">
              {col.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, idx) => (
          <tr key={getRowKey(row, idx)}>
            {columns.map((col) => (
              <td key={col.key}>{col.render(row)}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function DiffViewer({ title, diffText }: { title: string; diffText: string }) {
  const [wrap, setWrap] = useState(false);
  const lines = diffText ? diffText.split('\n') : [];

  return (
    <div style={{ marginBottom: 12 }}>
      <div className="section-header" style={{ marginBottom: 6 }}>
        <span className="meta-text mono">{title}</span>
        <button type="button" className="btn btn-sm" onClick={() => setWrap((w) => !w)}>
          {wrap ? 'Unwrap lines' : 'Wrap lines'}
        </button>
      </div>
      {lines.length === 0 ? (
        <div className="meta-text">No diff available.</div>
      ) : (
        <div className="diff-box mono" role="region" aria-label={title}>
          {lines.map((line, i) => {
            const cls = line.startsWith('+') && !line.startsWith('+++')
              ? 'add'
              : line.startsWith('-') && !line.startsWith('---')
                ? 'del'
                : '';
            return (
              <div key={i} className={`diff-line ${cls} ${wrap ? 'wrap' : ''}`}>
                <span className="diff-line__no">{i + 1}</span>
                <span>{line}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function RunStage({ currentStage, state }: { currentStage: string; state: string }) {
  const stages = [
    'queued',
    'propose',
    'contract_validation',
    'counterexample_arena',
    'task_finalized',
    'run_complete',
  ];
  const activeIdx = Math.max(0, stages.indexOf(currentStage));
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }} aria-label="Pipeline stages">
      {stages.map((st, idx) => {
        const done = idx < activeIdx || state === 'COMPLETED';
        const isCurrent = idx === activeIdx && state !== 'COMPLETED';
        const border = done
          ? 'var(--fb-navy)'
          : isCurrent
            ? 'var(--fb-orange)'
            : 'var(--fb-line)';
        const bg = done ? 'var(--fb-navy)' : isCurrent ? 'var(--fb-orange-soft)' : 'var(--fb-paper)';
        const fg = done ? 'var(--fb-white)' : isCurrent ? 'var(--fb-ink)' : 'var(--fb-text-3)';
        return (
          <div
            key={st}
            className="mono"
            style={{
              padding: '6px 14px',
              borderRadius: 999,
              fontSize: 14,
              fontWeight: 600,
              border: `2px solid ${border}`,
              background: bg,
              color: fg,
            }}
          >
            {st}
          </div>
        );
      })}
    </div>
  );
}
