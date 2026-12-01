#!/usr/bin/env python3
"""Start Sonar locally and open its online interface in the default browser."""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
FIRST_PORT = int(os.environ.get("PORT", "4173"))
LAST_PORT = min(FIRST_PORT + 40, 65535)
BUILD_ID_FILES = ("server.py", "index.html", "styles.css", "app.js", "verified_language_snapshot.json")


def calculate_expected_server_build(root: Path = ROOT) -> str:
    digest = hashlib.sha256()
    for filename in BUILD_ID_FILES:
        digest.update(filename.encode("utf-8"))
        digest.update(b"\0")
        digest.update((root / filename).read_bytes())
    return digest.hexdigest()[:12]


EXPECTED_SERVER_BUILD = calculate_expected_server_build()


def is_sonar_running(port: int) -> bool:
    request = urllib.request.Request(f"http://{HOST}:{port}/api/health", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=0.8) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return (
            payload.get("ok") is True
            and payload.get("service") == "sonar-local"
            and payload.get("build") == EXPECTED_SERVER_BUILD
        )
    except (OSError, ValueError, urllib.error.URLError):
        return False


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex((HOST, port)) != 0


def open_page(port: int) -> None:
    url = f"http://{HOST}:{port}/"
    print(f"Сонар открыт: {url}", flush=True)
    if not webbrowser.open(url, new=1):
        print("Не получилось открыть браузер автоматически — открой ссылку выше.", flush=True)


def main() -> int:
    for port in range(FIRST_PORT, LAST_PORT + 1):
        if is_sonar_running(port):
            print("Сервер Сонар уже работает — использую его.", flush=True)
            open_page(port)
            return 0
        if not port_is_free(port):
            continue

        env = os.environ.copy()
        env["SONAR_HOST"] = HOST
        env["PORT"] = str(port)
        process = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "server.py")],
            cwd=ROOT,
            env=env,
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if is_sonar_running(port):
                open_page(port)
                print("Оставь это окно открытым, пока пользуешься Сонаром. Для остановки нажми Ctrl+C.", flush=True)
                try:
                    process.wait()
                except KeyboardInterrupt:
                    process.terminate()
                    try:
                        process.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        process.kill()
                return 0
            if process.poll() is not None:
                break
            time.sleep(0.2)
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()

    print(f"Не удалось запустить Сонар. Проверь, что Python 3 установлен и порты {FIRST_PORT}–{LAST_PORT} свободны.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
