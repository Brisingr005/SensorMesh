#!/usr/bin/env python3
"""Pi: sudo apt install python3-pymysql; python3 pi_receiver.py
Reads private/receiver_config.json. HTTP:5000 bait; HTTPS:8443 secure.
MariaDB tables must each contain only sno, time, dht, flame.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import ssl
import threading
import pymysql

BASE = Path(__file__).resolve().parent


def validate(data, role):
    required = {"device_id", "boot_id", "seq", "temperature_c", "humidity_percent", "flame"}
    if type(data) is not dict or set(data) != required:
        raise ValueError("Unexpected telemetry fields")
    if data["device_id"] != role + "-01":
        raise ValueError("Wrong device identity")
    boot = data["boot_id"]
    if type(boot) is not str or len(boot) != 16 or any(c not in "0123456789abcdef" for c in boot):
        raise ValueError("Invalid boot_id")
    if type(data["seq"]) is not int or not 0 <= data["seq"] < 2**63:
        raise ValueError("Invalid seq")
    t, humidity = data["temperature_c"], data["humidity_percent"]
    if (t is None) != (humidity is None):
        raise ValueError("Both DHT values must be null together on failure")
    if t is not None:
        for number, lower, upper in ((t, -40, 80), (humidity, 0, 100)):
            if type(number) not in (float, int) or not math.isfinite(number) or not lower <= number <= upper:
                raise ValueError("DHT value outside sensor range")
    if data["flame"] is not None and type(data["flame"]) is not bool:
        raise ValueError("flame must be boolean or null")
    return data


def unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key")
        obj[key] = value
    return obj


class Store:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.sessions = {}
        self.retired = {"secure": set(), "bait": set()}
        with closing(self.connect()) as db:
            with db.cursor() as cursor:
                for table in ("secure", "bait"):
                    cursor.execute("SHOW COLUMNS FROM `" + table + "`")
                    if [r[0] for r in cursor.fetchall()] != ["sno", "time", "dht", "flame"]:
                        raise ValueError(table + " table must have exactly sno, time, dht, flame")

    def connect(self):
        return pymysql.connect(
            unix_socket=self.config.get("db_socket", "/run/mysqld/mysqld.sock"),
            user=self.config["db_user"], password=self.config["db_password"],
            database="sensormesh_midsem", charset="utf8mb4", autocommit=True,
            connect_timeout=5, read_timeout=5, write_timeout=5,
            init_command="SET SESSION time_zone = '+00:00'",
        )

    def save(self, role, data):
        # Role is selected by the server listener, never interpolated from JSON.
        with self.lock:
            boot, seq = data["boot_id"], data["seq"]
            previous = self.sessions.get(role)
            if previous and previous[0] == boot and seq <= previous[1]:
                raise ValueError("Duplicate or out-of-order reading")
            if previous and previous[0] != boot:
                if boot in self.retired[role] or len(self.retired[role]) >= 32:
                    raise ValueError("Retired boot or session limit; restart the receiver")
            dht = None if data["temperature_c"] is None else "{:.2f} C, {:.2f} %".format(
                data["temperature_c"], data["humidity_percent"])
            flame = None if data["flame"] is None else int(data["flame"])
            now = datetime.now(timezone.utc)
            with closing(self.connect()) as db:
                with db.cursor() as cursor:
                    cursor.execute("INSERT INTO `" + role + "` (`time`, dht, flame) VALUES (%s, %s, %s)",
                                   (now.replace(tzinfo=None), dht, flame))
            if previous and previous[0] != boot:
                self.retired[role].add(previous[0])
            self.sessions[role] = (boot, seq)
            print("{} | {} | DHT={} | flame={} | seq={}".format(
                now.isoformat(timespec="seconds"), role, dht or "INVALID", flame, seq), flush=True)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, role, store, token):
        self.role, self.store, self.token = role, store, token
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(address, Handler)

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(5)
        if isinstance(sock, ssl.SSLSocket):
            try:
                sock.do_handshake()
            except Exception:
                sock.close()
                raise
        return sock, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, message):
        body = json.dumps(message).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404,
                   {"role": self.server.role, "ok": self.path == "/health"})

    def do_POST(self):
        try:
            if self.path != "/telemetry":
                self.reply(404, {"error": "Use /telemetry"}); return
            auth = self.headers.get_all("Authorization", [])
            if len(auth) != 1 or not hmac.compare_digest(
                    auth[0].encode("utf-8"), ("Bearer " + self.server.token).encode("utf-8")):
                self.reply(401, {"error": "Device authentication required"}); return
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get("Transfer-Encoding") or len(lengths) != 1:
                raise ValueError("One Content-Length required; no transfer coding")
            if not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 4:
                raise ValueError("Invalid Content-Length")
            length = int(lengths[0])
            if not 0 < length <= 1024:
                self.reply(413, {"error": "Body limit 1024 bytes"}); return
            if self.headers.get_content_type() != "application/json":
                self.reply(415, {"error": "application/json required"}); return
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete body")
            data = validate(json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs), self.server.role)
            self.server.store.save(self.server.role, data)
            self.reply(200, {"ok": True})
        except (ValueError, UnicodeError, RecursionError) as exc:
            self.reply(400, {"error": str(exc)})
        except pymysql.MySQLError:
            print("Database write failed; check MariaDB and user permissions", flush=True)
            self.reply(503, {"error": "Database unavailable; reading not saved"})
        except OSError:
            self.close_connection = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(BASE / "private/receiver_config.json"))
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    store = Store(config)
    plain = Server(("0.0.0.0", 5000), "bait", store, config["bait_token"])
    secure = Server(("0.0.0.0", 8443), "secure", store, config["secure_token"])
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(BASE / "private/server.crt"), str(BASE / "private/server.key"))
    secure.socket = ctx.wrap_socket(secure.socket, server_side=True, do_handshake_on_connect=False)
    for server in (plain, secure):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    print("READY: bait HTTP :5000; secure HTTPS :8443. Ctrl+C to stop.", flush=True)
    print("Replay tracking is in RAM; restart clears it. Four-column tables store readings only.", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        for server in (plain, secure):
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
