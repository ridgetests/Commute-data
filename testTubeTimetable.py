"""Run: python3 testTubeTimetable.py"""
from tubeTimetable import collect, days_of, hours, pack, trains

def answer(schedules):
    return {'timetable': {'routes': [{'stationIntervals': [{'id': '0', 'intervals': [{'stopId': 'B'}, {'stopId': 'C'}]}, {'id': '1', 'intervals': [{'stopId': 'D'}]}],
        'schedules': [{'name': n, 'knownJourneys': [{'hour': str(h), 'minute': str(m), 'intervalId': i} for h, m, i in js]} for n, js in schedules]}]}}

assert days_of('Monday - Thursday') == {0, 1, 2, 3}
assert days_of('Friday') == {4}
assert days_of('Saturday (also Good Friday)') == {5}
assert days_of('Saturdays and Public Holidays') == {5}
assert days_of('Daily') is None
assert trains(answer([('Daily', [(8, 0, 0)])])) is None
got = trains(answer([('Friday', [(8, 0, 0), (8, 10, 1), (25, 10, 0)]), ('Saturdays and Public Holidays', [(9, 0, 0)])]))
assert got['B'] == {4: [480], 5: [70, 540], 'bh': [540]}, got       # 25:10 on Friday is Saturday 01:10
assert got['D'] == {4: [490]}
h = hours([480, 490, 500, 530, 545])
assert h[8] == [4, 30] and h[9] == [1, 15] and h[7] == [0, 0], h[7:10]
row = pack({('l', 'A', 'B'): {0: [480], 1: [480], 5: [600], 'bh': [600]}})[0]
assert row['w'] == [0, 0, 1, 1, 1, 2, 1, 2] and len(row['k']) == 3, row
assert pack({('l', 'A', 'B'): {6: [600]}})[0]['w'][7] == pack({('l', 'A', 'B'): {6: [600]}})[0]['w'][6]   # no holiday column: Sunday's

def fake(path):
    if 'Sequence' in path:
        return {'stopPointSequences': [{'stopPoint': [{'id': 'A'}, {'id': 'Z'}]}]} if 'inbound' in path else {}
    if '/Z?' in path: return {}
    return answer([('Daily' if '/tmp/' in path else 'Sunday', [(8, 0, 0)])])
p, temporary, silent, asked = collect(fake, ['tmp', 'ok'])
assert list(p) == [('ok', 'A', 'B')] and temporary == ['tmp'] and len(silent) == 2 and asked == 4, (p, temporary, silent, asked)
print('tube timetable: all passed')
