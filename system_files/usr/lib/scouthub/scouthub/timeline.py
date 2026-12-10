"""One Rewind timeline from three sources of history.

- System versions: rpm-ostree deployments (each can be rolled back).
- Apps: flatpak install/update/uninstall history (updates can be rolled back
  to the previous commit).
- Files: home-folder snapshots from scouthub.rewind.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import rewind
from .util import CommandError, run

FLATPAK_COLUMNS = "time,change,application,branch,installation,commit,old-commit,version"


@dataclass
class Event:
    when: datetime
    kind: str            # "system" | "app" | "files" | "settings"
    title: str
    detail: str = ""
    undo: list[str] = field(default_factory=list)   # command that undoes it
    undo_label: str = ""
    ref: str = ""


# ------------------------------------------------------------- system ---

def parse_ostree_status(text: str) -> list[Event]:
    data = json.loads(text)
    deployments = data.get("deployments", [])
    events = []
    for idx, dep in enumerate(deployments):
        ts = dep.get("timestamp")
        if not ts:
            continue
        version = dep.get("version") or dep.get("checksum", "")[:10]
        image = dep.get("container-image-reference", "")
        if dep.get("booted"):
            state = "running now"
        elif dep.get("staged"):
            state = "installed, starts after restart"
        elif idx > 0 and not dep.get("booted"):
            state = "previous version, can be restored"
        else:
            state = "available"
        detail = f"Version {version} · {state}"
        if image:
            detail += f" · {image.split(':', 1)[-1]}"
        ev = Event(datetime.fromtimestamp(ts), "system", "SCOUTHUB system update", detail,
                   ref=dep.get("checksum", ""))
        if state.startswith("previous"):
            ev.undo = ["rpm-ostree", "rollback"]
            ev.undo_label = "Go back to this version"
        if dep.get("pinned"):
            ev.detail += " · kept permanently"
        events.append(ev)
    return events


def system_events() -> list[Event]:
    try:
        return parse_ostree_status(run(["rpm-ostree", "status", "--json"], timeout=20))
    except (CommandError, ValueError):
        return []


def rollback_available(text: str | None = None) -> bool:
    try:
        text = text or run(["rpm-ostree", "status", "--json"], timeout=20)
        deps = json.loads(text).get("deployments", [])
    except (CommandError, ValueError):
        return False
    return any(not d.get("booted") and not d.get("staged") for d in deps)


# --------------------------------------------------------------- apps ---

def _split_row(line: str) -> list[str]:
    if "\t" in line:
        return [c.strip() for c in line.split("\t")]
    import re
    return [c.strip() for c in re.split(r"\s{2,}", line.strip())]


def _parse_flatpak_time(value: str, now: datetime) -> datetime | None:
    value = " ".join(value.split())
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    for fmt in ("%Y %b %d %H:%M:%S", "%Y %b %d %H:%M"):  # flatpak omits the year
        for year in (now.year, now.year - 1):
            try:
                dt = datetime.strptime(f"{year} {value}", fmt)
            except ValueError:
                continue
            if dt <= now + timedelta(days=1):
                return dt
    return None


def parse_flatpak_history(text: str, now: datetime | None = None) -> list[Event]:
    now = now or datetime.now()
    events = []
    for line in text.splitlines():
        if not line.strip():
            continue
        cols = _split_row(line)
        if len(cols) < 3:
            continue
        cols += [""] * (8 - len(cols))
        time_s, change, app, branch, inst, commit, old_commit, version = cols[:8]
        when = _parse_flatpak_time(time_s, now)
        if when is None or not app or "." not in app:
            continue
        if app.endswith((".Locale", ".Debug", ".Sources")) or app.startswith(("org.freedesktop.Platform", "org.kde.Platform", "org.gnome.Platform")):
            continue  # runtimes and extensions: not interesting on the timeline
        if "uninstall" in change:
            title, undo, label = f"{app} removed", [], ""
        elif "update" in change:
            title = f"{app} updated" + (f" to {version}" if version else "")
            undo, label = [], ""
            if old_commit:
                ref = f"{app}//{branch}" if branch else app
                undo = ["flatpak", "update", "-y", f"--{inst or 'system'}",
                        f"--commit={old_commit}", ref]
                label = "Roll back this app"
        elif "install" in change or "deploy" in change:
            title = f"{app} installed" + (f" ({version})" if version else "")
            undo, label = ["flatpak", "uninstall", "-y", app], "Remove app"
        else:
            continue
        events.append(Event(when, "app", title, f"{inst or 'system'} installation",
                            undo, label, ref=app))
    return events


def app_events() -> list[Event]:
    try:
        out = run(["flatpak", "history", f"--columns={FLATPAK_COLUMNS}"], timeout=30)
    except CommandError:
        return []
    return parse_flatpak_history(out)


# -------------------------------------------------------------- files ---

def file_events(snaps: list[rewind.Snapshot] | None = None) -> list[Event]:
    """One timeline row per day of snapshots (individual ones are in the file view)."""
    snaps = snaps if snaps is not None else rewind.list_snapshots()
    by_day: dict[str, list[rewind.Snapshot]] = {}
    for s in snaps:
        by_day.setdefault(s.created.strftime("%Y-%m-%d"), []).append(s)
    events = []
    for _day, items in by_day.items():
        newest = max(items, key=lambda s: s.created)
        n = len(items)
        events.append(Event(newest.created, "files",
                            f"Files saved by Rewind ({n} point{'s' if n != 1 else ''} in time)",
                            "Open any file's history to restore an earlier version",
                            ref=newest.name))
    return events


def settings_events(user: str | None = None, snaps: list[rewind.Snapshot] | None = None,
                    home: str | None = None) -> list[Event]:
    import getpass
    import os
    user = user or getpass.getuser()
    home = home or os.path.expanduser("~")
    events = []
    for ch in rewind.settings_changes(user, snaps):
        undo, label = [], ""
        if ch.before is not None and ch.before.is_file():
            undo, label = ["cp", "--", str(ch.before), f"{home}/{ch.rel}"], "Put back the earlier setting"
        events.append(Event(ch.when, "settings", f"Settings changed: {ch.what}",
                            f"{ch.rel} · noticed by Rewind", undo, label, ref=ch.rel))
    return events


def build_timeline(limit: int = 200) -> list[Event]:
    events = system_events() + app_events() + file_events() + settings_events()
    events.sort(key=lambda e: e.when, reverse=True)
    return events[:limit]
