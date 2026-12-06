import { useEffect, useMemo, useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type { TaskSummary } from '../api/types';
import { Bot, Bubble, PillGroup, Ribbon, type PillOption } from '../components/ForgeBotKit';

const PX_PER_POINT = 2.55;

type RankingModeId = 'works' | 'clean';

interface ClassStudent {
  id: string;
  name: string;
  eyes: 'happy' | 'dots' | 'side';
  works: number;
  clean: number;
  note: {
    works: string;
    clean: string;
  };
}

const MODES: Array<{ id: RankingModeId; label: string; lead: string; quip: string }> = [
  {
    id: 'works',
    label: 'Does it work?',
    lead: 'Each bot stands as tall as the share of hidden tests it passed.',
    quip: 'who passed my hidden tests?',
  },
  {
    id: 'clean',
    label: 'Is it clean?',
    lead: 'Now the same class, measured on how clean the passing code is.',
    quip: 'and who wrote it neatly?',
  },
];

const SAMPLE_CLASS: ClassStudent[] = [
  {
    id: 'model-a',
    name: 'Model A',
    eyes: 'happy',
    works: 92,
    clean: 84,
    note: { works: 'top of the class', clean: 'tidy enough' },
  },
  {
    id: 'model-b',
    name: 'Model B',
    eyes: 'dots',
    works: 90,
    clean: 61,
    note: { works: 'right, but wordy', clean: 'writes essays' },
  },
  {
    id: 'model-c',
    name: 'Model C',
    eyes: 'dots',
    works: 64,
    clean: 90,
    note: { works: 'misses edge cases', clean: 'neatest code here' },
  },
  {
    id: 'model-d',
    name: 'Model D',
    eyes: 'side',
    works: 41,
    clean: 70,
    note: { works: 'memorises examples', clean: 'neat when it works' },
  },
];

export function ClassScreen({
  client,
  tasks,
  modelMode = 'recorded',
}: {
  client: ForgeBenchApiClient;
  tasks: TaskSummary[];
  modelMode?: 'recorded' | 'live';
}) {
  const [modeId, setModeId] = useState<RankingModeId>('works');
  const [source, setSource] = useState<'sample' | 'live'>('sample');
  const [liveClass, setLiveClass] = useState<ClassStudent[]>([]);
  const [liveTaskCount, setLiveTaskCount] = useState(0);
  const [pillarsReady, setPillarsReady] = useState(false);

  // Trigger pillar growth on the frame after mount so bars rise smoothly from zero height.
  useEffect(() => {
    let raf2 = 0;
    const raf1 = window.requestAnimationFrame(() => {
      raf2 = window.requestAnimationFrame(() => {
        setPillarsReady(true);
      });
    });
    return () => {
      window.cancelAnimationFrame(raf1);
      window.cancelAnimationFrame(raf2);
    };
  }, []);

  // Aggregate real multi-model evaluations across certified tasks when available.
  useEffect(() => {
    const certified = tasks.filter((t) => t.state === 'CERTIFIED');
    if (certified.length === 0) {
      setLiveClass([]);
      setLiveTaskCount(0);
      return;
    }

    let cancelled = false;
    (async () => {
      const grouped = new Map<
        string,
        { total: number; passed: number; passingQualityScores: number[] }
      >();
      let tasksWithEvals = 0;

      for (const task of certified.slice(0, 12)) {
        try {
          const res = await client.listEvaluations(task.task_id, task.version);
          if (res.items.length === 0) continue;
          tasksWithEvals += 1;
          for (const ev of res.items) {
            const entry = grouped.get(ev.candidate_label) || {
              total: 0,
              passed: 0,
              passingQualityScores: [],
            };
            entry.total += 1;
            const passed = ev.functional_status.toUpperCase() === 'PASS';
            if (passed) {
              entry.passed += 1;
              if (ev.composite_score !== null) {
                entry.passingQualityScores.push(ev.composite_score);
              }
            }
            grouped.set(ev.candidate_label, entry);
          }
        } catch {
          // Ignore individual task fetch errors while scanning evaluations.
        }
      }

      if (cancelled) return;
      if (grouped.size < 2) {
        setLiveClass([]);
        setLiveTaskCount(0);
        return;
      }

      const computed: ClassStudent[] = Array.from(grouped.entries())
        .slice(0, 5)
        .map(([label, stats]) => {
          const works = Math.round((stats.passed / Math.max(1, stats.total)) * 100);
          const clean =
            stats.passingQualityScores.length > 0
              ? Math.round(
                  stats.passingQualityScores.reduce((a, b) => a + b, 0) /
                    stats.passingQualityScores.length,
                )
              : 0;
          const eyes: ClassStudent['eyes'] =
            works >= 80 ? 'happy' : works < 50 ? 'side' : 'dots';
          return {
            id: label,
            name: label,
            eyes,
            works,
            clean,
            note: {
              works: `${stats.passed} of ${stats.total} solved`,
              clean:
                stats.passingQualityScores.length > 0
                  ? `${clean}% mean passing quality`
                  : 'not graded yet',
            },
          };
        });

      setLiveClass(computed);
      setLiveTaskCount(tasksWithEvals);
    })();

    return () => {
      cancelled = true;
    };
  }, [client, tasks]);

  const students = source === 'live' && liveClass.length >= 2 ? liveClass : SAMPLE_CLASS;
  const activeMode = MODES.find((m) => m.id === modeId) || MODES[0];
  const best = Math.max(...students.map((s) => s[modeId]));

  const modePills: PillOption[] = useMemo(
    () => MODES.map((m) => ({ id: m.id, label: m.label })),
    [],
  );

  return (
    <main className="fb-main">
      <h1 className="fb-h1">The class</h1>
      <p className="fb-lead" aria-live="polite">
        {activeMode.lead}
      </p>

      <div className="fb-toolbar-row">
        <PillGroup
          label="Rank by"
          items={modePills}
          selected={modeId}
          onPick={(id) => setModeId(id as RankingModeId)}
        />

        {liveClass.length >= 2 ? (
          <div className="fb-pills" role="group" aria-label="Class data source">
            <button
              type="button"
              className="fb-pill fb-pill--quiet"
              aria-pressed={source === 'live'}
              onClick={() => setSource('live')}
            >
              {modelMode === 'live' ? 'Live results' : 'Recorded class'} ({liveClass.length})
            </button>
            <button
              type="button"
              className="fb-pill fb-pill--quiet"
              aria-pressed={source === 'sample'}
              onClick={() => setSource('sample')}
            >
              Sample class
            </button>
          </div>
        ) : null}
      </div>

      <div className="fb-classroom">
        <div className="fb-classroom__row">
          <div className="fb-classroom__stage">
            <div className="fb-classroom__floor" aria-hidden="true" />

            {students.map((student, index) => {
              const value = student[modeId];
              const isTop = pillarsReady && value === best;
              const heightPx = pillarsReady ? Math.round(value * PX_PER_POINT) : 0;
              return (
                <div key={student.id} className="fb-student">
                  <div className="fb-student__ribbon">
                    {isTop ? <Ribbon /> : null}
                  </div>
                  <Bot
                    variant="student"
                    eyes={student.eyes}
                    bobDelay={`${(index * 0.35).toFixed(2)}s`}
                    label={`${student.name} bot`}
                    className="fb-student__bot"
                  />
                  <div className="fb-pillar">
                    <div className="fb-pillar__top" aria-hidden="true" />
                    <div className="fb-pillar__front" style={{ height: `${heightPx}px` }}>
                      <div className="fb-pillar__side" aria-hidden="true" />
                      <div className="fb-pillar__score">
                        <span>{value}</span>
                        <small>%</small>
                      </div>
                    </div>
                  </div>
                  <div className="fb-student__label">
                    <div className="fb-student__name">{student.name}</div>
                    <div className="fb-student__note">{student.note[modeId]}</div>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="fb-classroom__teacher">
            <Bubble key={`class-quip-${modeId}`}>{activeMode.quip}</Bubble>
            <Bot
              variant="teacher"
              eyes="look-left"
              pen="none"
              width={104}
              height={130}
              bobDelay="0.6s"
              label="Teacher bot"
            />
            <div className="fb-classroom__teacher-spacer" aria-hidden="true" />
          </div>
        </div>
      </div>

      {/* Screen-reader data table companion for the pillar chart. */}
      <table className="fb-sr-only" aria-label="Model comparison scores">
        <thead>
          <tr>
            <th scope="col">Model</th>
            <th scope="col">Works (%)</th>
            <th scope="col">Clean (%)</th>
          </tr>
        </thead>
        <tbody>
          {students.map((s) => (
            <tr key={s.id}>
              <td>{s.name}</td>
              <td>{s.works}%</td>
              <td>{s.clean}%</td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="fb-footnote">
        <span className="fb-footnote__tag">
          {source === 'live' && liveClass.length >= 2
            ? `${modelMode === 'live' ? 'Live results' : 'Recorded benchmark data'} across ${liveTaskCount} tasks`
            : 'Demonstration data (sample numbers for layout only)'}
        </span>
        <span>
          Works measures hidden tests passed. Clean measures code quality across solved tasks.
        </span>
      </div>
    </main>
  );
}
