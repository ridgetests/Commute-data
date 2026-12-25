// HOW LONG DOES IT LAST? — answered only from what we actually watched.
//
// The old median took "first time we saw it" to "first time we saw it gone". But
// the collector is not always running, and it starts each run with no memory. A
// 30-minute fault that cleared during a 4-hour hole was logged as 4 hours.
// Measured 25 Dec 2026: that inflated the typical disruption from ~72 to 252 min.
//
// So: only count disruptions whose START we saw. Follow each one until we see it
// end, or until the collector stops watching. The second kind is not thrown away
// (that would bias short, because long ones are the ones we lose) — it counts as
// "lasted at least this long". That is a standard Kaplan-Meier estimate.
export interface StatusEvent { t: string; line: string; from?: number | null; to?: number }
export interface Watch { minutes: number; ended: boolean; event: StatusEvent }
export interface Recovery {
  watched: number;          // starts we saw
  ended: number;            // ...of which we also saw the end
  medianMin: number | null; // null = we never watched long enough to say
  p90Min: number | null;
}

// A run begins by logging every line at once, all with from = null.
const RESTART_LINES = 5;
// Below this many still being watched, one incident swings the answer. Say nothing.
const MIN_STILL_WATCHED = 5;

export function watches(
  events: StatusEvent[], heartbeats: string[], disrupted: (sev: number) => boolean,
): Watch[] {
  const evs = [...events].filter((e) => e.t && e.to !== undefined)
    .sort((a, b) => (a.t < b.t ? -1 : a.t > b.t ? 1 : 0));
  const nulls = new Map<string, number>();
  for (const e of evs) if (e.from == null) nulls.set(e.t, (nulls.get(e.t) ?? 0) + 1);
  const isRestart = (t: string) => (nulls.get(t) ?? 0) >= RESTART_LINES;

  // Every moment we know the collector was alive, in order.
  const alive = [...new Set([...heartbeats, ...evs.map((e) => e.t)])].sort();
  let k = 0;
  let lastAlive = '';
  const open = new Map<string, StatusEvent>();
  const out: Watch[] = [];
  const mins = (a: string, b: string) => (Date.parse(b) - Date.parse(a)) / 60000;
  const stopWatching = () => {
    for (const s of open.values()) {
      out.push({ minutes: Math.max(0, mins(s.t, lastAlive)), ended: false, event: s });
    }
    open.clear();
  };

  let current = '';
  for (const e of evs) {
    if (e.t !== current) {
      current = e.t;
      while (k < alive.length && alive[k] < e.t) lastAlive = alive[k++];
      if (isRestart(e.t)) stopWatching();
    }
    const now = disrupted(e.to!);
    const s = open.get(e.line);
    if (s && !now) {
      out.push({ minutes: mins(s.t, e.t), ended: true, event: s });
      open.delete(e.line);
    } else if (!s && now && e.from != null && !disrupted(e.from)) {
      open.set(e.line, e);
    }
  }
  if (alive.length) lastAlive = alive[alive.length - 1];
  stopWatching();
  return out;
}

export function recovery(ws: Watch[]): Recovery {
  const s = [...ws].sort((a, b) => a.minutes - b.minutes || Number(b.ended) - Number(a.ended));
  let still = 1;
  let atRisk = s.length;
  let medianMin: number | null = null;
  let p90Min: number | null = null;
  for (const w of s) {
    if (atRisk < MIN_STILL_WATCHED) break;
    if (w.ended) still *= 1 - 1 / atRisk;
    atRisk--;
    if (medianMin === null && still <= 0.5 + 1e-9) medianMin = Math.round(w.minutes);
    if (p90Min === null && still <= 0.1 + 1e-9) p90Min = Math.round(w.minutes);
  }
  return { watched: s.length, ended: s.filter((w) => w.ended).length, medianMin, p90Min };
}
