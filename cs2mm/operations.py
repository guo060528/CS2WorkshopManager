"""File operations: safe deletion, ACF/VDF cleanup and backups."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

from . import vdf
from .config import APP_ID, normalize_path
from .localmaps import classify_local_map
from .steam import build_environment, folder_size

APP_NAME = "CS2WorkshopManager"


class SteamRunningError(RuntimeError):
    def __init__(self, processes: list[str]) -> None:
        self.processes = processes
        super().__init__("Steam 或 CS2 正在运行: " + ", ".join(processes))


class SafetyError(RuntimeError):
    pass


def is_reparse_point(path: Path) -> bool:
    if os.name != "nt":
        return path.is_symlink()
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return False
    attrs = getattr(info, "st_file_attributes", 0)
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attrs & flag)


def _norm(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def is_within(child: str | os.PathLike[str], parent: str | os.PathLike[str]) -> bool:
    child_n = _norm(child)
    parent_n = _norm(parent).rstrip("\\/")
    if not parent_n:
        return False
    try:
        return os.path.commonpath([child_n, parent_n]) == parent_n
    except ValueError:
        return False


def is_steam_running() -> dict[str, Any]:
    if os.name != "nt":
        return {"running": False, "processes": []}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return {"running": False, "processes": []}
    wanted = {"steam.exe", "cs2.exe"}
    found: list[str] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        name = line.split(",", 1)[0].strip().strip('"').lower()
        if name in wanted and name not in found:
            found.append(name)
    return {"running": bool(found), "processes": found}


def recycle_path(path: str | os.PathLike[str]) -> None:
    """Move a file or folder to the Windows Recycle Bin."""

    src = Path(path)
    if not src.exists():
        return
    if os.name != "nt":
        try:
            from send2trash import send2trash  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise SafetyError("当前系统没有可用的回收站接口") from exc
        send2trash(str(src))
        return

    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400
    FOF_NOCONFIRMMKDIR = 0x0200

    operation = SHFILEOPSTRUCTW()
    operation.hwnd = None
    operation.wFunc = FO_DELETE
    operation.pFrom = str(src.resolve()) + "\0"
    operation.pTo = None
    operation.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR
    operation.fAnyOperationsAborted = False
    operation.hNameMappings = None
    operation.lpszProgressTitle = None

    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0:
        raise OSError(f"移入回收站失败 (SHFileOperation={result})")
    if operation.fAnyOperationsAborted:
        raise OSError("移入回收站操作被取消")


def _remove_path(path: Path, mode: str) -> int:
    if not path.exists():
        return 0
    size = folder_size(path)[0] if path.is_dir() else path.stat().st_size
    if mode == "recycle":
        recycle_path(path)
    elif mode == "permanent":
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    else:
        raise SafetyError(f"未知的删除方式: {mode}")
    return size


def _validate_content_dir(path: Path, workshop_id: str, content_roots: list[str]) -> str:
    if not path.exists():
        return "路径不存在"
    if path.name != workshop_id:
        return "文件夹名与工坊 ID 不一致"
    if not any(is_within(path, root) for root in content_roots):
        return "路径不在 Steam 工坊目录内"
    if is_reparse_point(path):
        return "该文件夹是符号链接/目录联接，已拒绝删除以保护目标文件"
    return ""


def _discover_content(config: dict[str, Any], env: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    content: dict[str, list[dict[str, str]]] = {}
    for root in env.get("content_roots", []):
        root_path = Path(root)
        if not root_path.exists():
            continue
        try:
            with os.scandir(root_path) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False) and entry.name.isdigit():
                        content.setdefault(entry.name, []).append({"path": entry.path, "root": root})
        except OSError:
            continue
    return content


def _load_acfs(acf_paths: list[str], errors: list[str]) -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for path in acf_paths:
        try:
            loaded[path] = vdf.load(path)
        except (OSError, ValueError) as exc:
            errors.append(f"读取 {path} 失败: {exc}")
    return loaded


def _subscription_files(config: dict[str, Any], env: dict[str, Any]) -> list[str]:
    app_id = int(config.get("app_id", APP_ID))
    userdata = env.get("userdata") or ""
    result: list[str] = []
    if userdata and Path(userdata).exists():
        try:
            for entry in Path(userdata).iterdir():
                if entry.is_dir() and entry.name.isdigit() and int(entry.name) > 0:
                    path = entry / "ugc" / f"{app_id}_subscriptions.vdf"
                    if path.exists():
                        result.append(str(path))
        except OSError:
            pass
    return result


def _remove_ids_from_acf(data: dict[str, Any], ids: set[str]) -> bool:
    app = data.get("AppWorkshop")
    if not isinstance(app, dict):
        return False
    installed = app.get("WorkshopItemsInstalled")
    details = app.get("WorkshopItemDetails")
    changed = False
    if isinstance(installed, dict):
        for wid in ids:
            if wid in installed:
                installed.pop(wid, None)
                changed = True
    if isinstance(details, dict):
        for wid in ids:
            if wid in details:
                details.pop(wid, None)
                changed = True
    if changed:
        total = 0
        if isinstance(installed, dict):
            for record in installed.values():
                if isinstance(record, dict):
                    try:
                        total += int(record.get("size") or 0)
                    except (TypeError, ValueError):
                        pass
        app["SizeOnDisk"] = str(total)
        app["TimeLastUpdated"] = str(int(time.time()))
    return changed


def _remove_ids_from_subscriptions(data: dict[str, Any], ids: set[str]) -> bool:
    root = data.get("subscribedfiles")
    if not isinstance(root, dict):
        return False
    kept: list[dict[str, Any]] = []
    changed = False
    for key, value in root.items():
        if key in ("appid", "time_last_updated"):
            continue
        if not isinstance(value, dict):
            continue
        wid = str(value.get("publishedfileid") or "")
        if wid in ids:
            changed = True
            continue
        kept.append(value)
    if not changed:
        return False
    for key in [k for k in root if k not in ("appid", "time_last_updated")]:
        root.pop(key, None)
    for index, value in enumerate(kept):
        root[str(index)] = value
    root["time_last_updated"] = str(int(time.time()))
    return True


def _write_manifest(backup_dir: Path, payload: dict[str, Any]) -> str:
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        path = backup_dir / "operation.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)
    except OSError:
        return ""


def delete_items(
    config: dict[str, Any],
    backup_root: str | Path,
    workshop_ids: list[str],
    mode: str = "recycle",
    clean_subscriptions: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    ids: list[str] = []
    for wid in workshop_ids:
        wid = str(wid).strip()
        if not wid.isdigit():
            raise ValueError(f"无效的工坊 ID: {wid!r}")
        if wid not in ids:
            ids.append(wid)
    if not ids:
        raise ValueError("没有选择任何地图")
    if mode not in ("recycle", "permanent"):
        raise ValueError("删除方式必须是 recycle 或 permanent")

    running = is_steam_running()
    if running["running"] and not force:
        raise SteamRunningError(running["processes"])

    env = build_environment(config)
    content = _discover_content(config, env)
    errors: list[str] = []
    acf_data = _load_acfs(env.get("acf_paths", []), errors)
    sub_files = _subscription_files(config, env)
    sub_data: dict[str, dict[str, Any]] = {}
    for path in sub_files:
        try:
            sub_data[path] = vdf.load(path)
        except (OSError, ValueError) as exc:
            errors.append(f"读取 {path} 失败: {exc}")

    acf_ids: set[str] = set()
    for data in acf_data.values():
        app = data.get("AppWorkshop", {})
        if isinstance(app, dict):
            installed = app.get("WorkshopItemsInstalled", {})
            details = app.get("WorkshopItemDetails", {})
            if isinstance(installed, dict):
                acf_ids.update(str(k) for k in installed if str(k).isdigit())
            if isinstance(details, dict):
                acf_ids.update(str(k) for k in details if str(k).isdigit())

    stamp = time.strftime("%Y%m%d-%H%M%S")
    operation_dir = Path(backup_root) / stamp
    results: list[dict[str, Any]] = []
    deleted_ids: set[str] = set()
    total_size = 0
    backups: list[str] = []

    for wid in ids:
        dirs = content.get(wid, [])
        if not dirs and wid not in acf_ids:
            results.append({"id": wid, "ok": False, "size": 0, "errors": ["没有找到该地图的文件或安装记录"]})
            continue

        item_errors: list[str] = []
        item_size = 0
        for directory in dirs:
            path = Path(directory["path"])
            reason = _validate_content_dir(path, wid, env.get("content_roots", []))
            if reason:
                item_errors.append(f"{path}: {reason}")
                continue
            try:
                item_size += _remove_path(path, mode)
            except (OSError, SafetyError) as exc:
                item_errors.append(f"{path}: {exc}")

        # Steam may leave partial downloads for the same item.
        for lib in env.get("libraries", []):
            steamapps = Path(lib["path"]) / "steamapps" / "workshop"
            for sub in ("downloads", "temp"):
                leftover = steamapps / sub / str(config.get("app_id", APP_ID)) / wid
                if leftover.exists():
                    try:
                        item_size += _remove_path(leftover, mode)
                    except (OSError, SafetyError) as exc:
                        item_errors.append(f"{leftover}: {exc}")

        remaining = [Path(d["path"]) for d in dirs if Path(d["path"]).exists()]
        if remaining:
            item_errors.append("仍有文件未能删除，已保留安装记录以便 Steam 识别")
            results.append({"id": wid, "ok": False, "size": item_size, "errors": item_errors})
            continue

        deleted_ids.add(wid)
        total_size += item_size
        results.append({"id": wid, "ok": True, "size": item_size, "errors": item_errors})

    if deleted_ids:
        for path, data in acf_data.items():
            if _remove_ids_from_acf(data, deleted_ids):
                try:
                    backup = vdf.save(path, data, backup_dir=operation_dir)
                    if backup:
                        backups.append(str(backup))
                except OSError as exc:
                    errors.append(f"写入 {path} 失败: {exc}")

        if clean_subscriptions:
            for path, data in sub_data.items():
                if _remove_ids_from_subscriptions(data, deleted_ids):
                    try:
                        backup = vdf.save(path, data, backup_dir=operation_dir)
                        if backup:
                            backups.append(str(backup))
                    except OSError as exc:
                        errors.append(f"写入 {path} 失败: {exc}")

    manifest = {
        "operation": "delete_items",
        "time": int(time.time()),
        "ids": sorted(deleted_ids),
        "mode": mode,
        "clean_subscriptions": bool(clean_subscriptions),
        "steam_running_at_start": running,
        "total_size": total_size,
        "results": results,
        "backups": backups,
        "errors": errors,
    }
    manifest_path = _write_manifest(operation_dir, manifest) if deleted_ids else ""

    return {
        "ok": not errors and all(item["ok"] for item in results),
        "deleted": sorted(deleted_ids),
        "results": results,
        "total_size": total_size,
        "backups": backups,
        "errors": errors,
        "manifest": manifest_path,
        "steam_running": running,
    }


def cleanup_records(
    config: dict[str, Any],
    backup_root: str | Path,
    force: bool = False,
) -> dict[str, Any]:
    """Remove ACF entries whose content folder no longer exists."""

    running = is_steam_running()
    if running["running"] and not force:
        raise SteamRunningError(running["processes"])

    env = build_environment(config)
    content = _discover_content(config, env)
    existing = set(content)
    app_id = str(config.get("app_id", APP_ID))

    pending: set[str] = set()
    for lib in env.get("libraries", []):
        steamapps = Path(lib["path"]) / "steamapps" / "workshop"
        for sub in ("downloads", "temp"):
            base = steamapps / sub / app_id
            if base.exists():
                try:
                    with os.scandir(base) as it:
                        pending.update(entry.name for entry in it if entry.name.isdigit())
                except OSError:
                    pass

    local_subscriptions: set[str] = set()
    for path in _subscription_files(config, env):
        try:
            data = vdf.load(path)
            root = data.get("subscribedfiles", {})
            if isinstance(root, dict):
                for key, value in root.items():
                    if key in ("appid", "time_last_updated") or not isinstance(value, dict):
                        continue
                    wid = str(value.get("publishedfileid") or "")
                    if wid.isdigit():
                        local_subscriptions.add(wid)
        except (OSError, ValueError):
            continue

    stamp = time.strftime("%Y%m%d-%H%M%S")
    operation_dir = Path(backup_root) / stamp
    errors: list[str] = []
    acf_data = _load_acfs(env.get("acf_paths", []), errors)
    removed: set[str] = set()
    backups: list[str] = []

    for path, data in acf_data.items():
        app = data.get("AppWorkshop")
        if not isinstance(app, dict):
            continue
        installed = app.get("WorkshopItemsInstalled")
        details = app.get("WorkshopItemDetails")
        changed = False
        if isinstance(installed, dict):
            for wid in list(installed.keys()):
                wid_s = str(wid)
                if not wid_s.isdigit():
                    continue
                if wid_s not in existing and wid_s not in pending:
                    installed.pop(wid, None)
                    removed.add(wid_s)
                    changed = True
        if isinstance(details, dict):
            for wid in list(details.keys()):
                wid_s = str(wid)
                if not wid_s.isdigit():
                    continue
                if wid_s in existing or wid_s in pending or wid_s in local_subscriptions:
                    continue
                details.pop(wid, None)
                removed.add(wid_s)
                changed = True
        if changed:
            total = 0
            if isinstance(installed, dict):
                for record in installed.values():
                    if isinstance(record, dict):
                        try:
                            total += int(record.get("size") or 0)
                        except (TypeError, ValueError):
                            pass
            app["SizeOnDisk"] = str(total)
            app["TimeLastUpdated"] = str(int(time.time()))
            try:
                backup = vdf.save(path, data, backup_dir=operation_dir)
                if backup:
                    backups.append(str(backup))
            except OSError as exc:
                errors.append(f"写入 {path} 失败: {exc}")

    manifest_path = ""
    if removed:
        manifest_path = _write_manifest(
            operation_dir,
            {
                "operation": "cleanup_records",
                "time": int(time.time()),
                "removed": sorted(removed),
                "backups": backups,
                "errors": errors,
            },
        )

    return {
        "ok": not errors,
        "removed": sorted(removed),
        "count": len(removed),
        "backups": backups,
        "errors": errors,
        "manifest": manifest_path,
        "steam_running": running,
    }


def delete_local_maps(
    config: dict[str, Any],
    backup_root: str | Path,
    paths: list[str],
    mode: str = "recycle",
    force: bool = False,
) -> dict[str, Any]:
    if mode not in ("recycle", "permanent"):
        raise ValueError("删除方式必须是 recycle 或 permanent")
    running = is_steam_running()
    if running["running"] and not force:
        raise SteamRunningError(running["processes"])

    env = build_environment(config)
    allowed_dirs = [Path(p) for p in env.get("cs2_maps_dirs", [])]
    results: list[dict[str, Any]] = []
    total_size = 0
    deleted: list[str] = []
    for raw in paths:
        path = Path(raw)
        if not path.exists() or not path.is_file():
            results.append({"path": str(path), "ok": False, "size": 0, "errors": ["文件不存在"]})
            continue
        if path.suffix.lower() not in (".vpk", ".bsp"):
            results.append({"path": str(path), "ok": False, "size": 0, "errors": ["只允许删除 .vpk/.bsp 地图文件"]})
            continue
        info = classify_local_map(path.name)
        if info["protected"]:
            results.append(
                {
                    "path": str(path),
                    "ok": False,
                    "size": 0,
                    "errors": [
                        str(
                            info.get("protected_reason")
                            or f"{info['category_label']}受保护，不能通过本工具删除"
                        )
                    ],
                }
            )
            continue
        if not any(is_within(path, root) for root in allowed_dirs):
            results.append({"path": str(path), "ok": False, "size": 0, "errors": ["文件不在 CS2 地图目录内"]})
            continue
        if is_reparse_point(path):
            results.append({"path": str(path), "ok": False, "size": 0, "errors": ["符号链接已拒绝删除"]})
            continue
        try:
            size = _remove_path(path, mode)
            total_size += size
            deleted.append(str(path))
            results.append({"path": str(path), "ok": True, "size": size, "errors": []})
        except (OSError, SafetyError) as exc:
            results.append({"path": str(path), "ok": False, "size": 0, "errors": [str(exc)]})

    stamp = time.strftime("%Y%m%d-%H%M%S")
    operation_dir = Path(backup_root) / stamp
    manifest_path = ""
    if deleted:
        manifest_path = _write_manifest(
            operation_dir,
            {
                "operation": "delete_local_maps",
                "time": int(time.time()),
                "mode": mode,
                "deleted": deleted,
                "total_size": total_size,
            },
        )

    return {
        "ok": all(item["ok"] for item in results),
        "deleted": deleted,
        "results": results,
        "total_size": total_size,
        "manifest": manifest_path,
        "steam_running": running,
    }


def open_in_explorer(path: str | os.PathLike[str]) -> None:
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(str(target))
    if os.name == "nt":
        if target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    else:  # pragma: no cover
        subprocess.Popen(["xdg-open", str(target.parent if target.is_file() else target)])


def is_allowed_open_path(config: dict[str, Any], path: str | os.PathLike[str], app_dir: str | os.PathLike[str]) -> bool:
    target = Path(path)
    if not target.exists():
        return False
    env = build_environment(config)
    roots: list[str] = [
        env.get("steam_root", ""),
        env.get("userdata", ""),
        str(app_dir),
    ]
    roots.extend(env.get("content_roots", []))
    roots.extend(env.get("cs2_maps_dirs", []))
    roots.extend(lib.get("path", "") for lib in env.get("libraries", []))
    roots = [root for root in roots if root]
    return any(is_within(target, root) for root in roots)
