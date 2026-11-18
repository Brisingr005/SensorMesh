# Raspberry Pi

Final receiver, flame/temperature alert engine, MariaDB schema and rule settings.
On the Pi, these files belong directly in `/home/aakanksh05/Desktop/SensorMesh`.
The Windows `Pi` folder is a source-code grouping, not another required Pi subfolder.

Keep `private` beside `pi_receiver.py`; it contains existing credentials and TLS keys.
Use `PI_START_DEMO.txt` for normal startup. No ESP firmware change is required for detection.
Run `python3 -m unittest test_alert_engine -v` to check the computation rules.
Copy these final source files to the Pi root and follow `PI_START_DEMO.txt`.

The engine writes `alerts/latest_status.json`, incident reports and daily timelines.
BREACH_ALERT means a rule triggered, not independently confirmed compromise.
AWS upload and attacker request metadata collection are not yet integrated.
