#!/usr/bin/env python3
"""Small made-up timetables for allTrains.py. python3 testAllTrains.py"""
import gzip, json, os, sys, tempfile
from datetime import date

import allTrains as at
import trainStops as ts
from testTrainStops import NAMES, split, stop, train

TUE = date(2026, 12, 29)
bad = 0


def ok(label, cond):
    global bad
    bad += not cond
    print(("✓ " if cond else "✗ ") + label)


def doc(*recs, most=9999, n=2):
    f = tempfile.NamedTemporaryFile(suffix=".gz", delete=False)
    with gzip.open(f.name, "wt") as g:
        for r in [{"TiplocV1": {"tiploc_code": "CLPHMJC", "crs_code": "CLJ", "tps_description": "CLAPHAM JN"}}] + list(recs):
            g.write(json.dumps(r, separators=(",", ":")) + "\n")
    codes = {}
    found = at.gather(ts.read(f.name, TUE, date(2026, 12, 31)), NAMES, TUE, n, codes, set())
    os.unlink(f.name)
    return at.document(found, at.within(found, ["London Waterloo", "Clapham Junction"], most), TUE, n, codes, "now")


def rows(d):
    """[(minute, days, [(stop, arrive, depart)], end, bus, cut)] read back the way the app does."""
    out, cut = [], dict(map(tuple, d["cut"]))
    for i in range(0, len(d["trains"]), 3):
        s, t, mask = d["trains"][i:i + 3]
        at_, calls, sh = t, [], d["shapes"][s]
        for k in range(0, len(sh), 3):
            n, gap, stand = sh[k:k + 3]
            at_ += gap
            calls.append((d["names"][n], None if stand == -1 else at_, None if stand == -2 else at_ + max(0, stand)))
            at_ += max(0, stand)
        out.append((t, mask, calls, d["names"][d["ends"][s]], s in d["bus"], cut.get(s)))
    return out


ALTON = [stop("WATRLMN", None, "0720"), stop("CLPHMJC", None, "0727"), stop("WOKING", "0746", "0748"), stop("FARNHAM", "0813", "0814"), stop("ALTON", "0828", None)]
later = lambda locs, h: [{k: (f"{int(v[:2]) + h:02d}{v[2:]}" if isinstance(v, str) and k != "tiploc_code" else v) for k, v in l.items()} for l in locs]

d = doc(train("A1", ALTON), train("A2", later(ALTON, 1)))
ok("times and stops come back exactly", rows(d)[0] == (440, 6, [("London Waterloo", None, 440), ("Clapham Junction", None, 447), ("Woking", 466, 468), ("Farnham", 493, 494), ("Alton", 508, None)], "Alton", False, None))
ok("an hourly train is written once", len(d["shapes"]) == 1 and [r[0] for r in rows(d)] == [440, 500])
ok("yesterday's train is kept only if still running", rows(doc(train("N1", [stop("WATRLMN", None, "2340"), stop("ALTON", "0050", None)])))[0][:2] == (1420, 7))
ok("cancelled on one day", rows(doc(train("A1", ALTON), train("A1", None, "C", "0100000", "2026-12-29", "2026-12-29")))[0][1] == 4)
ok("a bus is marked", rows(doc(train("B1", ALTON, status="B")))[0][4] is True)
FRONT = [stop("WATRLMN", None, "0700"), stop("WOKING", "0726", "0730"), stop("BSNGSTK", "0750", None)]
REAR = [stop("WOKING", None, "0734"), stop("FARNHAM", "0800", "0801"), stop("ALTON", "0815", None)]
r = [x for x in rows(doc(train("F1", FRONT), train("R1", REAR), split("F1", "R1", "WOKING"))) if x[5]]
ok("a dividing train: the portion that leaves it, and where", len(r) == 1 and r[0][5] == 2 and r[0][2][2] == ("Farnham", 480, 481) and r[0][3] == "Alton")
FAR = [stop("WATRLMN", None, "0700"), stop("WOKING", "0726", "0727"), stop("ALTON", "0900", None)]
f = rows(doc(train("X1", FAR), most=60))[0]
ok("beyond the limit: the stop goes, the name of the end stays", [c[0] for c in f[2]] == ["London Waterloo", "Woking"] and f[3] == "Alton" and f[2][-1][2] == 447)
ok("a train wholly outside is left out", rows(doc(train("A1", ALTON), train("Z1", [stop("BSNGSTK", None, "0900"), stop("ZZZ", "0930", None)])))[-1][0] == 440)
ok("letters for each name", d["codes"][:2] == ["WAT", "CLJ"])
print("PASS" if not bad else f"FAIL {bad}")
sys.exit(bool(bad))
