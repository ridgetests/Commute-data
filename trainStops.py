#!/usr/bin/env python3
"""
trainStops.py: every stop of every booked train at the stations we watch.

People know their own stop, not where the train finishes. The archive records only
the final destination, so the stops come from the timetable.

  python3 trainStops.py toc-full.gz docs/stops WAT,CLJ,... 2026-12-29 8

With a folder for arrivals and the London stations to do it for, also writes the
trains INTO each of those, with every earlier stop, so a trip can start anywhere:

  python3 trainStops.py toc-full.gz docs/stops WAT,CLJ,... 2026-12-29 8 docs/stops-in WAT,CLJ,...

Writes one small file per station. Purely schedule-derived (Network Rail CIF, Open
Government Licence v3.0); each file carries the attribution. No Darwin data.

What the timetable needs care with:
  - A cancelled or diverted day. The short-term record wins over the permanent one,
    even when it no longer calls at the station, or has no stops at all.
  - Trains that divide. The rear portion is a separate train from the split onwards,
    so it is listed as its own row, with where it divides.
  - Trains that join. The Alton train on a Sunday is coupled to another at Woking and
    goes on to Waterloo, though its own record ends at Woking. You can stay on.
  - After midnight. A record belongs to the day the train sets off; a call at 00:10
    belongs to the next day.
  - Set-down-only calls have no public departure, pick-up-only no public arrival.
"""
import gzip, json, os, sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from extractPlatforms import STP_PRECEDENCE
from publishPlatformChanges import ATTRIBUTION, LICENCE_URL

BUS = {"B", "5"}      # CIF_train status: bus, short-term bus
DAY = 1440
# Big stations have a code for each set of platforms, and the feed's own list links
# few of them. Read from the service ids of trains we recorded (data/rail).
CODES = {
    "WAT": ["WATRLMN"], "CLJ": ["CLPHMJM", "CLPHMJC", "CLPHMJW", "CLPHMJ1", "CLPHMJ2"], "VXH": ["VAUXHLM", "VAUXHLW"],
    "WIM": ["WDON", "WIMBLDN"], "SUR": ["SURBITN"], "RMD": ["RICHMND", "RICHNLL"], "EAD": ["ERLFLD"], "PUT": ["PUTNEY"],
    "AON": ["ALTON"], "FNH": ["FARNHAM"], "VIC": ["VICTRIC", "VICTRIE"], "LBG": ["LNDNBDE", "LNDNBDC"], "CHX": ["CHRX"], "CST": ["CANONST"],
    "BFR": ["BLFR"], "ECR": ["ECROYDN"], "STP": ["STPX", "STPXBOX", "STPADOM", "STPANCI"], "KGX": ["KNGX"], "EUS": ["EUSTON"],
    "PAD": ["PADTON", "PADTLL"], "MYB": ["MARYLBN"], "LST": ["LIVST", "LIVSTLL"], "FST": ["FENCHRS"], "SRA": ["STFD"],
}


def minutes(t):
    return int(t[:2]) * 60 + int(t[2:4]) if t else None


def calls_of(locs):
    """[(tiploc, arrive, depart, platform)] at public stops, in minutes from midnight on the day it sets off."""
    out, prev = [], None
    for l in locs:
        first = l.get("public_arrival") or l.get("arrival") or l.get("pass") or l.get("public_departure") or l.get("departure")
        if not first:
            continue
        t = minutes(first)
        # Public times can sit a minute before working ones, so only a big step back is midnight.
        while prev is not None and t < prev - 120:
            t += DAY
        prev = t
        a, d = minutes(l.get("public_arrival")), minutes(l.get("public_departure"))
        if a is None and d is None:
            continue
        near = lambda x: None if x is None else x + DAY * round((t - x) / DAY)
        out.append((l["tiploc_code"], near(a), near(d), l.get("platform")))
    return out


def read(path, start, end):
    """Everything in the feed that can touch start..end."""
    crs_of, tps, plans, splits = {}, {}, defaultdict(list), defaultdict(list)
    lo, hi = (start - timedelta(days=1)).isoformat(), end.isoformat()
    with gzip.open(path, "rt") as f:
        for line in f:
            if line.startswith('{"JsonScheduleV1"'):
                s = json.loads(line)["JsonScheduleV1"]
                if s.get("transaction_type") == "Delete":
                    continue
                a, b = s["schedule_start_date"][:10], s["schedule_end_date"][:10]
                if b < lo or a > hi:
                    continue
                locs = (s.get("schedule_segment") or {}).get("schedule_location") or []
                plans[s["CIF_train_uid"].strip()].append((STP_PRECEDENCE.get(s["CIF_stp_indicator"], 9), a, b,
                                                 s["schedule_days_runs"], calls_of(locs), s.get("train_status") in BUS))
            elif line.startswith('{"TiplocV1"'):
                t = json.loads(line)["TiplocV1"]
                tps[t["tiploc_code"]] = t.get("tps_description") or t["tiploc_code"]
                if t.get("crs_code"):
                    crs_of[t["tiploc_code"]] = t["crs_code"]
            elif line.startswith('{"JsonAssociationV1"'):
                s = json.loads(line)["JsonAssociationV1"]
                a, b = s["assoc_start_date"][:10], s["assoc_end_date"][:10]
                if s.get("transaction_type") == "Delete" or b < lo or a > hi:
                    continue
                splits[(s["main_train_uid"].strip(), s["assoc_train_uid"].strip(), s["location"])].append(
                    (STP_PRECEDENCE.get(s["CIF_stp_indicator"], 9), a, b, s["assoc_days"], s.get("category"), s.get("date_indicator")))
    return crs_of, tps, plans, splits


def on(cands, d):
    """The one record that applies on day d, or None. Lowest number wins."""
    iso, wd = d.isoformat(), d.weekday()
    live = [c for c in cands if c[1] <= iso <= c[2] and c[3][wd] == "1"]
    best = min(live, key=lambda c: c[0], default=None)
    return None if best is None or best[0] == STP_PRECEDENCE["C"] else best


def coupled(splits):
    """What each train gives off, and what each is coupled to."""
    parts, joins = defaultdict(list), defaultdict(list)
    for (main, other, where), recs in splits.items():
        parts[main].append((other, where, recs))
        joins[other].append((main, where, recs))
    return parts, joins


def running(plans, parts, joins, uid, d):
    """(bus?, [(calls, where it divides or None)]) for one train setting off on day d."""
    p = on(plans[uid], d)
    if not p or not p[4]:
        return False, []
    whole = p[4]
    for main, where, recs in joins.get(uid, []):
        if whole[-1][0] != where:
            continue
        for ind, back in (("S", 0), ("N", 1), ("P", -1)):
            r, m = on(recs, d - timedelta(days=back)), on(plans.get(main, []), d - timedelta(days=back))
            if not r or r[4] != "JJ" or (r[5] or "S") != ind or not m:
                continue
            i = next((k for k, c in enumerate(m[4]) if c[0] == where), None)
            if i is not None and i < len(m[4]) - 1 and whole is p[4]:
                whole = p[4] + [(t, a if a is None else a - DAY * back, b if b is None else b - DAY * back, f) for t, a, b, f in m[4][i + 1:]]
    runs = [(whole, None)]
    for other, where, recs in parts.get(uid, []):
        r = on(recs, d)
        i = next((k for k, c in enumerate(p[4]) if c[0] == where), None)
        if not r or r[4] != "VV" or i is None:
            continue
        q = on(plans.get(other, []), d + timedelta(days={"N": 1, "P": -1}.get(r[5], 0)))
        if q and q[4] and q[4][0][0] == where:
            shift = DAY if r[5] == "N" else -DAY if r[5] == "P" else 0
            rear = [(t, a if a is None else a + shift, b if b is None else b + shift, f) for t, a, b, f in q[4][1:]]
            runs.append((p[4][:i + 1] + rear, i))
    return p[5], runs


def codes_at(crs_of, stations):
    at = {t: c for t, c in crs_of.items() if c in stations}
    at.update({t: c for c in stations for t in CODES.get(c, [])})
    return at


def namer(names, crs_of, tps, at, codes, unnamed):
    """Timetable code to the name people use. Fills `codes` with each name's three letters."""
    by_crs = {}
    for t, n in names.items():
        if t in crs_of:
            by_crs.setdefault(crs_of[t], n)

    def name(t):
        n = names.get(t) or by_crs.get(crs_of.get(t))
        if not n:
            unnamed.add(t)
            n = tps.get(t, t).title()
        if codes is not None and (at.get(t) or crs_of.get(t)):     # ours first: the feed gives Waterloo none
            codes.setdefault(n, at.get(t) or crs_of[t])
        return n
    return name


def build(feed, names, stations, start, ndays, into=None, codes=None):
    """`into` {station: {}} is filled with the trains that arrive there; `codes` {} with each name's three letters."""
    crs_of, tps, plans, splits = feed
    days = [start + timedelta(days=i) for i in range(ndays)]
    at, unnamed = codes_at(crs_of, stations), set()
    name = namer(names, crs_of, tps, at, codes, unnamed)
    parts, joins = coupled(splits)

    found = {c: defaultdict(int) for c in stations}
    split_rows = 0
    ours = {uid for uid, cands in plans.items() if any(t in at for c in cands for t, *_ in c[4])}
    for uid, cands in plans.items():
        # Or it is coupled to, or gives off, a train that comes here.
        if uid not in ours and not (into is not None and any(o in ours for o, *_ in joins.get(uid, []) + parts.get(uid, []))):
            continue
        for d in [start - timedelta(days=1)] + days:
            bus, runs = running(plans, parts, joins, uid, d)
            for calls, cut in runs:
                for i, (t, _, dep, plat) in enumerate(calls):
                    c = at.get(t)
                    if not c or dep is None or i == len(calls) - 1 or (cut is not None and i >= cut):
                        continue
                    k = (d + timedelta(days=dep // DAY) - start).days
                    if not 0 <= k < ndays:
                        continue
                    own, stops = name(t), []
                    for t2, arr, _, _ in calls[i + 1:]:
                        n = name(t2)
                        if arr is not None and n != own:
                            stops.append((n, arr - dep))
                    if not stops:
                        continue
                    m = dep % DAY
                    row = (f"{m // 60:02d}:{m % 60:02d}", plat, tuple(stops), bus, None if cut is None else name(calls[cut][0]))
                    split_rows += cut is not None
                    found[c][row] |= 1 << k
                if into is None:
                    continue
                for i, (t, arr, _, _) in enumerate(calls):
                    c = at.get(t)
                    if c not in into or arr is None or not i or (cut is not None and i <= cut):
                        continue          # up to the divide, the front portion's row already says it
                    k = (d + timedelta(days=arr // DAY) - start).days
                    if not 0 <= k < ndays:
                        continue
                    own = name(t)
                    # A loop train comes here twice. Only what it has called at since last time.
                    since = max((q + 1 for q, x in enumerate(calls[:i]) if name(x[0]) == own), default=0)
                    stops = tuple((name(t2), arr - dep) for q, (t2, _, dep, _) in enumerate(calls[:i])
                                  if q >= since and dep is not None and q != cut)   # where it divides, this portion's own row has its real time
                    if not stops:
                        continue
                    end = calls[-1]
                    on_to = (name(end[0]), end[1] - arr) if i < len(calls) - 1 and end[1] is not None else None
                    m = arr % DAY
                    into[c][(f"{m // 60:02d}:{m % 60:02d}", stops, bus, None if cut is None else name(calls[cut][0]), on_to)] |= 1 << k
    return days, found, unnamed, split_rows


def arrivals(crs, days, rows, now, codes):
    order = {}
    ix = lambda n: order.setdefault(n, len(order))
    trains = []
    for (t, stops, bus, cut, on_to), mask in sorted(rows.items(), key=lambda x: (x[0][0], x[0][1], str(x[0][4]), x[1])):
        r = {"t": t, "d": mask, "s": [v for n, m in stops for v in (ix(n), m)]}
        if on_to:
            r["e"] = [ix(on_to[0]), on_to[1]]
        if bus:
            r["bus"] = 1
        if cut:
            r["cut"] = ix(cut)
        trains.append(r)
    return {
        "generatedAt": now, "source": "Network Rail SCHEDULE feed (CIF)", "licence": "OGL-3.0", "licenceUrl": LICENCE_URL,
        "attribution": ATTRIBUTION + ". Station names: Powered by TfL Open Data",
        "note": "Trains INTO this station. t: arrives (London). d: bit n = arrives on days[n]. s: pairs of earlier stop (index into names), "
                "minutes before arrival that it leaves there. e: where it goes on to finish, minutes after. bus: replacement bus. "
                "cut: where this portion joined from a train that divides. codes: three letters for each name. Booked, not live.",
        "crs": crs, "days": [d.isoformat() for d in days], "names": list(order), "codes": [codes.get(n, "") for n in order], "trains": trains}


def document(crs, days, rows, now, codes=None):
    order = {}
    ix = lambda n: order.setdefault(n, len(order))
    trains = []
    for (t, plat, stops, bus, cut), mask in sorted(rows.items(), key=lambda x: (x[0][0], x[0][2][-1][0], x[1])):
        r = {"t": t, "d": mask, "s": [v for n, m in stops for v in (ix(n), m)]}
        if plat:
            r["p"] = plat
        if bus:
            r["bus"] = 1
        if cut:
            r["cut"] = ix(cut)
        trains.append(r)
    return {
        "generatedAt": now, "source": "Network Rail SCHEDULE feed (CIF)", "licence": "OGL-3.0", "licenceUrl": LICENCE_URL,
        "attribution": ATTRIBUTION + ". Station names: Powered by TfL Open Data",
        "note": "t: departs (London). d: bit n = runs on days[n]. s: pairs of stop (index into names), minutes after departure; "
                "the last is where it finishes. p: booked platform. bus: replacement bus. cut: this row is the portion that leaves the "
                "train where it divides. Booked, not live.",
        "crs": crs, "days": [d.isoformat() for d in days], "names": list(order),
        **({"codes": [codes.get(n, "") for n in order]} if codes else {}), "trains": trains}


def main():
    path, out, stations = sys.argv[1], sys.argv[2], [s for s in sys.argv[3].upper().split(",") if s]
    start, ndays = date.fromisoformat(sys.argv[4]), int(sys.argv[5])
    here = os.path.dirname(os.path.abspath(__file__))
    names = json.load(open(os.path.join(here, "data/reference/station-names.json")))["names"]
    feed = read(path, start, start + timedelta(days=ndays))
    folder, hubs = (sys.argv[6], sys.argv[7].upper().split(",")) if len(sys.argv) > 7 else (None, [])
    if set(hubs) - set(stations):
        sys.exit(f"arrivals asked for at stations we do not read: {sorted(set(hubs) - set(stations))}")
    into, codes = {c: defaultdict(int) for c in hubs}, {}
    days, found, unnamed, split_rows = build(feed, names, stations, start, ndays, into, codes)
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    empty = [c for c in stations if not found[c]]
    os.makedirs(out, exist_ok=True)
    print("| station | trains, first day | rows | stops you can pick | KB |\n|---|---|---|---|---|")
    for c in stations:
        if c in empty:
            continue                  # keep yesterday's file rather than publish an empty one
        doc = document(c, days, found[c], now, codes)
        text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False) + "\n"
        with open(os.path.join(out, f"{c}.json"), "w") as f:
            f.write(text)
        print(f"| {c} | {sum(1 for t in doc['trains'] if t['d'] & 1)} | {len(doc['trains'])} | {len(doc['names'])} | {len(text) // 1024} |")
    print(f"\nPortions of dividing trains: {split_rows} (train-days). Names not in our list: {len(unnamed)} {sorted(unnamed)[:20]}")
    if folder:
        os.makedirs(folder, exist_ok=True)
        print("\n| trains into | rows | stations you can start from | KB |\n|---|---|---|---|")
        for c in hubs:
            if not into[c]:
                empty.append(f"into {c}")
                continue
            doc = arrivals(c, days, into[c], now, codes)
            text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False) + "\n"
            with open(os.path.join(folder, f"{c}.json"), "w") as f:
                f.write(text)
            print(f"| {c} | {len(doc['trains'])} | {len(doc['names'])} | {len(text) // 1024} |")
    if empty:
        sys.exit(f"no trains at all for {empty}: the timetable codes are wrong, or the feed is")


if __name__ == "__main__":
    main()
