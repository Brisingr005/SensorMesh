#!/usr/bin/env python3
"""Pi computation only: existing MariaDB tables -> local dashboard JSON and incidents."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import time
import uuid

from pi_fuzzy import assess as fuzzy_assess

BASE = Path(__file__).resolve().parent
DEFAULTS = dict(stale_seconds=10, pair_skew_seconds=4, history_seconds=120,
                trend_seconds=30, trend_min_seconds=15, trend_min_samples=5,
                rise_delta_c=1.0, rise_rate_c_min=2.0, temperature_offset_c=0.0,
                temperature_difference_c=3.0, mismatch_seconds=5,
                breach_wait_seconds=30, min_pairs=3, clear_seconds=10,
                fuzzy_watch_score=35, fuzzy_alert_score=70)


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def reading(row):
    match = re.fullmatch(r'\s*([-+\d.]+) C, ([-+\d.]+) %\s*', row['dht'] or '')
    temp, humidity = None, None
    if match:
        try:
            t, h = map(float, match.groups())
            if math.isfinite(t) and math.isfinite(h) and -40 <= t <= 80 and 0 <= h <= 100:
                temp, humidity = t, h
        except ValueError:
            pass
    return dict(sno=row['sno'], timestamp=row['time'].replace(tzinfo=timezone.utc).timestamp(),
                temperature_c=temp, humidity_percent=humidity, flame=row['flame'])


def at_threshold(value, threshold):
    return value >= threshold or math.isclose(value, threshold, rel_tol=0, abs_tol=1e-10)


def trend(history, end, cfg):
    points = [r for r in history if end-cfg['trend_seconds'] <= r['timestamp'] <= end]
    unknown = dict(state='UNKNOWN', rate_c_min=None, delta_c=None)
    if (len(points) < cfg['trend_min_samples'] or
            any(r['temperature_c'] is None for r in points) or
            points[-1]['timestamp']-points[0]['timestamp'] < cfg['trend_min_seconds'] or
            any(b['timestamp']-a['timestamp'] > cfg['stale_seconds']
                for a, b in zip(points, points[1:]))):
        return unknown
    xs = [r['timestamp']-points[0]['timestamp'] for r in points]
    ys = [r['temperature_c'] for r in points]
    mx, my = sum(xs)/len(xs), sum(ys)/len(ys)
    rate = 60*sum((x-mx)*(y-my) for x, y in zip(xs, ys))/sum((x-mx)**2 for x in xs)
    delta = ys[-1]-ys[0]
    middle = len(ys)//2
    half_min = cfg['rise_delta_c'] / 4
    sustained = at_threshold(ys[middle]-ys[0], half_min) and at_threshold(ys[-1]-ys[middle], half_min)
    # Sensor decimals and the fitted slope can land a few float ULPs below an inclusive boundary.
    rising = (at_threshold(delta, cfg['rise_delta_c']) and
              at_threshold(rate, cfg['rise_rate_c_min']) and sustained)
    return dict(state='RISING' if rising else 'NOT_RISING', rate_c_min=round(rate, 3), delta_c=round(delta, 3))


def pair_readings(secure, bait, cfg):
    pairs, i, j = [], len(secure)-1, len(bait)-1
    while i >= 0 and j >= 0:
        difference = secure[i]['timestamp']-bait[j]['timestamp']
        if abs(difference) <= cfg['pair_skew_seconds']:
            pairs.append((secure[i], bait[j])); i -= 1; j -= 1
        elif difference < 0:
            j -= 1
        else:
            i -= 1
    return list(reversed(pairs))


def analyze_baseline(histories, now, cfg):
    result = dict(schema_version=1, computed_at=utc(now), fire_alert=False,
                  security_alert='NONE', breach_confirmed=False, health_alerts=[],
                  physical_warning='NONE', reasons=[], devices={}, evidence={})
    for role in ('secure', 'bait'):
        history = histories[role]
        latest = history[-1] if history else None
        age = now-latest['timestamp'] if latest else None
        fresh = latest is not None and 0 <= age <= cfg['stale_seconds']
        result['devices'][role] = dict(latest=latest, age_seconds=age, fresh=fresh,
                                      trend=trend(history, latest['timestamp'], cfg) if fresh else dict(state='UNKNOWN'))
        if not fresh:
            result['health_alerts'].append(role+': missing/stale or clock invalid')
        else:
            if latest['flame'] not in (0, 1):
                result['health_alerts'].append(role+': invalid flame reading')
            if latest['temperature_c'] is None:
                result['health_alerts'].append(role+': invalid DHT reading')
            if latest['flame'] == 1:
                result['physical_warning'] = 'FLAME_REPORTED'
    devices = result['devices']
    pairs = pair_readings(histories['secure'], histories['bait'], cfg)
    usable = (pairs and all(d['fresh'] for d in devices.values()) and
              all(pairs[-1][i]['sno'] == devices[r]['latest']['sno']
                  for i, r in enumerate(('secure', 'bait'))))
    if not usable:
        result['physical_reasons'] = [
            role + ' reports flame; paired physical assessment unavailable'
            for role, dev in devices.items() if dev['fresh'] and dev['latest']['flame'] == 1
        ]
        result['reasons'].extend(result['physical_reasons'])
        result['health_alerts'].append('Comparison unavailable: readings missing or not aligned')
        result['reasons'].append('No reliable recent pair; security classification withheld')
        return finish(result)
    a, b = pairs[-1]
    valid_flame = a['flame'] in (0, 1) and b['flame'] in (0, 1)
    mismatch = valid_flame and a['flame'] != b['flame']

    def temp_diff(pair):
        x, y = pair
        if x['temperature_c'] is None or y['temperature_c'] is None:
            return None
        return y['temperature_c']-x['temperature_c']-cfg['temperature_offset_c']

    def run(predicate):
        selected = []
        for pair in reversed(pairs):
            if not predicate(pair):
                break
            if selected and any(selected[-1][i]['timestamp']-pair[i]['timestamp'] > cfg['stale_seconds'] for i in (0, 1)):
                break
            selected.append(pair)
        duration = (max(r['timestamp'] for r in selected[0])-max(r['timestamp'] for r in selected[-1])) if selected else 0
        return duration, len(selected)

    seconds, count = run(lambda p: mismatch and p[0]['flame'] == a['flame'] and p[1]['flame'] == b['flame'])
    delta = temp_diff((a, b))
    temp_seconds, temp_count = run(lambda p: temp_diff(p) is not None and at_threshold(abs(temp_diff(p)), cfg['temperature_difference_c']))
    temp_mismatch = delta is not None and at_threshold(abs(delta), cfg['temperature_difference_c'])
    persistent_temp = temp_mismatch and temp_seconds >= cfg['mismatch_seconds'] and temp_count >= cfg['min_pairs']
    trends = [devices[r]['trend']['state'] for r in ('secure', 'bait')]
    both_rising = trends == ['RISING', 'RISING']
    result['evidence'] = dict(flame_mismatch=mismatch, flame_mismatch_seconds=seconds,
        flame_mismatch_pairs=count, temperature_difference_c=delta,
        temperature_mismatch=temp_mismatch, temperature_mismatch_seconds=temp_seconds,
        temperature_mismatch_pairs=temp_count, pair_skew_seconds=abs(a['timestamp']-b['timestamp']),
        thresholds=cfg)
    if valid_flame and a['flame'] == b['flame'] == 1:
        result['fire_alert'] = True
        result['reasons'].append('Both sensors report flame; temperature rise is not required')
    elif mismatch and both_rising:
        result['fire_alert'] = True
        result['reasons'].append('Flame disagreement with sustained temperature rise on both devices')
    elif both_rising:
        if result['physical_warning'] == 'NONE':
            result['physical_warning'] = 'HEATING_DETECTED'
        result['reasons'].append('Both temperatures rising without paired flame confirmation')
    if result['physical_warning'] == 'FLAME_REPORTED' and not result['fire_alert']:
        role = 'Protected' if a['flame'] == 1 else 'Bait'
        result['reasons'].append(role + ' ESP32 reports flame')
    result['physical_reasons'] = list(result['reasons'])
    if mismatch:
        result['security_alert'] = 'POSSIBLE_BREACH'
        result['reasons'].append('Flame disagreement: manipulation, sensor fault or positioning difference possible')
        if persistent_temp:
            result['security_alert'] = 'BREACH_ALERT'
            result['reasons'].append('Flame disagreement and persistent temperature disagreement')
        elif seconds >= cfg['breach_wait_seconds'] and count >= cfg['min_pairs'] and trends == ['NOT_RISING', 'NOT_RISING']:
            result['security_alert'] = 'BREACH_ALERT'
            result['reasons'].append('Persistent flame disagreement; neither temperature shows sustained rise')
        elif both_rising:
            result['security_alert'] = 'NONE'
        result['suspected_category'] = 'FALSE_ALARM_INJECTION' if a['flame'] == 0 else 'ALARM_SUPPRESSION'
    elif persistent_temp:
        result['security_alert'] = 'BREACH_ALERT'
        result['suspected_category'] = 'TEMPERATURE_ANOMALY'
        result['reasons'].append('Persistent temperature disagreement; manipulation or sensor/environment difference possible')
    elif temp_mismatch:
        result['security_alert'] = 'POSSIBLE_BREACH'
        result['reasons'].append('Temperature disagreement awaiting persistence check')
    if not result['reasons']:
        result['reasons'].append('No rule triggered in available readings')
    return finish(result)


def analyze(histories, now, cfg, mode='hybrid'):
    """Evaluate both methods on one snapshot. Mode selects the reported verdict."""
    if mode not in ('baseline', 'hybrid'):
        raise ValueError('Detector mode must be baseline or hybrid')
    result = analyze_baseline(histories, now, cfg)
    result['baseline'] = dict(status=result['status'], security_alert=result['security_alert'],
                              suspected_category=result.get('suspected_category'),
                              reasons=list(result['reasons']))
    assessment = fuzzy_assess(result, cfg)
    result['detector_mode'] = mode
    result['integrity'] = assessment
    if mode == 'hybrid':
        result['security_alert'] = assessment['alert']
        result['suspected_category'] = assessment['suspected_category']
        result['reasons'] = result['physical_reasons'] + assessment['reasons']
        finish(result)
        if result['status'] == 'NORMAL' and assessment['state'] == 'WARMING_UP':
            result['status'] = 'COLLECTING_TREND'
    return result


def finish(result):
    security = result['security_alert']
    if result['fire_alert']:
        # Keep a low-confidence watch in its own field while showing the fire alert.
        combined = security == 'BREACH_ALERT'
        if result.get('detector_mode') != 'hybrid':
            combined = security != 'NONE'  # Historical fixed-rule headline.
        result['status'] = 'FIRE_AND_BREACH_ALERT' if combined else 'FIRE_ALERT'
    elif security != 'NONE':
        result['status'] = security
    elif result['health_alerts']:
        result['status'] = 'DEVICE_HEALTH_ALERT'
    elif result['physical_warning'] != 'NONE':
        result['status'] = 'PHYSICAL_WARNING'
    else:
        result['status'] = 'NORMAL'
    result['attribution'] = dict(source_ip=None, request_details=None,
        reason='Sensor tables contain no attacker access metadata')
    return result


def atomic_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2), encoding='utf-8')
    temporary.replace(path)


class Reports:
    def __init__(self, directory, cfg):
        self.directory, self.cfg = directory, cfg
        directory.mkdir(parents=True, exist_ok=True)
        self.active_path = directory/'active_incident.json'
        self.active = json.loads(self.active_path.read_text()) if self.active_path.exists() else None
        self.normal_since = None
        self.last_normal = None
        self.signature = None

    @staticmethod
    def signature_for(snapshot):
        return (snapshot['status'], snapshot['security_alert'], snapshot.get('suspected_category'),
                tuple(snapshot['health_alerts']), snapshot.get('detector_mode'))

    def save(self, snapshot, histories, now):
        atomic_json(self.directory/'latest_status.json', snapshot)
        signature = self.signature_for(snapshot)
        if signature != self.signature:
            print(utc(now), snapshot['status'], '; '.join(snapshot['reasons']), flush=True)
            self.signature = signature
        # Complete per-poll evidence timeline for later incident/AWS processing.
        with (self.directory/('timeline-'+utc(now)[:10]+'.jsonl')).open('a', encoding='utf-8') as log:
            log.write(json.dumps(snapshot)+'\n')
        if snapshot['status'] != 'NORMAL':
            self.normal_since = None
            self.last_normal = None
            if snapshot['status'] == 'COLLECTING_TREND' and self.active is None:
                return
            if self.active is None:
                self.active = dict(incident_id=str(uuid.uuid4()), started_at=utc(now), started_epoch=now,
                    affected_devices=['secure', 'bait'], transitions=[], initial_readings=histories,
                    response='Logged only; no automatic blocking', breach_confirmed=False)
            transitions = self.active['transitions']
            if not transitions or self.signature_for(transitions[-1]['evidence']) != signature:
                transitions.append(dict(time=utc(now), status=snapshot['status'], evidence=snapshot))
            self.active['latest'] = snapshot
            self.active['duration_seconds'] = now-self.active['started_epoch']
            atomic_json(self.active_path, self.active)
        elif self.active:
            stamps = tuple(snapshot['devices'][role]['latest']['timestamp'] for role in ('secure', 'bait'))
            if self.last_normal is None or any(
                    not 0 <= current - last <= self.cfg['stale_seconds']
                    for current, last in zip(stamps, self.last_normal)):
                self.normal_since = stamps
            self.last_normal = stamps
            if all(current - start >= self.cfg['clear_seconds']
                   for current, start in zip(stamps, self.normal_since)):
                self.active.update(ended_at=utc(now), duration_seconds=now-self.active['started_epoch'],
                                   outcome='Readings returned to normal', final_readings=histories, latest=snapshot)
                atomic_json(self.directory/(self.active['incident_id']+'.json'), self.active)
                self.active = None
                atomic_json(self.active_path, None)


def load_rules(path):
    cfg = dict(DEFAULTS)
    if path.exists():
        settings = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(settings, dict) or set(settings) - set(cfg):
            raise ValueError('Expected a JSON object containing supported rule settings')
        cfg.update(settings)
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in cfg.values()):
        raise ValueError('Rule settings must be finite numbers')
    if any(v <= 0 for k, v in cfg.items() if k != 'temperature_offset_c'):
        raise ValueError('Rule settings must be positive (except temperature offset)')
    for key in ('trend_min_samples', 'min_pairs'):
        if type(cfg[key]) is not int or cfg[key] < 2:
            raise ValueError(key + ' must be an integer of at least 2')
    if cfg['trend_min_seconds'] > cfg['trend_seconds']:
        raise ValueError('Trend window must cover its minimum sample span')
    if cfg['breach_wait_seconds'] <= cfg['mismatch_seconds']:
        raise ValueError('Breach wait must exceed the initial mismatch window')
    if cfg['history_seconds'] < cfg['breach_wait_seconds'] + cfg['trend_seconds']:
        raise ValueError('History must cover breach wait plus trend window')
    if not 0 < cfg['fuzzy_watch_score'] < cfg['fuzzy_alert_score'] <= 100:
        raise ValueError('Expected 0 < fuzzy watch threshold < alert threshold <= 100')
    return cfg


def read_histories(config, cfg):
    import pymysql

    histories = {}
    with closing(pymysql.connect(
            unix_socket=config.get('db_socket', '/run/mysqld/mysqld.sock'),
            user=config['db_user'], password=config['db_password'],
            database='sensormesh_midsem', autocommit=False,
            cursorclass=pymysql.cursors.DictCursor, connect_timeout=5, read_timeout=5, write_timeout=5,
            init_command="SET SESSION time_zone = '+00:00'")) as db:
        with db.cursor() as cursor:
            cursor.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT')
            cutoff = datetime.fromtimestamp(time.time() - cfg['history_seconds'], timezone.utc)
            cutoff_utc = cutoff.replace(tzinfo=None)
            for role in ('secure', 'bait'):
                # Bound work even if a device is offline and its table is large.
                # The table identifier comes from the fixed pair of role names above.
                cursor.execute(f"""
                    SELECT sno, `time`, dht, flame FROM (
                        SELECT sno, `time`, dht, flame FROM `{role}`
                        ORDER BY sno DESC LIMIT 1000
                    ) AS recent
                    WHERE `time` >= %s ORDER BY sno
                """, (cutoff_utc,))
                histories[role] = [reading(row) for row in cursor.fetchall()]
    return histories


def monitor(config, cfg, output, mode):
    import pymysql

    reports = Reports(output, cfg)
    print('SensorMesh detector running in ' + mode + ' mode. Calibrate thresholds on lab trials.', flush=True)
    while True:
        try:
            histories = read_histories(config, cfg)
            now = time.time()
            snapshot = analyze(histories, now, cfg, mode)
        except pymysql.MySQLError:
            histories = {'secure': [], 'bait': []}
            now = time.time()
            snapshot = analyze(histories, now, cfg, mode)
            reason = 'Cannot read sensor database; check MariaDB, credentials and SELECT grants'
            snapshot.update(status='DATABASE_UNAVAILABLE', reasons=[reason])
            snapshot['baseline'].update(status='DATABASE_UNAVAILABLE', reasons=[reason])
        reports.save(snapshot, histories, now)
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(BASE/'private/receiver_config.json'))
    parser.add_argument('--rules', default=str(BASE/'detector_rules.json'))
    parser.add_argument('--output', type=Path, default=BASE/'alerts')
    parser.add_argument('--mode', choices=('hybrid', 'baseline'), default='hybrid')
    args = parser.parse_args()
    import fcntl  # Raspberry Pi OS file locking: one writer per alerts directory.
    config = json.loads(Path(args.config).read_text(encoding='utf-8'))
    cfg = load_rules(Path(args.rules))
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output/'.detector.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, 'A detector already owns this alerts directory.\n')
        try:
            monitor(config, cfg, args.output, args.mode)
        except KeyboardInterrupt:
            print('Detector stopped.')


if __name__ == '__main__':
    main()
