"""Start the local SensorMesh services and display their live status on the Pi."""
import fcntl
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
ALERTS = ROOT / "alerts"
WORKER = "sensormesh-upload.service"


def receiver_ready():
    try:
        with urlopen("http://127.0.0.1:5000/health", timeout=1) as reply:
            return json.load(reply) == {"ok": True, "role": "bait"}
    except (OSError, ValueError):
        return False


def detector_running():
    with (ALERTS / ".detector.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def ensure_running(script, log_name, ready, *args):
    if ready():
        return
    path = ROOT / log_name
    with path.open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / script), *args],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, start_new_session=True,
        )
    for _ in range(40):
        time.sleep(0.25)
        if ready():
            return
        if process.poll() is not None:
            break
    raise RuntimeError(f"{script} did not become ready. Check {path}.")


def start():
    ALERTS.mkdir(exist_ok=True)
    with (ALERTS / ".desktop-start.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        subprocess.run(["sudo", "systemctl", "start", "mariadb"], check=True)
        ensure_running("pi_receiver.py", "receiver.log", receiver_ready)
        ensure_running("pi_alert_engine.py", "alert_engine.log", detector_running, "--mode", "hybrid")
        # Keep the local monitor usable even if AWS setup is incomplete.
        subprocess.run(["systemctl", "--user", "start", WORKER], check=False)


def show_snapshot(snapshot, now):
    stamp = snapshot["computed_at"]
    age = now - datetime.fromisoformat(stamp).timestamp()
    status = snapshot["status"]
    if age > 10 or age < -1:
        print(f"STALE detector output ({stamp}). Last verdict: {status}")
        return
    print(f"Detector: {status}   Updated: {stamp}")
    for role in ("secure", "bait"):
        device = snapshot["devices"].get(role, {})
        row = device.get("latest") or {}
        if not row:
            print(f"{role.capitalize()}: waiting for a reading")
            continue
        temp = row.get("temperature_c")
        flame = {0: "clear", 1: "detected"}.get(row.get("flame"), "unknown")
        freshness = "fresh" if device.get("fresh") else "stale"
        print(f"{role.capitalize()}: {temp if temp is not None else '--'} °C | "
              f"flame {flame} | {freshness} | {now - row['timestamp']:.0f}s ago")
    score = snapshot["integrity"].get("score")
    print(f"Fire alert: {snapshot['fire_alert']} | Security: {snapshot['security_alert']} | "
          f"Fuzzy score: {score if score is not None else 'unavailable'}")
    for reason in snapshot.get("reasons", []):
        print(" ", reason)


def monitor():
    while True:
        worker = subprocess.run(["systemctl", "--user", "is-active", WORKER],
                                capture_output=True, text=True)
        print("\033[H\033[2J", end="")
        print("SensorMesh | Raspberry Pi")
        print("Receiver:", "ready" if receiver_ready() else "unavailable")
        print("AWS worker process:", worker.stdout.strip() or "unavailable")
        if worker.returncode:
            print(f"Worker log: journalctl --user -u {WORKER} -n 15")
        try:
            snapshot = json.loads((ALERTS / "latest_status.json").read_text())
            show_snapshot(snapshot, time.time())
        except (OSError, ValueError, KeyError) as exc:
            print("Waiting for detector output:", exc)
        print("\nClose this window to leave SensorMesh running.", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    if sys.argv[1:] == ["--install-desktop"]:
        # Raspberry Pi OS desktop entry for the current project location.
        script = str(Path(__file__).resolve())
        escaped = script.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`").replace("%", "%%")
        desktop = Path.home() / "Desktop" / "Start_SensorMesh.desktop"
        desktop.write_text(
            "[Desktop Entry]\nType=Application\nName=Start SensorMesh\n"
            f'Exec=/usr/bin/python3 "{escaped}"\n'
            "Icon=utilities-terminal\nTerminal=true\nCategories=Utility;\n",
            encoding="utf-8",
        )
        desktop.chmod(0o755)
        print(f"Desktop launcher installed: {desktop}")
        sys.exit(0)
    try:
        print("Starting SensorMesh…", flush=True)
        start()
        monitor()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Startup failed: {exc}")
        input("Press Enter to close.")
        sys.exit(1)
