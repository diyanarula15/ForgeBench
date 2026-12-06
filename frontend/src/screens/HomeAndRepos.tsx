import React, { useEffect, useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type {
  HarborSuiteReport,
  HealthReport,
  RepositoryGraph,
  RepositoryRecord,
  RunSummary,
  SymbolNode,
} from '../api/types';
import { DataTable, EvidenceLink, MetricValue, StatusLabel } from '../components/CorePrimitives';

function formatRunnerModeLabel(mode: string): string {
  if (mode === 'docker_vm_isolated') return 'Docker VM';
  if (mode === 'process_isolated_oracle') return 'External oracle';
  if (mode === 'trusted_local_subprocess') return 'Local subprocess';
  return mode;
}

export function HomeScreen({
  health,
  apiOffline = false,
  repos,
  runs,
  harborSuite = null,
  onNavigate,
  onSelectRun,
}: {
  health: HealthReport | null;
  apiOffline?: boolean;
  repos: RepositoryRecord[];
  runs: RunSummary[];
  harborSuite?: HarborSuiteReport | null;
  onNavigate: (tab: string) => void;
  onSelectRun: (runId: string) => void;
}) {
  const readyCount = repos.filter((r) => r.import_status === 'READY').length;
  const totalCertified = runs.reduce((acc, r) => acc + r.counts.certified, 0);
  const totalAttempted = runs.reduce((acc, r) => acc + r.counts.attempted, 0);

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Control Plane Overview</h1>
          <div className="meta-text">
            Measured repository readiness, factory runs, and runtime isolation status.
          </div>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => onNavigate('factory-config')}>
          Create factory run
        </button>
      </div>

      {health && health.remediation.length > 0 ? (
        <div className="error-banner" role="alert">
          <strong>Runtime remediation required:</strong> {health.remediation.join(' ')}
        </div>
      ) : null}

      <div className="grid-4" style={{ marginBottom: 16 }}>
        <MetricValue
          label="Runner Mode"
          value={health ? formatRunnerModeLabel(health.runner_mode) : apiOffline ? 'Offline' : 'Loading'}
          sublabel={
            health
              ? `${health.runner_mode} · ${health.runner_available ? 'Available' : 'Unavailable'}`
              : apiOffline
                ? 'Start API with ./start.sh'
                : ''
          }
        />
        <MetricValue
          label="Model Mode"
          value={health ? health.model_mode : apiOffline ? 'Offline' : 'Loading'}
          sublabel={health ? (health.model_mode === 'recorded' ? 'Deterministic fixture traces' : health.live_model_configured ? 'Key configured' : 'Missing key') : ''}
        />
        <MetricValue
          label="Verified Repositories"
          value={`${readyCount} / ${repos.length}`}
          sublabel="Pinned Git snapshots"
        />
        <MetricValue
          label="Certified / Attempted"
          value={`${totalCertified} / ${totalAttempted}`}
          sublabel={health ? `Policy ${health.default_policy_id}` : ''}
        />
      </div>

      <div className="grid-2">
        <div className="panel">
          <div className="section-header" style={{ marginBottom: 10 }}>
            <strong>Imported Repositories</strong>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate('repos')}>
              Open Explorer
            </button>
          </div>
          <DataTable
            caption="Imported repositories"
            rows={repos.slice(0, 6)}
            emptyMessage="No repositories imported yet. Open Repository Explorer to import a pinned Git snapshot."
            getRowKey={(r) => r.id}
            columns={[
              { key: 'name', header: 'Repository', render: (r) => <span className="mono">{r.name}</span> },
              { key: 'commit', header: 'Commit', render: (r) => <span className="mono">{r.commit_sha.slice(0, 8)}</span> },
              { key: 'license', header: 'License', render: (r) => r.license },
              { key: 'status', header: 'Status', render: (r) => <StatusLabel status={r.import_status} /> },
            ]}
          />
        </div>

        <div className="panel">
          <div className="section-header" style={{ marginBottom: 10 }}>
            <strong>Recent Factory Runs</strong>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate('library')}>
              Task Library
            </button>
          </div>
          <DataTable
            caption="Recent factory runs"
            rows={runs.slice(0, 6)}
            emptyMessage="No factory runs executed yet."
            getRowKey={(r) => r.id}
            columns={[
              {
                key: 'id',
                header: 'Run',
                render: (r) => (
                  <button
                    type="button"
                    className="btn btn-sm mono"
                    onClick={() => {
                      onSelectRun(r.id);
                      onNavigate('live-factory');
                    }}
                  >
                    {r.id.slice(0, 8)}
                  </button>
                ),
              },
              { key: 'state', header: 'State', render: (r) => <StatusLabel status={r.state} /> },
              {
                key: 'counts',
                header: 'Cert / Att / Rej / Quar',
                render: (r) => (
                  <span className="mono">
                    {r.counts.certified} / {r.counts.attempted} / {r.counts.rejected} / {r.counts.quarantined}
                  </span>
                ),
              },
            ]}
          />
        </div>
      </div>

      {harborSuite?.available && harborSuite.counts ? (
        <div className="panel" style={{ marginTop: 16 }}>
          <div className="section-header" style={{ marginBottom: 8 }}>
            <div>
              <strong>Recorded Live Harbor v0.25 Suite</strong>
              <div className="meta-text">
                {harborSuite.repository} @ {(harborSuite.base_commit || '').slice(0, 7)} ({harborSuite.model_name}).
                Harbor-validated (Docker nop=0.0, oracle=1.0) is tracked separately from ForgeBench G01-G12 certification.
              </div>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate('library')}>
              Inspect Harbor Packages
            </button>
          </div>
          <div className="fb-meta-strip mono">
            <span>{harborSuite.counts.validated} Harbor-validated</span>
            <span>{harborSuite.counts.proposals} proposals ({harborSuite.counts.rejected} rejected)</span>
            <span>{harborSuite.counts.feature_tests} feature tests</span>
            <span>
              {harborSuite.counts.mutants_killed}/{harborSuite.counts.mutants_eligible} AST mutants killed
            </span>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function RepoExplorerScreen({
  client,
  repos,
  onImported,
}: {
  client: ForgeBenchApiClient;
  repos: RepositoryRecord[];
  onImported: () => Promise<void>;
}) {
  const [sourceInput, setSourceInput] = useState('');
  const [commitInput, setCommitInput] = useState('');
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState('');
  const [selectedId, setSelectedId] = useState<string>(repos[0]?.id || '');
  const [graph, setGraph] = useState<RepositoryGraph | null>(null);
  const [fileFilter, setFileFilter] = useState('');
  const [selectedSymbol, setSelectedSymbol] = useState<SymbolNode | null>(null);
  const [viewMode, setViewMode] = useState<'graph' | 'table'>('graph');

  const selectedRepo = repos.find((r) => r.id === selectedId) || repos[0] || null;

  useEffect(() => {
    if (!selectedRepo || selectedRepo.import_status !== 'READY') {
      setGraph(null);
      return;
    }
    let cancelled = false;
    client
      .getRepositoryGraph(selectedRepo.id)
      .then((g) => {
        if (!cancelled) {
          setGraph(g);
          setSelectedSymbol(g.symbols.find((s) => !s.is_test && s.kind !== 'module') || g.symbols[0] || null);
        }
      })
      .catch(() => {
        if (!cancelled) setGraph(null);
      });
    return () => {
      cancelled = true;
    };
  }, [client, selectedRepo]);

  async function handleImport(e: React.FormEvent) {
    e.preventDefault();
    if (!sourceInput.trim()) return;
    setImporting(true);
    setError('');
    try {
      const res = await client.importRepository({
        source: sourceInput.trim(),
        commit: commitInput.trim() || undefined,
      });
      await onImported();
      setSelectedId(res.repository.id);
      setSourceInput('');
      setCommitInput('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Repository import failed');
    } finally {
      setImporting(false);
    }
  }

  const modules = graph ? graph.symbols.filter((s) => s.kind === 'module') : [];
  const filteredFiles = graph
    ? graph.files.filter((f) => f.toLowerCase().includes(fileFilter.toLowerCase()))
    : [];

  return (
    <div>
      <div className="section-header">
        <div>
          <h1 className="section-title">Repository Explorer</h1>
          <div className="meta-text">
            Pinned commits, baseline verification, evidence-linked AST graph, and explicit dynamic uncertainties.
          </div>
        </div>
      </div>

      <div className="panel">
        <form onSubmit={handleImport} style={{ display: 'grid', gridTemplateColumns: '2fr 1fr auto', gap: 10 }}>
          <input
            className="input"
            aria-label="Repository source path or allowlisted HTTPS URL"
            placeholder="Allowlisted HTTPS URL (or local Git path with operator token)"
            value={sourceInput}
            onChange={(e) => setSourceInput(e.target.value)}
          />
          <input
            className="input mono"
            aria-label="Optional commit SHA"
            placeholder="Optional commit SHA"
            value={commitInput}
            onChange={(e) => setCommitInput(e.target.value)}
          />
          <button type="submit" className="btn btn-primary" disabled={importing}>
            {importing ? 'Importing...' : 'Import Snapshot'}
          </button>
        </form>
        {error ? <div className="error-banner" style={{ marginTop: 10, marginBottom: 0 }}>{error}</div> : null}
      </div>

      <div className="panel">
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
            <label htmlFor="repo-select" className="meta-text">Active snapshot:</label>
            <select
              id="repo-select"
              className="select"
              style={{ width: 280 }}
              value={selectedRepo?.id || ''}
              onChange={(e) => setSelectedId(e.target.value)}
            >
              {repos.length === 0 ? <option value="">No repositories</option> : null}
              {repos.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} ({r.commit_sha.slice(0, 7)}) [{r.import_status}]
                </option>
              ))}
            </select>
            {selectedRepo ? <StatusLabel status={selectedRepo.import_status} /> : null}
          </div>
          {selectedRepo?.baseline_report_hash ? (
            <EvidenceLink sha256={selectedRepo.baseline_report_hash} label="Baseline report" client={client} />
          ) : null}
        </div>
        {selectedRepo?.error_message ? (
          <div className="error-banner" style={{ marginTop: 10, marginBottom: 0 }}>
            {selectedRepo.error_code}: {selectedRepo.error_message}
          </div>
        ) : null}
      </div>

      {graph ? (
        <div className="grid-3">
          <div className="panel">
            <strong>Files ({filteredFiles.length})</strong>
            <input
              className="input"
              style={{ margin: '8px 0' }}
              placeholder="Filter files..."
              value={fileFilter}
              onChange={(e) => setFileFilter(e.target.value)}
            />
            <div style={{ maxHeight: 340, overflowY: 'auto' }}>
              {filteredFiles.map((f) => (
                <div key={f} className="mono" style={{ padding: '6px 0', fontSize: 15 }}>
                  {f}
                </div>
              ))}
            </div>
          </div>

          <div className="panel">
            <div className="section-header" style={{ marginBottom: 8 }}>
              <strong>Dependency Graph</strong>
              <div style={{ display: 'flex', gap: 6 }}>
                <button
                  type="button"
                  className={`btn btn-sm ${viewMode === 'graph' ? 'btn-primary' : ''}`}
                  onClick={() => setViewMode('graph')}
                >
                  Graph
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${viewMode === 'table' ? 'btn-primary' : ''}`}
                  onClick={() => setViewMode('table')}
                >
                  Accessible Table
                </button>
              </div>
            </div>
            <div className="meta-text" style={{ marginBottom: 8 }}>
              Solid edges: statically resolved. Dashed edges: uncertain dynamic/attribute resolution.
            </div>
            {viewMode === 'graph' ? (
              <svg
                viewBox="0 0 360 300"
                style={{
                  width: '100%',
                  height: 300,
                  background: 'var(--fb-paper)',
                  border: '2px solid var(--fb-navy)',
                  borderRadius: 12,
                }}
                role="img"
                aria-label="Repository module dependency graph"
              >
                {graph.edges.slice(0, 24).map((edge, idx) => {
                  const sMod = modules.findIndex((m) => edge.source.startsWith(m.path));
                  const tMod = modules.findIndex((m) => edge.target.startsWith(m.path));
                  if (sMod < 0 || tMod < 0 || sMod === tMod) return null;
                  const a1 = (2 * Math.PI * sMod) / Math.max(1, modules.length);
                  const a2 = (2 * Math.PI * tMod) / Math.max(1, modules.length);
                  return (
                    <line
                      key={idx}
                      x1={180 + Math.cos(a1) * 108}
                      y1={146 + Math.sin(a1) * 96}
                      x2={180 + Math.cos(a2) * 108}
                      y2={146 + Math.sin(a2) * 96}
                      stroke={edge.confidence === 'resolved' ? '#003D5C' : '#FF6600'}
                      strokeWidth={2}
                      strokeDasharray={edge.confidence === 'uncertain' ? '5 4' : undefined}
                    />
                  );
                })}
                {modules.map((mod, idx) => {
                  const angle = (2 * Math.PI * idx) / Math.max(1, modules.length);
                  const cx = 180 + Math.cos(angle) * 108;
                  const cy = 146 + Math.sin(angle) * 96;
                  return (
                    <g key={mod.symbol_id} onClick={() => setSelectedSymbol(mod)} style={{ cursor: 'pointer' }}>
                      <circle
                        cx={cx}
                        cy={cy}
                        r={18}
                        fill={mod.is_test ? '#FF6600' : '#003D5C'}
                        stroke="#071C28"
                        strokeWidth={2}
                      />
                      <text
                        x={cx}
                        y={cy + 32}
                        textAnchor="middle"
                        fill="#071C28"
                        fontSize="12"
                        fontWeight="600"
                      >
                        {mod.name.split('.').slice(-1)[0]}
                      </text>
                    </g>
                  );
                })}
              </svg>
            ) : (
              <DataTable
                caption="Graph edges table"
                rows={graph.edges}
                getRowKey={(_, i) => String(i)}
                columns={[
                  { key: 'kind', header: 'Kind', render: (e) => <span className="mono">{e.kind}</span> },
                  { key: 'conf', header: 'Confidence', render: (e) => <StatusLabel status={e.confidence} /> },
                  { key: 'ev', header: 'Evidence', render: (e) => <span className="mono">{e.path}:{e.line} {e.evidence}</span> },
                ]}
              />
            )}
          </div>

          <div className="panel">
            <strong>Symbol & Evidence Panel</strong>
            <div className="meta-text" style={{ marginBottom: 8 }}>
              Conventions: {graph.conventions.layout}, docstrings {(graph.conventions.docstring_coverage_ratio * 100).toFixed(0)}%, avg func {graph.conventions.avg_function_lines} lines
            </div>
            <div style={{ maxHeight: 160, overflowY: 'auto', marginBottom: 10 }}>
              {graph.symbols.filter((s) => s.kind !== 'module').map((sym) => (
                <button
                  key={sym.symbol_id}
                  type="button"
                  className={`btn btn-sm mono ${selectedSymbol?.symbol_id === sym.symbol_id ? 'btn-primary' : ''}`}
                  style={{ width: '100%', justifyContent: 'flex-start', marginBottom: 4 }}
                  onClick={() => setSelectedSymbol(sym)}
                >
                  {sym.qualified_name} ({sym.path}:{sym.line_start})
                </button>
              ))}
            </div>
            {selectedSymbol ? (
              <div className="meta-text mono">
                <div>Symbol: {selectedSymbol.qualified_name}</div>
                <div>Span: {selectedSymbol.path}:{selectedSymbol.line_start}-{selectedSymbol.line_end}</div>
                <div>Signature: {selectedSymbol.signature || selectedSymbol.kind}</div>
              </div>
            ) : null}
            {graph.uncertainties.length > 0 ? (
              <div style={{ marginTop: 10 }}>
                <strong className="meta-text">Recorded Uncertainties ({graph.uncertainties.length})</strong>
                {graph.uncertainties.map((u, idx) => (
                  <div key={idx} className="meta-text mono">
                    {u.path}:{u.line} {u.detail}
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="panel meta-text">Select a READY repository to inspect its AST intelligence graph.</div>
      )}
    </div>
  );
}
