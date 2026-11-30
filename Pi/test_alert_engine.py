import json
from pathlib import Path
import tempfile
import unittest
from pi_alert_engine import analyze, DEFAULTS, Reports, trend


def sample(flames=(0, 0), rising=(False, False), offset=0, duration=40):
    histories = {}
    for i, role in enumerate(('secure', 'bait')):
        histories[role] = [dict(sno=t+1, timestamp=1000+t,
            temperature_c=25+(t*0.1 if rising[i] else 0)+(offset if i else 0),
            humidity_percent=60, flame=flames[i]) for t in range(0, duration+1, 2)]
    return histories


class RulesTest(unittest.TestCase):
    def check(self, expected, **kw):
        data = sample(**kw)
        result = analyze(data, data['secure'][-1]['timestamp'], DEFAULTS, mode='baseline')
        self.assertEqual(result['status'], expected)
        self.assertFalse(result['breach_confirmed'])
        return result

    def test_combinations(self):
        self.check('NORMAL')
        self.check('FIRE_ALERT', flames=(1, 1))
        self.check('FIRE_ALERT', flames=(0, 1), rising=(True, True))
        self.check('FIRE_ALERT', flames=(1, 0), rising=(True, True))
        self.check('POSSIBLE_BREACH', flames=(0, 1), duration=10)
        self.check('BREACH_ALERT', flames=(0, 1))
        self.check('BREACH_ALERT', flames=(1, 0))
        self.check('BREACH_ALERT', flames=(0, 1), offset=20)
        self.check('BREACH_ALERT', offset=20)
        self.check('FIRE_AND_BREACH_ALERT', flames=(1, 1), offset=20)
        self.check('PHYSICAL_WARNING', rising=(True, True))

    def test_invalid_stale_and_unknown(self):
        data = sample(flames=(0, 1))
        for row in data['bait']:
            row['temperature_c'] = None
        result = analyze(data, 1040, DEFAULTS)
        self.assertEqual(result['security_alert'], 'POSSIBLE_BREACH')
        self.assertTrue(result['health_alerts'])
        self.assertEqual(analyze(data, 1100, DEFAULTS)['status'], 'DEVICE_HEALTH_ALERT')
        self.assertEqual(analyze({'secure': [], 'bait': []}, 1040, DEFAULTS)['status'], 'DEVICE_HEALTH_ALERT')

    def test_duplicate_polls_and_gap(self):
        data = sample(flames=(0, 1), duration=2)
        for now in (1002, 1003, 1004):
            self.assertEqual(analyze(data, now, DEFAULTS)['security_alert'], 'POSSIBLE_BREACH')
        data = sample(flames=(0, 1))
        for role in data:
            data[role] = data[role][:3]+data[role][-2:]
        self.assertEqual(analyze(data, 1040, DEFAULTS)['security_alert'], 'POSSIBLE_BREACH')

    def test_step_not_rise(self):
        data = sample()['bait']
        for row in data[-3:]:
            row['temperature_c'] = 45
        self.assertEqual(trend(data, 1040, DEFAULTS)['state'], 'NOT_RISING')

    def test_incident_recovery_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            reports = Reports(path, DEFAULTS)
            data = sample(flames=(0, 1))
            reports.save(analyze(data, 1040, DEFAULTS), data, 1040)
            identifier = reports.active['incident_id']
            reports = Reports(path, DEFAULTS)
            self.assertEqual(reports.active['incident_id'], identifier)
            data = sample()
            normal = analyze(data, 1040, DEFAULTS)
            reports.save(normal, data, 1041)
            self.assertIsNotNone(reports.active)
            reports.save(normal, data, 1047)
            self.assertIsNotNone(reports.active)  # Polling the same pair cannot prove recovery.
            for seconds in (46, 52):
                data = sample(duration=seconds)
                reports.save(analyze(data, 1000+seconds, DEFAULTS), data, 1000+seconds)
            self.assertIsNone(reports.active)
            self.assertEqual(json.loads((path/(identifier+'.json')).read_text())['outcome'], 'Readings returned to normal')


if __name__ == '__main__':
    unittest.main()
