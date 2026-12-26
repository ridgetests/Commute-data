import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { toStates, diff, type LineState } from './events';
import { RunTracker, toPredictions } from './runtimes';
import { ArrivalLog, type Arrival } from './arrivals';
import { toCrowdSample, shouldRecord, CROWD_STATIONS, type CrowdRecord } from './crowding';
import { putRaw, sinkConfigured } from './sink';
import { putRelease } from './release';
import { refreshBankHolidays } from './calendar';
import { LIFTS_V2, LIFTS_V1, parseLifts, diffLifts, type LiftOutage } from './lifts';
import { loadHeadwayModel, mergeHeadways, saveHeadwayModel,
  exportForApp as exportHeadways } from './headway';
import { loadModel, mergeObservations, saveModel, exportForApp } from './model';
import { loadScore, scoreRuns, saveScore } from './scoreRuns';

// One long-running collector. GitHub Actions caps a job at 6 hours, so we run four
// a day, each polling for ~5h50m at 60-second cadence. That sidesteps GitHub's
// unreliable short-interval cron and gives continuous minute resolution — free,
// on a public repo.

const KEY = process.env.TFL_APP_KEY;
const MODES = process.env.MODES ?? 'tube,dlr,overground,elizabeth-line';
const RUN_MINUTES = Number(process.env.RUN_MINUTES ?? 340); // 5h40m, safe margin
const INTERVAL_MS = 60_000;

const DATA = join(process.cwd(), 'data');
const day = (d = new Date()) => d.toISOString().slice(0, 10);
const write = (kind: string, rows: unknown[]) => {
  if (!rows.length) return;
  const dir = join(DATA, kind);
  mkdirSync(dir, { recursive: true });
  appendFileSync(join(dir, `${day()}.jsonl`),
    rows.map((r) => JSON.stringify(r)).join('\n') + '\n');
};

async function get(path: string): Promise<any> {
  const sep = path.includes('?') ? '&' : '?';
  const res = await fetch(`https://api.tfl.gov.uk${path}${sep}app_key=${KEY}`);
  if (!res.ok) throw new Error(`TfL ${res.status} ${path}`);
  return res.json();
}

async function main() {
  if (!KEY) { console.error('Set TFL_APP_KEY'); process.exit(1); }

  const lines: any[] = await get(`/Line/Mode/${MODES}`);
  const lineIds: string[] = lines.map((l) => l.id);
  console.log(`Collecting ${lineIds.length} lines for ${RUN_MINUTES} min at 60s cadence.`);

  // Bank holidays, from gov.uk's official feed. Free, no key. Cached to the repo
  // so a network blip can't silently mislabel Boxing Day as a normal Friday.
  const bh = await refreshBankHolidays();
  console.log(`Bank holidays: ${bh.n} known${bh.ok ? '' : ' (from cache — refresh failed)'}`);

  const prev = new Map<string, LineState>();
  const tracker = new RunTracker();
  const arrivalLog = new ArrivalLog();
  const rawArrivals: Arrival[] = [];
  const deadline = Date.now() + RUN_MINUTES * 60_000;
  let polls = 0, events = 0, runs = 0, plats = 0, crowds = 0;
  const rawRuns: any[] = [];
  const rawPlatforms: any[] = [];
  // LIFTS. A step-free route is worthless if the lift is broken — that's not a
  // slower journey, it's a person stranded at the bottom of a staircase. And lift
  // OUTAGE HISTORY is unpublished and ephemeral: which lifts break, how often,
  // for how long, exists nowhere. Same clock as platforms.
  const prevLifts = new Map<string, LiftOutage>();
  let liftEvents = 0;
  let liftFailures = 0;
  let liftReads = 0;
  let liftError = '';
  const LIFT_EVERY = Number(process.env.LIFT_EVERY_POLLS ?? 5);
  // Crowding moves slowly; TfL's own live feed updates every 5 min. Match it.
  const CROWD_EVERY = Number(process.env.CROWD_EVERY_POLLS ?? 5);

  while (Date.now() < deadline) {
    const started = Date.now();
    try {
      // 1) Status → change events only. detail=true gives affectedRoutes/Stops.
      const raw = await get(`/Line/Mode/${MODES}/Status?detail=true`);
      const states = toStates(raw);
      const changes = diff(prev, states, new Date());
      if (changes.length) {
        write('events', changes);
        events += changes.length;
        for (const c of changes) {
          console.log(`  ${c.t} ${c.line}: ${c.from ?? '–'}→${c.to} (${c.cause})` +
            `${c.segments.length ? ` [${c.segments.join('; ')}]` : ''}`);
        }
      }
      for (const s of states) prev.set(s.line, s);

      // 2) Arrivals → observed run times + platform/direction history.
      const preds = [];
      for (const id of lineIds) {
        try { preds.push(...toPredictions(await get(`/Line/${id}/Arrivals`))); }
        catch (e) { /* one line failing shouldn't kill the poll */ }
      }
      const out = tracker.ingest(preds);
      rawArrivals.push(...arrivalLog.ingest(preds));
      // RAW RUN TIMES NO LONGER GO INTO GIT. They accumulate in memory for this
      // job, then: the MODEL (histograms) is merged into the repo, and the RAW is
      // pushed to object storage. Git is not a time-series database, and raw
      // movements would strangle the repo within months — permanently, because
      // git history can't be deleted your way out of.
      rawRuns.push(...out.runs);
      // Platform observations are RAW too — thousands a day, append-only, and they
      // were quietly adding megabytes to git every day. They belong with the run
      // times: aggregated into the model, raw to object storage.
      rawPlatforms.push(...out.platforms);
      runs += out.runs.length;
      plats += out.platforms.length;

      // 3) Crowding — but ONLY the rows that tell us something (see crowding.ts).
      //    On a normal day live crowding is just the historical pattern playing
      //    out, and TfL already publishes that. What nobody has is how the crowd
      //    behaves WHEN THINGS BREAK — where it goes, which stations become
      //    unbearable, how long the surge takes to clear. That cannot be
      //    recovered retrospectively, and it is exactly the moment this app
      //    exists for: if we send everyone via Clapham Junction, Clapham Junction
      //    becomes the new crush.
      if (polls % CROWD_EVERY === 0) {
        const disrupted = [...prev.values()]
          .filter((s) => s.sev < 10)
          .map((s) => s.line);
        const rows: CrowdRecord[] = [];
        for (const st of CROWD_STATIONS) {
          try {
            const sample = toCrowdSample(await get(`/crowding/${st}/Live`), st, new Date());
            if (sample && shouldRecord(sample, disrupted)) {
              rows.push({ ...sample, disruptedLines: disrupted.length ? disrupted : undefined });
            }
          } catch (e) {
            // A few stations have no crowding data (Kensington Olympia,
            // Heathrow T5, Willesden Junction; Monument folds into Bank).
          }
        }
        if (rows.length) { write('crowding', rows); crowds += rows.length; }
      }

      // Lifts, every ~5 min. The endpoint is genuinely flaky — TfL took it offline
      // for a spell in 2025, and ~8% of calls fail. A FAILED CALL IS NOT "ALL
      // LIFTS WORKING", so we count failures and never infer health from silence.
      if (polls % LIFT_EVERY === 0) {
        try {
          let raw: any;
          try { raw = await get(LIFTS_V2.replace('https://api.tfl.gov.uk', '')); }
          catch { raw = await get(LIFTS_V1.replace('https://api.tfl.gov.uk', '')); }
          const outages = parseLifts(raw);
          const evts = diffLifts(prevLifts, outages, new Date(), liftReads === 0);
          liftReads++;
          if (evts.length) { write('lifts', evts); liftEvents += evts.length; }
          prevLifts.clear();
          for (const o of outages) prevLifts.set(`${o.naptan || o.station}~${o.lift}`, o);
        } catch (e) {
          liftFailures++;
          liftError = (e as Error).message;
        }
      }

      polls++;
      if (polls % 30 === 0) {
        console.log(`[${polls} polls] ${events} events · ${runs} run times · ` +
          `${plats} platforms · ${crowds} crowding`);
      }
    } catch (e) {
      console.error('poll failed:', (e as Error).message);
    }

    const wait = INTERVAL_MS - (Date.now() - started);
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
  }

  // ---- MODEL: histograms into git. Bounded, and gets BETTER not BIGGER. ----
  const modelPath = join(process.cwd(), 'data', 'model', 'runtimes.json');
  const model = loadModel(modelPath);

  // SCORE FIRST, then learn. Each new run time is checked against what the model
  // said before it had seen that train. Never allowed to stop the collector.
  try {
    const scorePath = join(process.cwd(), 'docs', 'runtime-score.json');
    const score = loadScore(scorePath);
    const checked = scoreRuns(score, model, rawRuns);
    saveScore(scorePath, score);
    console.log(`Score: ${checked} of ${rawRuns.length} run times checked against the model`);
  } catch (e) {
    console.log(`::warning::Scoring the run times failed: ${(e as Error).message}`);
  }

  const added = mergeObservations(model, rawRuns);
  saveModel(modelPath, model);

  // The artefact the app ships: p50 / p90 per segment per time band.
  const appPath = join(process.cwd(), 'data', 'model', 'app-runtimes.json');
  writeFileSync(appPath, JSON.stringify(exportForApp(model)));

  const cells = Object.keys(model.cells).length;
  if (rawRuns.length > 0 && added === 0) {
    console.log(`\nWARNING: collected ${rawRuns.length} run times but merged 0 into the model — field mismatch or filter bug. INVESTIGATE.`);
  }
  console.log(`\nModel: +${added} observations → ${cells} segment×band cells`);

  // ---- HEADWAY MODEL: the "three-train wait". Derived from the SAME run
  //      observations — no new collection, and it works on data already banked.
  const hwPath = join(process.cwd(), 'data', 'model', 'headways.json');
  const hw = loadHeadwayModel(hwPath);
  const hwAdded = mergeHeadways(hw, rawRuns);
  saveHeadwayModel(hwPath, hw);
  writeFileSync(
    join(process.cwd(), 'data', 'model', 'app-headways.json'),
    JSON.stringify(exportHeadways(hw)),
  );
  console.log(`Headways: +${hwAdded} gaps → ${Object.keys(hw.cells).length} cells`);
  console.log(`Lifts: ${liftReads} good reads · ${prevLifts.size} out now · ${liftEvents} change(s)` +
    (liftFailures ? ` · ⚠️ ${liftFailures} failed (last: ${liftError})` : ''));
  if (liftReads === 0) console.log('::warning::Lifts: not one good read this run. Lift data is being lost.');

  // ---- RAW: kept as GitHub release files (free, outside git history), or in R2
  //      if someone sets that up. TfL data only: see release.ts. ----
  rawArrivals.push(...arrivalLog.flush());
  const endedAt = new Date();
  const stamp = endedAt.toISOString().slice(0, 13);
  const keep = (kind: string, rows: unknown[]) => (sinkConfigured()
    ? putRaw(`raw/${kind}/${stamp}.jsonl.gz`, rows)
    : putRelease(kind, rows, endedAt));
  for (const [kind, rows] of [['runtimes', rawRuns], ['platforms', rawPlatforms], ['arrivals', rawArrivals]] as const) {
    const r = await keep(kind, rows);
    console.log(`Raw ${kind}: ${rows.length} records, ${(r.bytes / 1e6).toFixed(2)} MB → ${r.where}`);
    if (!r.ok) console.log(`::warning::Raw ${kind} records were lost this run: ${r.where}`);
  }

  console.log(`\nDone. ${polls} polls · ${events} events · ${runs} run times · ` +
    `${plats} platforms · ${crowds} crowding rows`);

  // DIAGNOSTIC: run-time bounds rejects. If genuine long hops are being dropped,
  // the long-reject histogram tapers smoothly just past MAX_RUN (600s); a wall of
  // rejects far out (>20 min) is vanish/reappear noise, not hops. Tune MIN_RUN/
  // MAX_RUN in runtimes.ts from this, don't guess.
  const rj = tracker.rejects;
  if (rj.short || rj.long) {
    console.log(`\nRun-time bounds rejects — short (<${40}s): ${rj.short} · ` +
      `long (>${600}s, <1h): ${rj.long}`);
    const hist = [...rj.longHist.entries()].sort((a, b) => a[0] - b[0]);
    console.log('  long-reject histogram (60s buckets, seconds → count):');
    console.log('   ' + hist.map(([s, c]) => `${s}:${c}`).join('  '));
    const byLine = [...rj.longByLine.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8);
    console.log('  long rejects by line: ' + byLine.map(([l, c]) => `${l}:${c}`).join('  '));
  }
}

main();
