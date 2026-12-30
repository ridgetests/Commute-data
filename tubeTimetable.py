"""How many Tube and DLR trains TfL's timetable has, hour by hour, at every platform.

  python3 tubeTimetable.py [out.json]        needs no key; TFL_APP_KEY makes it faster

For each line, station and next stop: trains in each hour of each day of the week, and
the long gap between them. The app uses it for the wait where nothing has been measured,
and to avoid sending anyone to a train that is not timetabled at that hour.

A line TfL lists under one "Daily" timetable is running a temporary one (Christmas, say).
It says nothing about a normal week, so that line is left out and named in `temporary`.
"""
import json, os, sys, time, threading, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

LINES = ['bakerloo', 'central', 'circle', 'district', 'hammersmith-city', 'jubilee', 'metropolitan',
         'northern', 'piccadilly', 'victoria', 'waterloo-city', 'dlr']
API = 'https://api.tfl.gov.uk'
DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']


def days_of(name):
    """'Monday - Thursday' -> {0,1,2,3}. None for a name that is not about days of the week."""
    low = name.lower().split('(')[0]
    hit = [i for i, d in enumerate(DAYS) if d in low]
    if not hit:
        return None
    if '-' in low and len(hit) == 2:
        return set(range(hit[0], hit[1] + 1))
    return set(hit)


def is_holiday(name):
    return 'holiday' in name.lower()


def trains(answer):
    """One TfL answer -> {next stop: {day 0-6 or 'bh': set of minutes of the CALENDAR day}}, or None if temporary."""
    out = {}
    for r in (answer.get('timetable') or {}).get('routes') or []:
        nxt = {str(s['id']): s['intervals'][0]['stopId'] for s in r['stationIntervals'] if s['intervals']}
        for s in r['schedules']:
            days = days_of(s['name'])
            if days is None:
                return None
            for j in s['knownJourneys']:
                n = nxt.get(str(j['intervalId']))
                if not n:
                    continue
                at = int(j['hour']) * 60 + int(j['minute'])
                here = out.setdefault(n, {})
                for d in days:      # 25:10 on a Friday is ten past one on Saturday
                    here.setdefault((d + at // 1440) % 7, []).append(at % 1440)
                if is_holiday(s['name']) and at < 1440:
                    here.setdefault('bh', []).append(at)
    return out


def hours(minutes):
    """Minutes of one day -> 24 pairs: trains in the hour, and the long gap (9 in 10 are shorter), in minutes."""
    m, res = sorted(minutes), []
    for h in range(24):
        n = sum(h * 60 <= x < h * 60 + 60 for x in m)
        gaps = sorted(b - a for a, b in zip(m, m[1:]) if h * 60 <= b < h * 60 + 60)
        res.append([n, gaps[min(len(gaps) - 1, int(len(gaps) * .9))] if gaps else 0])
    return res


def pack(platforms):
    """{(line, stop, next): {day: minutes}} -> rows with each distinct day held once."""
    rows = []
    for (l, s, d), by in sorted(platforms.items()):
        kinds, which = [], []
        for k in [0, 1, 2, 3, 4, 5, 6, 'bh' if 'bh' in by else 6]:
            h = hours(by.get(k, []))
            flat = [[x[0] for x in h], [x[1] for x in h]]
            if flat not in kinds:
                kinds.append(flat)
            which.append(kinds.index(flat))
        rows.append({'l': l, 's': s, 'd': d, 'w': which, 'k': kinds})
    return rows


class Fetch:
    def __init__(self):
        self.key = os.environ.get('TFL_APP_KEY')
        self.every, self.next, self.lock = (.15 if self.key else 1.28), 0, threading.Lock()

    def __call__(self, path):
        url = API + path + (('&' if '?' in path else '?') + 'app_key=' + urllib.parse.quote(self.key) if self.key else '')
        for go in range(4):
            with self.lock:
                at = max(self.next, time.time()); self.next = at + self.every
            time.sleep(max(0, at - time.time()))
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'curl/8.5.0'}), timeout=40) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in (400, 404):
                    return {}
                why = f'HTTP {e.code}'
            except OSError as e:
                why = type(e).__name__
            time.sleep(5 * (go + 1))
        raise SystemExit(f'{path}: {why}')      # never the address: it holds the key


def collect(get, lines=LINES):
    jobs, platforms, temporary, silent = [], {}, set(), []
    for l in lines:
        for way in ('inbound', 'outbound'):
            seq = get(f'/Line/{l}/Route/Sequence/{way}?serviceTypes=Regular')
            stops = {p['id'] for q in seq.get('stopPointSequences') or [] for p in q['stopPoint']}
            jobs += [(l, s, way) for s in sorted(stops)]
    with ThreadPoolExecutor(8) as ex:
        answers = list(ex.map(lambda j: get(f'/Line/{j[0]}/Timetable/{j[1]}?direction={j[2]}'), jobs))
    for (l, s, way), a in zip(jobs, answers):
        got = trains(a)
        if got is None:
            temporary.add(l)
        elif not got:
            silent.append(f'{l} {s} {way}')
        else:
            for nxt, by in got.items():
                here = platforms.setdefault((l, s, nxt), {})
                for d, m in by.items():
                    here.setdefault(d, []).extend(m)
    return {k: v for k, v in platforms.items() if k[0] not in temporary}, sorted(temporary), silent, len(jobs)


if __name__ == '__main__':
    platforms, temporary, silent, asked = collect(Fetch())
    if not platforms:
        raise SystemExit('No normal timetable for any line. Keeping the old file.')
    out = {'generatedAt': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
           'source': 'Transport for London timetables', 'attribution': 'Powered by TfL Open Data',
           'note': 'w: which entry of k applies Monday to Sunday, then on a bank holiday. k: [trains in each hour, long gap in minutes in each hour].',
           'temporary': temporary, 'platforms': pack(platforms)}
    dest = sys.argv[1] if len(sys.argv) > 1 else 'data/reference/tube-timetable.json'
    with open(dest, 'w') as f:
        json.dump(out, f, separators=(',', ':'))
    print(f'{asked} platforms asked, {len(platforms)} written, {len(silent)} with no timetable, temporary: {temporary or "none"}, {os.path.getsize(dest) // 1024} KB')
    print('no timetable:', silent[:40])
