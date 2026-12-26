import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { dateOf } from './calendar';
import { bandOf, percentile, type RunModel, type Observation } from './model';

// SCORING THE RUN TIMES. Did the trains do what we said they would?
//
// Every run, BEFORE the new run times are merged into the model, each one is
// checked against what the model already said for that stretch at that hour:
// was it within the typical time (p50), and within the bad-day time (p90)?
// The model has never seen these trains, so this is an honest test.
//
// If "bad day" means anything, about 9 trains in 10 should come in within it.
// A line where it is 7 in 10 is a line where the app's "could be" time is too
// kind, and an arrive-by promise built on it would be broken.
//
// Stored per London day, per line. Counts only — bounded, and nothing raw.

export const SCORE_MIN_N = 20;      // the same bar the app's figures clear
export const SCORE_KEEP_DAYS = 120;
const HALF_BUCKET = 7.5;            // p50/p90 are mid-points of 15 s buckets

export interface LineScore {
  n: number;        // run times checked
  in50: number;     // at or under the typical time
  in90: number;     // at or under the bad-day time
  over: number;     // seconds over the bad-day time, summed over those that were
  absErr: number;   // seconds away from the typical time, summed
}
export interface RunScore {
  note: string;
  updatedAt: string;
  minObservations: number;
  days: Record<string, Record<string, LineScore>>;   // London date → line → score
}

const NOTE = 'Each run time is checked against the model as it stood BEFORE that '
  + 'run time was added. n = run times checked; in50 / in90 = how many were at or '
  + 'under the typical / bad-day time; over = seconds beyond the bad-day time, '
  + 'summed; absErr = seconds from the typical time, summed. A sound model has '
  + 'in90/n near 0.9 and in50/n near 0.5 (a little above, as times are in 15 s steps).';

export const emptyScore = (): RunScore =>
  ({ note: NOTE, updatedAt: new Date().toISOString(), minObservations: SCORE_MIN_N, days: {} });

export function loadScore(path: string): RunScore {
  if (!existsSync(path)) return emptyScore();
  try {
    const s = JSON.parse(readFileSync(path, 'utf8')) as RunScore;
    return s && typeof s.days === 'object' && s.days ? { ...emptyScore(), days: s.days } : emptyScore();
  } catch {
    return emptyScore();
  }
}

// Score, do not merge. Call this BEFORE mergeObservations. Returns how many
// run times had a prediction to be checked against.
export function scoreRuns(score: RunScore, model: RunModel, obs: Observation[]): number {
  let checked = 0;
  for (const o of obs) {
    if (!Number.isFinite(o.sec) || o.sec <= 0) continue;
    const cell = model.cells[`${o.line}|${o.from}|${o.to}|${bandOf(o.dep)}`];
    if (!cell || cell.n < SCORE_MIN_N) continue;      // we said nothing: nothing to score
    const p50 = percentile(cell, 0.5), p90 = percentile(cell, 0.9);
    if (p50 === null || p90 === null) continue;
    const day = (score.days[dateOf(o.dep)] ??= {});
    const s = (day[o.line] ??= { n: 0, in50: 0, in90: 0, over: 0, absErr: 0 });
    s.n++;
    if (o.sec < p50 + HALF_BUCKET) s.in50++;
    if (o.sec < p90 + HALF_BUCKET) s.in90++;
    else s.over += Math.round(o.sec - p90);
    s.absErr += Math.round(Math.abs(o.sec - p50));
    checked++;
  }
  // Bounded: keep the most recent days only.
  const days = Object.keys(score.days).sort();
  for (const d of days.slice(0, Math.max(0, days.length - SCORE_KEEP_DAYS))) delete score.days[d];
  score.updatedAt = new Date().toISOString();
  return checked;
}

export function saveScore(path: string, score: RunScore): void {
  writeFileSync(path, JSON.stringify(score, null, 1) + '\n');
}
