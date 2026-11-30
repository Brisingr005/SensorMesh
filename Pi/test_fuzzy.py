import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from pi_alert_engine import DEFAULTS, Reports, analyze, load_rules, monitor, reading
from pi_fuzzy import sugeno
from test_alert_engine import sample


def classify(history, **settings):
    now = max(row['timestamp'] for rows in history.values() for row in rows)
    return analyze(history, now, dict(DEFAULTS, **settings))


class FuzzyDetectorTests(unittest.TestCase):
    def test_normal_and_membership_interpolation(self):
        self.assertEqual(classify(sample())['integrity']['score'], 0)
        scores = [classify(sample(offset=gap))['integrity']['score']
                  for gap in (1.5, 2.625, 3.75, 4.875, 6)]
        self.assertEqual(scores, [0, 20, 40, 60, 80])
        self.assertEqual(sugeno(0.5, 0.5, 0.5, False), (0+80+45+80+90+95+85+100)/8)
        self.assertEqual(classify(sample(offset=4), temperature_offset_c=4)['status'], 'NORMAL')

    def test_config_and_decimal_threshold(self):
        self.assertEqual(load_rules(Path(__file__).with_name('detector_rules.json')), DEFAULTS)
        history = sample(duration=30)
        for rows in history.values():
            for row in rows:
                row['temperature_c'] = 15.1 + (row['timestamp']-1000)/30
        history['bait'][-1]['flame'] = 1
        self.assertTrue(classify(history)['fire_alert'])
        self.assertFalse(classify(history, rise_rate_c_min=2.001)['fire_alert'])

    def test_injection_and_suppression_by_direction(self):
        for flags, category in [((0, 1), 'FALSE_ALARM_INJECTION'), ((1, 0), 'ALARM_SUPPRESSION')]:
            with self.subTest(flags=flags):
                r = classify(sample(flames=flags))
                self.assertEqual(r['security_alert'], 'BREACH_ALERT')
                self.assertEqual(r['suspected_category'], category)
                self.assertEqual(r['physical_warning'], 'FLAME_REPORTED')
                self.assertFalse(r['breach_confirmed'])
                self.assertIsNone(r['attribution']['source_ip'])

    def test_midsem_step_to_45_and_short_transient(self):
        history = sample(duration=70)
        for row in history['bait']:
            if row['timestamp'] >= 1050:
                row.update(temperature_c=45, flame=1)
        def at(t):
            return classify({key: [row for row in rows if row['timestamp'] <= t]
                             for key, rows in history.items()})
        self.assertEqual(at(1048)['status'], 'NORMAL')
        first = at(1050)
        self.assertEqual(first['security_alert'], 'POSSIBLE_BREACH')
        self.assertFalse(first['integrity']['persistence_met'])
        self.assertEqual(at(1056)['security_alert'], 'BREACH_ALERT')
        history['bait'][-1].update(temperature_c=25, flame=0)
        self.assertNotEqual(classify(history)['security_alert'], 'BREACH_ALERT')

    def test_physical_event_survives_integrity_and_sensor_failure(self):
        for missing in (False, True):
            history = sample(flames=(1, 1))
            if missing:
                history['secure'][-1].update(temperature_c=None, humidity_percent=None)
            r = classify(history)
            self.assertTrue(r['fire_alert'])
            self.assertEqual(r['status'], 'FIRE_ALERT')
            self.assertEqual(r['integrity']['score'], None if missing else 0)
        r = classify(sample(flames=(1, 0), rising=(True, True)))
        self.assertTrue(r['fire_alert'])
        self.assertEqual(r['security_alert'], 'POSSIBLE_BREACH')
        self.assertEqual(r['integrity']['score'], 50)
        self.assertEqual(r['status'], 'FIRE_ALERT')
        short = sample(rising=(True, True))
        short['secure'][-1]['flame'] = 1
        first = classify(short)
        self.assertEqual(first['status'], 'FIRE_ALERT')
        self.assertEqual(first['security_alert'], 'NONE')
        r = classify(sample(flames=(1, 1), offset=20))
        self.assertTrue(r['fire_alert'])
        self.assertEqual(r['security_alert'], 'BREACH_ALERT')

    def test_baseline_and_hybrid_on_identical_pair(self):
        history = sample(offset=3.75)
        hybrid = classify(history)
        baseline = analyze(history, 1040, DEFAULTS, mode='baseline')
        self.assertEqual(hybrid['baseline'], baseline['baseline'])
        self.assertEqual(hybrid['integrity'], baseline['integrity'])
        self.assertEqual(baseline['security_alert'], 'BREACH_ALERT')
        self.assertEqual(hybrid['security_alert'], 'POSSIBLE_BREACH')

    def test_unaligned_stale_warmup_and_sensor_faults(self):
        warm = classify(sample(duration=4))
        self.assertEqual(warm['status'], 'COLLECTING_TREND')
        self.assertIsNone(warm['integrity']['score'])
        data = sample(flames=(1, 0))
        for delay in (6, 12):  # Still fresh but misaligned; then stale.
            data['bait'] = [row for row in sample()['bait'] if row['timestamp'] <= 1040-delay]
            r = classify(data)
            self.assertEqual(r['status'], 'DEVICE_HEALTH_ALERT')
            self.assertEqual(r['physical_warning'], 'FLAME_REPORTED')
            self.assertIsNone(r['integrity']['score'])
        data = sample()
        data['bait'][-1]['flame'] = None
        self.assertEqual(classify(data)['integrity']['state'], 'INSUFFICIENT_DATA')
        data['bait'][-1].update(flame=1, temperature_c=None, humidity_percent=None)
        r = classify(data)
        self.assertTrue(r['health_alerts'])
        self.assertEqual(r['security_alert'], 'POSSIBLE_BREACH')
        self.assertIsNone(r['integrity']['score'])

    def test_polling_and_gaps_do_not_create_persistence(self):
        history = sample()
        history['bait'][-1]['flame'] = 1
        for now in (1040, 1044, 1049):
            r = analyze(history, now, DEFAULTS)
            self.assertEqual(r['evidence']['flame_mismatch_pairs'], 1)
            self.assertFalse(r['integrity']['persistence_met'])
        history = sample(flames=(0, 1))
        history = {role: rows[:5] + rows[-2:] for role, rows in history.items()}
        self.assertEqual(classify(history)['evidence']['flame_mismatch_seconds'], 2)
        self.assertIsNone(classify(history)['integrity']['score'])

    def test_sql_row_format_and_incident_file(self):
        history = {}
        for index, role in enumerate(('secure', 'bait')):
            history[role] = []
            for sequence in range(21):
                received = datetime.fromtimestamp(1000+sequence*2, timezone.utc).replace(tzinfo=None)
                row = dict(sno=sequence+1, time=received, dht=f'{25+20*index}.00 C, 60.00 %', flame=index)
                history[role].append(reading(row))
        with TemporaryDirectory() as tmp:
            reports = Reports(Path(tmp), DEFAULTS)
            reports.save(classify(history), history, 1040)
            record = json.loads(reports.active_path.read_text())
            self.assertFalse(record['breach_confirmed'])
            self.assertEqual(record['latest']['baseline']['status'], 'BREACH_ALERT')
            self.assertEqual(record['latest']['integrity']['score'], 95)
            self.assertEqual(record['latest']['devices']['bait']['latest']['temperature_c'], 45)
            files = list(Path(tmp).glob('timeline-*.jsonl'))
            self.assertEqual(json.loads(files[0].read_text())['integrity']['state'], 'ASSESSED')

    def test_database_outage_is_a_health_event(self):
        class DatabaseError(Exception):
            pass

        # Exercise one real monitor iteration without a live DB on the test machine.
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            driver = patch.dict('sys.modules', {'pymysql': SimpleNamespace(MySQLError=DatabaseError)})
            outage = patch('pi_alert_engine.read_histories', side_effect=DatabaseError)
            stop = patch('pi_alert_engine.time.sleep', side_effect=KeyboardInterrupt)
            with driver, outage, stop:
                with self.assertRaises(KeyboardInterrupt):
                    monitor({}, DEFAULTS, directory, 'hybrid')
            record = json.loads((directory / 'latest_status.json').read_text())
            self.assertEqual(record['status'], 'DATABASE_UNAVAILABLE')
            self.assertEqual(record['baseline']['status'], 'DATABASE_UNAVAILABLE')
            self.assertEqual(record['integrity']['state'], 'UNAVAILABLE')
            self.assertIsNone(record['integrity']['score'])
            self.assertFalse(record['breach_confirmed'])

    def test_legacy_config_and_threshold_validation(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'rules.json'
            path.write_text('{"temperature_offset_c": -0.5}')
            cfg = load_rules(path)
            self.assertEqual(cfg['fuzzy_alert_score'], 70)
            self.assertEqual(cfg['temperature_offset_c'], -0.5)
            for invalid in ({'fuzzy_alert_score': 30}, {'mismatch_seconds': 30}, {'min_pairs': 1}):
                path.write_text(json.dumps(invalid))
                with self.assertRaises(ValueError):
                    load_rules(path)


if __name__ == '__main__':
    unittest.main()
