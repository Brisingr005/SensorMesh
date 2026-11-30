"""SensorMesh integrity assessment. Scores express rule support on a 0–100 scale."""


def ramp(value, low, high):
    """Membership in 'large' with linear interpolation between the two limits."""
    return min(1.0, max(0.0, (value - low) / (high - low)))


def sugeno(gap, trend_gap, duration, both_heating):
    """Three complementary membership pairs, product AND, constant consequents."""
    # Axes are calibrated temperature gap, difference in slopes, and duration
    # of same-direction flame disagreement. A 1 means "large" (or "long").
    # Two heating sensors can see a real flame from different angles, so in
    # that context a long flame disagreement alone carries less weight.
    rules = (
        ((0, 0, 0), 0),
        ((1, 0, 0), 80),
        ((0, 1, 0), 45),
        ((0, 0, 1), 50 if both_heating else 80),
        ((1, 1, 0), 90),
        ((1, 0, 1), 95),
        ((0, 1, 1), 85),
        ((1, 1, 1), 100),
    )
    total = 0.0
    weights = 0.0
    for conditions, consequent in rules:
        weight = 1.0
        for large, membership in zip(conditions, (gap, trend_gap, duration)):
            weight *= membership if large else 1.0 - membership
        total += weight * consequent
        weights += weight
    return total / weights


def assess(snapshot, cfg):
    """Use sensor evidence only. A missing feature cannot produce a numeric score."""
    evidence = snapshot['evidence']
    result = dict(method='zero_order_sugeno', state='UNAVAILABLE', score=None,
                  alert='NONE', suspected_category=None, reasons=[], features={},
                  memberships={}, persistence_met=False)
    if not evidence:
        result['reasons'].append('Waiting for a fresh, time-aligned pair of readings')
        return result

    devices = snapshot['devices']
    secure, bait = devices['secure'], devices['bait']
    difference = evidence['temperature_difference_c']
    gap = abs(difference) if difference is not None else None
    flame_ok = all(device['latest']['flame'] in (0, 1) for device in (secure, bait))
    mismatch = evidence['flame_mismatch'] if flame_ok else None
    seconds = evidence['flame_mismatch_seconds'] if flame_ok else None
    pairs = evidence['flame_mismatch_pairs']
    secure_rate = secure['trend'].get('rate_c_min')
    bait_rate = bait['trend'].get('rate_c_min')
    rate_gap = None
    if secure_rate is not None and bait_rate is not None:
        rate_gap = abs(bait_rate - secure_rate)
    result['features'] = dict(absolute_temperature_gap_c=gap, trend_gap_c_min=rate_gap,
                              flame_mismatch_seconds=seconds)
    both_heating = all(device['trend']['state'] == 'RISING' for device in (secure, bait))
    long_flame = bool(mismatch and pairs >= cfg['min_pairs'] and seconds >= cfg['breach_wait_seconds'])
    sustained_gap = (evidence['temperature_mismatch_pairs'] >= cfg['min_pairs'] and
                     evidence['temperature_mismatch_seconds'] >= cfg['mismatch_seconds'])
    result['persistence_met'] = long_flame or sustained_gap

    score = None
    reasons = result['reasons']
    if gap is None or not flame_ok or rate_gap is None:
        result['state'] = 'WARMING_UP' if flame_ok and gap is not None else 'INSUFFICIENT_DATA'
        reasons.append('Fuzzy score pending: two valid flame readings, temperatures and trend windows required')
    else:
        gap_limit = cfg['temperature_difference_c']
        rate_limit = cfg['rise_rate_c_min']
        gap_mu = ramp(gap, gap_limit / 2, gap_limit * 2)
        rate_mu = ramp(rate_gap, rate_limit / 2, rate_limit * 2)
        time_mu = ramp(seconds, cfg['mismatch_seconds'], cfg['breach_wait_seconds'])
        score = round(sugeno(gap_mu, rate_mu, time_mu, both_heating), 2)
        result.update(state='ASSESSED', score=score,
                      memberships=dict(large_gap=round(gap_mu, 4), divergent_trends=round(rate_mu, 4),
                                       long_flame_disagreement=round(time_mu, 4)))

    # One unusual sample can warrant a watch. Escalation also needs elapsed
    # sensor time and distinct pairs; repeated database polls add no evidence.
    persistent_mismatch = (mismatch and seconds >= cfg['mismatch_seconds'] and pairs >= cfg['min_pairs'])
    watch_flame = mismatch and (not both_heating or persistent_mismatch)
    if score is not None and score >= cfg['fuzzy_alert_score'] and result['persistence_met']:
        result['alert'] = 'BREACH_ALERT'
        reasons.append('Integrity score crossed the alert threshold with persistent paired evidence')
    elif watch_flame or evidence['temperature_mismatch'] or (score is not None and score >= cfg['fuzzy_watch_score']):
        result['alert'] = 'POSSIBLE_BREACH'

    if mismatch:
        if result['alert'] != 'NONE':
            result['suspected_category'] = ('ALARM_SUPPRESSION' if secure['latest']['flame'] == 1
                                            else 'FALSE_ALARM_INJECTION')
        reasons.append(f'Flame readings differ across {pairs} paired samples spanning {seconds:.1f} s')
    elif result['alert'] != 'NONE':
        result['suspected_category'] = 'TEMPERATURE_ANOMALY'
    if result['alert'] != 'NONE' and gap is not None:
        reasons.append(f'Calibrated temperature gap {gap:.2f} °C')
    if result['alert'] != 'NONE' and rate_gap is not None:
        reasons.append(f'Temperature slopes differ by {rate_gap:.2f} °C/min')
    if not reasons:
        reasons.append('Fresh paired readings are within the integrity watch threshold')
    return result
