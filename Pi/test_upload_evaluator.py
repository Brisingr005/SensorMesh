import csv
from io import StringIO
import json
from pathlib import Path
from datetime import datetime, timezone
import unittest

from pi_alert_engine import DEFAULTS
from upload_evaluator import evaluate, FIELDS, MAX_BYTES


def trial():
    rows = []
    for second in range(0, 121, 5):
        ts = datetime.fromtimestamp(1700000000 + second, timezone.utc).isoformat()
        for role in ('secure', 'bait'):
            drift = role == 'bait' and 45 <= second <= 65
            rows.append(dict(timestamp_utc=ts, device=role, temperature_c=45 if drift else 25,
                             humidity_percent=60, flame=int(drift)))
    return rows


class ReplayTests(unittest.TestCase):
    def test_exports_replay_equally_and_keep_a_resolved_incident(self):
        rows = trial()
        stream = StringIO()
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(reversed(rows))
        flat = evaluate('capture.CSV', '\ufeff'+stream.getvalue(), DEFAULTS)
        pairs = []
        for a,b in zip(rows[::2],rows[1::2]):
            ts = datetime.fromisoformat(a['timestamp_utc']).timestamp()
            pairs.append(dict(time=int(ts*1000), **{r['device']:{k:r[k] for k in FIELDS[2:]} for r in (a,b)}))
        wrapped = evaluate('capture.json', json.dumps({'demo_data':True,'readings':pairs}), DEFAULTS)
        self.assertEqual(flat, wrapped)
        self.assertEqual(flat['final']['status'], 'NORMAL')
        self.assertEqual(flat['strongest_security']['category'], 'FALSE_ALARM_INJECTION')
        self.assertGreaterEqual(flat['peak_score'],70)
        self.assertIsNone(flat['first_fire'])
        self.assertTrue(flat['end'].startswith('2023-'))

    def test_fire_and_missing_sensor_values(self):
        rows = trial()[:2]
        for r in rows:
            r.update(flame=True, temperature_c=None, humidity_percent=None)
        report = evaluate('f.json', json.dumps(rows), DEFAULTS)
        self.assertTrue(report['first_fire']['fire'])
        self.assertIsNone(report['peak_score'])

    def test_invalid_files(self):
        rows = trial()[:2]
        bad_objects = [rows[:1], rows+rows, [dict(rows[0], timestamp_utc='2022-01-01'),rows[1]],
                       [dict(rows[0],flame='flame'),rows[1]], [dict(rows[0],temperature_c=-400),rows[1]],
                       [dict(rows[0],humidity_percent=None),rows[1]], {'incidents':[]}]
        bad = [('x.json',json.dumps(v)) for v in bad_objects] + [('x.csv','a,b\n2,3'),
               ('x.json',' '*(MAX_BYTES+1)),('x.txt','{}'),('x.json','{"readings":[],"readings":[]}')]
        for name, content in bad:
            with self.subTest(name=name, start=content[:25]), self.assertRaises(ValueError):
                evaluate(name,content,DEFAULTS)

    def test_limit_is_on_device_readings(self):
        base = trial()[:2]
        rows = []
        for i in range(501):
            ts = datetime.fromtimestamp(1700000000+i,timezone.utc).isoformat()
            rows.extend([dict(r,timestamp_utc=ts) for r in base])
        # Compact CSV stays below the byte limit.
        out=StringIO()
        writer=csv.DictWriter(out,fieldnames=FIELDS)
        writer.writeheader(); writer.writerows(rows)
        with self.assertRaisesRegex(ValueError,'1,000'):
            evaluate('x.csv',out.getvalue(),DEFAULTS)


if __name__ == '__main__':
    unittest.main()
