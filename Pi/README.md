# SensorMesh on Raspberry Pi 4B

Run the receiver and detector in `/home/aakanksh05/Desktop/SensorMesh` on Raspberry Pi OS Bullseye. The receiver authenticates each ESP32 and writes its samples to the existing MariaDB database `sensormesh_midsem`. The detector reads the `secure` and `bait` tables and writes local decisions and incident records. See `PI_START_DEMO.txt` for commands.

## Files and configuration

- `pi_receiver.py` accepts bait telemetry over HTTP on port 5000 and protected telemetry over HTTPS on port 8443. Each listener checks its device token. Both tables contain `sno`, `time`, `dht` and `flame`.
- `pi_alert_engine.py` pairs readings, evaluates the physical rules and fixed baseline, runs the integrity assessment and writes reports.
- `pi_fuzzy.py` implements the three-input Sugeno fuzzy model in Python. The only external runtime dependency is `python3-pymysql`.
- `detector_rules.json` holds calibration and alert thresholds. Existing settings files also work. New keys use the defaults in the engine when omitted.
- `create_database.sql` defines the two application tables. For an existing working receiver, use the tables and private configuration already on the Pi.
- `private/receiver_config.json` is your existing configuration with `db_user`, `db_password`, `secure_token`, `bait_token` and optional `db_socket`. The receiver loads its existing `private/server.crt` and `private/server.key`. Keep those files on the Pi. The ZIP contains public source and tests only.

## How the Pi decides

1. Read both tables in the same database snapshot using UTC receipt times. Keep the last 120 seconds, scanning up to 1,000 recent rows per device. Pair each reading at most once. Default maximum age is 10 seconds and maximum time difference is 4 seconds.
2. Fit a temperature slope on each device's most recent 30 seconds. Require at least 5 samples spanning 15 seconds. Missing temperatures or a gap longer than the freshness window withhold the slope. To classify a rise, require a net increase of at least 1 °C, a slope of at least 2 °C/min and an increase in each half of the window.
3. Both devices reporting flame triggers a fire alert immediately. One reporting flame with both temperatures rising also triggers a fire alert. Two rising temperatures with both flames clear give a heating warning. A single fresh flame report stays visible even when the other reading is unavailable.
4. Assess integrity using the absolute calibrated temperature difference, the absolute difference between slopes and the duration of consecutive, same-direction paired flame disagreement. Gap membership increases linearly between half and twice `temperature_difference_c`. Slope difference uses the same scale around `rise_rate_c_min`. Duration membership increases between `mismatch_seconds` and `breach_wait_seconds`. Each input also has the complementary low membership. The eight combinations in `pi_fuzzy.py` use product weights and constant outputs. Their weighted mean is the score on a 0–100 scale.
5. The default watch threshold is 35 and the alert threshold is 70. An observed flame or temperature discrepancy can open a watch before escalation. When both devices are heating, a flame discrepancy alone must persist for the initial mismatch window before opening a watch. A high score becomes a breach alert only with distinct paired evidence: a calibrated temperature gap of at least 3 °C for 5 seconds, or a flame discrepancy for 30 seconds, with at least 3 pairs in either case. A brief gap can yield a high score and still remain a watch.
6. Missing or unaligned current readings produce an unavailable assessment. If the temperatures or their recent history are incomplete, the score is null. Available flame evidence still contributes to the physical decision. The field `security_alert` describes emitted alerts; check `integrity.state` to see whether a numerical assessment was possible.

Start-up values are provisional. Measure the normal bait-minus-protected offset with the sensors side by side and enter it as `temperature_offset_c`. Use benign trials to measure normal gaps, slope differences and response delays. Compare the fixed and hybrid results on separate held-out trials, counting missed events, false alerts per normal hour and seconds to alert. The 0–100 score measures support for the configured rules. Independent ground truth is needed to evaluate security incidents.

## Local output

`alerts/latest_status.json` holds `status`, `fire_alert`, `physical_warning`, `security_alert`, `health_alerts`, both devices' latest readings, the evidence and the reasons. `integrity` includes the fuzzy score, input values, membership values, persistence flag and an explanation. `baseline` records the comparison verdict from the original fixed rules on the identical samples. Running `--mode baseline` selects that verdict as the headline while still recording the fuzzy assessment. Run one detector for both methods.

`alerts/active_incident.json` exists after the first incident and contains the current incident or JSON null after closure. Completed `alerts/<incident-id>.json` files retain readings and transitions. Recovery requires 10 seconds of advancing normal readings from both devices by default. Daily `timeline-YYYY-MM-DD.jsonl` files contain the per-poll evidence and grow while the detector runs. An IP address or Windows username cannot be inferred from the four sensor columns. The detector leaves attribution unknown and sets `breach_confirmed` to false.

## Evaluate PC uploads from AWS

Use [UPLOAD_WORKER.txt](UPLOAD_WORKER.txt) for the Windows copy command, Pi identity, and systemd service. The independent worker runs the same analyzer against recorded UTC times and retains the strongest security finding, first fire alert, final verdict and a bounded timeline. Uploaded data is never inserted into live sensor tables. `python3 -m unittest -v test_upload_evaluator` exercises the parser and replay.
