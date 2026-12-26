import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { toStates, diff, classifyCause, extractSegments, type LineState } from './src/events';
import { RunTracker, type Prediction } from './src/runtimes';
import { parseLifts, diffLifts, type LiftOutage } from './src/lifts';
import { watches, recovery } from './src/recovery';
import { ArrivalLog, type Arrival } from './src/arrivals';
import { emptyModel, mergeObservations } from './src/model';
import { emptyScore, scoreRuns, SCORE_KEEP_DAYS } from './src/scoreRuns';

// Proves the whole pipeline offline — no key, no network.

let bad = 0;
const ok = (label: string, cond: boolean, got?: unknown) => {
  console.log(`  ${cond ? '✓' : '✗'} ${label}${cond ? '' : `  — got: ${JSON.stringify(got)}`}`);
  if (!cond) bad++;
};

console.log('\nCause taxonomy');
ok('signal failure', classifyCause('an earlier signal failure at Liverpool Street') === 'signal-failure');
ok('person on track', classifyCause('a person on the track at Oval') === 'person-on-track');
ok('fire alert', classifyCause('while we respond to a fire alert at Stratford') === 'fire-alert');
ok('weather', classifyCause('due to adverse weather conditions') === 'weather');
ok('good service = none', classifyCause('') === 'none');

console.log('\nSegment extraction (the cry-wolf fix)');
const segs = extractSegments(
  'No service between Whitechapel and Shenfield and SEVERE DELAYS between Abbey Wood and Hayes & Harlington while we respond to a fire alert at Stratford.',
);
ok('finds both affected sections', segs.length === 2, segs);
ok('first is Whitechapel — Shenfield', segs[0] === 'Whitechapel — Shenfield', segs[0]);

console.log('\nEvent log (writes on change only)');
const raw = JSON.parse(readFileSync(join(process.cwd(), 'fixtures/status.sample.json'), 'utf8'));
const states = toStates(raw);
const prev = new Map<string, LineState>();

const first = diff(prev, states, new Date('2026-07-11T18:00:00Z'));
ok('first poll logs all 3 lines', first.length === 3, first.length);
ok('central classified as signal-failure',
  first.find((e) => e.line === 'central')?.cause === 'signal-failure');
ok('central has a segment', (first.find((e) => e.line === 'central')?.segments.length ?? 0) > 0);
ok('elizabeth keeps affectedStops',
  (first.find((e) => e.line === 'elizabeth')?.stops.length ?? 0) === 2);

for (const s of states) prev.set(s.line, s);
const second = diff(prev, states, new Date('2026-07-11T18:01:00Z'));
ok('unchanged poll writes NOTHING', second.length === 0, second.length);

const worse: LineState[] = states.map((s) =>
  s.line === 'victoria' ? { ...s, sev: 6, cause: 'weather' as const } : s);
const third = diff(prev, worse, new Date('2026-07-11T18:02:00Z'));
ok('only the changed line is logged', third.length === 1 && third[0].line === 'victoria', third);
ok('records the transition 10 to 6', third[0]?.from === 10 && third[0]?.to === 6);

console.log('\nObserved run times + direction/platform');
const t = new RunTracker();
const base = Date.parse('2026-07-11T18:00:00Z');
const p = (station: string, eta: number): Prediction => ({
  vehicleId: '204', naptanId: station, lineId: 'victoria',
  expectedArrival: new Date(base + eta * 1000).toISOString(),
  platformName: 'Northbound - Platform 1',
  towards: 'Walthamstow Central', direction: 'inbound',
});

const r1 = t.ingest([p('VXL', 60), p('PCO', 180)], base);
ok('captures platform + direction', r1.platforms.length === 2, r1.platforms.length);
ok('direction is recorded', r1.platforms[0]?.towards === 'Walthamstow Central');

const r2 = t.ingest([p('PCO', 180)], base + 60_000);
ok('no run time yet (one arrival only)', r2.runs.length === 0, r2.runs.length);

const r3 = t.ingest([], base + 200_000);
ok('derives one observed run time', r3.runs.length === 1, r3.runs);
ok('Vauxhall to Pimlico = 120s', r3.runs[0]?.seconds === 120, r3.runs[0]?.seconds);
ok('run time carries direction', r3.runs[0]?.towards === 'Walthamstow Central');

console.log('\nLifts (TfL v2 format)');
const lifts = parseLifts([
  { stationUniqueId: '940GZZDLPOP', disruptedLiftUniqueIds: ['940GZZDLPOP-Lift-1', '940GZZDLPOP-Lift-2'], message: 'Poplar: no step-free access' },
  { stationUniqueId: 'HUBLBG', disruptedLiftUniqueIds: [], message: 'London Bridge: no step-free access' },
]);
ok('one row per broken lift', lifts.length === 3, lifts);
ok('keeps station and lift ids', lifts[1].naptan === '940GZZDLPOP' && lifts[1].lift === '940GZZDLPOP-Lift-2');
ok('empty list = no outages', parseLifts([]).length === 0);
let threw = 0;
for (const x of [[{ somethingNew: 1 }], { error: 'x' }, null]) { try { parseLifts(x); } catch { threw++; } }
ok('unreadable reply is an error, not "all fine"', threw === 3, threw);
const lk = new Map<string, LiftOutage>();
const l0 = diffLifts(lk, lifts, new Date(base), true);
ok('first look is marked as already out', l0.length === 3 && l0.every((e) => e.alreadyOut));
for (const o of lifts) lk.set(`${o.naptan || o.station}~${o.lift}`, o);
const l1 = diffLifts(lk, lifts.slice(1), new Date(base));
ok('a repaired lift is logged once', l1.length === 1 && l1[0].state === 'restored', l1);

console.log('\nHow long disruptions last');
const at = (m: number) => new Date(base + m * 60_000).toISOString();
const boot = (m: number, sev = 10) => ['a', 'b', 'c', 'd', 'e'].map((line) => ({ t: at(m), line, from: null, to: sev }));
const isBad = (s: number) => s < 10;
const w = watches([
  ...boot(0),
  { t: at(10), line: 'a', from: 10, to: 6 }, { t: at(40), line: 'a', from: 6, to: 10 },
  { t: at(80), line: 'b', from: 10, to: 6 },           // collector dies at 100
  ...boot(500, 6),                                     // back up: everything already bad
  { t: at(510), line: 'c', from: 6, to: 10 },          // start never seen: must not count
], [at(100), at(520)], isBad);
ok('counts only starts we saw', w.length === 2, w);
ok('full disruption = 30 min', w.some((x) => x.ended && x.minutes === 30));
ok('a gap is "at least 20 min", not 420', w.some((x) => !x.ended && x.minutes === 20), w);
const mk = (minutes: number, ended: boolean) => ({ minutes, ended, event: { t: '', line: '' } });
ok('median, all seen', recovery([10, 20, 30, 40, 50, 60, 70, 80, 90, 100].map((m) => mk(m, true))).medianMin === 50);
ok('too few left to call the worst case', recovery([10, 20, 30, 40, 50, 60, 70, 80, 90, 100].map((m) => mk(m, true))).p90Min === null);
ok('no ends seen = no answer', recovery([mk(50, false), mk(60, false)]).medianMin === null);

console.log('\nThe arrivals log (a flickering feed must not break trains)');
{
  // 40 trains, 2 min apart, 12 stops, 2 min a hop. The feed drops 5% of its
  // predictions for one poll each, and the whole line for one poll.
  const T0 = Date.parse('2026-12-01T08:00:00Z');
  const due = (v: number, s: number) => T0 + (v * 2 + s * 2 + 1) * 60_000 + 17_000;
  let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const log = new ArrivalLog(), got: Arrival[] = [];
  let now = T0;
  for (; now < T0 + 110 * 60_000; now += 60_000) {
    const preds: Prediction[] = [];
    if (now !== T0 + 40 * 60_000) for (let v = 0; v < 40; v++) for (let s = 0; s < 12; s++) {
      if (due(v, s) > now && due(v, s) < now + 30 * 60_000 && rnd() >= 0.05) {
        preds.push({ vehicleId: `v${v}`, naptanId: `S${s}`, lineId: 'x', expectedArrival: new Date(due(v, s)).toISOString() });
      }
    }
    got.push(...log.ingest(preds, now));
  }
  got.push(...log.flush(now));
  const keys = new Set(got.map((a) => `${a.v}|${a.station}`));
  ok('every train at every stop, once', got.length === 480 && keys.size === 480, [got.length, keys.size]);
  ok('every time right', got.every((a) => Date.parse(a.t) === due(+a.v.slice(1), +a.station.slice(1))));
  ok('less certain ones are marked', got.some((a) => a.early) && got.filter((a) => a.early).length < 60, got.filter((a) => a.early).length);
  const end = new ArrivalLog();
  end.ingest([{ vehicleId: 'v', naptanId: 'S', lineId: 'x', expectedArrival: new Date(T0 + 600_000).toISOString() }], T0);
  ok('a train still due when the run ends is not filed', end.flush(T0 + 60_000).length === 0);
}

console.log('\nScoring the run times');
{
  const dep = (d: number, h = 8) => `2026-07-${String(d).padStart(2, '0')}T${String(h).padStart(2, '0')}:10:00.000Z`;
  const run = (sec: number, d = 14, line = 'x') => ({ line, from: 'A', to: 'B', dep: dep(d), sec });
  const m = emptyModel();
  // 100 past trains on a weekday: 85 take 2 min, 15 take 5 min.
  mergeObservations(m, [...Array(85).fill(0).map(() => run(120, 13)), ...Array(15).fill(0).map(() => run(300, 13))]);
  const sc = emptyScore();
  const n = scoreRuns(sc, m, [run(118), run(125), run(200), run(310), run(400), run(-1), { ...run(120), to: 'Z' }]);
  const x = sc.days['2026-07-14']?.x;
  ok('checks only stretches the model speaks for', n === 5 && x?.n === 5, [n, x]);
  ok('typical time: 2 of 5 within', x?.in50 === 2, x);
  ok('bad-day time: 4 of 5 within, the 400 s train is over', x?.in90 === 4 && (x?.over ?? 0) > 90, x);
  const before = JSON.stringify(m.cells);
  ok('scoring does not teach the model', JSON.stringify(m.cells) === before && m.cells['x|A|B|wd-09'].n > 99, Object.keys(m.cells));
  const thin = emptyModel();
  mergeObservations(thin, Array(19).fill(0).map(() => run(120, 13)));
  ok('under 20 past trains: nothing scored', scoreRuns(emptyScore(), thin, [run(120)]) === 0);
  const long = emptyScore();
  for (let d = 0; d < SCORE_KEEP_DAYS + 30; d++) long.days[new Date(Date.UTC(2026, 0, 1 + d)).toISOString().slice(0, 10)] = {};
  scoreRuns(long, m, [run(120)]);
  ok('keeps a bounded number of days, newest kept', Object.keys(long.days).length === SCORE_KEEP_DAYS && !!long.days['2026-07-14'], Object.keys(long.days).length);
}

console.log(bad === 0 ? '\n✓ all checks passed\n' : `\n✗ ${bad} FAILED\n`);
process.exitCode = bad ? 1 : 0;
