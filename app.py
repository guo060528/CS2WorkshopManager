"""CS2 Workshop Map Manager - local web application."""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from cs2mm import __version__
from cs2mm.manager import Manager
from cs2mm.operations import SteamRunningError

APP_NAME = "CS2 Workshop Map Manager"


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


BASE_DIR = _app_dir()
RESOURCE_DIR = _resource_dir()
CONFIG_PATH = BASE_DIR / "config.json"
DATA_DIR = BASE_DIR / "data"
BACKUP_DIR = BASE_DIR / "backups"

MANAGER = Manager(BASE_DIR, CONFIG_PATH, DATA_DIR, BACKUP_DIR)
CSRF_TOKEN = secrets.token_urlsafe(32)

app = Flask(
    __name__,
    template_folder=str(RESOURCE_DIR / "templates"),
    static_folder=str(RESOURCE_DIR / "static"),
    static_url_path="/static",
)
app.json.ensure_ascii = False
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024
app.config["JSON_SORT_KEYS"] = False

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _client_host() -> str:
    host = request.host or ""
    if host.startswith("["):
        return host[1 : host.find("]")] if "]" in host else host
    return host.split(":", 1)[0]


@app.before_request
def _guard_local_request():
    remote = request.remote_addr or ""
    if remote not in ("127.0.0.1", "::1", "localhost"):
        return jsonify({"ok": False, "error": "只允许本机访问"}), 403
    if _client_host() not in ALLOWED_HOSTS:
        return jsonify({"ok": False, "error": "非法的 Host 头"}), 403
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        token = request.headers.get("X-CSRF-Token", "")
        if not secrets.compare_digest(token, CSRF_TOKEN):
            return jsonify({"ok": False, "error": "CSRF 校验失败，请刷新页面"}), 403
    return None


@app.after_request
def _security_headers(response: Response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; font-src 'self'; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'",
    )
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/")
def index():
    return render_template("index.html", csrf_token=CSRF_TOKEN, version=__version__)


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "version": __version__, "app": APP_NAME})


@app.get("/api/state")
def api_state():
    try:
        return jsonify(MANAGER.state())
    except Exception as exc:  # pragma: no cover - defensive
        app.logger.exception("state failed")
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500


@app.post("/api/scan")
def api_scan():
    payload = request.get_json(silent=True) or {}
    try:
        MANAGER.scan(force_metadata=bool(payload.get("force_metadata", False)))
        return jsonify(MANAGER.state())
    except Exception as exc:  # pragma: no cover - defensive
        app.logger.exception("scan failed")
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500


@app.post("/api/delete")
def api_delete():
    payload = request.get_json(silent=True) or {}
    ids = payload.get("ids") or []
    if not isinstance(ids, list):
        return jsonify({"ok": False, "error": "ids 必须是数组"}), 400
    mode = str(payload.get("mode") or "recycle")
    clean_subscriptions = bool(payload.get("clean_subscriptions", True))
    force = bool(payload.get("force", False))
    try:
        result = MANAGER.delete(ids, mode, clean_subscriptions, force)
        return jsonify(result)
    except SteamRunningError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": str(exc),
                    "need_force": True,
                    "steam_running": {"running": True, "processes": exc.processes},
                }
            ),
            409,
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        app.logger.exception("delete failed")
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500


@app.post("/api/cleanup")
def api_cleanup():
    payload = request.get_json(silent=True) or {}
    force = bool(payload.get("force", False))
    try:
        return jsonify(MANAGER.cleanup(force))
    except SteamRunningError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": str(exc),
                    "need_force": True,
                    "steam_running": {"running": True, "processes": exc.processes},
                }
            ),
            409,
        )
    except Exception as exc:
        app.logger.exception("cleanup failed")
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500


@app.post("/api/local/delete")
def api_delete_local():
    payload = request.get_json(silent=True) or {}
    paths = payload.get("paths") or []
    if not isinstance(paths, list):
        return jsonify({"ok": False, "error": "paths 必须是数组"}), 400
    mode = str(payload.get("mode") or "recycle")
    force = bool(payload.get("force", False))
    try:
        return jsonify(MANAGER.delete_local(paths, mode, force))
    except SteamRunningError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": str(exc),
                    "need_force": True,
                    "steam_running": {"running": True, "processes": exc.processes},
                }
            ),
            409,
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        app.logger.exception("local delete failed")
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500


@app.post("/api/settings")
def api_settings():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "无效的配置"}), 400
    try:
        return jsonify(MANAGER.update_settings(payload))
    except Exception as exc:
        app.logger.exception("settings failed")
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500


@app.post("/api/open")
def api_open():
    payload = request.get_json(silent=True) or {}
    path = str(payload.get("path") or "")
    try:
        MANAGER.open_path(path)
        return jsonify({"ok": True})
    except FileNotFoundError:
        return jsonify({"ok": False, "error": "路径不存在"}), 404
    except PermissionError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 403
    except Exception as exc:
        app.logger.exception("open failed")
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500


@app.get("/api/thumb/<workshop_id>")
def api_thumb(workshop_id: str):
    if not workshop_id.isdigit():
        return jsonify({"ok": False, "error": "无效的工坊 ID"}), 400
    thumb = MANAGER.metadata.thumb(workshop_id)
    if thumb is None:
        title = ""
        workshop = MANAGER._workshop or {}
        for item in workshop.get("items", []):
            if item.get("id") == workshop_id:
                title = item.get("title", "")
                break
        data = MANAGER.metadata.placeholder(workshop_id, title)
        response = Response(data, mimetype="image/svg+xml")
        response.headers["Cache-Control"] = "public, max-age=86400"
        return response
    data, mimetype = thumb
    response = Response(data, mimetype=mimetype)
    response.headers["Cache-Control"] = "public, max-age=604800"
    return response


@app.errorhandler(413)
def too_large(_error):
    return jsonify({"ok": False, "error": "请求体过大"}), 413


def _free_port(host: str, start: int) -> int:
    for port in range(start, start + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError("找不到可用端口")


def _open_browser(url: str) -> None:
    time.sleep(1.1)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(DATA_DIR / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    app.logger.addHandler(handler)
    app.logger.setLevel(logging.INFO)


def main() -> None:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    _setup_logging()
    server_cfg = MANAGER.config.get("server", {})
    host = args.host or str(server_cfg.get("host") or "127.0.0.1")
    start_port = int(args.port or server_cfg.get("port") or 5000)
    port = _free_port(host, start_port)
    url = f"http://{host}:{port}/"

    if not args.no_browser and bool(MANAGER.config.get("options", {}).get("open_browser", True)):
        threading.Thread(target=_open_browser, args=(url,), daemon=True).start()

    app.logger.info("Starting %s %s at %s", APP_NAME, __version__, url)
    print(f"{APP_NAME} {__version__}")
    print(f"Open: {url}")
    print("Close this window to stop the server.")
    app.run(host=host, port=port, debug=bool(args.debug), use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
