"""File tools: Source Trail, duplicates, cleanup preview, metadata removal."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .util import CommandError, human_size, run

# ----------------------------------------------------------- Source Trail ---

XATTR_LABELS = {
    "user.xdg.origin.url": "Downloaded from",
    "user.xdg.referrer.url": "Linked from page",
    "user.xdg.publisher": "Published by",
    "user.scouthub.source": "Came from",
}


@dataclass
class Trail:
    facts: list[tuple[str, str]] = field(default_factory=list)


def source_trail(path: Path, versions: int | None = None) -> Trail:
    path = Path(path)
    t = Trail()
    try:
        names = os.listxattr(path)
    except OSError:
        names = []
    for key, label in XATTR_LABELS.items():
        if key in names:
            try:
                t.facts.append((label, os.getxattr(path, key).decode(errors="replace")))
            except OSError:
                pass
    st = path.stat()
    try:
        born = int(run(["stat", "-c", "%W", str(path)]).strip())
        if born > 0:
            t.facts.append(("Created on this PC", datetime.fromtimestamp(born).strftime("%-d %b %Y %H:%M")))
    except (CommandError, ValueError):
        pass
    t.facts.append(("Last changed", datetime.fromtimestamp(st.st_mtime).strftime("%-d %b %Y %H:%M")))
    if versions is not None:
        t.facts.append(("Earlier versions in Rewind", str(versions)))
    if not any(k in names for k in XATTR_LABELS):
        t.facts.append(("Origin", "Not recorded (created here, or copied without origin information)"))
    return t


def mark_source(path: Path, text: str) -> None:
    try:
        os.setxattr(path, "user.scouthub.source", text.encode())
    except OSError:
        pass


# ------------------------------------------------------------- duplicates ---

def _hash(path: Path, limit: int | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        if limit:
            h.update(fh.read(limit))
        else:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def find_duplicates(folders: list[Path], min_size: int = 1024) -> list[list[Path]]:
    """Groups of identical files (any name), biggest waste first."""
    by_size: dict[int, list[Path]] = {}
    for folder in folders:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in files:
                p = Path(root) / f
                try:
                    if p.is_symlink():
                        continue
                    size = p.stat().st_size
                except OSError:
                    continue
                if size >= min_size:
                    by_size.setdefault(size, []).append(p)
    groups = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_head: dict[str, list[Path]] = {}
        for p in paths:
            try:
                by_head.setdefault(_hash(p, 65536), []).append(p)
            except OSError:
                continue
        for same_head in by_head.values():
            if len(same_head) < 2:
                continue
            by_full: dict[str, list[Path]] = {}
            for p in same_head:
                try:
                    by_full.setdefault(_hash(p), []).append(p)
                except OSError:
                    continue
            groups.extend(sorted(g) for g in by_full.values() if len(g) > 1)
    groups.sort(key=lambda g: -(g[0].stat().st_size * (len(g) - 1)))
    return groups


# --------------------------------------------------------- cleanup preview ---

@dataclass
class CleanupItem:
    key: str
    title: str
    size: int
    paths: list[Path]
    reversible: bool
    note: str


def folder_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).lstat().st_size
            except OSError:
                pass
    return total


def cleanup_plan(home: Path | None = None, now: float | None = None, old_days: int = 365) -> list[CleanupItem]:
    home = home or Path.home()
    now = now or time.time()
    items = []
    cache = home / ".cache"
    if cache.is_dir():
        entries = [p for p in cache.iterdir() if p.name not in ("scouthub",)]
        size = sum(folder_size(p) if p.is_dir() else p.lstat().st_size for p in entries)
        if size:
            items.append(CleanupItem("cache", "App caches", size, entries, False,
                                     "Apps rebuild these when needed. Can't be undone, and nothing personal is lost."))
    trash = home / ".local/share/Trash/files"
    if trash.is_dir():
        entries = list(trash.iterdir())
        size = sum(folder_size(p) if p.is_dir() else p.lstat().st_size for p in entries)
        if size:
            items.append(CleanupItem("trash", f"Trash ({len(entries)} items)", size,
                                     [home / ".local/share/Trash"], False,
                                     "Permanently deletes what's in the Trash. Can't be undone."))
    downloads = home / "Downloads"
    if downloads.is_dir():
        old = [p for p in downloads.iterdir()
               if p.is_file() and now - p.stat().st_mtime > old_days * 86400]
        size = sum(p.stat().st_size for p in old)
        if old:
            items.append(CleanupItem("old-downloads",
                                     f"Downloads older than {old_days // 365} year ({len(old)} files)",
                                     size, old, True, "Moved to Trash, so you can still restore them."))
    return sorted(items, key=lambda i: -i.size)


def apply_cleanup(item: CleanupItem) -> None:
    if item.key == "old-downloads":
        for p in item.paths:
            subprocess.run(["gio", "trash", str(p)], check=False)
    elif item.key == "trash":
        for p in item.paths:
            for sub in ("files", "info", "expunged"):
                d = p / sub
                if d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)
                    d.mkdir(parents=True, exist_ok=True)
    elif item.key == "cache":
        for p in item.paths:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    p.unlink()
                except OSError:
                    pass


def describe_plan(items: list[CleanupItem]) -> str:
    return "\n".join(f"{human_size(i.size):>10}  {i.title}  ({i.note})" for i in items) or "Nothing to clean."


# --------------------------------------------------------- metadata (mat2) ---

def metadata_report(path: Path) -> list[str]:
    """Personal details hidden in a file (author, GPS, software...)."""
    if not shutil.which("mat2"):
        raise RuntimeError("mat2 is not installed in this image.")
    out = subprocess.run(["mat2", "--show", str(path)], capture_output=True, text=True, timeout=60)
    lines = [l.strip() for l in out.stdout.splitlines()[1:] if l.strip()]
    return [re.sub(r"\s+", " ", l) for l in lines]


def remove_metadata(path: Path) -> Path:
    """Write a cleaned copy next to the original ('photo.cleaned.jpg')."""
    if not shutil.which("mat2"):
        raise RuntimeError("mat2 is not installed in this image.")
    proc = subprocess.run(["mat2", str(path)], capture_output=True, text=True, timeout=120)
    cleaned = path.with_name(f"{path.stem}.cleaned{path.suffix}")
    if proc.returncode != 0 or not cleaned.exists():
        raise RuntimeError((proc.stderr or proc.stdout).strip() or "mat2 could not clean this file")
    return cleaned
