import { useEffect, useMemo, useState } from 'react';
import type { ForgeBenchApiClient } from '../api/client';
import type { CandidateEvaluationDetail, TaskSummary } from '../api/types';
import {
  Bot,
  Bubble,
  MarkedCode,
  PillGroup,
  type MarkedCodeRow,
  type PillOption,
} from '../components/ForgeBotKit';

interface VerdictBlock {
  answer: string;
  good: boolean | null;
  why: string;
}

interface ReportStudent {
  id: string;
  label: string;
  taskTitle: string;
  quip: string;
  stamp: string;
  stampDelay: number;
  works: VerdictBlock;
  clean: VerdictBlock;
  lines: MarkedCodeRow[];
}

const SAMPLE_STUDENTS: ReportStudent[] = [
  {
    id: 'a',
    label: 'Model A',
    taskTitle: 'checkout promo codes',
    quip: 'neat work!',
    stamp: 'CLEAN SOLVE',
    stampDelay: 2.2,
    works: {
      answer: 'yes',
      good: true,
      why: 'Visible tests 6/6, hidden tests 6/6, and nothing else broke.',
    },
    clean: {
      answer: 'yes',
      good: true,
      why: 'Matches the size of the reference solution with zero quality notes.',
    },
    lines: [
      { code: 'def apply_promo(self, code, now):', note: '', kind: '' },
      { code: '    promo = self.store.get_promotion(code)', note: '', kind: '' },
      { code: '    if promo is None or promo.expires_at <= now:', note: 'exact boundary, nice', kind: 'good' },
      { code: '        raise PromotionError(code)', note: '', kind: '' },
      { code: '    if promo.single_use and self.store.used(code):', note: 'once means once', kind: 'good' },
      { code: '        raise PromotionError(code)', note: '', kind: '' },
      { code: '    return self.subtotal * promo.percent_off // 100', note: 'short and clear', kind: 'good' },
    ],
  },
  {
    id: 'b',
    label: 'Model B',
    taskTitle: 'checkout promo codes',
    quip: 'right answer, too many words',
    stamp: 'WORKS, TRIM IT',
    stampDelay: 2.8,
    works: {
      answer: 'yes',
      good: true,
      why: 'Visible tests 6/6, hidden tests 6/6, and nothing else broke.',
    },
    clean: {
      answer: '3 cuts',
      good: false,
      why: '2.5x the reference size: a factory nobody needs, a repeated check, and a comment that echoes the code.',
    },
    lines: [
      { code: 'class PromoValidatorFactory:', note: 'a factory for one class?', kind: 'bad' },
      { code: '    def build(self): return PromoValidator()', note: '', kind: '' },
      { code: 'def apply_promo(self, code, now):', note: '', kind: '' },
      { code: '    # get the promotion from the store', note: 'says what the code says', kind: 'bad' },
      { code: '    promo = self.store.get_promotion(code)', note: '', kind: '' },
      { code: '    v = PromoValidatorFactory().build()', note: '', kind: '' },
      { code: '    if not v.is_valid(promo, now): raise PromotionError(code)', note: 'expiry checked', kind: 'good' },
      { code: '    if promo.expires_at <= now: raise PromotionError(code)', note: 'same check twice', kind: 'bad' },
      { code: '    return self.subtotal * promo.percent_off // 100', note: '', kind: '' },
    ],
  },
  {
    id: 'c',
    label: 'Model C',
    taskTitle: 'checkout promo codes',
    quip: 'passes your test, fails mine',
    stamp: 'TRY AGAIN',
    stampDelay: 1.8,
    works: {
      answer: 'no',
      good: false,
      why: 'Visible tests 6/6, but hidden tests 1/6: it memorised the example.',
    },
    clean: {
      answer: 'not graded',
      good: null,
      why: 'Cleanliness only counts after the code passes hidden tests.',
    },
    lines: [
      { code: 'def apply_promo(self, code, now):', note: 'now is never used', kind: 'remark' },
      { code: '    if code == "SAVE10":', note: 'only knows the example', kind: 'bad' },
      { code: '        return self.subtotal // 10', note: '', kind: '' },
      { code: '    raise PromotionError(code)', note: 'every other code fails', kind: 'remark' },
    ],
  },
];

function buildLiveStudent(
  detail: CandidateEvaluationDetail,
  taskTitle: string,
  patchText: string,
): ReportStudent {
  const ev = detail.evaluation;
  const qr = detail.quality_report;
  const passed = ev.functional_status.toUpperCase() === 'PASS';
  const findings = qr?.findings || [];
  const actionable = findings.filter((f) => f.severity === 'block' || f.severity === 'review');

  const addedLines = patchText
    .split('\n')
    .filter((line) => line.startsWith('+') && !line.startsWith('+++'))
    .map((line) => line.slice(1))
    .slice(0, 10);

  const rows: MarkedCodeRow[] = [];
  if (addedLines.length > 0) {
    addedLines.forEach((codeLine, idx) => {
      const finding = findings[idx];
      if (finding) {
        const shortNote =
          finding.evidence.length > 38 ? `${finding.evidence.slice(0, 35)}...` : finding.evidence;
        rows.push({
          code: codeLine,
          note: shortNote,
          kind:
            finding.severity === 'block' || finding.severity === 'review' ? 'bad' : 'remark',
        });
      } else if (passed && idx === addedLines.length - 1 && actionable.length === 0) {
        rows.push({ code: codeLine, note: 'clean and minimal', kind: 'good' });
      } else {
        rows.push({ code: codeLine, note: '', kind: '' });
      }
    });
  } else {
    rows.push({
      code: '# Candidate patch stored in content-addressed artifact store',
      note: passed ? 'patch verified' : 'failed functional checks',
      kind: passed ? 'good' : 'remark',
    });
  }

  const ratio = qr?.minimality.ratio_to_comparator;
  const ratioText =
    ratio !== null && ratio !== undefined ? `${ratio.toFixed(2)}x the reference size.` : '';

  const works: VerdictBlock = passed
    ? {
        answer: 'yes',
        good: true,
        why: `Functional status is ${ev.functional_status}. Hidden tests and regression checks passed.`,
      }
    : {
        answer: 'no',
        good: false,
        why: `Functional status is ${ev.functional_status}. Excluded from ranking until tests pass.`,
      };

  // Enforce ForgeBench invariant: clean is only graded once the code works.
  const clean: VerdictBlock = !passed
    ? {
        answer: 'not graded',
        good: null,
        why: 'Cleanliness only counts after the code passes hidden tests.',
      }
    : actionable.length === 0
      ? {
          answer: 'yes',
          good: true,
          why: `${ratioText} Quality status is ${ev.quality_status} with zero review or block findings.`.trim(),
        }
      : {
          answer: `${actionable.length} ${actionable.length === 1 ? 'cut' : 'cuts'}`,
          good: false,
          why: `${ratioText} ${actionable.length} findings flagged (${actionable.map((f) => f.rule_id).slice(0, 3).join(', ')}).`.trim(),
        };

  const quip = !passed
    ? 'fails the hidden tests'
    : actionable.length === 0
      ? 'neat work!'
      : 'right answer, trim the extras';

  const stamp = !passed ? 'TRY AGAIN' : actionable.length === 0 ? 'CLEAN SOLVE' : 'WORKS, TRIM IT';
  const notedCount = rows.filter((r) => r.kind !== '').length;

  return {
    id: ev.id,
    label: ev.candidate_label,
    taskTitle,
    quip,
    stamp,
    stampDelay: Number((0.6 + notedCount * 0.55).toFixed(2)),
    works,
    clean,
    lines: rows,
  };
}

export function ReportCardScreen({
  client,
  tasks,
  modelMode = 'recorded',
}: {
  client: ForgeBenchApiClient;
  tasks: TaskSummary[];
  modelMode?: 'recorded' | 'live';
}) {
  const [liveStudents, setLiveStudents] = useState<ReportStudent[]>([]);
  const [mode, setMode] = useState<'sample' | 'live'>('sample');
  const [selectedId, setSelectedId] = useState<string>(SAMPLE_STUDENTS[0].id);

  // Check certified tasks for real evaluated candidate patches.
  useEffect(() => {
    const certified = tasks.filter((t) => t.state === 'CERTIFIED');
    if (certified.length === 0) {
      setLiveStudents([]);
      return;
    }

    let cancelled = false;
    (async () => {
      for (const task of certified.slice(0, 4)) {
        try {
          const list = await client.listEvaluations(task.task_id, task.version);
          if (list.items.length === 0) continue;

          const details = await Promise.all(
            list.items.slice(0, 5).map(async (item) => {
              const det = await client.getEvaluation(item.id);
              let patchText = '';
              try {
                patchText = await client.getArtifactText(det.evaluation.candidate_patch_hash);
              } catch {
                patchText = '';
              }
              return buildLiveStudent(det, task.family_id.replace(/-/g, ' '), patchText);
            }),
          );
          if (!cancelled && details.length > 0) {
            setLiveStudents(details);
            return;
          }
        } catch {
          // Continue checking next certified task if an endpoint returns an error.
        }
      }
      if (!cancelled) setLiveStudents([]);
    })();

    return () => {
      cancelled = true;
    };
  }, [client, tasks]);

  const students = mode === 'live' && liveStudents.length > 0 ? liveStudents : SAMPLE_STUDENTS;
  const student = students.find((s) => s.id === selectedId) || students[0];

  const pillItems: PillOption[] = useMemo(
    () => students.map((s) => ({ id: s.id, label: s.label })),
    [students],
  );

  function switchMode(next: 'sample' | 'live') {
    setMode(next);
    const nextList = next === 'live' && liveStudents.length > 0 ? liveStudents : SAMPLE_STUDENTS;
    setSelectedId(nextList[0].id);
  }

  return (
    <main className="fb-main">
      <h1 className="fb-h1">Report card</h1>
      <p className="fb-lead">
        {mode === 'live' && liveStudents.length > 0
          ? 'Evaluated candidate submissions graded line by line against the frozen policy.'
          : 'Three AI models handed in the same task. The teacher marks every line.'}
      </p>

      <div className="fb-toolbar-row">
        <PillGroup
          label="Pick a student"
          items={pillItems}
          selected={student.id}
          onPick={setSelectedId}
        />

        {liveStudents.length > 0 ? (
          <div className="fb-pills" role="group" aria-label="Report card data source">
            <button
              type="button"
              className="fb-pill fb-pill--quiet"
              aria-pressed={mode === 'live'}
              onClick={() => switchMode('live')}
            >
              {modelMode === 'live' ? 'Live results' : 'Recorded evaluations'} ({liveStudents.length})
            </button>
            <button
              type="button"
              className="fb-pill fb-pill--quiet"
              aria-pressed={mode === 'sample'}
              onClick={() => switchMode('sample')}
            >
              Sample submissions
            </button>
          </div>
        ) : null}
      </div>

      <div className="fb-desk">
        <Bubble key={`quip-${student.id}`} className="fb-desk__quip" ariaLive="polite">
          {student.quip}
        </Bubble>
        <Bot
          variant="teacher"
          pen="left"
          width={114}
          height={142}
          label="Teacher bot"
          className="fb-desk__teacher"
        />

        <article className="fb-card" aria-labelledby="card-student">
          <div className="fb-card__head">
            <div className="fb-card__field">
              <span className="fb-card__field-label">Student</span>
              <span className="fb-card__field-value" id="card-student">
                {student.label}
              </span>
            </div>
            <div className="fb-card__field">
              <span className="fb-card__field-label">Task</span>
              <span className="fb-card__field-value">{student.taskTitle}</span>
            </div>
          </div>

          <div className="fb-card__body">
            <div className="fb-card__code">
              <MarkedCode
                key={`code-${student.id}`}
                rows={student.lines}
                firstDelay={0.3}
                stepDelay={0.55}
              />
            </div>

            <div className="fb-card__verdicts">
              <div>
                <div className="fb-verdict__q">Does it work?</div>
                <div
                  className={`fb-verdict__a ${
                    student.works.good === true
                      ? 'is-good'
                      : student.works.good === false
                        ? 'is-bad'
                        : ''
                  }`.trim()}
                >
                  {student.works.answer}
                </div>
                <div className="fb-verdict__why">{student.works.why}</div>
              </div>

              <div>
                <div className="fb-verdict__q">Is it clean?</div>
                <div
                  className={`fb-verdict__a ${
                    student.clean.good === true
                      ? 'is-good'
                      : student.clean.good === false
                        ? 'is-bad'
                        : ''
                  }`.trim()}
                >
                  {student.clean.answer}
                </div>
                <div className="fb-verdict__why">{student.clean.why}</div>
              </div>

              <div
                key={`stamp-${student.id}`}
                className="fb-stamp fb-a-stamp"
                style={{ animationDelay: `${student.stampDelay}s` }}
              >
                {student.stamp}
              </div>
            </div>
          </div>
        </article>
      </div>

      <div className="fb-footnote">
        <span className="fb-footnote__tag">
          {mode === 'live' && liveStudents.length > 0 ? (modelMode === 'live' ? 'Live results' : 'Recorded benchmark data') : 'Demonstration data'}
        </span>
        <span>
          Works means hidden tests pass with no regressions. Clean is graded only after the code
          works.
        </span>
      </div>
    </main>
  );
}
