#!/usr/bin/env python3
"""
allTrains.py: one file with every booked train, so the app can find a trip that
changes trains anywhere, not only in London.

  python3 allTrains.py toc-full.gz docs/trains.json 2026-12-29 8

Trains that call at the same places the same minutes apart share one "shape", so an
hourly service is written once. Dividing, joining, cancelled and after-midnight trains
are worked out by trainStops.py. Schedule-derived (Network Rail CIF, OGL v3.0).
"""
import gzip, json, os, sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from publishPlatformChanges import ATTRIBUTION, LICENCE_URL
from trainStops import CODES, DAY, codes_at, coupled, namer, read, running

GET_ON, GET_OFF = -1, -2      # in place of the minutes it stands there: only that is allowed


def gather(feed, names, start, ndays, codes, unnamed):
    """{(calls, bus, cut): {(minute it sets off): days}}; calls = ((name, arrive, depart), ...), minutes from setting off."""
    crs_of, tps, plans, splits = feed
    name = namer(names, crs_of, tps, codes_at(crs_of, list(CODES)), codes, unnamed)
    parts, joins = coupled(splits)
    found = defaultdict(lambda: defaultdict(int))
    for uid in list(plans):
        for k in range(ndays + 1):                      # day 0 is yesterday: still running after midnight
            bus, runs = running(plans, parts, joins, uid, start + timedelta(days=k - 1))
            for calls, cut in runs:
                if len(calls) < 2:
                    continue
                first = calls[0][2] if calls[0][2] is not None else calls[0][1]
                rel = lambda x: None if x is None else x - first
                last = calls[-1][1] if calls[-1][1] is not None else calls[-1][2]
                if k == 0 and last < DAY:
                    continue
                found[(tuple((name(t), rel(a), rel(b)) for t, a, b, _ in calls), bool(bus), cut)][first] |= 1 << k
    return found


def document(found, start, ndays, codes, now):
    order, shapes, rows = {}, {}, defaultdict(int)
    ix = lambda n: order.setdefault(n, len(order))
    for (calls, bus, cut), runs in sorted(found.items(), key=lambda x: (x[0][0][0][0], x[0][0][-1][0], str(x[0]))):
        flat, prev = [], 0
        for q, (n, a, b) in enumerate(calls):
            at = a if a is not None else b
            flat += [ix(n), at - prev if q else 0, GET_ON if not q or a is None else GET_OFF if b is None or q == len(calls) - 1 else b - a]
            prev = b if b is not None else a
        s = (tuple(flat), bus, None if cut is None else cut + 1)      # how many stops before it divides, that one included
        i = shapes.setdefault(s, len(shapes))
        for first, mask in runs.items():
            rows[(i, first)] |= mask
    trains = [v for (i, t), mask in sorted(rows.items()) for v in (i, t, mask)]
    return {
        "generatedAt": now, "source": "Network Rail SCHEDULE feed (CIF)", "licence": "OGL-3.0", "licenceUrl": LICENCE_URL,
        "attribution": ATTRIBUTION + ". Station names: Powered by TfL Open Data",
        "note": "Booked trains, not live. trains: threes of shape, minute after midnight it sets off (London), days: bit 0 = the day before `from`, bit n = n-1 days after it. "
                "shapes: threes of stop (index into names), minutes since it left the stop before, minutes it stands there (-1 get on only, -2 get off only). "
                "bus: shapes that are replacement buses. cut: shape and how many stops come before the train divides; "
                "the rest is the portion that leaves it. codes: three letters for each name.",
        "from": start.isoformat(), "days": ndays, "names": list(order), "codes": [codes.get(n, "") for n in order],
        "shapes": [list(s[0]) for s in shapes],
        "bus": [i for s, i in shapes.items() if s[1]], "cut": [[i, s[2]] for s, i in shapes.items() if s[2] is not None], "trains": trains}


def main():
    path, out, start, ndays = sys.argv[1], sys.argv[2], date.fromisoformat(sys.argv[3]), int(sys.argv[4])
    here = os.path.dirname(os.path.abspath(__file__))
    names = json.load(open(os.path.join(here, "data/reference/station-names.json")))["names"]
    codes, unnamed = {}, set()
    found = gather(read(path, start, start + timedelta(days=ndays)), names, start, ndays, codes, unnamed)
    doc = document(found, start, ndays, codes, datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    if len(doc["trains"]) < 30000:
        sys.exit("almost no trains: keeping yesterday's file")
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False) + "\n"
    with open(out, "w") as f:
        f.write(text)
    print("\n| all trains | stations | shapes | rows | KB | KB sent |\n|---|---|---|---|---|---|")
    print(f"| | {len(doc['names'])} | {len(doc['shapes'])} | {len(doc['trains']) // 3} | {len(text.encode()) // 1024} | {len(gzip.compress(text.encode())) // 1024} |")


if __name__ == "__main__":
    main()
