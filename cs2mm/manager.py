"""Application service layer."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from . import __version__
from .config import (
    DEFAULT_CONFIG,
    detect_steam_root,
    load_config,
    normalize_path,
    public_config,
    save_config,
)
from .metadata import MetadataStore
from .operations import (
    cleanup_records,
    delete_items,
    delete_local_maps,
    is_allowed_open_path,
    is_steam_running,
    open_in_explorer,
)
from .steam import scan_local_maps, scan_workshop


class Manager:
    def __init__(
        self,
        base_dir: str | Path,
        config_path: str | Path,
        data_dir: str | Path,
        backup_dir: str | Path,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.config_path = Path(config_path)
        self.data_dir = Path(data_dir)
        self.backup_dir = Path(backup_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.config = load_config(self.config_path)
        options = self.config.get("options", {})
        self.metadata = MetadataStore(
            self.data_dir,
            timeout=int(options.get("metadata_timeout", 8)),
            ttl_days=int(options.get("metadata_ttl_days", 7)),
        )
        self._workshop: dict[str, Any] | None = None
        self._local_maps: dict[str, Any] | None = None
        self._state_time = 0.0
        self._running_cache: tuple[float, dict[str, Any]] = (0.0, {"running": False, "processes": []})
        self._last_error: str | None = None

    # ---------------------------------------------------------------- settings
    def reload(self) -> None:
        with self.lock:
            self.config = load_config(self.config_path)
            options = self.config.get("options", {})
            self.metadata = MetadataStore(
                self.data_dir,
                timeout=int(options.get("metadata_timeout", 8)),
                ttl_days=int(options.get("metadata_ttl_days", 7)),
            )
            self._workshop = None
            self._local_maps = None
            self._state_time = 0.0

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            current = load_config(self.config_path)
            if "steam_root" in payload:
                root = normalize_path(payload.get("steam_root"))
                if not root:
                    root = detect_steam_root()
                current["steam_root"] = root
            if "steam_userdata_path" in payload:
                current["steam_userdata_path"] = normalize_path(payload.get("steam_userdata_path"))
            if "extra_libraries" in payload:
                extras = payload.get("extra_libraries") or []
                if isinstance(extras, str):
                    extras = [line for line in extras.splitlines() if line.strip()]
                current["extra_libraries"] = [normalize_path(p) for p in extras if normalize_path(p)]
            if "options" in payload and isinstance(payload["options"], dict):
                options = dict(current.get("options", {}))
                for key in ("fetch_metadata", "open_browser"):
                    if key in payload["options"]:
                        options[key] = bool(payload["options"][key])
                for key in ("metadata_timeout", "metadata_ttl_days"):
                    if key in payload["options"]:
                        try:
                            options[key] = max(2, int(payload["options"][key]))
                        except (TypeError, ValueError):
                            pass
                current["options"] = options
            save_config(self.config_path, current)
            self.config = current
            options = current.get("options", {})
            self.metadata = MetadataStore(
                self.data_dir,
                timeout=int(options.get("metadata_timeout", 8)),
                ttl_days=int(options.get("metadata_ttl_days", 7)),
            )
            self._workshop = None
            self._local_maps = None
            self._state_time = 0.0
            return self.state(force=True)

    # ------------------------------------------------------------------- scan
    def _steam_running(self) -> dict[str, Any]:
        now = time.time()
        if now - self._running_cache[0] < 4:
            return self._running_cache[1]
        value = is_steam_running()
        self._running_cache = (now, value)
        return value

    def scan(self, force_metadata: bool = False) -> dict[str, Any]:
        with self.lock:
            try:
                result = scan_workshop(
                    self.config,
                    self.metadata,
                    fetch_metadata=None if not force_metadata else True,
                )
                self._workshop = result
                self._last_error = None
            except Exception as exc:  # keep the UI alive on unexpected data
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._workshop = {
                    "ok": False,
                    "items": [],
                    "accounts": [],
                    "stats": self._empty_stats(),
                    "environment": {},
                    "metadata_summary": {"requested": 0, "updated": 0, "error": self._last_error},
                    "errors": [self._last_error],
                    "scan_duration": 0,
                    "scanned_at": int(time.time()),
                    "active_user": None,
                }
            try:
                self._local_maps = scan_local_maps(self.config)
            except Exception as exc:
                self._local_maps = {
                    "ok": False,
                    "maps": [],
                    "stats": {"count": 0, "total_size": 0},
                    "errors": [f"{type(exc).__name__}: {exc}"],
                }
            self._state_time = time.time()
            return self._workshop

    def _empty_stats(self) -> dict[str, Any]:
        return {
            "count": 0,
            "record_count": 0,
            "record_only_count": 0,
            "total_size": 0,
            "cleanup_count": 0,
            "cleanup_size": 0,
            "ghost_count": 0,
            "orphan_count": 0,
            "unmanaged_count": 0,
            "missing_count": 0,
            "subscribed_count": 0,
            "local_account_count": 0,
            "library_count": 0,
            "content_library_count": 0,
        }

    def state(self, force: bool = False, max_age: float = 20.0) -> dict[str, Any]:
        with self.lock:
            if force or self._workshop is None or time.time() - self._state_time > max_age:
                self.scan()
            workshop = self._workshop or {}
            local = self._local_maps or {"ok": True, "maps": [], "stats": {"count": 0, "total_size": 0}, "errors": []}
            payload = {
                "ok": bool(workshop.get("ok", False)) and self._last_error is None,
                "version": __version__,
                "config": public_config(self.config),
                "config_path": str(self.config_path),
                "backup_dir": str(self.backup_dir),
                "accounts": workshop.get("accounts", []),
                "items": workshop.get("items", []),
                "stats": workshop.get("stats", self._empty_stats()),
                "environment": workshop.get("environment", {}),
                "metadata_summary": workshop.get("metadata_summary", {}),
                "errors": list(workshop.get("errors", [])) + list(local.get("errors", [])),
                "scan_duration": workshop.get("scan_duration", 0),
                "scanned_at": workshop.get("scanned_at", 0),
                "active_user": workshop.get("active_user"),
                "steam_running": self._steam_running(),
                "local_maps": local,
            }
            if self._last_error:
                payload["fatal_error"] = self._last_error
            return payload

    # ---------------------------------------------------------------- actions
    def delete(self, workshop_ids: list[str], mode: str, clean_subscriptions: bool, force: bool) -> dict[str, Any]:
        with self.lock:
            result = delete_items(
                self.config,
                self.backup_dir,
                workshop_ids,
                mode=mode,
                clean_subscriptions=clean_subscriptions,
                force=force,
            )
            self._workshop = None
            self._local_maps = None
            self._state_time = 0.0
            return result

    def cleanup(self, force: bool) -> dict[str, Any]:
        with self.lock:
            result = cleanup_records(self.config, self.backup_dir, force=force)
            self._workshop = None
            self._state_time = 0.0
            return result

    def delete_local(self, paths: list[str], mode: str, force: bool) -> dict[str, Any]:
        with self.lock:
            result = delete_local_maps(self.config, self.backup_dir, paths, mode=mode, force=force)
            self._local_maps = None
            self._state_time = 0.0
            return result

    def open_path(self, path: str) -> None:
        if not is_allowed_open_path(self.config, path, self.base_dir):
            raise PermissionError("不允许打开该路径")
        open_in_explorer(path)
