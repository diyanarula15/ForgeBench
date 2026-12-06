import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  BarChart3,
  BookOpen,
  CheckSquare,
  FlaskConical,
  FolderGit2,
  Home,
  PlayCircle,
  RefreshCw,
  Shield,
  Sliders,
  Swords,
} from 'lucide-react';
import { ForgeBenchApiClient } from './api/client';
import type {
  HarborSuiteReport,
  HealthReport,
  PolicyItem,
  RepositoryRecord,
  RunSummary,
  TaskSummary,
} from './api/types';
import { StatusLabel } from './components/CorePrimitives';
import { BrandMark } from './components/ForgeBotKit';
import { ClassScreen } from './screens/ClassScreen';
import { FactoryConfigScreen, LiveFactoryScreen } from './screens/FactoryAndLive';
import { ForgeScreen } from './screens/ForgeScreen';
import { HomeScreen, RepoExplorerScreen } from './screens/HomeAndRepos';
import {
  EvaluationLabScreen,
  ExperimentLabScreen,
  QualityInspectorScreen,
  ReplayInspectorScreen,
} from './screens/QualityEvalReplayExp';
import { ReportCardScreen } from './screens/ReportCardScreen';
import { ArenaScreen, LibraryScreen, TaskInspectorScreen } from './screens/TaskAndArena';

type PrimaryPage = 'forge' | 'report-card' | 'class' | 'workbench';

type WorkbenchKey =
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

const PRIMARY_NAV: Array<{ key: PrimaryPage; label: string }> = [
  { key: 'forge', label: 'Forge' },
  { key: 'report-card', label: 'Report card' },
  { key: 'class', label: 'The class' },
  { key: 'workbench', label: 'Control plane' },
];

const WORKBENCH_GROUPS: Array<{
  title: string;
  items: Array<{ key: WorkbenchKey; label: string; icon: React.ReactNode }>;
}> = [
  {
    title: 'Build',
    items: [
      { key: 'home', label: 'Overview', icon: <Home size={15} aria-hidden="true" /> },
      { key: 'repos', label: 'Repository Explorer', icon: <FolderGit2 size={15} aria-hidden="true" /> },
      { key: 'factory-config', label: 'Factory Config', icon: <Sliders size={15} aria-hidden="true" /> },
      { key: 'live-factory', label: 'Live Factory', icon: <Activity size={15} aria-hidden="true" /> },
    ],
  },
  {
    title: 'Inspect',
    items: [
      { key: 'task-inspector', label: 'Task Inspector', icon: <CheckSquare size={15} aria-hidden="true" /> },
      { key: 'arena', label: 'Counterexample Arena', icon: <Swords size={15} aria-hidden="true" /> },
      { key: 'quality', label: 'Quality Inspector', icon: <Shield size={15} aria-hidden="true" /> },
    ],
  },
  {
    title: 'Benchmark',
    items: [
      { key: 'library', label: 'Benchmark Library', icon: <BookOpen size={15} aria-hidden="true" /> },
      { key: 'eval-lab', label: 'Evaluation Lab', icon: <PlayCircle size={15} aria-hidden="true" /> },
      { key: 'replay', label: 'Replay Inspector', icon: <RefreshCw size={15} aria-hidden="true" /> },
      { key: 'experiments', label: 'Experiment Lab', icon: <FlaskConical size={15} aria-hidden="true" /> },
    ],
  },
];

const VALID_PAGES = new Set<PrimaryPage>(['forge', 'report-card', 'class', 'workbench']);
const VALID_WORKBENCH_TABS = new Set<WorkbenchKey>([
  'home',
  'repos',
  'factory-config',
  'live-factory',
  'task-inspector',
  'arena',
  'quality',
  'library',
  'eval-lab',
  'replay',
  'experiments',
]);

interface ParsedRoute {
  page: PrimaryPage;
  workbenchTab: WorkbenchKey;
  runId: string;
  taskId: string;
  taskVersion: number;
}

function parseRouteFromHash(hashValue: string): ParsedRoute {
  const clean = hashValue.replace(/^#\/?/, '');
  const [rawPath = '', rawQuery = ''] = clean.split('?');
  const segments = rawPath.split('/').filter(Boolean);
  const first = segments[0] as PrimaryPage | undefined;
  const page: PrimaryPage = first && VALID_PAGES.has(first) ? first : 'forge';
  const second = segments[1] as WorkbenchKey | undefined;
  const workbenchTab: WorkbenchKey =
    second && VALID_WORKBENCH_TABS.has(second) ? second : 'home';
  const params = new URLSearchParams(rawQuery);
  const parsedVersion = Number.parseInt(params.get('v') || '1', 10);
  return {
    page,
    workbenchTab,
    runId: params.get('run') || '',
    taskId: params.get('task') || '',
    taskVersion: Number.isFinite(parsedVersion) && parsedVersion > 0 ? parsedVersion : 1,
  };
}

function buildRouteHash(route: ParsedRoute): string {
  const basePath =
    route.page === 'workbench' ? `#/workbench/${route.workbenchTab}` : `#/${route.page}`;
  const params = new URLSearchParams();
  if (route.runId) params.set('run', route.runId);
  if (route.taskId) {
    params.set('task', route.taskId);
    params.set('v', String(route.taskVersion));
  }
  const qs = params.toString();
  return qs ? `${basePath}?${qs}` : basePath;
}

export function App({ apiClient }: { apiClient?: ForgeBenchApiClient }) {
  const client = useMemo(() => apiClient || new ForgeBenchApiClient(), [apiClient]);
  const initialRoute = useMemo(
    () => parseRouteFromHash(typeof window !== 'undefined' ? window.location.hash : ''),
    [],
  );

  const [page, setPage] = useState<PrimaryPage>(initialRoute.page);
  const [workbenchTab, setWorkbenchTab] = useState<WorkbenchKey>(initialRoute.workbenchTab);
  const [operatorToken, setOperatorToken] = useState('');
  const [health, setHealth] = useState<HealthReport | null>(null);
  const [policies, setPolicies] = useState<PolicyItem[]>([]);
  const [repos, setRepos] = useState<RepositoryRecord[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [harborSuite, setHarborSuite] = useState<HarborSuiteReport | null>(null);
  const [activeRunId, setActiveRunId] = useState(initialRoute.runId);
  const [activeTaskId, setActiveTaskId] = useState(initialRoute.taskId);
  const [activeTaskVersion, setActiveTaskVersion] = useState(initialRoute.taskVersion);
  const [globalError, setGlobalError] = useState('');

  const refreshAll = useCallback(async () => {
    setGlobalError('');
    try {
      const [h, p, r, rn, t, hs] = await Promise.all([
        client.getHealth(),
        client.getPolicies(),
        client.listRepositories(),
        client.listRuns(),
        client.listTasks(),
        client.getHarborSuite().catch(() => null),
      ]);
      setHealth(h);
      setPolicies(p.items);
      setRepos(r.items);
      setRuns(rn.items);
      setTasks(t.items);
      setHarborSuite(hs);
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

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const nextHash = buildRouteHash({
      page,
      workbenchTab,
      runId: activeRunId,
      taskId: activeTaskId,
      taskVersion: activeTaskVersion,
    });
    if (window.location.hash !== nextHash) {
      window.history.replaceState(null, '', nextHash);
    }
  }, [page, workbenchTab, activeRunId, activeTaskId, activeTaskVersion]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const onHashChange = () => {
      const parsed = parseRouteFromHash(window.location.hash);
      setPage(parsed.page);
      setWorkbenchTab(parsed.workbenchTab);
      if (parsed.runId) setActiveRunId(parsed.runId);
      if (parsed.taskId) {
        setActiveTaskId(parsed.taskId);
        setActiveTaskVersion(parsed.taskVersion);
      }
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  function applyOperatorToken(val: string) {
    setOperatorToken(val);
    client.setOperatorToken(val);
    void client
      .getHarborSuite()
      .then((hs) => setHarborSuite(hs))
      .catch(() => null);
  }

  function inspectTask(taskId: string, version: number) {
    setActiveTaskId(taskId);
    setActiveTaskVersion(version);
    setPage('workbench');
    setWorkbenchTab('task-inspector');
  }

  function openWorkbenchScreen(screen: WorkbenchKey) {
    setPage('workbench');
    setWorkbenchTab(screen);
  }

  return (
    <div className="fb-page">
      <header className="fb-header">
        <button
          type="button"
          className="fb-brand"
          onClick={() => setPage('forge')}
          aria-label="ForgeBench home"
        >
          <BrandMark />
          <span className="fb-brand__word">forgebench</span>
        </button>

        <nav className="fb-nav" aria-label="Primary">
          {PRIMARY_NAV.map((item) => (
            <button
              key={item.key}
              type="button"
              className="fb-nav__link"
              aria-current={page === item.key ? 'page' : undefined}
              onClick={() => setPage(item.key)}
            >
              {item.label}
            </button>
          ))}
        </nav>
      </header>

      {page === 'forge' ? (
        <ForgeScreen
          client={client}
          health={health}
          repos={repos}
          tasks={tasks}
          harborSuite={harborSuite}
          onOpenWorkbench={openWorkbenchScreen}
        />
      ) : null}

      {page === 'report-card' ? <ReportCardScreen client={client} tasks={tasks} modelMode={health?.model_mode} /> : null}

      {page === 'class' ? <ClassScreen client={client} tasks={tasks} modelMode={health?.model_mode} /> : null}

      {page === 'workbench' ? (
        <main className="fb-main fb-main--workbench">
          <div className="fb-wb-bar">
            <div className="fb-wb-bar__status">
              <strong className="panel-heading">Control plane</strong>
              {health ? <StatusLabel status={health.status} /> : null}
              {health ? (
                <span className="meta-text mono">
                  {health.model_mode} mode, {health.runner_mode}
                </span>
              ) : null}
            </div>

            <div className="fb-wb-bar__controls">
              <input
                type="password"
                className="input mono"
                style={{ width: 350, maxWidth: '100%' }}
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
                <BarChart3 size={16} aria-hidden="true" />
                <span>Refresh</span>
              </button>
            </div>
          </div>

          <div className="fb-wb-layout">
            <nav className="fb-wb-rail" aria-label="Control plane sections">
              {WORKBENCH_GROUPS.map((group) => (
                <div key={group.title} className="fb-wb-group">
                  <div className="fb-wb-group__label">{group.title}</div>
                  <div className="fb-wb-group__list">
                    {group.items.map((item) => (
                      <button
                        key={item.key}
                        type="button"
                        className={`fb-wb-tab ${workbenchTab === item.key ? 'active' : ''}`.trim()}
                        aria-current={workbenchTab === item.key ? 'page' : undefined}
                        onClick={() => setWorkbenchTab(item.key)}
                      >
                        {item.icon}
                        <span>{item.label}</span>
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </nav>

            <div className="fb-wb-canvas">
              {globalError ? (
                <div className="error-banner" role="alert">
                  {globalError}
                </div>
              ) : null}

          {workbenchTab === 'home' ? (
            <HomeScreen
              health={health}
              apiOffline={Boolean(globalError)}
              repos={repos}
              runs={runs}
              harborSuite={harborSuite}
              onNavigate={(key) => setWorkbenchTab(key as WorkbenchKey)}
              onSelectRun={(id) => setActiveRunId(id)}
            />
          ) : null}

          {workbenchTab === 'repos' ? (
            <RepoExplorerScreen client={client} repos={repos} onImported={refreshAll} />
          ) : null}

          {workbenchTab === 'factory-config' ? (
            <FactoryConfigScreen
              client={client}
              repos={repos}
              policies={policies}
              modelMode={health?.model_mode || 'recorded'}
              onRunCreated={(runId) => {
                setActiveRunId(runId);
                setWorkbenchTab('live-factory');
                void refreshAll();
              }}
            />
          ) : null}

          {workbenchTab === 'live-factory' ? (
            <LiveFactoryScreen
              client={client}
              runId={activeRunId}
              runs={runs}
              onSelectRun={(id) => setActiveRunId(id)}
              onInspectTask={inspectTask}
              onRunFinished={refreshAll}
            />
          ) : null}

          {workbenchTab === 'task-inspector' ? (
            <TaskInspectorScreen
              client={client}
              taskId={activeTaskId}
              version={activeTaskVersion}
              tasks={tasks}
              onSelectTask={(id, v) => {
                setActiveTaskId(id);
                setActiveTaskVersion(v);
              }}
              onOpenArena={() => setWorkbenchTab('arena')}
              onOpenQuality={() => setWorkbenchTab('quality')}
              onOpenReplay={() => setWorkbenchTab('replay')}
            />
          ) : null}

          {workbenchTab === 'arena' ? (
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

          {workbenchTab === 'quality' ? (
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

          {workbenchTab === 'library' ? (
            <LibraryScreen client={client} tasks={tasks} harborSuite={harborSuite} onInspectTask={inspectTask} />
          ) : null}

          {workbenchTab === 'eval-lab' ? (
            <EvaluationLabScreen
              client={client}
              tasks={tasks}
              onInspectQuality={(id, v) => {
                setActiveTaskId(id);
                setActiveTaskVersion(v);
                setWorkbenchTab('quality');
              }}
            />
          ) : null}

          {workbenchTab === 'replay' ? (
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

          {workbenchTab === 'experiments' ? <ExperimentLabScreen client={client} /> : null}
            </div>
          </div>
        </main>
      ) : null}
    </div>
  );
}
