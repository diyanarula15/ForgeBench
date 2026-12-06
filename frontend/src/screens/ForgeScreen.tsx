import React, { useEffect, useMemo, useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type { HarborSuiteReport, HealthReport, RepositoryRecord, TaskSummary } from '../api/types';
import { Bot, Bubble, CheckTick, MarkedCode, type MarkedCodeRow } from '../components/ForgeBotKit';

const ACT_START = [0, 2600, 5200, 9200, 17800] as const;
const LOOP_MS = 31000;
const TICK_MS = 50;
const READ_MS_PER_FILE = 640;
const TICK_SHOWS_AFTER_MS = 420;
const TYPE_MS = 7800;

interface RepoIdentity {
  owner: string;
  name: string;
  commit: string;
}

const SAMPLE_REPO: RepoIdentity = {
  owner: 'owner',
  name: 'shop-api',
  commit: 'main @ 4f2a9c1',
};

const SAMPLE_FILES = [
  'src/shop/checkout.py',
  'src/shop/pricing.py',
  'src/shop/store.py',
  'src/shop/models.py',
  'src/shop/errors.py',
  'tests/test_shop.py',
];

const SAMPLE_TEST_CODE = [
  '# task: checkout-promotions',
  '# R01  a valid code takes percent_off from the subtotal',
  '# R02  an expired code raises PromotionError, stock untouched',
  '# R03  a single-use code works exactly once',
  '',
  'def test_expired_code_is_rejected():',
  '    store, shop = make_shop(expires_in=-1)',
  '    with pytest.raises(PromotionError):',
  '        shop.checkout("ana", [("MUG", 1)], promo_code="SAVE10")',
  '    assert store.stock("MUG") == 10',
  '',
  'def test_single_use_code_works_once():',
  '    store, shop = make_shop(single_use=True)',
  '    shop.checkout("ana", [("MUG", 1)], promo_code="ONCE")',
  '    with pytest.raises(PromotionError):',
  '        shop.checkout("ben", [("MUG", 1)], promo_code="ONCE")',
].join('\n');

const SAMPLE_GRADED: MarkedCodeRow[] = [
  { code: 'def apply_promo(self, code, now):', note: '', kind: '' },
  { code: '    promo = self.store.get_promotion(code)', note: '', kind: '' },
  { code: '    if promo is None or promo.expires_at <= now:', note: 'exact expiry moment', kind: 'good' },
  { code: '        raise PromotionError(code)', note: '', kind: '' },
  { code: '    if promo.single_use and self.store.used(code):', note: 'used once, then no', kind: 'good' },
  { code: '        raise PromotionError(code)', note: '', kind: '' },
  { code: '    helper = PromoAdapterFactory().build(promo)', note: 'nobody needs this wrapper', kind: 'bad' },
  { code: '    return helper.discount(self.subtotal)', note: '', kind: '' },
];

function actAt(clockMs: number): number {
  let found = 0;
  for (let i = 0; i < ACT_START.length; i += 1) {
    if (clockMs >= ACT_START[i]) {
      found = i;
    }
  }
  return found;
}

function parseRepoLink(raw: string): { owner: string; name: string } | null {
  const match = raw
    .trim()
    .replace(/^https?:\/\//i, '')
    .replace(/^www\./i, '')
    .replace(/\.git$/i, '')
    .match(/^github\.com\/([A-Za-z0-9-]+)\/([A-Za-z0-9._-]+)\/?$/i);
  return match ? { owner: match[1], name: match[2] } : null;
}

function stepTwoCopy(runnerMode?: string): string {
  if (runnerMode === 'docker_vm_isolated') {
    return 'Pinned to one commit and run inside an isolated Docker sandbox, so nothing leaks out.';
  }
  if (runnerMode === 'process_isolated_oracle') {
    return 'Pinned to one commit and checked by a separate external oracle process (no container sandbox).';
  }
  return 'Pinned to one commit and verified in a clean local workspace (trusted local mode; use Docker for untrusted code).';
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export function ForgeScreen({
  client,
  health,
  repos,
  tasks,
  harborSuite = null,
  onOpenWorkbench,
}: {
  client: ForgeBenchApiClient;
  health: HealthReport | null;
  repos: RepositoryRecord[];
  tasks: TaskSummary[];
  harborSuite?: HarborSuiteReport | null;
  onOpenWorkbench: (screen: 'repos' | 'factory-config' | 'library') => void;
}) {
  const readyRepos = useMemo(
    () => repos.filter((r) => r.import_status === 'READY'),
    [repos],
  );

  const [selectedSourceId, setSelectedSourceId] = useState<string>('sample');
  const [clock, setClock] = useState(0);
  const [paused, setPaused] = useState(false);
  const [repoInput, setRepoInput] = useState('github.com/owner/shop-api');
  const [repoError, setRepoError] = useState(false);
  const [customRepo, setCustomRepo] = useState<RepoIdentity>(SAMPLE_REPO);
  const [liveFiles, setLiveFiles] = useState<string[] | null>(null);
  const [liveTestCode, setLiveTestCode] = useState<string | null>(null);
  const [liveTestFileName, setLiveTestFileName] = useState<string>('tests/test_promotions.py');
  const [liveGraded, setLiveGraded] = useState<MarkedCodeRow[] | null>(null);
  const [liveStamp, setLiveStamp] = useState<{ big: string; small: string } | null>(null);
  const [manualJumpCount, setManualJumpCount] = useState(0);

  const reduceMotion = useMemo(() => prefersReducedMotion(), []);

  const harborPackages = useMemo(
    () => (harborSuite?.available && harborSuite.packages ? harborSuite.packages : []),
    [harborSuite],
  );

  // Load real Harbor suite or imported repository artifacts when selected.
  useEffect(() => {
    if (selectedSourceId === 'sample') {
      setLiveFiles(null);
      setLiveTestCode(null);
      setLiveTestFileName('tests/test_promotions.py');
      setLiveGraded(null);
      setLiveStamp(null);
      return;
    }

    if (selectedSourceId === 'harbor-suite' && harborPackages.length > 0) {
      const repoUrl = harborSuite?.repository || 'https://github.com/pallets/click';
      const parsed = parseRepoLink(repoUrl);
      const shortCommit = (harborSuite?.base_commit || '').slice(0, 7);
      setCustomRepo({
        owner: parsed?.owner || 'pallets',
        name: parsed?.name || 'click',
        commit: shortCommit ? `pinned @ ${shortCommit}` : 'pinned commit',
      });
      setRepoInput(repoUrl);
      setLiveFiles(harborPackages.map((pkg) => pkg.target_file));
      const featured = harborPackages[0];
      setLiveTestCode(featured.test_feature_py.trim().split('\n').slice(0, 18).join('\n'));
      setLiveTestFileName(`hackathon/tasks/${featured.task_id}/tests/test_feature.py`);
      setLiveGraded(
        harborPackages.map((pkg) => ({
          code: `${pkg.task_id} (${pkg.target_file})`,
          note:
            pkg.finding_ids.length > 0
              ? `nop ${pkg.nop_reward} -> oracle ${pkg.oracle_reward}, ${pkg.finding_ids.join(', ')}`
              : `nop ${pkg.nop_reward} -> oracle ${pkg.oracle_reward}, ${pkg.mutation_killed}/${pkg.mutation_eligible} killed`,
          kind: pkg.quality_status === 'PASS' ? 'good' : 'remark',
        })),
      );
      setLiveStamp({
        big: 'HARBOR',
        small: `${harborPackages.length}/${harborSuite?.counts?.proposals ?? harborPackages.length} Docker valid`,
      });
      return;
    }

    const chosenRepo = readyRepos.find((r) => r.id === selectedSourceId);
    if (!chosenRepo) {
      return;
    }

    let cancelled = false;
    setCustomRepo({
      owner: chosenRepo.source_kind === 'local' ? 'local' : 'github',
      name: chosenRepo.name,
      commit: `commit @ ${chosenRepo.commit_sha.slice(0, 7)}`,
    });
    setRepoInput(chosenRepo.canonical_source);

    client
      .getRepositoryGraph(chosenRepo.id)
      .then((graph) => {
        if (!cancelled && graph.files.length > 0) {
          setLiveFiles(graph.files.slice(0, 6));
        }
      })
      .catch(() => {
        if (!cancelled) setLiveFiles(null);
      });

    const repoTask =
      tasks.find((t) => t.repository_id === chosenRepo.id && t.state === 'CERTIFIED') ||
      tasks.find((t) => t.repository_id === chosenRepo.id);

    if (repoTask) {
      client
        .getTaskVersion(repoTask.task_id, repoTask.version)
        .then((detail) => {
          if (cancelled) return;
          if (detail.visible_tests) {
            const lines = detail.visible_tests.trim().split('\n').slice(0, 18);
            setLiveTestCode(lines.join('\n'));
            setLiveTestFileName(`tests/test_${repoTask.family_id.replace(/-/g, '_')}.py`);
          }
          const findings = detail.findings || [];
          const badCount = findings.filter(
            (f) => f.severity === 'block' || f.severity === 'review',
          ).length;
          if (findings.length > 0) {
            const rows: MarkedCodeRow[] = findings.slice(0, 5).map((f) => ({
              code: `${f.path}:${f.line_start}  ${f.symbol || f.rule_id}`,
              note: f.evidence.length > 36 ? `${f.evidence.slice(0, 33)}...` : f.evidence,
              kind: f.severity === 'block' || f.severity === 'review' ? 'bad' : 'remark',
            }));
            setLiveGraded(rows);
            setLiveStamp({
              big: repoTask.state === 'CERTIFIED' ? 'CERTIFIED' : repoTask.state,
              small: badCount === 0 ? 'clean reference' : `${badCount} notes to check`,
            });
          } else {
            setLiveGraded(null);
            setLiveStamp({
              big: repoTask.state === 'CERTIFIED' ? 'CERTIFIED' : repoTask.state,
              small: 'clean reference',
            });
          }
        })
        .catch(() => {
          if (!cancelled) {
            setLiveTestCode(null);
            setLiveGraded(null);
            setLiveStamp(null);
          }
        });
    } else {
      setLiveTestCode(null);
      setLiveGraded(null);
      setLiveStamp(null);
    }

    return () => {
      cancelled = true;
    };
  }, [client, harborPackages, harborSuite, readyRepos, selectedSourceId, tasks]);

  useEffect(() => {
    if (paused) return;
    const interval = window.setInterval(() => {
      setClock((prev) => (prev + TICK_MS >= LOOP_MS ? 0 : prev + TICK_MS));
    }, TICK_MS);
    return () => window.clearInterval(interval);
  }, [paused]);

  const act = actAt(clock);

  const acts = useMemo(
    () => [
      {
        label: 'Repo',
        headline: 'Hand the bot a repo.',
        sub: 'Paste any public GitHub link. That is the whole setup.',
        says: 'feed me a repo!',
      },
      {
        label: 'Open',
        headline: 'It opens the repo.',
        sub: stepTwoCopy(health?.runner_mode),
        says: 'opening',
      },
      {
        label: 'Read',
        headline: 'It reads every file.',
        sub: 'Functions, calls and tests become a map of what already exists.',
        says: 'reading',
      },
      {
        label: 'Write',
        headline: 'It writes the task, live.',
        sub: 'Requirements and tests that fail before the change and pass after it.',
        says: 'typing...',
      },
      {
        label: 'Grade',
        headline: 'Then the teacher grades it.',
        sub: 'Correct comes first. Then clean: no padding, no pointless wrappers, no tricks.',
        says: 'fingers crossed',
      },
    ],
    [health?.runner_mode],
  );

  const files = liveFiles || SAMPLE_FILES;
  const testCode = liveTestCode || SAMPLE_TEST_CODE;
  const gradedRows = liveGraded || SAMPLE_GRADED;
  const stamp = liveStamp || { big: 'CORRECT', small: '1 thing to clean' };

  const readElapsed = clock - ACT_START[2];
  const readingIndex =
    act === 2 ? Math.min(files.length - 1, Math.floor(readElapsed / READ_MS_PER_FILE)) : -1;

  const botSays =
    act === 1
      ? `opening ${customRepo.name}`
      : act === 2
        ? `reading ${files[readingIndex]?.split('/').pop() || ''}`
        : acts[act].says;

  const typedLength =
    act === 3
      ? reduceMotion
        ? testCode.length
        : Math.floor(Math.min(1, Math.max(0, (clock - ACT_START[3]) / TYPE_MS)) * testCode.length)
      : 0;

  function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    const parsed = parseRepoLink(repoInput);
    if (!parsed) {
      setRepoError(true);
      return;
    }
    setRepoError(false);
    setSelectedSourceId('sample');
    setCustomRepo({
      owner: parsed.owner,
      name: parsed.name,
      commit: 'main @ 4f2a9c1',
    });
    setPaused(false);
    setClock(ACT_START[1]);
    setManualJumpCount((n) => n + 1);
  }

  function jumpToStep(index: number) {
    setClock(ACT_START[index]);
    setManualJumpCount((n) => n + 1);
  }

  function handleReplay() {
    setClock(0);
    setManualJumpCount((n) => n + 1);
  }

  const isHarbor = selectedSourceId === 'harbor-suite' && harborPackages.length > 0;
  const isLive = selectedSourceId !== 'sample';
  const sourceBadge = isHarbor
    ? 'Recorded live Harbor run'
    : !isLive
      ? 'Demonstration data'
      : health?.model_mode === 'live'
        ? 'Live results'
        : 'Recorded benchmark data';
  const sourceCaption = isHarbor
    ? `Showing ${harborPackages.length} Docker-validated Harbor v0.25 packages from pallets/click (distinct from ForgeBench G01-G12 certification).`
    : !isLive
      ? 'Demonstration walkthrough. Import a repo in Control plane to run a real build.'
      : health?.model_mode === 'live'
        ? 'Showing live snapshot files and checks from your imported repository.'
        : 'Showing recorded-mode benchmark files and checks from your imported repository.';

  return (
    <main className="fb-main fb-main--wide">
      <div className="fb-intro" aria-live={paused || manualJumpCount > 0 ? 'polite' : 'off'}>
        <p className="fb-eyebrow">STEP {act + 1} OF 5</p>
        <h1 className="fb-h1">{acts[act].headline}</h1>
        <p className="fb-lead">{acts[act].sub}</p>
      </div>

      <div className="fb-stage">
        <div className="fb-stage__bot">
          <Bubble key={`bot-says-${act}-${manualJumpCount}`}>{botSays}</Bubble>
          {act === 2 ? <div className="fb-beam fb-a-sweep" aria-hidden="true" /> : null}
          <Bot
            variant="forge"
            eyes={act === 2 || act === 3 ? 'look' : 'default'}
            label="Forge bot"
          />
        </div>

        <div className="fb-stage__center">
          {act === 0 ? (
            <form className="fb-intake fb-a-rise" onSubmit={handleSubmit} noValidate>
              <label className="fb-intake__label" htmlFor="fb-repo-input">
                paste a GitHub repo
              </label>
              <div className="fb-intake__field">
                <input
                  id="fb-repo-input"
                  name="repo"
                  type="text"
                  inputMode="url"
                  autoComplete="off"
                  spellCheck={false}
                  className="fb-intake__input"
                  value={repoInput}
                  aria-invalid={repoError ? 'true' : 'false'}
                  aria-describedby={repoError ? 'fb-repo-error' : undefined}
                  onFocus={() => setPaused(true)}
                  onChange={(e) => {
                    setRepoInput(e.target.value);
                    if (repoError) setRepoError(false);
                  }}
                />
                <button className="fb-cta" type="submit">
                  Forge it
                </button>
              </div>
              {repoError ? (
                <p className="fb-intake__error" id="fb-repo-error" role="alert">
                  That does not look like a GitHub repo link. Try github.com/owner/name.
                </p>
              ) : null}
            </form>
          ) : null}

          {act === 1 || act === 2 ? (
            <div className="fb-window fb-a-open">
              <div className="fb-window__bar">
                <span className="fb-window__dots" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </span>
                <span className="fb-window__url">
                  {isLive
                    ? repoInput
                    : `github.com/${customRepo.owner}/${customRepo.name}`}
                </span>
              </div>
              <div className="fb-window__body">
                <div className="fb-window__title">
                  <span className="fb-window__repo">
                    {customRepo.owner} / {customRepo.name}
                  </span>
                  <span className="fb-window__commit">{customRepo.commit}</span>
                </div>
                <ul className="fb-files" aria-label="Files being read">
                  {files.map((path, i) => {
                    const seen =
                      act === 2 &&
                      (i < readingIndex ||
                        (i === readingIndex &&
                          readElapsed - i * READ_MS_PER_FILE > TICK_SHOWS_AFTER_MS));
                    return (
                      <li key={path}>
                        <span>{path}</span>
                        {seen ? <CheckTick /> : null}
                      </li>
                    );
                  })}
                  {act === 2 ? (
                    <li className="fb-scanbar fb-a-scan" aria-hidden="true" />
                  ) : null}
                </ul>
              </div>
            </div>
          ) : null}

          {act >= 3 ? (
            <div className="fb-editor fb-a-open">
              <div className="fb-editor__bar">
                <span>{act === 3 ? liveTestFileName : 'solution.py'}</span>
                <span>{act === 3 ? 'written by the bot' : 'graded by the teacher'}</span>
              </div>
              <div className="fb-editor__body">
                {act === 3 ? (
                  <pre className="fb-editor__code">
                    <span>{testCode.slice(0, typedLength)}</span>
                    <span className="fb-caret fb-a-caret" aria-hidden="true" />
                  </pre>
                ) : (
                  <div className="fb-editor__graded">
                    <MarkedCode
                      key={`forge-graded-${selectedSourceId}-${manualJumpCount}`}
                      rows={gradedRows}
                      firstDelay={0.7}
                      stepDelay={0.8}
                      onInk
                    />
                  </div>
                )}
              </div>
            </div>
          ) : null}
        </div>

        <div className="fb-stage__teacher">
          {act === 4 ? (
            <>
              <Bubble>let me see...</Bubble>
              <Bot
                variant="teacher"
                pen="right"
                showShadow
                label="Teacher bot"
                className="fb-a-rise"
                style={{ animationDelay: '0.15s' }}
              />
              <div
                key={`teacher-stamp-${stamp.big}-${manualJumpCount}`}
                className="fb-stamp-round fb-a-stamp"
                style={{ animationDelay: '2.9s' }}
              >
                <span className="fb-stamp-round__big">{stamp.big}</span>
                <span className="fb-stamp-round__small">{stamp.small}</span>
              </div>
            </>
          ) : null}
        </div>
      </div>

      <div className="fb-controls">
        <ol className="fb-steps" aria-label="Progress">
          {acts.map((step, i) => (
            <li key={step.label}>
              <button
                type="button"
                className={`fb-step ${i < act ? 'is-done' : ''}`.trim()}
                aria-current={i === act ? 'step' : undefined}
                onClick={() => jumpToStep(i)}
              >
                <span className="fb-step__dot" aria-hidden="true" />
                {step.label}
              </button>
            </li>
          ))}
        </ol>

        <button
          type="button"
          className="fb-pill fb-pill--quiet"
          aria-pressed={paused}
          onClick={() => setPaused((p) => !p)}
        >
          {paused ? 'Play' : 'Pause'}
        </button>

        <button type="button" className="fb-pill fb-pill--quiet" onClick={handleReplay}>
          Replay
        </button>
      </div>

      {readyRepos.length > 0 || harborPackages.length > 0 ? (
        <div className="fb-pills" role="group" aria-label="Story data source">
          <button
            type="button"
            className="fb-pill fb-pill--quiet"
            aria-pressed={selectedSourceId === 'sample'}
            onClick={() => {
              setSelectedSourceId('sample');
              setCustomRepo(SAMPLE_REPO);
              setRepoInput('github.com/owner/shop-api');
              setClock(ACT_START[1]);
            }}
          >
            Sample walkthrough
          </button>
          {harborPackages.length > 0 ? (
            <button
              type="button"
              className="fb-pill fb-pill--quiet"
              aria-pressed={selectedSourceId === 'harbor-suite'}
              onClick={() => {
                setSelectedSourceId('harbor-suite');
                setClock(ACT_START[1]);
              }}
            >
              Harbor Click suite ({harborPackages.length} validated)
            </button>
          ) : null}
          {readyRepos.slice(0, 4).map((r) => (
            <button
              key={r.id}
              type="button"
              className="fb-pill fb-pill--quiet"
              aria-pressed={selectedSourceId === r.id}
              onClick={() => {
                setSelectedSourceId(r.id);
                setClock(ACT_START[1]);
              }}
            >
              {r.name} ({r.commit_sha.slice(0, 7)})
            </button>
          ))}
        </div>
      ) : null}

      <div className="fb-footnote">
        <span className="fb-footnote__tag">{sourceBadge}</span>
        <span>{sourceCaption}</span>
        <button
          type="button"
          className="fb-pill fb-pill--quiet"
          onClick={() =>
            onOpenWorkbench(
              isHarbor ? 'library' : readyRepos.length > 0 ? 'factory-config' : 'repos',
            )
          }
        >
          {isHarbor
            ? 'Inspect Harbor packages'
            : readyRepos.length > 0
              ? 'Run real factory'
              : 'Import a real repository'}
        </button>
      </div>
    </main>
  );
}
