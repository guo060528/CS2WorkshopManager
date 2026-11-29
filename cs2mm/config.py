"""Configuration and Steam location discovery."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import vdf

try:  # Windows only
    import winreg  # type: ignore
except Exception:  # pragma: no cover - non-Windows
    winreg = None  # type: ignore


APP_ID = 730
CS2_DIR_NAME = "Counter-Strike Global Offensive"

DEFAULT_CONFIG: dict[str, Any] = {
    "steam_root": "",
    "steam_userdata_path": "",
    "extra_libraries": [],
    "app_id": APP_ID,
    "server": {"host": "127.0.0.1", "port": 5000, "debug": False},
    "options": {
        "fetch_metadata": True,
        "open_browser": True,
        "metadata_timeout": 8,
        "metadata_ttl_days": 7,
    },
}


def _merge(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def normalize_path(value: str | os.PathLike[str] | None) -> str:
    if not value:
        return ""
    text = str(value).strip().strip('"').strip("'")
    if not text:
        return ""
    text = os.path.expandvars(os.path.expanduser(text))
    # Path() gives us consistent separators on Windows.
    try:
        return str(Path(text))
    except (OSError, ValueError):
        return text


def path_key(value: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(str(value))).rstrip("\\/")


def _root_from_legacy(library_path: str) -> str:
    """Accept .../Steam, .../Steam/steamapps or a library path."""

    p = Path(normalize_path(library_path))
    if p.name.lower() == "steamapps":
        return str(p.parent)
    if (p / "steamapps").exists():
        return str(p)
    return str(p)


def load_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg_path = Path(path)
    if cfg_path.exists():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                config = _merge(config, raw)
        except (OSError, ValueError):
            pass

    # Import the two keys used by the Wallpaper Manager project if present.
    if not config.get("steam_root") and config.get("steam_library_path"):
        config["steam_root"] = _root_from_legacy(config["steam_library_path"])
    if not config.get("steam_userdata_path") and config.get("steam_userdata_path_legacy"):
        config["steam_userdata_path"] = normalize_path(config["steam_userdata_path_legacy"])

    config["steam_root"] = normalize_path(config.get("steam_root"))
    config["steam_userdata_path"] = normalize_path(config.get("steam_userdata_path"))
    extras = config.get("extra_libraries") or []
    if isinstance(extras, str):
        extras = [line for line in extras.splitlines() if line.strip()]
    config["extra_libraries"] = [normalize_path(p) for p in extras if normalize_path(p)]
    config["app_id"] = int(config.get("app_id") or APP_ID)

    if not config["steam_root"]:
        config["steam_root"] = detect_steam_root()

    return config


def save_config(path: str | os.PathLike[str], config: dict[str, Any]) -> None:
    cfg_path = Path(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "steam_root": normalize_path(config.get("steam_root")),
        "steam_userdata_path": normalize_path(config.get("steam_userdata_path")),
        "extra_libraries": [normalize_path(p) for p in config.get("extra_libraries", []) if normalize_path(p)],
        "app_id": int(config.get("app_id") or APP_ID),
        "server": {
            "host": config.get("server", {}).get("host", "127.0.0.1"),
            "port": int(config.get("server", {}).get("port", 5000)),
            "debug": bool(config.get("server", {}).get("debug", False)),
        },
        "options": {
            "fetch_metadata": bool(config.get("options", {}).get("fetch_metadata", True)),
            "open_browser": bool(config.get("options", {}).get("open_browser", True)),
            "metadata_timeout": int(config.get("options", {}).get("metadata_timeout", 8)),
            "metadata_ttl_days": int(config.get("options", {}).get("metadata_ttl_days", 7)),
        },
    }
    tmp = cfg_path.with_name(cfg_path.name + ".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, cfg_path)


def _registry_value(key_path: str, value_name: str) -> Any:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            return winreg.QueryValueEx(key, value_name)[0]
    except OSError:
        return None


def detect_active_user() -> int | None:
    value = _registry_value(r"Software\Valve\Steam\ActiveProcess", "ActiveUser")
    try:
        user = int(value)
        return user if user > 0 else None
    except (TypeError, ValueError):
        return None


def detect_steam_root() -> str:
    candidates: list[str] = []

    registry = _registry_value(r"Software\Valve\Steam", "SteamPath")
    if registry:
        candidates.append(str(registry))

    env = os.environ.get("STEAM_PATH") or os.environ.get("STEAM_ROOT")
    if env:
        candidates.append(env)

    for drive in "CDEFGH":
        candidates.append(f"{drive}:\\Program Files (x86)\\Steam")
        candidates.append(f"{drive}:\\Program Files\\Steam")
        candidates.append(f"{drive}:\\Steam")
        candidates.append(f"{drive}:\\SteamLibrary")

    for candidate in candidates:
        path = normalize_path(candidate)
        if path and Path(path).exists():
            if (Path(path) / "steamapps").exists() or (Path(path) / "steam.exe").exists():
                return path
    return ""


def _library_paths_from_vdf(root: Path) -> list[str]:
    paths: list[str] = []
    for name in ("libraryfolders.vdf",):
        candidate = root / "steamapps" / name
        if not candidate.exists():
            continue
        try:
            data = vdf.load(candidate)
        except (OSError, ValueError):
            continue
        folders = data.get("libraryfolders", data.get("LibraryFolders", {}))
        if not isinstance(folders, dict):
            continue
        for key, value in folders.items():
            if key in ("contentid", "totalsize", "update_clean_bytes_tally", "time_last_update_verified"):
                continue
            if isinstance(value, dict):
                path = value.get("path")
            else:
                path = value
            if isinstance(path, str) and path.strip():
                paths.append(normalize_path(path))
    return paths


def discover_libraries(config: dict[str, Any]) -> list[dict[str, Any]]:
    root = normalize_path(config.get("steam_root"))
    candidates: list[str] = []
    if root:
        candidates.append(root)
        if (Path(root) / "steamapps").exists():
            candidates.extend(_library_paths_from_vdf(Path(root)))
    candidates.extend(config.get("extra_libraries") or [])

    seen: set[str] = set()
    libraries: list[dict[str, Any]] = []
    for candidate in candidates:
        path = normalize_path(candidate)
        if not path:
            continue
        key = path_key(path)
        if key in seen:
            continue
        seen.add(key)

        lib = Path(path)
        steamapps = lib / "steamapps"
        content = steamapps / "workshop" / "content" / str(config.get("app_id", APP_ID))
        acf = steamapps / "workshop" / f"appworkshop_{config.get('app_id', APP_ID)}.acf"
        cs2 = steamapps / "common" / CS2_DIR_NAME
        libraries.append(
            {
                "path": str(lib),
                "exists": lib.exists(),
                "steamapps_exists": steamapps.exists(),
                "workshop_content": str(content),
                "workshop_content_exists": content.exists(),
                "appworkshop": str(acf),
                "appworkshop_exists": acf.exists(),
                "cs2_installed": cs2.exists(),
                "cs2_maps": str(cs2 / "game" / "csgo" / "maps"),
                "cs2_maps_exists": (cs2 / "game" / "csgo" / "maps").exists(),
            }
        )

    libraries.sort(key=lambda item: (0 if path_key(item["path"]) == path_key(root) else 1, item["path"].lower()))
    return libraries


def detect_userdata(config: dict[str, Any]) -> str:
    explicit = normalize_path(config.get("steam_userdata_path"))
    if explicit:
        return explicit
    root = normalize_path(config.get("steam_root"))
    if root:
        return str(Path(root) / "userdata")
    return ""


def public_config(config: dict[str, Any]) -> dict[str, Any]:
    libraries = discover_libraries(config)
    userdata = detect_userdata(config)
    return {
        "steam_root": normalize_path(config.get("steam_root")),
        "steam_userdata_path": userdata,
        "userdata_exists": bool(userdata and Path(userdata).exists()),
        "extra_libraries": config.get("extra_libraries", []),
        "app_id": int(config.get("app_id", APP_ID)),
        "libraries": libraries,
        "options": config.get("options", {}),
        "config_dir": str(Path(sys.argv[0]).resolve().parent) if sys.argv else "",
    }
