#!/usr/bin/env python3
"""Small made-up timetables, one per thing that is easy to get wrong. python3 testTrainStops.py"""
import gzip, json, os, tempfile
from datetime import date

import trainStops as ts

NAMES = {"WATRLMN": "London Waterloo", "WOKING": "Woking", "FARNHAM": "Farnham", "ALTON": "Alton", "BSNGSTK": "Basingstoke", "CLPHMJC": "Clapham Junction"}
TUE = date(2026, 12, 29)
bad = 0


def ok(label, cond):
    global bad
    bad += not cond
    print(("✓ " if cond else "✗ ") + label)


def stop(t, a, d, p=None):
    return {"tiploc_code": t, "public_arrival": a, "public_departure": d, "arrival": a and a + "H", "departure": d, "platform": p}


def train(uid, locs, stp="P", days="1111111", a="2026-12-01", b="2027-01-31", status="P"):
    return {"JsonScheduleV1": {"CIF_train_uid": uid, "CIF_stp_indicator": stp, "schedule_days_runs": days, "transaction_type": "Create",
            "schedule_start_date": a, "schedule_end_date": b, "train_status": status, "schedule_segment": {"schedule_location": locs} if locs else {}}}


def split(main, other, where, stp="P", cat="VV"):
    return {"JsonAssociationV1": {"main_train_uid": main, "assoc_train_uid": other, "location": where, "CIF_stp_indicator": stp, "category": cat,
            "transaction_type": "Create", "date_indicator": "S", "assoc_days": "1111111", "assoc_start_date": "2026-12-01T00:00:00Z", "assoc_end_date": "2027-01-31T00:00:00Z"}}


def board(*recs, crs="WAT", n=2, into=False):
    tip = [{"TiplocV1": {"tiploc_code": "CLPHMJC", "crs_code": "CLJ", "tps_description": "CLAPHAM JN"}}]
    f = tempfile.NamedTemporaryFile(suffix=".gz", delete=False)
    with gzip.open(f.name, "wt") as g:
        for r in tip + list(recs):
            g.write(json.dumps(r, separators=(",", ":")) + "\n")
    ins, codes = {crs: ts.defaultdict(int)}, {}
    days, found, _, _ = ts.build(ts.read(f.name, TUE, date(2026, 12, 31)), NAMES, ["WAT", "CLJ"], TUE, n, ins, codes)
    os.unlink(f.name)
    if into:
        doc = ts.arrivals(crs, days, ins[crs], "now", codes)
        nm = doc["names"]
        return [(r["t"], r["d"], [(nm[r["s"][i]], r["s"][i + 1]) for i in range(0, len(r["s"]), 2)], (nm[r["e"][0]], r["e"][1]) if "e" in r else None,
                 r.get("bus"), nm[r["cut"]] if "cut" in r else None) for r in doc["trains"]]
    doc = ts.document(crs, days, found[crs], "now")
    nm = doc["names"]
    return [(r["t"], r["d"], [(nm[r["s"][i]], r["s"][i + 1]) for i in range(0, len(r["s"]), 2)], r.get("p"), r.get("bus"), nm[r["cut"]] if "cut" in r else None) for r in doc["trains"]]


ALTON = [stop("WATRLMN", None, "0720", "9"), stop("CLPHMJC", None, "0727"), stop("WOKING", "0746", "0748"), stop("FARNHAM", "0813", "0814"), stop("ALTON", "0828", None)]

b = board(train("A1", ALTON))
ok("every stop, with minutes from Waterloo; both days; platform", b == [("07:20", 3, [("Woking", 26), ("Farnham", 53), ("Alton", 68)], "9", None, None)])
ok("a pick-up-only stop is not offered as somewhere to get off", "Clapham Junction" not in [s for s, _ in b[0][2]])
ok("the same train seen from Clapham Junction", board(train("A1", ALTON), crs="CLJ")[0][2] == [("Woking", 19), ("Farnham", 46), ("Alton", 61)])
ok("nothing departs from where it finishes", board(train("A1", [stop("ALTON", None, "0600"), stop("WATRLMN", "0710", None)])) == [])
ok("cancelled on one day, by a record with no stops", board(train("A1", ALTON), train("A1", None, "C", "0100000", "2026-12-29", "2026-12-29"))[0][1] == 2)
ok("diverted away from the station on one day", board(train("A1", ALTON), train("A1", ALTON[2:], "O", "0100000", "2026-12-29", "2026-12-29"))[0][1] == 2)
short = board(train("A1", ALTON), train("A1", ALTON[:3] + [stop("FARNHAM", "0813", None)], "O", "0010000", "2026-12-30", "2026-12-30"))
ok("cut short on one day: two rows, one day each", sorted((r[1], r[2][-1][0]) for r in short) == [(1, "Alton"), (2, "Farnham")])
night = [stop("ALTON", None, "2320"), stop("CLPHMJC", "2358", "0005"), stop("WATRLMN", "0014", None)]
ok("after midnight belongs to the next day", board(train("N1", night, days="0100000"), crs="CLJ") == [("00:05", 2, [("London Waterloo", 9)], None, None, None)])
ok("last night's train is on this morning's list", board(train("N1", night, days="1000000"), crs="CLJ")[0][1] == 1)
ok("arriving after midnight counts on, not back", board(train("L1", [stop("WATRLMN", None, "2342"), stop("WOKING", "0010", "0011"), stop("ALTON", "0055", None)]))[0][2] == [("Woking", 28), ("Alton", 73)])
rear = [stop("WOKING", None, "0752"), stop("BSNGSTK", "0815", None)]
both = board(split("A1", "B1", "WOKING"), train("A1", ALTON), train("B1", rear))
ok("a train that divides shows both ends", sorted((r[2][-1][0], r[2][-1][1], r[5]) for r in both) == [("Alton", 68, None), ("Basingstoke", 55, "Woking")])
ok("a cancelled divide is not shown", len(board(split("A1", "B1", "WOKING"), split("A1", "B1", "WOKING", "C"), train("A1", ALTON), train("B1", rear))) == 1)
ok("trains that join are not trains that divide", len(board(split("A1", "B1", "WOKING", cat="JJ"), train("A1", ALTON), train("B1", rear))) == 1)
up = [stop("ALTON", None, "0815"), stop("FARNHAM", "0823", "0824"), stop("WOKING", "0850", None)]
main = [stop("BSNGSTK", None, "0830"), stop("WOKING", "0855", "0900"), stop("WATRLMN", "0930", None)]
ts.CODES["CLJ"].append("ALTON")   # borrow a watched station for Alton
j = board(split("M1", "U1", "WOKING", cat="JJ"), train("U1", up), train("M1", main), crs="CLJ")
ok("a train that joins another carries on with it", [r[2] for r in j] == [[("Farnham", 8), ("Woking", 35), ("London Waterloo", 75)]])
ok("unless the join is cancelled", board(split("M1", "U1", "WOKING", cat="JJ"), split("M1", "U1", "WOKING", "C"), train("U1", up), train("M1", main), crs="CLJ")[0][2][-1][0] == "Woking")
ts.CODES["CLJ"].remove("ALTON")
ok("every set of platforms at a big station counts", len(board(train("A1", [stop("WATRLMN", None, "0720"), stop("CLPHMJM", None, "0727"), stop("ALTON", "0828", None)]), crs="CLJ")) == 1)
ok("a replacement bus is marked", board(train("A1", ALTON, status="5"))[0][4] == 1)
UP = [stop("ALTON", None, "0600"), stop("FARNHAM", "0608", "0609"), stop("CLPHMJC", "0702", "0703"), stop("WATRLMN", "0710", None)]
ok("trains in: every earlier stop, minutes before arrival", board(train("A1", UP), into=True) == [("07:10", 3, [("Alton", 70), ("Farnham", 61), ("Clapham Junction", 7)], None, None, None)])
ok("trains in: says where it goes on to", board(train("A1", UP), crs="CLJ", into=True)[0][2:4] == ([("Alton", 62), ("Farnham", 53)], ("London Waterloo", 8)))
ok("trains in: arriving after midnight belongs to the day it arrives", board(train("N1", night, days="1000000"), into=True)[0][:2] == ("00:14", 1))
ok("trains in: a set-down-only stop is not offered as a start", "Farnham" not in [s for s, _ in board(train("A1", [UP[0], stop("FARNHAM", "0608", None), *UP[2:]]), into=True)[0][2]])
ins, cs = {"WAT": ts.defaultdict(int)}, {}
with tempfile.NamedTemporaryFile(suffix=".gz") as f:
    with gzip.open(f.name, "wt") as g:
        g.write(json.dumps(train("A1", UP), separators=(",", ":")) + "\n")
    ts.build(ts.read(f.name, TUE, TUE), NAMES, ["WAT", "CLJ"], TUE, 1, ins, cs)
ok("trains in: big stations have their letters even when the feed gives none", cs["London Waterloo"] == "WAT" and cs["Clapham Junction"] == "CLJ")
loop = [stop("WATRLMN", None, "0700"), stop("CLPHMJC", "0707", "0708"), stop("WOKING", "0730", "0731"), stop("CLPHMJC", "0752", "0753"), stop("WATRLMN", "0800", None)]
ok("trains in: a loop train is not a ride all the way round", [r[2] for r in board(train("A1", loop), crs="CLJ", into=True)] == [[("London Waterloo", 7)], [("Woking", 21)]])
ok("trains in: a cancelled day", board(train("A1", UP), train("A1", None, "C", "0100000", "2026-12-29", "2026-12-29"), into=True)[0][1] == 2)
j = board(split("M1", "U1", "WOKING", cat="JJ"), train("U1", up), train("M1", main), into=True)
ok("trains in: one that joins another counts from its own start", sorted(r[2][0] for r in j) == [("Alton", 75), ("Basingstoke", 60)])
down = [stop("CLPHMJC", None, "0700"), stop("WOKING", "0720", "0725"), stop("ALTON", "0800", None)]
v = board(split("D1", "E1", "WOKING"), train("D1", down), train("E1", [stop("WOKING", None, "0730"), stop("WATRLMN", "0815", None)]), into=True)
ok("trains in: the portion that divides off and comes here", v == [("08:15", 3, [("Clapham Junction", 75)], None, None, "Woking"), ("08:15", 3, [("Woking", 45)], None, None, None)])
if __name__ == "__main__":
    print("FAIL" if bad else "PASS")
    raise SystemExit(bad)
