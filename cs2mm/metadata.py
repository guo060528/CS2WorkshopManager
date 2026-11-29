"""Steam Workshop metadata and preview-image cache.

Metadata is optional: the app is fully usable offline because every map ships
a local ``publish_data.txt``.  When the Steam Web API is reachable we use it
for nicer titles, descriptions and preview images, and cache everything on
disk so later launches are instant.
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

STEAM_API = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
USER_AGENT = "CS2WorkshopManager/1.0 (+local desktop tool)"

_TAG_RE = re.compile(r"\[/?(?:b|i|u|s|h[1-6]|quote|url|img|list|olist|\*|table|tr|td|th|code|spoiler|noparse|center|left|right|color|size|font|hr)[^\]]*\]", re.I)
_ANY_TAG_RE = re.compile(r"\[/?[^\]]{0,80}\]")


def strip_bbcode(text: str) -> str:
    if not text:
        return ""
    value = _TAG_RE.sub("", text)
    value = _ANY_TAG_RE.sub("", value)
    value = html.unescape(value)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"[ \t]+\n", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def _detect_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if data.startswith(b"<svg") or b"<svg" in data[:200]:
        return "image/svg+xml"
    return "image/jpeg"


class MetadataStore:
    def __init__(self, data_dir: str | Path, timeout: int = 8, ttl_days: int = 7) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.thumb_dir = self.data_dir / "thumbs"
        self.thumb_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "metadata.json"
        self.timeout = max(2, int(timeout))
        self.ttl = max(1, int(ttl_days)) * 86400
        self.lock = threading.RLock()
        self.data: dict[str, dict[str, Any]] = {}
        self.last_error: str | None = None
        self.last_attempt: float = 0.0
        self.backoff_until: float = 0.0
        self._load()

    # ------------------------------------------------------------------ store
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.data = {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            self.data = {}

    def _save(self) -> None:
        try:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def get(self, workshop_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self.data.get(str(workshop_id))

    def needs_refresh(self, workshop_ids: list[str], force: bool = False) -> list[str]:
        now = time.time()
        result = []
        with self.lock:
            for wid in workshop_ids:
                wid = str(wid)
                record = self.data.get(wid)
                if force or not record or now - float(record.get("fetched_at", 0)) > self.ttl:
                    if record and record.get("error") and now - float(record.get("fetched_at", 0)) < 3600:
                        continue
                    result.append(wid)
        return result

    # ------------------------------------------------------------------ fetch
    def _post(self, workshop_ids: list[str]) -> dict[str, Any] | None:
        fields: list[tuple[str, str]] = [("itemcount", str(len(workshop_ids)))]
        for index, wid in enumerate(workshop_ids):
            fields.append((f"publishedfileids[{index}]", str(wid)))
        body = urllib.parse.urlencode(fields).encode("utf-8")
        request = urllib.request.Request(
            STEAM_API,
            data=body,
            method="POST",
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
            response_data = parsed.get("response", {})
            details = response_data.get("publishedfiledetails", [])
            return {"details": details}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    def refresh(self, workshop_ids: list[str], force: bool = False) -> dict[str, Any]:
        """Fetch metadata for the given ids.  Never raises."""

        ids = [str(i) for i in workshop_ids if str(i).isdigit()]
        pending = self.needs_refresh(ids, force=force)
        if not pending:
            return {"requested": 0, "updated": 0, "error": self.last_error}

        now = time.time()
        if not force and now < self.backoff_until:
            return {"requested": len(pending), "updated": 0, "error": self.last_error or "network backoff"}

        self.last_attempt = now
        updated = 0
        errors = 0
        for start in range(0, len(pending), 100):
            batch = pending[start : start + 100]
            result = self._post(batch)
            if result is None:
                errors += len(batch)
                self.backoff_until = time.time() + 600
                break
            by_id: dict[str, dict[str, Any]] = {}
            for detail in result.get("details", []):
                if isinstance(detail, dict) and detail.get("publishedfileid"):
                    by_id[str(detail["publishedfileid"])] = detail

            with self.lock:
                for wid in batch:
                    detail = by_id.get(wid)
                    if not detail or int(detail.get("result", 0) or 0) != 1:
                        self.data[wid] = {
                            "error": "not found or private",
                            "fetched_at": time.time(),
                        }
                        errors += 1
                        continue
                    description = str(detail.get("description") or "")
                    self.data[wid] = {
                        "workshop_id": wid,
                        "title": str(detail.get("title") or "").strip(),
                        "description": description,
                        "description_text": strip_bbcode(description),
                        "creator": str(detail.get("creator") or ""),
                        "time_created": int(detail.get("time_created") or 0),
                        "time_updated": int(detail.get("time_updated") or 0),
                        "file_size": int(detail.get("file_size") or 0),
                        "preview_url": str(detail.get("preview_url") or ""),
                        "subscriptions": int(detail.get("subscriptions") or 0),
                        "favorited": int(detail.get("favorited") or 0),
                        "views": int(detail.get("views") or 0),
                        "tags": [str(t.get("tag", "")) for t in detail.get("tags", []) if isinstance(t, dict)],
                        "filename": str(detail.get("filename") or ""),
                        "visibility": int(detail.get("visibility") or 0),
                        "banned": int(detail.get("banned") or 0),
                        "fetched_at": time.time(),
                    }
                    updated += 1
                self._save()
            self.last_error = None

        return {"requested": len(pending), "updated": updated, "error": self.last_error if errors else None}

    # --------------------------------------------------------------- previews
    def _thumb_file(self, workshop_id: str) -> Path:
        return self.thumb_dir / f"{workshop_id}.img"

    def _failure_file(self, workshop_id: str) -> Path:
        return self.thumb_dir / f"{workshop_id}.fail"

    def _recent_failure(self, workshop_id: str) -> bool:
        marker = self._failure_file(workshop_id)
        try:
            return marker.exists() and time.time() - marker.stat().st_mtime < 3600
        except OSError:
            return False

    def _mark_failure(self, workshop_id: str) -> None:
        try:
            self._failure_file(workshop_id).write_text(str(int(time.time())), encoding="ascii")
        except OSError:
            pass

    def thumb(self, workshop_id: str) -> tuple[bytes, str] | None:
        workshop_id = str(workshop_id)
        if not workshop_id.isdigit():
            return None
        record = self.get(workshop_id) or {}
        cache = self._thumb_file(workshop_id)

        if cache.exists():
            try:
                data = cache.read_bytes()
                if data and time.time() - cache.stat().st_mtime < 30 * 86400:
                    return data, _detect_image_mime(data)
            except OSError:
                pass

        preview_url = str(record.get("preview_url") or "")
        if not preview_url.startswith(("https://", "http://")):
            return self._cached_or_none(cache)
        if self._recent_failure(workshop_id):
            return self._cached_or_none(cache)

        try:
            request = urllib.request.Request(
                preview_url,
                headers={"User-Agent": USER_AGENT, "Accept": "image/*"},
            )
            with urllib.request.urlopen(request, timeout=12) as response:
                content_type = response.headers.get("Content-Type", "")
                data = response.read(10 * 1024 * 1024 + 1)
            if len(data) > 10 * 1024 * 1024 or (content_type and not content_type.lower().startswith("image/")):
                raise ValueError("not an image")
            if not data:
                raise ValueError("empty image")
            tmp = cache.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(cache)
            return data, _detect_image_mime(data)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            self._mark_failure(workshop_id)
            return self._cached_or_none(cache)

    def _cached_or_none(self, cache: Path) -> tuple[bytes, str] | None:
        try:
            if cache.exists():
                data = cache.read_bytes()
                if data:
                    return data, _detect_image_mime(data)
        except OSError:
            pass
        return None

    def placeholder(self, workshop_id: str, title: str = "") -> bytes:
        wid = str(workshop_id)
        try:
            hue = int(wid) * 47 % 360
        except ValueError:
            hue = 210
        initials = re.sub(r"[\s_\-]+", "", title or "")[:2] or "CS2"
        initials = html.escape(initials, quote=True)
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">
<defs>
  <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="hsl({hue} 38% 22%)"/>
    <stop offset="1" stop-color="hsl({(hue + 38) % 360} 45% 12%)"/>
  </linearGradient>
  <pattern id="p" width="32" height="32" patternUnits="userSpaceOnUse">
    <path d="M32 0H0V32" fill="none" stroke="rgba(255,255,255,.055)" stroke-width="1"/>
  </pattern>
</defs>
<rect width="640" height="360" fill="url(#g)"/>
<rect width="640" height="360" fill="url(#p)"/>
<circle cx="520" cy="80" r="120" fill="hsl({hue} 70% 55% / .13)"/>
<text x="40" y="300" font-family="Segoe UI, Microsoft YaHei, sans-serif" font-size="72" font-weight="700" fill="rgba(255,255,255,.88)">{initials}</text>
<text x="42" y="332" font-family="Segoe UI, Microsoft YaHei, sans-serif" font-size="15" letter-spacing="3" fill="rgba(255,255,255,.38)">CS2 WORKSHOP</text>
</svg>"""
        return svg.encode("utf-8")
