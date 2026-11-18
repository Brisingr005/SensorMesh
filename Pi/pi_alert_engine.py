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

BASE = Path(__file__).resolve().parent
DEFAULTS = dict(stale_seconds=10, pair_skew_seconds=4, history_seconds=120,
                trend_seconds=30, trend_min_seconds=15, trend_min_samples=5,
                rise_delta_c=1.0, rise_rate_c_min=2.0, temperature_offset_c=0.0,
                temperature_difference_c=3.0, mismatch_seconds=5,
                breach_wait_seconds=30, min_pairs=3, clear_seconds=10)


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
    sustained = ys[middle]-ys[0] >= cfg['rise_delta_c']/4 and ys[-1]-ys[middle] >= cfg['rise_delta_c']/4
    rising = delta >= cfg['rise_delta_c'] and rate >= cfg['rise_rate_c_min'] and sustained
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


def analyze(histories, now, cfg):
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
    temp_seconds, temp_count = run(lambda p: temp_diff(p) is not None and abs(temp_diff(p)) >= cfg['temperature_difference_c'])
    temp_mismatch = delta is not None and abs(delta) >= cfg['temperature_difference_c']
    persistent_temp = temp_mismatch and temp_seconds >= cfg['mismatch_seconds'] and temp_count >= cfg['min_pairs']
    trends = [devices[r]['trend']['state'] for r in ('secure', 'bait')]
    both_rising = trends == ['RISING', 'RISING']
    result['evidence'] = dict(flame_mismatch=mismatch, flame_mismatch_seconds=seconds,
        flame_mismatch_pairs=count, temperature_difference_c=delta,
        temperature_mismatch=temp_mismatch, temperature_mismatch_seconds=temp_seconds, thresholds=cfg)
    if valid_flame and a['flame'] == b['flame'] == 1:
        result['fire_alert'] = True
        result['reasons'].append('Both sensors report flame; temperature rise is not required')
    elif mismatch and both_rising:
        result['fire_alert'] = True
        result['reasons'].append('Flame disagreement with sustained temperature rise on both devices')
    elif both_rising:
        result['physical_warning'] = 'HEATING_DETECTED'
        result['reasons'].append('Both temperatures rising without flame confirmation')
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


def finish(result):
    result['status'] = ('FIRE_AND_BREACH_ALERT' if result['fire_alert'] and result['security_alert'] != 'NONE'
                        else 'FIRE_ALERT' if result['fire_alert'] else result['security_alert']
                        if result['security_alert'] != 'NONE' else 'DEVICE_HEALTH_ALERT'
                        if result['health_alerts'] else 'PHYSICAL_WARNING'
                        if result['physical_warning'] != 'NONE' else 'NORMAL')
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
        self.normal_since, self.signature = None, None

    def save(self, snapshot, histories, now):
        atomic_json(self.directory/'latest_status.json', snapshot)
        signature = (snapshot['status'], snapshot['security_alert'], tuple(snapshot['health_alerts']))
        if signature != self.signature:
            print(utc(now), snapshot['status'], '; '.join(snapshot['reasons']), flush=True)
            self.signature = signature
        # Complete per-poll evidence timeline for later incident/AWS processing.
        with (self.directory/('timeline-'+utc(now)[:10]+'.jsonl')).open('a', encoding='utf-8') as log:
            log.write(json.dumps(snapshot)+'\n')
        if snapshot['status'] != 'NORMAL':
            self.normal_since = None
            if self.active is None:
                self.active = dict(incident_id=str(uuid.uuid4()), started_at=utc(now), started_epoch=now,
                    affected_devices=['secure', 'bait'], transitions=[], initial_readings=histories,
                    response='Logged only; no automatic blocking', breach_confirmed=False)
            if not self.active['transitions'] or self.active['transitions'][-1]['status'] != snapshot['status']:
                self.active['transitions'].append(dict(time=utc(now), status=snapshot['status'], evidence=snapshot))
            self.active['latest'] = snapshot
            self.active['duration_seconds'] = now-self.active['started_epoch']
            atomic_json(self.active_path, self.active)
        elif self.active:
            if self.normal_since is None:
                self.normal_since = now
            if now-self.normal_since >= self.cfg['clear_seconds']:
                self.active.update(ended_at=utc(now), duration_seconds=now-self.active['started_epoch'],
                                   outcome='Readings returned to normal', final_readings=histories, latest=snapshot)
                atomic_json(self.directory/(self.active['incident_id']+'.json'), self.active)
                self.active = None
                atomic_json(self.active_path, None)


def main():
    import pymysql
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(BASE/'private/receiver_config.json'))
    parser.add_argument('--rules', default=str(BASE/'detector_rules.json'))
    parser.add_argument('--output', default=str(BASE/'alerts'))
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    cfg = dict(DEFAULTS)
    if Path(args.rules).exists():
        cfg.update(json.loads(Path(args.rules).read_text()))
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in cfg.values()):
        raise ValueError('Rule settings must be finite numbers')
    if any(v <= 0 for k, v in cfg.items() if k != 'temperature_offset_c'):
        raise ValueError('Rule settings must be positive (except temperature offset)')
    if cfg['history_seconds'] < cfg['breach_wait_seconds']+cfg['trend_seconds']:
        raise ValueError('History must cover breach wait plus trend window')
    reports = Reports(Path(args.output), cfg)
    print('SensorMesh alert engine running. Thresholds are provisional; calibrate in your lab.', flush=True)
    try:
        while True:
            now = time.time()
            histories = {'secure': [], 'bait': []}
            try:
                with closing(pymysql.connect(
                    unix_socket=config.get('db_socket', '/run/mysqld/mysqld.sock'),
                    user=config['db_user'], password=config['db_password'],
                    database='sensormesh_midsem', autocommit=False,
                    cursorclass=pymysql.cursors.DictCursor, connect_timeout=5, read_timeout=5, write_timeout=5,
                    init_command="SET SESSION time_zone = '+00:00'")) as db:
                    with db.cursor() as cursor:
                        cursor.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT')
                        for role in histories:
                            cursor.execute('SELECT sno, `time`, dht, flame FROM `'+role+'` ORDER BY sno DESC LIMIT 1000')
                            histories[role] = [reading(r) for r in reversed(cursor.fetchall())
                                if r['time'].replace(tzinfo=timezone.utc).timestamp() >= now-cfg['history_seconds']]
                snapshot = analyze(histories, now, cfg)
            except pymysql.MySQLError:
                snapshot = analyze({'secure': [], 'bait': []}, now, cfg)
                snapshot.update(status='DATABASE_UNAVAILABLE', reasons=['Cannot read sensor database; detection unavailable'])
            reports.save(snapshot, histories, now)
            time.sleep(1)
    except KeyboardInterrupt:
        print('Detector stopped. Receiver continues independently.')


if __name__ == '__main__':
    main()
