import type { Prediction } from './runtimes';

// THE ARRIVALS LOG. One record per train per stop, with the train's own id, so
// a whole train can be followed from stop to stop.
//
// Why it exists beside RunTracker: TfL's feed drops a prediction for a poll now
// and then and brings it back. RunTracker reads the first disappearance as "the
// train has arrived", which files stops too early, breaks the chain of hops and
// leaves trains out of the gaps between trains. Here a stop is only filed once
// the prediction has stayed away until after the train was due.
//
// Raw and additive: nothing in the models reads this yet.

export interface Arrival {
  t: string;            // when the train reached the stop (last expected time seen)
  line: string;
  station: string;
  v: string;            // TfL's vehicle id: unique within a line, reused over a day
  towards?: string;
  direction?: string;
  platform?: string;
  early?: number;       // last seen this many seconds before it was due: less certain
}

interface Seen { at: number; last: number; p: Prediction; }

const SETTLE_MS = 120_000;     // how long past due before we believe it has gone
const CERTAIN_MS = 90_000;     // seen this close to its due time = a firm arrival

export class ArrivalLog {
  private open = new Map<string, Seen>();

  // Feed one poll. Returns the arrivals that have now settled.
  ingest(preds: Prediction[], now = Date.now()): Arrival[] {
    for (const p of preds) {
      const at = Date.parse(p.expectedArrival);
      if (!p.vehicleId || !p.naptanId || !Number.isFinite(at)) continue;
      this.open.set(`${p.lineId}|${p.vehicleId}|${p.naptanId}`, { at, last: now, p });
    }
    return this.settle(now, SETTLE_MS);
  }

  // The run is ending: file what was already due, drop what never happened.
  flush(now = Date.now()): Arrival[] {
    const out = this.settle(now, 0);
    this.open.clear();
    return out;
  }

  private settle(now: number, wait: number): Arrival[] {
    const out: Arrival[] = [];
    for (const [k, s] of this.open) {
      if (s.last === now && wait > 0) continue;       // still on the board
      if (now < s.at + wait) continue;                // not due yet: it may come back
      this.open.delete(k);
      const early = s.at - s.last;
      out.push({
        t: new Date(s.at).toISOString(), line: s.p.lineId, station: s.p.naptanId, v: s.p.vehicleId,
        towards: s.p.towards, direction: s.p.direction, platform: s.p.platformName,
        ...(early > CERTAIN_MS ? { early: Math.round(early / 1000) } : {}),
      });
    }
    return out.sort((a, b) => a.t.localeCompare(b.t));
  }
}
