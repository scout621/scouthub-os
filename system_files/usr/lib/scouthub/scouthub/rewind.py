"""Computer Rewind (prototype): Btrfs snapshots of everyone's home folders.

A system timer (scouthub-rewind.timer, as root) takes a read-only snapshot of
the home subvolume every 15 minutes and prunes old ones. Snapshots keep the
original file permissions, and home folders are private (0700), so each person
can read and restore their own earlier files without extra privileges.
Restores are always non-destructive: the old version is copied next to the
current file instead of overwriting it.

System changes are covered separately by rpm-ostree deployments (see timeline).
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .util import CommandError, run

SOURCE = Path(os.environ.get("SCOUTHUB_REWIND_SOURCE", "/var/home"))
SNAP_ROOT = Path(os.environ.get("SCOUTHUB_REWIND_ROOT", "/var/home/.scouthub-rewind"))
NAME_FMT = "%Y-%m-%dT%H-%M-%S"
NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Snapshot:
    name: str
    created: datetime
    reason: str = "scheduled"

    @property
    def path(self) -> Path:
        return SNAP_ROOT / self.name


@dataclass
class Policy:
    """How many snapshots to keep. Defaults suit a 256 GB disk."""
    keep_all_hours: int = 2       # every snapshot from the last 2 hours
    hourly_hours: int = 48        # then one per hour for 2 days
    daily_days: int = 30          # then one per day for 30 days
    weekly_weeks: int = 12        # then one per week for 12 weeks
    min_free_percent: float = 10  # delete oldest first if free space drops below


@dataclass
class FileVersion:
    snapshot: Snapshot
    path: Path
    size: int
    mtime: datetime


@dataclass
class Status:
    supported: bool
    reason: str = ""
    snapshots: list[Snapshot] = field(default_factory=list)

    @property
    def latest(self) -> Snapshot | None:
        return self.snapshots[-1] if self.snapshots else None


# ---------------------------------------------------------------- support ---

def fs_type(path: Path) -> str:
    try:
        return run(["stat", "-f", "-c", "%T", str(path)]).strip()
    except CommandError:
        return "unknown"


def is_subvolume(path: Path) -> bool:
    """Btrfs subvolume roots always have inode number 256."""
    try:
        return path.stat().st_ino == 256 and fs_type(path) == "btrfs"
    except OSError:
        return False


def check_support() -> tuple[bool, str]:
    if not SOURCE.exists():
        return False, f"{SOURCE} does not exist"
    if fs_type(SOURCE) != "btrfs":
        return False, "Rewind needs the Btrfs file system (the SCOUTHUB default)"
    if not is_subvolume(SOURCE):
        return False, f"{SOURCE} is not its own Btrfs subvolume"
    return True, ""


# ------------------------------------------------------------- snapshots ---

def parse_name(name: str) -> datetime | None:
    if not NAME_RE.match(name):
        return None
    try:
        return datetime.strptime(name, NAME_FMT)
    except ValueError:
        return None


def list_snapshots(root: Path | None = None) -> list[Snapshot]:
    root = root or SNAP_ROOT
    if not root.is_dir():
        return []
    snaps = []
    for entry in root.iterdir():
        created = parse_name(entry.name)
        if created is None or not entry.is_dir():
            continue
        reason = "scheduled"
        meta = root / f"{entry.name}.json"
        if meta.is_file():
            try:
                reason = json.loads(meta.read_text()).get("reason", reason)
            except (OSError, ValueError):
                pass
        snaps.append(Snapshot(entry.name, created, reason))
    return sorted(snaps, key=lambda s: s.created)


def status() -> Status:
    ok, why = check_support()
    return Status(ok, why, list_snapshots() if ok else [])


def create_snapshot(reason: str = "scheduled", now: datetime | None = None) -> Snapshot:
    """Take a read-only snapshot of the home subvolume. Needs root."""
    ok, why = check_support()
    if not ok:
        raise CommandError(why)
    now = now or datetime.now()
    name = now.strftime(NAME_FMT)
    SNAP_ROOT.mkdir(mode=0o755, exist_ok=True)
    os.chmod(SNAP_ROOT, 0o755)
    target = SNAP_ROOT / name
    if target.exists():
        return Snapshot(name, now, reason)
    run(["btrfs", "subvolume", "snapshot", "-r", str(SOURCE), str(target)], timeout=120)
    (SNAP_ROOT / f"{name}.json").write_text(json.dumps({"reason": reason}))
    return Snapshot(name, now, reason)


def delete_snapshot(snap: Snapshot) -> None:
    run(["btrfs", "subvolume", "delete", str(snap.path)], timeout=120)
    meta = SNAP_ROOT / f"{snap.name}.json"
    if meta.exists():
        meta.unlink()


def choose_prunable(snaps: list[Snapshot], now: datetime, policy: Policy,
                    free_percent: float = 100.0) -> list[Snapshot]:
    """Pure function: which snapshots to delete under the policy.

    Keeps everything recent, then thins out to hourly, daily and weekly.
    Snapshots taken before a system change ("before-update") are all kept
    until the weekly limit (12 weeks). If free space is low, the oldest are removed first, but the
    newest snapshot is never removed.
    """
    snaps = sorted(snaps, key=lambda s: s.created)
    keep: set[str] = set()
    buckets: set[tuple] = set()
    for s in reversed(snaps):  # newest first, so the newest in each bucket wins
        age = now - s.created
        if age <= timedelta(hours=policy.keep_all_hours):
            keep.add(s.name)
            continue
        if age <= timedelta(hours=policy.hourly_hours):
            key = ("h", s.created.strftime("%Y%m%d%H"))
        elif age <= timedelta(days=policy.daily_days):
            key = ("d", s.created.strftime("%Y%m%d"))
        elif age <= timedelta(weeks=policy.weekly_weeks):
            key = ("w", s.created.strftime("%G%V"))
        else:
            continue
        if s.reason != "scheduled":
            keep.add(s.name)
            continue
        if key not in buckets:
            buckets.add(key)
            keep.add(s.name)
    remove = [s for s in snaps if s.name not in keep]
    if free_percent < policy.min_free_percent:
        remaining = [s for s in snaps if s.name in keep]
        # Low on space: also drop the oldest kept ones (never the newest)
        shortfall = policy.min_free_percent - free_percent
        extra = max(1, int(len(remaining) * min(shortfall / policy.min_free_percent, 0.5)))
        remove.extend(remaining[:-1][:extra])
    return remove


def free_percent(path: Path | None = None) -> float:
    usage = shutil.disk_usage(path or SOURCE)
    return 100.0 * usage.free / usage.total if usage.total else 100.0


def prune(policy: Policy | None = None, now: datetime | None = None) -> list[Snapshot]:
    policy = policy or Policy()
    victims = choose_prunable(list_snapshots(), now or datetime.now(), policy, free_percent())
    for snap in victims:
        delete_snapshot(snap)
    return victims


# ---------------------------------------------------------- file restore ---

def relative_to_source(path: Path) -> Path:
    """'/home/maria/a.txt' -> 'maria/a.txt' (home is a link to /var/home)."""
    real = Path(os.path.realpath(path))
    src = Path(os.path.realpath(SOURCE))
    try:
        return real.relative_to(src)
    except ValueError as exc:
        raise ValueError(f"{path} is not inside a home folder, so Rewind does not cover it") from exc


def file_versions(path: Path, snaps: list[Snapshot] | None = None) -> list[FileVersion]:
    """Distinct earlier versions of a file, newest first."""
    rel = relative_to_source(path)
    snaps = snaps if snaps is not None else list_snapshots()
    versions: list[FileVersion] = []
    seen: set[tuple[int, float]] = set()
    for snap in sorted(snaps, key=lambda s: s.created, reverse=True):
        candidate = snap.path / rel
        try:
            st = candidate.stat()
        except (PermissionError, FileNotFoundError, NotADirectoryError):
            continue
        if not candidate.is_file():
            continue
        key = (st.st_size, st.st_mtime)
        if key in seen:
            continue
        seen.add(key)
        versions.append(FileVersion(snap, candidate, st.st_size,
                                    datetime.fromtimestamp(st.st_mtime)))
    return versions


def restored_name(original: Path, when: datetime) -> Path:
    """'report.odt' -> 'report (from 10 Dec 14.30).odt', never overwriting."""
    stamp = when.strftime("%-d %b %H.%M")
    stem, suffix = original.stem, original.suffix
    candidate = original.with_name(f"{stem} (from {stamp}){suffix}")
    n = 2
    while candidate.exists():
        candidate = original.with_name(f"{stem} (from {stamp}, {n}){suffix}")
        n += 1
    return candidate


def restore_copy(version: FileVersion, original: Path) -> Path:
    """Copy an old version next to the current file. Returns the new path."""
    dest = restored_name(original, version.mtime)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(version.path, dest)
    return dest


# -------------------------------------------------------- folder restore ---

@dataclass
class FolderVersion:
    snapshot: Snapshot
    path: Path
    files: int


def folder_versions(folder: Path, snaps: list[Snapshot] | None = None, limit: int = 30) -> list[FolderVersion]:
    """Points in time where the folder existed, newest first (distinct by content listing)."""
    rel = relative_to_source(folder)
    snaps = snaps if snaps is not None else list_snapshots()
    out: list[FolderVersion] = []
    last_sig = None
    for snap in sorted(snaps, key=lambda s: s.created, reverse=True):
        candidate = snap.path / rel
        if not candidate.is_dir():
            continue
        try:
            entries = sorted((p.name, p.stat().st_mtime) for p in candidate.iterdir())
        except OSError:
            continue
        sig = hash(tuple(entries))
        if sig == last_sig:
            continue
        last_sig = sig
        count = sum(1 for _ in candidate.rglob("*") if _.is_file())
        out.append(FolderVersion(snap, candidate, count))
        if len(out) >= limit:
            break
    return out


def restore_folder_copy(version: FolderVersion, original: Path) -> Path:
    """Copy a whole folder as it was, next to the current one."""
    stamp = version.snapshot.created.strftime("%-d %b %H.%M")
    dest = original.with_name(f"{original.name} (from {stamp})")
    n = 2
    while dest.exists():
        dest = original.with_name(f"{original.name} (from {stamp}, {n})")
        n += 1
    shutil.copytree(version.path, dest, symlinks=True)
    return dest


# ------------------------------------------------------ settings history ---

SETTINGS_FILES = {
    ".config/kdeglobals": "Appearance, colors and fonts",
    ".config/kwinrc": "Windows and desktop effects",
    ".config/kxkbrc": "Keyboard layouts",
    ".config/kcminputrc": "Mouse, touchpad and cursor",
    ".config/powerdevilrc": "Power and battery",
    ".config/kscreenlockerrc": "Screen lock",
    ".config/plasma-localerc": "Language and region",
    ".config/plasmanotifyrc": "Notifications",
    ".config/kglobalshortcutsrc": "Keyboard shortcuts",
    ".config/plasma-org.kde.plasma.desktop-appletsrc": "Desktop, panels and wallpaper",
    ".config/mimeapps.list": "Default apps",
    ".config/autostart": "Apps that start automatically",
}


@dataclass
class SettingsChange:
    when: datetime
    what: str
    rel: str                 # path inside the home folder
    before: Path | None      # the file as it was before the change (to undo)


def settings_changes(user: str, snaps: list[Snapshot] | None = None) -> list[SettingsChange]:
    """Settings files that changed between consecutive Rewind points in time."""
    snaps = sorted(snaps if snaps is not None else list_snapshots(), key=lambda s: s.created)
    changes: list[SettingsChange] = []
    previous: dict[str, tuple] = {}
    prev_snap: Snapshot | None = None
    for snap in snaps:
        for rel, label in SETTINGS_FILES.items():
            p = snap.path / user / rel
            try:
                st = p.stat()
                sig = (st.st_size, st.st_mtime) if p.is_file() else tuple(
                    sorted(c.name for c in p.iterdir()))
            except OSError:
                sig = None
            if rel in previous and previous[rel] != sig and prev_snap is not None:
                before = prev_snap.path / user / rel
                changes.append(SettingsChange(snap.created, label, rel,
                                              before if before.exists() else None))
            previous[rel] = sig
        prev_snap = snap
    return changes
