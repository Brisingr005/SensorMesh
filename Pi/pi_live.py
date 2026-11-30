"""Publish measured data for signed-in SensorMesh dashboard users."""
from datetime import datetime
import json
from pathlib import Path
import time
import uuid

from pi_alert_engine import read_histories, utc


def reading_rows(histories, until):
    rows = {}
    for device in ('secure', 'bait'):
        for sample in histories.get(device, []):
            ts = sample['timestamp']
            if ts <= until:
                rows[(ts, device)] = dict(timestamp_utc=utc(ts), device=device,
                                          temperature_c=sample.get('temperature_c'),
                                          humidity_percent=sample.get('humidity_percent'), flame=sample.get('flame'))
    return [rows[key] for key in sorted(rows)]


def incident_summary(doc):
    latest = doc['latest']
    # A resolved incident's final snapshot can be normal. Preserve the last alert.
    events = doc.get('transitions') or []
    evidence = events[-1]['evidence'] if events else latest
    slices = {}
    for role in ('secure', 'bait'):
        before = doc.get('initial_readings', {}).get(role, [])[-12:]
        after = doc.get('final_readings', {}).get(role, [])[-12:]
        slices[role] = before + [r for r in [latest['devices'].get(role, {}).get('latest')] if r] + after
    return dict(id=doc['incident_id'], at=doc['started_at'], end=doc.get('ended_at'),
                status=evidence['status'], category=evidence.get('suspected_category') or evidence['status'],
                reasons=evidence['reasons'], duration_seconds=doc.get('duration_seconds'),
                outcome=doc.get('outcome'), readings=reading_rows(slices, float('inf')))


def recent_incidents(directory):
    paths = []
    for path in directory.glob('*.json'):
        try:
            uuid.UUID(path.stem)
        except ValueError:
            continue
        paths.append(path)
    paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    items = {}
    for path in paths[:6] + [directory/'active_incident.json']:
        try:
            doc = json.loads(path.read_text())
        except FileNotFoundError:
            continue
        if doc:
            items[doc['incident_id']] = incident_summary(doc)
    return sorted(items.values(), key=lambda i: i['at'], reverse=True)


class LivePublisher:
    def __init__(self, root, rules):
        self.root = Path(root)
        self.rules = rules
        self.last_sent = None
        self.next_check = 0

    def publish(self, table):
        now = time.time()
        if now < self.next_check:
            return
        self.next_check = now + 5
        directory = self.root/'alerts'
        try:
            snapshot = json.loads((directory/'latest_status.json').read_text())
        except FileNotFoundError:
            return  # File uploads also work on a Pi without a live detector.
        stamp = snapshot['computed_at']
        until = datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()
        if stamp == self.last_sent or not 0 <= now-until < 60:
            return
        if snapshot['status'] == 'DATABASE_UNAVAILABLE':
            histories = {}
        else:
            config = json.loads((self.root/'private/receiver_config.json').read_text())
            histories = read_histories(config, self.rules)
        rows = reading_rows(histories, until)[-400:]
        doc = dict(snapshot=snapshot, readings=rows, incidents=recent_incidents(directory),
                   stale_seconds=self.rules['stale_seconds'])
        key = dict(owner='sensormesh:pi', job_id='live')
        table.update_item(Key=key, UpdateExpression='SET payload_json=:p, expires_at=:ttl, sample_time=:ts',
                          ConditionExpression='attribute_not_exists(sample_time) OR sample_time <= :ts',
                          ExpressionAttributeValues={':p':json.dumps(doc, allow_nan=False, separators=(',',':')),
                                                     ':ttl':int(now)+86400, ':ts':int(until*1000000)})
        self.last_sent = stamp
