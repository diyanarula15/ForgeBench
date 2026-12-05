import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  BarChart3,
  BookOpen,
  CheckSquare,
  FlaskConical,
  FolderGit2,
  Home,
  Moon,
  PlayCircle,
  RefreshCw,
  Shield,
  Sliders,
  Sun,
  Swords,
} from 'lucide-react';
import { ForgeBenchApiClient } from './api/client';
import type {
  HealthReport,
  PolicyItem,
  RepositoryRecord,
  RunSummary,
  TaskSummary,
} from './api/types';
import { StatusLabel } from './components/CorePrimitives';
import { FactoryConfigScreen, LiveFactoryScreen } from './screens/FactoryAndLive';
import { HomeScreen, RepoExplorerScreen } from './screens/HomeAndRepos';
import {
  EvaluationLabScreen,
  ExperimentLabScreen,
  QualityInspectorScreen,
  ReplayInspectorScreen,
} from './screens/QualityEvalReplayExp';
import { ArenaScreen, LibraryScreen, TaskInspectorScreen } from './screens/TaskAndArena';

type NavKey =
  | 'home'
  | 'repos'
  | 'factory-config'
  | 'live-factory'
  | 'task-inspector'
  | 'arena'
  | 'quality'
  | 'library'
  | 'eval-lab'
  | 'replay'
  | 'experiments';

const NAV_ITEMS: Array<{ key: NavKey; label: string; icon: React.ReactNode }> = [
  { key: 'home', label: 'Home', icon: <Home size={15} aria-hidden="true" /> },
  { key: 'repos', label: 'Repository Explorer', icon: <FolderGit2 size={15} aria-hidden="true" /> },
  { key: 'factory-config', label: 'Factory Config', icon: <Sliders size={15} aria-hidden="true" /> },
  { key: 'live-factory', label: 'Live Factory', icon: <Activity size={15} aria-hidden="true" /> },
  { key: 'task-inspector', label: 'Task Inspector', icon: <CheckSquare size={15} aria-hidden="true" /> },
  { key: 'arena', label: 'Counterexample Arena', icon: <Swords size={15} aria-hidden="true" /> },
  { key: 'quality', label: 'Quality Inspector', icon: <Shield size={15} aria-hidden="true" /> },
  { key: 'library', label: 'Benchmark Library', icon: <BookOpen size={15} aria-hidden="true" /> },
  { key: 'eval-lab', label: 'Evaluation Lab', icon: <PlayCircle size={15} aria-hidden="true" /> },
  { key: 'replay', label: 'Replay Inspector', icon: <RefreshCw size={15} aria-hidden="true" /> },
  { key: 'experiments', label: 'Experiment Lab', icon: <FlaskConical size={15} aria-hidden="true" /> },
];

export function App({ apiClient }: { apiClient?: ForgeBenchApiClient }) {
  const client = useMemo(() => apiClient || new ForgeBenchApiClient(), [apiClient]);

  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const [nav, setNav] = useState<NavKey>('home');
  const [operatorToken, setOperatorToken] = useState('');
  const [health, setHealth] = useState<HealthReport | null>(null);
  const [policies, setPolicies] = useState<PolicyItem[]>([]);
  const [repos, setRepos] = useState<RepositoryRecord[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [activeRunId, setActiveRunId] = useState('');
  const [activeTaskId, setActiveTaskId] = useState('');
  const [activeTaskVersion, setActiveTaskVersion] = useState(1);
  const [globalError, setGlobalError] = useState('');

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  const refreshAll = useCallback(async () => {
    setGlobalError('');
    try {
      const [h, p, r, rn, t] = await Promise.all([
        client.getHealth(),
        client.getPolicies(),
        client.listRepositories(),
        client.listRuns(),
        client.listTasks(),
      ]);
      setHealth(h);
      setPolicies(p.items);
      setRepos(r.items);
      setRuns(rn.items);
      setTasks(t.items);
    } catch (err) {
      setGlobalError(
        err instanceof Error
          ? `Control plane unreachable: ${err.message}`
          : 'Control plane unreachable',
      );
    }
  }, [client]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  function applyOperatorToken(val: string) {
    setOperatorToken(val);
    client.setOperatorToken(val);
  }

  function inspectTask(taskId: string, version: number) {
    setActiveTaskId(taskId);
    setActiveTaskVersion(version);
    setNav('task-inspector');
  }

  return (
    <div className="app-shell">
      <header className="top-bar">
        <div className="brand">
          <span className="brand-dot" aria-hidden="true" />
          <span>ForgeBench</span>
          {health ? <StatusLabel status={health.status} /> : null}
          {health ? (
            <span className="meta-text mono">
              {health.model_mode} | {health.runner_mode}
            </span>
          ) : null}
        </div>

        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input
            type="password"
            className="input mono"
            style={{ width: 200 }}
            aria-label="Operator token (optional)"
            placeholder="Operator token (public default)"
            value={operatorToken}
            onChange={(e) => applyOperatorToken(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-sm"
            aria-label="Refresh dashboard data"
            onClick={() => void refreshAll()}
          >
            <BarChart3 size={14} aria-hidden="true" />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            className="btn btn-sm"
            aria-label="Toggle color theme"
            onClick={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
          >
            {theme === 'dark' ? <Sun size={14} aria-hidden="true" /> : <Moon size={14} aria-hidden="true" />}
            <span>{theme === 'dark' ? 'Light' : 'Dark'}</span>
          </button>
        </div>
      </header>

      <nav className="sidebar" aria-label="Primary navigation">
        {NAV_ITEMS.map((item) => (
          <button
            key={item.key}
            type="button"
            className={`nav-btn ${nav === item.key ? 'active' : ''}`}
            aria-current={nav === item.key ? 'page' : undefined}
            onClick={() => setNav(item.key)}
          >
            {item.icon}
            <span>{item.label}</span>
          </button>
        ))}
      </nav>

      <main className="main-content">
        {globalError ? (
          <div className="error-banner" role="alert">
            {globalError}
          </div>
        ) : null}

        {nav === 'home' ? (
          <HomeScreen
            health={health}
            repos={repos}
            runs={runs}
            onNavigate={(key) => setNav(key as NavKey)}
            onSelectRun={(id) => setActiveRunId(id)}
          />
        ) : null}

        {nav === 'repos' ? (
          <RepoExplorerScreen client={client} repos={repos} onImported={refreshAll} />
        ) : null}

        {nav === 'factory-config' ? (
          <FactoryConfigScreen
            client={client}
            repos={repos}
            policies={policies}
            modelMode={health?.model_mode || 'recorded'}
            onRunCreated={(runId) => {
              setActiveRunId(runId);
              setNav('live-factory');
              void refreshAll();
            }}
          />
        ) : null}

        {nav === 'live-factory' ? (
          <LiveFactoryScreen
            client={client}
            runId={activeRunId}
            runs={runs}
            onSelectRun={(id) => setActiveRunId(id)}
            onInspectTask={inspectTask}
            onRunFinished={refreshAll}
          />
        ) : null}

        {nav === 'task-inspector' ? (
          <TaskInspectorScreen
            client={client}
            taskId={activeTaskId}
            version={activeTaskVersion}
            tasks={tasks}
            onSelectTask={(id, v) => {
              setActiveTaskId(id);
              setActiveTaskVersion(v);
            }}
            onOpenArena={() => setNav('arena')}
            onOpenQuality={() => setNav('quality')}
            onOpenReplay={() => setNav('replay')}
          />
        ) : null}

        {nav === 'arena' ? (
          <ArenaScreen
            client={client}
            taskId={activeTaskId}
            version={activeTaskVersion}
            tasks={tasks}
            onSelectTask={(id, v) => {
              setActiveTaskId(id);
              setActiveTaskVersion(v);
            }}
          />
        ) : null}

        {nav === 'quality' ? (
          <QualityInspectorScreen
            client={client}
            taskId={activeTaskId}
            version={activeTaskVersion}
            tasks={tasks}
            onSelectTask={(id, v) => {
              setActiveTaskId(id);
              setActiveTaskVersion(v);
            }}
          />
        ) : null}

        {nav === 'library' ? (
          <LibraryScreen client={client} tasks={tasks} onInspectTask={inspectTask} />
        ) : null}

        {nav === 'eval-lab' ? (
          <EvaluationLabScreen
            client={client}
            tasks={tasks}
            onInspectQuality={(id, v) => {
              setActiveTaskId(id);
              setActiveTaskVersion(v);
              setNav('quality');
            }}
          />
        ) : null}

        {nav === 'replay' ? (
          <ReplayInspectorScreen
            client={client}
            taskId={activeTaskId}
            version={activeTaskVersion}
            tasks={tasks}
            onSelectTask={(id, v) => {
              setActiveTaskId(id);
              setActiveTaskVersion(v);
            }}
          />
        ) : null}

        {nav === 'experiments' ? <ExperimentLabScreen client={client} /> : null}
      </main>
    </div>
  );
}
