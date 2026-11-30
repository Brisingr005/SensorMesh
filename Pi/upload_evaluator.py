"""Replay a bounded SensorMesh readings file using the live detector at recorded times."""
import csv
from collections import deque
from datetime import datetime
from io import StringIO
from itertools import groupby
import json
import math
from pathlib import Path

from pi_alert_engine import analyze, utc

MAX_BYTES = 128 * 1024
MAX_ROWS = 1000
FIELDS = ('timestamp_utc', 'device', 'temperature_c', 'humidity_percent', 'flame')
SENSORS = set(FIELDS[2:])


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('JSON contains a duplicate field')
        obj[key] = value
    return obj


def instant(value, epoch_ms=False):
    try:
        if epoch_ms and type(value) in (int, float):
            ts = value / 1000
        else:
            if not isinstance(value, str) or len(value) > 40:
                raise ValueError()
            date = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
            if date.utcoffset() is None:
                raise ValueError()
            ts = date.timestamp()
        if not math.isfinite(ts) or not 0 <= ts < 4102444800:
            raise ValueError()
        return ts
    except (ValueError, TypeError, OverflowError, OSError) as exc:
        raise ValueError('Use timestamps from 1970–2099 with a UTC offset or Z') from exc


def number(value, low, high):
    if value is None or value == '':
        return None
    # The dashboard CSV writer quotes negative numbers with a leading apostrophe.
    if isinstance(value, str) and value.startswith("'-"):
        value = value[1:]
    if type(value) not in (str, int, float):
        raise ValueError('Invalid temperature or humidity')
    try:
        result = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError('Invalid temperature or humidity') from exc
    if not math.isfinite(result) or not low <= result <= high:
        raise ValueError('Temperature or humidity is outside sensor range')
    return result


def measurement(role, ts, values, line):
    if role not in ('secure', 'bait'):
        raise ValueError('Device must be secure or bait')
    temperature = number(values['temperature_c'], -40, 80)
    humidity = number(values['humidity_percent'], 0, 100)
    if (temperature is None) != (humidity is None):
        raise ValueError('Use null or blank for both DHT values when unavailable')
    flame = values['flame']
    if flame is None or flame == '':
        flame = None
    elif type(flame) in (str, int, bool) and flame in ('0', '1', 0, 1):
        flame = int(flame)
    else:
        raise ValueError('Flame must be 0, 1, true, false or null')
    return role, dict(sno=line, timestamp=ts, temperature_c=temperature,
                      humidity_percent=humidity, flame=flame)


def parse_file(name, content):
    if not isinstance(content, str) or not 0 < len(content.encode('utf-8')) <= MAX_BYTES:
        raise ValueError('Choose a nonempty UTF-8 file up to 128 KiB')
    text = content.lstrip('\ufeff')
    ext = Path(name).suffix.lower()
    if ext == '.csv':
        reader = csv.DictReader(StringIO(text, newline=''), strict=True)
        if sorted(reader.fieldnames or []) != sorted(FIELDS):
            raise ValueError('CSV header must contain ' + ','.join(FIELDS))
        raw = reader
    elif ext == '.json':
        obj = json.loads(text, object_pairs_hook=unique_keys)
        raw = obj.get('readings') if isinstance(obj, dict) else obj
        if not isinstance(raw, list):
            raise ValueError('Expected a readings array or an object with a readings array')
    else:
        raise ValueError('Only .csv and .json files are supported')
    rows = []
    unique = set()
    for index, record in enumerate(raw, 1):
        try:
            if not isinstance(record, dict):
                raise ValueError('Expected a reading object')
            if set(record) == set(FIELDS):
                if ext == '.csv' and any(v is None for v in record.values()):
                    raise ValueError('CSV row is missing cells')
                entries = [(record['device'], instant(record['timestamp_utc']), record)]
            elif ext == '.json' and set(record) == {'time', 'secure', 'bait'}:
                ts = instant(record['time'], epoch_ms=True)
                entries = [(role, ts, record[role]) for role in ('secure', 'bait')]
                if any(not isinstance(v, dict) or set(v) != SENSORS for _, _, v in entries):
                    raise ValueError('Paired readings need temperature_c, humidity_percent and flame')
            else:
                raise ValueError('Reading fields do not match the upload schema')
            for role, ts, values in entries:
                role, row = measurement(role, ts, values, index)
                if (role, ts) in unique:
                    raise ValueError('Duplicate device and timestamp')
                unique.add((role, ts))
                rows.append((role, row))
                if len(rows) > MAX_ROWS:
                    raise ValueError('At most 1,000 device readings per upload')
        except ValueError as exc:
            raise ValueError(f'Record {index}: {exc}') from exc
    if {role for role, _ in rows} != {'secure', 'bait'}:
        raise ValueError('Include readings from both secure and bait devices')
    return sorted(rows, key=lambda entry: entry[1]['timestamp'])


def evidence(snapshot):
    return dict(at=snapshot['computed_at'], status=snapshot['status'], fire=snapshot['fire_alert'],
                security=snapshot['security_alert'], score=snapshot['integrity']['score'],
                baseline=snapshot['baseline']['status'], category=snapshot.get('suspected_category'),
                reasons=snapshot['reasons'], health=snapshot['health_alerts'])


def evaluate(name, content, rules):
    try:
        rows = parse_file(name, content)
    except (csv.Error, RecursionError, UnicodeError) as exc:
        raise ValueError('Invalid CSV/JSON encoding or structure') from exc
    histories = {role: deque() for role in ('secure', 'bait')}
    ranks = {'NONE': 0, 'POSSIBLE_BREACH': 1, 'BREACH_ALERT': 2}
    strongest = None
    peak = None
    first_fire = None
    last_key = None
    transitions = []
    transition_count = 0
    # Advance once per recorded instant, adding both devices before comparing.
    for ts, group in groupby(rows, key=lambda entry: entry[1]['timestamp']):
        for role, row in group:
            histories[role].append(row)
        for stream in histories.values():
            while stream and stream[0]['timestamp'] < ts - rules['history_seconds']:
                stream.popleft()
        result = evidence(analyze({role: list(stream) for role, stream in histories.items()}, ts, rules))
        if result['fire'] and first_fire is None:
            first_fire = result
        if result['score'] is not None:
            peak = result['score'] if peak is None else max(peak, result['score'])
        if strongest is None or ranks[result['security']] > ranks[strongest['security']]:
            strongest = result
        key = (result['status'], result['security'], result['fire'], result['category'])
        if key != last_key:
            transition_count += 1
            if len(transitions) < 20:
                transitions.append({k: result[k] for k in ('at', 'status', 'fire', 'security', 'score')})
            last_key = key
    return dict(schema_version=1, source='uploaded_readings', detector_mode='hybrid',
                detector_rules=dict(rules), rows=len(rows), start=utc(rows[0][1]['timestamp']),
                end=result['at'], final=result, strongest_security=strongest, first_fire=first_fire,
                peak_score=peak, transition_count=transition_count, transitions=transitions)
