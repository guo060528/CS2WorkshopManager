"""Minimal Valve KeyValues (VDF/ACF) parser and writer.

The files we touch (appworkshop_730.acf, 730_subscriptions.vdf and
publish_data.txt) use the classic KeyValues format.  This module keeps the
parser deliberately small but handles comments, quoted/unquoted tokens,
escaped characters and nested blocks.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any, Iterator


class VDFError(ValueError):
    """Raised when a KeyValues document cannot be parsed."""


_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "\\": "\\",
    '"': '"',
}


def _tokenize(text: str) -> Iterator[str]:
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]

        if ch in " \t\r\n﻿":
            i += 1
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            end = text.find("\n", i)
            i = n if end == -1 else end + 1
            continue

        if ch in "{}":
            yield ch
            i += 1
            continue

        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt in _ESCAPES:
                        buf.append(_ESCAPES[nxt])
                        i += 2
                        continue
                    # Unknown escape: keep the escaped character.
                    buf.append(nxt)
                    i += 2
                    continue
                if ch == '"':
                    i += 1
                    break
                buf.append(ch)
                i += 1
            yield "".join(buf)
            continue

        # Unquoted token (usually a brace or a numeric value).
        start = i
        while i < n and text[i] not in ' \t\r\n{}"':
            i += 1
        yield text[start:i]


def loads(text: str) -> dict[str, Any]:
    """Parse a KeyValues document into nested dictionaries."""

    tokens = list(_tokenize(text))
    pos = 0
    total = len(tokens)

    def parse_block(expect_closing: bool) -> dict[str, Any]:
        nonlocal pos
        block: dict[str, Any] = {}
        while pos < total:
            key = tokens[pos]
            pos += 1
            if key == "}":
                if expect_closing:
                    return block
                raise VDFError("unexpected '}'")

            if pos >= total:
                raise VDFError(f"missing value for key {key!r}")
            value = tokens[pos]
            pos += 1

            if value == "{":
                block[key] = parse_block(True)
            elif value == "}":
                raise VDFError(f"missing value for key {key!r}")
            else:
                block[key] = value
        if expect_closing:
            raise VDFError("unexpected end of file (missing '}')")
        return block

    root: dict[str, Any] = {}
    while pos < total:
        key = tokens[pos]
        pos += 1
        if key == "}":
            raise VDFError("unexpected '}' at document root")
        if pos >= total:
            raise VDFError(f"missing block for root key {key!r}")
        if tokens[pos] != "{":
            raise VDFError(f"expected '{{' after root key {key!r}")
        pos += 1
        root[key] = parse_block(True)
    return root


def load(path: str | os.PathLike[str]) -> dict[str, Any]:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gbk", errors="replace")
    return loads(text)


def _quote(value: Any) -> str:
    text = str(value)
    text = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
    )
    return f'"{text}"'


def dumps(data: dict[str, Any], indent: int = 0) -> str:
    """Serialize nested dictionaries back to KeyValues text."""

    lines: list[str] = []
    pad = "\t" * indent
    for key, value in data.items():
        if isinstance(value, dict):
            lines.append(f"{pad}{_quote(key)}")
            lines.append(f"{pad}{{")
            inner = dumps(value, indent + 1)
            if inner:
                lines.extend(inner.rstrip("\n").split("\n"))
            lines.append(f"{pad}}}")
        else:
            lines.append(f"{pad}{_quote(key)}\t\t{_quote(value)}")
    return "\n".join(lines) + ("\n" if lines else "")


def backup_path_for(path: str | os.PathLike[str], backup_dir: str | os.PathLike[str]) -> Path:
    src = Path(path)
    digest = hashlib.sha1(str(src).encode("utf-8", errors="replace")).hexdigest()[:10]
    return Path(backup_dir) / f"{src.name}.{digest}.bak"


def backup_file(path: str | os.PathLike[str], backup_dir: str | os.PathLike[str]) -> Path | None:
    """Copy a file into the backup directory (if it exists)."""

    src = Path(path)
    if not src.exists():
        return None
    dst = backup_path_for(src, backup_dir)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def save(
    path: str | os.PathLike[str],
    data: dict[str, Any],
    backup_dir: str | os.PathLike[str] | None = None,
) -> Path | None:
    """Atomically write KeyValues data, optionally backing up the old file."""

    dst = Path(path)
    backup = backup_file(dst, backup_dir) if backup_dir else None
    text = dumps(data)
    tmp = dst.with_name(dst.name + ".cs2mm.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, dst)
    return backup


def get(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    cur: Any = data
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur
