"""Reset this Pi's SensorMesh trial and leave its writers stopped."""
import fcntl
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DESKTOP = Path.home() / "Desktop"
WORKER = "sensormesh-upload.service"
DATABASE = "sensormesh_midsem"
SCRIPTS = {"pi_receiver.py", "pi_alert_engine.py"}
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
REPORT = re.compile(rf"(?:(?:latest_status|active_incident|{UUID})\.(?:json|tmp)|timeline-\d{{4}}-\d{{2}}-\d{{2}}\.jsonl)")


def install_shortcut():
    shortcut = DESKTOP / "Reset_SensorMesh_Trial.desktop"
    shortcut.write_text(
        "[Desktop Entry]\nType=Application\nName=Reset SensorMesh Trial\n"
        f'Exec=/usr/bin/python3 "{ROOT / "reset_trial.py"}"\n'
        "Icon=edit-clear\nTerminal=true\nCategories=Utility;\n",
        encoding="utf-8",
    )
    shortcut.chmod(0o755)
    print("Installed", shortcut)


def writers():
    """Only select this user's Python processes running these exact project files."""
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            argv = (proc / "cmdline").read_bytes().split(b"\0")
            if not re.fullmatch(rb"python3(?:\.\d+)?", argv[0].split(b"/")[-1]):
                continue
            args = argv[1:]
            if args and args[0] == b"-u":
                args = args[1:]
            if not args or Path(os.fsdecode(args[0])).name not in SCRIPTS:
                continue
            script = (proc / "cwd" / os.fsdecode(args[0])).resolve(strict=True)
            if script.parent == ROOT:
                found.append(int(proc.name))
        except (FileNotFoundError, ProcessLookupError):
            continue
    return found


def clear_files(alerts):
    for path in alerts.iterdir():
        if REPORT.fullmatch(path.name) and (path.is_file() or path.is_symlink()):
            path.unlink()
    for name in ("receiver.log", "alert_engine.log"):
        (ROOT / name).unlink(missing_ok=True)


def reset():
    alerts = ROOT / "alerts"
    if alerts.is_symlink():
        raise RuntimeError("The alerts directory is a symbolic link. Check its location.")
    alerts.mkdir(exist_ok=True)
    db = ["sudo", "mariadb", "--batch", "--skip-column-names", DATABASE, "-e"]
    counts = "SELECT (SELECT COUNT(*) FROM secure), (SELECT COUNT(*) FROM bait);"
    with (alerts / ".desktop-start.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Check database access and both tables before interrupting a running trial.
        subprocess.run(db + [counts], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["systemctl", "--user", "stop", WORKER], check=True)
        for pid in writers():
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 8
        while writers():
            if time.monotonic() >= deadline:
                raise RuntimeError("A writer is still active. Reset stopped before clearing data.")
            time.sleep(0.25)
        with (alerts / ".detector.lock").open("a") as detector:
            fcntl.flock(detector, fcntl.LOCK_EX | fcntl.LOCK_NB)
            subprocess.run(db + [
                "START TRANSACTION; DELETE FROM secure; DELETE FROM bait; COMMIT; "
                "ALTER TABLE secure AUTO_INCREMENT=1; ALTER TABLE bait AUTO_INCREMENT=1;"
            ], check=True)
            clear_files(alerts)
            result = subprocess.check_output(db + [counts], text=True).split()
            if result != ["0", "0"]:
                raise RuntimeError("Readings are still present. Check for another receiver.")
    print("Reset complete. Secure: 0 rows. Bait: 0 rows. Local incident files and trial logs cleared.")
    print("When ready, double-click Start SensorMesh to begin a new trial.")


def main():
    if ROOT != (DESKTOP / "SensorMesh").resolve() or not all((ROOT / name).is_file() for name in SCRIPTS):
        raise RuntimeError("Place reset_trial.py beside the receiver and detector in ~/Desktop/SensorMesh.")
    if sys.argv[1:] == ["--install-desktop"]:
        install_shortcut()
        return
    if sys.argv[1:]:
        raise RuntimeError("Use --install-desktop once, or launch without arguments to reset.")
    print("Reset SensorMesh Trial | Raspberry Pi")
    print("Permanently clear local secure/bait readings, alert reports, timelines and trial logs.")
    print("The receiver, detector and AWS worker will stop. AWS records are kept.")
    if input("Type RESET to continue, or press Enter to cancel: ").strip() != "RESET":
        print("Cancelled.")
        return
    reset()
    input("Press Enter to close.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit(1)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Reset did not complete: {exc}", file=sys.stderr)
        if sys.stdin.isatty():
            input("Press Enter to close.")
        sys.exit(1)
