"""Steam library / CS2 workshop scanning."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from . import vdf
from .config import (
    APP_ID,
    detect_active_user,
    detect_userdata,
    discover_libraries,
    normalize_path,
)
from .metadata import MetadataStore
from .localmaps import CATEGORY_ORDER, classify_local_map

STEAM_ID64_BASE = 76561197960265728
_PUBLISH_CACHE: dict[tuple[str, int], dict[str, Any]] = {}


def build_environment(config: dict[str, Any]) -> dict[str, Any]:
    libraries = discover_libraries(config)
    root = normalize_path(config.get("steam_root"))
    userdata = detect_userdata(config)
    acf_paths: list[str] = []
    content_roots: list[str] = []
    cs2_maps_dirs: list[str] = []
    for lib in libraries:
        if lib.get("appworkshop_exists"):
            acf_paths.append(lib["appworkshop"])
        if lib.get("workshop_content_exists"):
            content_roots.append(lib["workshop_content"])
        if lib.get("cs2_maps_exists"):
            cs2_maps_dirs.append(lib["cs2_maps"])
    return {
        "steam_root": root,
        "userdata": userdata,
        "libraries": libraries,
        "acf_paths": acf_paths,
        "content_roots": content_roots,
        "cs2_maps_dirs": cs2_maps_dirs,
        "app_id": int(config.get("app_id", APP_ID)),
    }


def parse_login_users(steam_root: str) -> dict[int, dict[str, Any]]:
    users: dict[int, dict[str, Any]] = {}
    if not steam_root:
        return users
    path = Path(steam_root) / "config" / "loginusers.vdf"
    if not path.exists():
        return users
    try:
        data = vdf.load(path)
    except (OSError, ValueError):
        return users
    block = data.get("users", {})
    if not isinstance(block, dict):
        return users
    for steamid64, info in block.items():
        if not isinstance(info, dict):
            continue
        try:
            sid = int(steamid64)
        except (TypeError, ValueError):
            continue
        account_id = sid - STEAM_ID64_BASE
        if account_id <= 0:
            continue
        users[account_id] = {
            "account_id": account_id,
            "steamid64": str(sid),
            "account_name": str(info.get("AccountName") or ""),
            "persona": str(info.get("PersonaName") or "").strip(),
            "auto_login": str(info.get("AutoLogin") or "0") == "1",
            "most_recent": str(info.get("MostRecent") or "0") == "1",
            "timestamp": _int(info.get("timestamp")),
        }
    return users


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _account_name(account_id: int, login_users: dict[int, dict[str, Any]]) -> str:
    info = login_users.get(account_id) or {}
    return str(info.get("persona") or info.get("account_name") or f"账号 {account_id}")


def scan_accounts(
    config: dict[str, Any],
    env: dict[str, Any],
    login_users: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    app_id = int(config.get("app_id", APP_ID))
    userdata = env.get("userdata") or ""
    login_users = login_users if login_users is not None else parse_login_users(env.get("steam_root") or "")
    active = detect_active_user()
    accounts: list[dict[str, Any]] = []

    if userdata and Path(userdata).exists():
        for entry in sorted(Path(userdata).iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or not entry.name.isdigit():
                continue
            account_id = int(entry.name)
            if account_id <= 0:
                continue
            sub_path = entry / "ugc" / f"{app_id}_subscriptions.vdf"
            subscriptions: dict[str, dict[str, Any]] = {}
            parse_error = None
            if sub_path.exists():
                try:
                    data = vdf.load(sub_path)
                    root = data.get("subscribedfiles", {})
                    if isinstance(root, dict):
                        for key, value in root.items():
                            if key in ("appid", "time_last_updated") or not isinstance(value, dict):
                                continue
                            wid = str(value.get("publishedfileid") or "").strip()
                            if wid.isdigit():
                                subscriptions[wid] = {
                                    "disabled": str(value.get("disabled_locally") or "0") == "1",
                                    "time_subscribed": _int(value.get("time_subscribed")),
                                }
                except (OSError, ValueError) as exc:
                    parse_error = str(exc)

            accounts.append(
                {
                    "account_id": account_id,
                    "steamid64": str(account_id + STEAM_ID64_BASE),
                    "persona": _account_name(account_id, login_users),
                    "account_name": (login_users.get(account_id) or {}).get("account_name", ""),
                    "current": active == account_id,
                    "auto_login": bool((login_users.get(account_id) or {}).get("auto_login")),
                    "subscriptions": subscriptions,
                    "subscription_count": len(subscriptions),
                    "subscriptions_file": str(sub_path),
                    "subscriptions_exists": sub_path.exists(),
                    "parse_error": parse_error,
                    "last_modified": _safe_mtime(sub_path) or _safe_mtime(entry),
                }
            )

    accounts.sort(key=lambda item: (0 if item["current"] else 1, item["persona"].lower(), item["account_id"]))
    return accounts


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _read_publish_data(folder: Path) -> dict[str, Any]:
    path = folder / "publish_data.txt"
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = (str(path), stat.st_mtime_ns)
    cached = _PUBLISH_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        data = vdf.load(path)
        block = data.get("publish_data", {})
        if not isinstance(block, dict):
            block = {}
        result = {
            "title": str(block.get("title") or "").strip(),
            "source_folder": str(block.get("source_folder") or "").strip(),
            "publish_time": _int(block.get("publish_time")),
        }
    except (OSError, ValueError):
        result = {}
    _PUBLISH_CACHE[key] = result
    # Keep the cache from growing forever during long sessions.
    if len(_PUBLISH_CACHE) > 512:
        for old_key in list(_PUBLISH_CACHE)[:128]:
            _PUBLISH_CACHE.pop(old_key, None)
    return result


def folder_size(folder: Path) -> tuple[int, int, float]:
    """Return (bytes, file_count, newest_mtime) for a folder tree."""

    total = 0
    files = 0
    newest = 0.0
    stack = [str(folder)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            stat = entry.stat(follow_symlinks=False)
                            total += int(stat.st_size)
                            files += 1
                            if stat.st_mtime > newest:
                                newest = stat.st_mtime
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, newest


def _list_vpks(folder: Path) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if not entry.is_file(follow_symlinks=False):
                    continue
                if not entry.name.lower().endswith((".vpk", ".bsp")):
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                result.append({"name": entry.name, "size": int(stat.st_size)})
    except OSError:
        pass
    result.sort(key=lambda item: (-item["size"], item["name"].lower()))
    return result


def _collect_acf(env: dict[str, Any], errors: list[str]) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for acf_path in env.get("acf_paths", []):
        try:
            data = vdf.load(acf_path)
        except (OSError, ValueError) as exc:
            errors.append(f"无法读取 {acf_path}: {exc}")
            continue
        app = data.get("AppWorkshop", {})
        if not isinstance(app, dict):
            continue
        installed = app.get("WorkshopItemsInstalled", {})
        details = app.get("WorkshopItemDetails", {})
        if not isinstance(installed, dict):
            installed = {}
        if not isinstance(details, dict):
            details = {}
        for wid, record in installed.items():
            if not str(wid).isdigit() or not isinstance(record, dict):
                continue
            item = records.setdefault(str(wid), {"installed": {}, "details": {}, "acf_paths": []})
            item["installed"] = record
            item["acf_paths"].append(acf_path)
        for wid, record in details.items():
            if not str(wid).isdigit() or not isinstance(record, dict):
                continue
            item = records.setdefault(str(wid), {"installed": {}, "details": {}, "acf_paths": []})
            item["details"] = record
            if acf_path not in item["acf_paths"]:
                item["acf_paths"].append(acf_path)
    return records


def _library_from_path(path: Path) -> str:
    for parent in path.parents:
        if parent.name.lower() == "steamapps":
            return str(parent.parent)
    return ""


def _collect_content(env: dict[str, Any], errors: list[str]) -> dict[str, list[dict[str, str]]]:
    content: dict[str, list[dict[str, str]]] = {}
    for root in env.get("content_roots", []):
        root_path = Path(root)
        if not root_path.exists():
            continue
        library = _library_from_path(root_path)
        try:
            with os.scandir(root_path) as it:
                for entry in it:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if not entry.name.isdigit():
                        continue
                    content.setdefault(entry.name, []).append(
                        {"path": entry.path, "library": library}
                    )
        except OSError as exc:
            errors.append(f"无法读取 {root}: {exc}")
    return content


def scan_workshop(
    config: dict[str, Any],
    metadata_store: MetadataStore,
    fetch_metadata: bool | None = None,
) -> dict[str, Any]:
    started = time.time()
    errors: list[str] = []
    env = build_environment(config)
    login_users = parse_login_users(env.get("steam_root") or "")
    accounts = scan_accounts(config, env, login_users)
    local_account_ids = {a["account_id"] for a in accounts}
    active_user = detect_active_user()

    sub_index: dict[str, list[dict[str, Any]]] = {}
    for account in accounts:
        for wid, sub in account["subscriptions"].items():
            sub_index.setdefault(wid, []).append(
                {
                    "account_id": account["account_id"],
                    "persona": account["persona"],
                    "disabled": bool(sub.get("disabled")),
                }
            )

    acf_records = _collect_acf(env, errors)
    content = _collect_content(env, errors)
    all_ids = sorted(set(acf_records) | set(content), key=lambda x: (len(x), x))

    items: list[dict[str, Any]] = []
    for wid in all_ids:
        dirs = content.get(wid, [])
        record = acf_records.get(wid, {})
        installed = record.get("installed", {}) if isinstance(record.get("installed"), dict) else {}
        details = record.get("details", {}) if isinstance(record.get("details"), dict) else {}

        size = 0
        file_count = 0
        newest = 0.0
        publish: dict[str, Any] = {}
        vpk_files: list[dict[str, Any]] = []
        for directory in dirs:
            folder = Path(directory["path"])
            part_size, part_files, part_newest = folder_size(folder)
            size += part_size
            file_count += part_files
            newest = max(newest, part_newest)
            if not publish:
                publish = _read_publish_data(folder)
            if not vpk_files:
                vpk_files = _list_vpks(folder)

        meta = metadata_store.get(wid) or {}
        if meta.get("error"):
            meta = {}
        title = str(meta.get("title") or "").strip() or str(publish.get("title") or "").strip() or f"地图 {wid}"
        acf_size = _int(installed.get("size"))
        time_updated = _int(installed.get("timeupdated")) or _int(details.get("timeupdated"))
        if not time_updated:
            time_updated = int(newest) if newest else 0

        raw_subscribers = str(details.get("subscribedby") or "")
        subscribed_by: list[int] = []
        for chunk in raw_subscribers.split(","):
            chunk = chunk.strip()
            if chunk.isdigit():
                value = int(chunk)
                if value not in subscribed_by:
                    subscribed_by.append(value)

        local_subscribers = [a for a in subscribed_by if a in local_account_ids]
        ghost_subscribers = [a for a in subscribed_by if a not in local_account_ids]
        local_sub_records = sub_index.get(wid, [])
        subscribed_locally = bool(local_sub_records)

        subscriber_details = []
        for account_id in subscribed_by:
            local_account = next((a for a in accounts if a["account_id"] == account_id), None)
            known = login_users.get(account_id) or {}
            subscriber_details.append(
                {
                    "account_id": account_id,
                    "name": (local_account or {}).get("persona") or known.get("persona") or known.get("account_name") or f"账号 {account_id}",
                    "local": account_id in local_account_ids,
                    "current": account_id == active_user,
                    "ghost": account_id not in local_account_ids,
                }
            )

        has_content = bool(dirs)
        in_acf = bool(record)
        missing_content = in_acf and not has_content
        unmanaged = has_content and not in_acf
        ghost = bool(ghost_subscribers)
        orphan = has_content and not subscribed_locally and not local_subscribers
        needs_cleanup = ghost or orphan or unmanaged or missing_content
        disabled = bool(local_sub_records) and all(rec.get("disabled") for rec in local_sub_records)

        status: list[str] = []
        if ghost:
            status.append("ghost")
        if orphan:
            status.append("orphan")
        if unmanaged:
            status.append("unmanaged")
        if missing_content:
            status.append("missing")
        if subscribed_locally or local_subscribers:
            status.append("subscribed")
        if disabled:
            status.append("disabled")
        if len(dirs) > 1:
            status.append("duplicate")

        creator = str(meta.get("creator") or "")
        items.append(
            {
                "id": wid,
                "title": title,
                "local_title": str(publish.get("title") or ""),
                "source_folder": str(publish.get("source_folder") or ""),
                "workshop_url": f"https://steamcommunity.com/sharedfiles/filedetails/?id={wid}",
                "size": size,
                "acf_size": acf_size,
                "file_count": file_count,
                "vpk_files": vpk_files,
                "updated": time_updated,
                "publish_time": _int(publish.get("publish_time")),
                "created": _int(meta.get("time_created")),
                "path": dirs[0]["path"] if dirs else "",
                "paths": [d["path"] for d in dirs],
                "library": dirs[0]["library"] if dirs else "",
                "has_content": has_content,
                "in_acf": in_acf,
                "missing_content": missing_content,
                "unmanaged": unmanaged,
                "ghost": ghost,
                "orphan": orphan,
                "needs_cleanup": needs_cleanup,
                "subscribed_locally": subscribed_locally,
                "local_subscribers": local_subscribers,
                "ghost_subscribers": ghost_subscribers,
                "subscribers": subscriber_details,
                "local_subscription_accounts": local_sub_records,
                "disabled": disabled,
                "status": status,
                "description": str(meta.get("description_text") or "")[:4000],
                "description_raw": str(meta.get("description") or "")[:8000],
                "preview_url": str(meta.get("preview_url") or ""),
                "creator": creator,
                "creator_url": f"https://steamcommunity.com/profiles/{creator}" if creator.isdigit() else "",
                "tags": meta.get("tags") or [],
                "subscriptions": _int(meta.get("subscriptions")),
                "views": _int(meta.get("views")),
                "favorited": _int(meta.get("favorited")),
                "metadata": bool(meta),
                "metadata_error": str(meta.get("error") or "") if meta else "",
            }
        )

    if fetch_metadata is None:
        fetch_metadata = bool(config.get("options", {}).get("fetch_metadata", True))
    metadata_summary: dict[str, Any] = {"requested": 0, "updated": 0, "error": None}
    if fetch_metadata and items:
        metadata_summary = metadata_store.refresh([item["id"] for item in items])
        # Merge newly fetched metadata into the freshly scanned items.
        if metadata_summary.get("updated"):
            for item in items:
                meta = metadata_store.get(item["id"]) or {}
                if not meta or meta.get("error"):
                    continue
                item["title"] = str(meta.get("title") or "").strip() or item["title"]
                item["description"] = str(meta.get("description_text") or "")[:4000]
                item["description_raw"] = str(meta.get("description") or "")[:8000]
                item["preview_url"] = str(meta.get("preview_url") or "")
                item["created"] = _int(meta.get("time_created"))
                item["creator"] = str(meta.get("creator") or "")
                item["creator_url"] = f"https://steamcommunity.com/profiles/{item['creator']}" if item["creator"].isdigit() else ""
                item["tags"] = meta.get("tags") or []
                item["subscriptions"] = _int(meta.get("subscriptions"))
                item["views"] = _int(meta.get("views"))
                item["favorited"] = _int(meta.get("favorited"))
                item["metadata"] = True
                item["metadata_error"] = ""

    items.sort(key=lambda item: (-item["size"], item["title"].lower()))

    total_size = sum(item["size"] for item in items)
    cleanup_items = [item for item in items if item["needs_cleanup"]]
    stats = {
        "count": sum(1 for item in items if item["has_content"]),
        "record_count": len(items),
        "record_only_count": sum(1 for item in items if not item["has_content"]),
        "total_size": total_size,
        "cleanup_count": len(cleanup_items),
        "cleanup_size": sum(item["size"] for item in cleanup_items),
        "ghost_count": sum(1 for item in items if item["ghost"]),
        "orphan_count": sum(1 for item in items if item["orphan"]),
        "unmanaged_count": sum(1 for item in items if item["unmanaged"]),
        "missing_count": sum(1 for item in items if item["missing_content"]),
        "subscribed_count": sum(1 for item in items if item["subscribed_locally"] or item["local_subscribers"]),
        "local_account_count": len(accounts),
        "library_count": len(env.get("libraries", [])),
        "content_library_count": len(env.get("content_roots", [])),
    }

    return {
        "ok": True,
        "items": items,
        "accounts": accounts,
        "stats": stats,
        "environment": {
            "steam_root": env.get("steam_root", ""),
            "userdata": env.get("userdata", ""),
            "libraries": env.get("libraries", []),
            "acf_paths": env.get("acf_paths", []),
            "content_roots": env.get("content_roots", []),
            "cs2_maps_dirs": env.get("cs2_maps_dirs", []),
        },
        "metadata_summary": metadata_summary,
        "errors": errors,
        "scan_duration": round(time.time() - started, 2),
        "scanned_at": int(time.time()),
        "active_user": active_user,
    }


def scan_local_maps(config: dict[str, Any]) -> dict[str, Any]:
    env = build_environment(config)
    maps: list[dict[str, Any]] = []
    errors: list[str] = []
    for maps_dir in env.get("cs2_maps_dirs", []):
        path = Path(maps_dir)
        if not path.exists():
            continue
        try:
            with os.scandir(path) as it:
                for entry in it:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if not entry.name.lower().endswith((".vpk", ".bsp")):
                        continue
                    try:
                        stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    info = classify_local_map(entry.name)
                    maps.append(
                        {
                            "name": entry.name,
                            "stem": Path(entry.name).stem,
                            "path": entry.path,
                            "size": int(stat.st_size),
                            "modified": int(stat.st_mtime),
                            "library": _library_from_path(path),
                            **info,
                        }
                    )
        except OSError as exc:
            errors.append(f"无法读取 {path}: {exc}")

    maps.sort(key=lambda item: (-item["size"], item["name"].lower()))
    categories = {
        key: {"count": 0, "size": 0} for key in CATEGORY_ORDER
    }
    for item in maps:
        bucket = categories.setdefault(item["category"], {"count": 0, "size": 0})
        bucket["count"] += 1
        bucket["size"] += item["size"]

    protected = [item for item in maps if item["protected"]]
    candidates = [item for item in maps if item["recommendation"] == "review"]
    return {
        "ok": True,
        "maps": maps,
        "stats": {
            "count": len(maps),
            "total_size": sum(item["size"] for item in maps),
            "categories": categories,
            "protected_count": len(protected),
            "protected_size": sum(item["size"] for item in protected),
            "candidate_count": len(candidates),
            "candidate_size": sum(item["size"] for item in candidates),
        },
        "errors": errors,
    }
