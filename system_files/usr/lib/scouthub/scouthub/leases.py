"""Permission Leases and per-app internet blocking for Flatpak apps.

A lease adds a user-level Flatpak override (camera, microphone, a folder or
the internet) and records when it ends. A user timer runs `scouthub leases
expire` every minute; when the last lease for an app ends, the app's override
file is restored exactly as it was before the first lease.

Flatpak applies permissions when an app starts, so a new or ended lease takes
effect the next time the app is opened. SCOUTHUB tells the user if the app is
running at that moment.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .util import CommandError, run, user_data_dir

KINDS = {
    "camera": ("Camera and microphone", ["--device=all", "--socket=pulseaudio"]),
    "microphone": ("Microphone", ["--socket=pulseaudio"]),
    "folder": ("Folder", []),           # filled with --filesystem=PATH
    "internet": ("Internet", ["--share=network"]),
    "no-internet": ("Internet blocked", ["--unshare=network"]),
}


@dataclass
class Lease:
    app_id: str
    kind: str
    until: str | None      # ISO time, or None = until removed
    path: str = ""
    created: str = ""

    @property
    def ends(self) -> datetime | None:
        return datetime.fromisoformat(self.until) if self.until else None

    def describe(self, now: datetime | None = None) -> str:
        label = KINDS[self.kind][0] + (f": {self.path}" if self.path else "")
        if not self.until:
            return f"{label} · until you remove it"
        now = now or datetime.now()
        left = self.ends - now
        if left.total_seconds() <= 0:
            return f"{label} · ended"
        mins = int(left.total_seconds() // 60)
        if mins <= 60:
            return f"{label} · ends in {mins} min"
        if left < timedelta(days=1):
            return f"{label} · ends at {self.ends:%H:%M}"
        return f"{label} · ends {self.ends:%a %-d %b %H:%M}"

    def flags(self) -> list[str]:
        if self.kind == "folder":
            return [f"--filesystem={self.path}"]
        return list(KINDS[self.kind][1])


def overrides_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "flatpak" / "overrides"


def state_path() -> Path:
    return user_data_dir() / "leases.json"


def load_state() -> dict:
    try:
        return json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {"leases": [], "base": {}}


def save_state(state: dict) -> None:
    tmp = state_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(state_path())


def _apply(app_id: str, base: str | None, leases: list[Lease], runner=run) -> None:
    """Restore the original override file, then add every active lease on top."""
    path = overrides_dir() / app_id
    path.parent.mkdir(parents=True, exist_ok=True)
    if base is None:
        if path.exists():
            path.unlink()
    else:
        path.write_text(base)
    for lease in leases:
        runner(["flatpak", "override", "--user", *lease.flags(), app_id])


def active(state: dict, now: datetime | None = None) -> list[Lease]:
    now = now or datetime.now()
    out = []
    for raw in state.get("leases", []):
        lease = Lease(**raw)
        if lease.ends is None or lease.ends > now:
            out.append(lease)
    return out


def grant(app_id: str, kind: str, minutes: int | None, path: str = "",
          now: datetime | None = None, runner=run) -> Lease:
    if kind not in KINDS:
        raise ValueError(f"unknown lease kind {kind}")
    if kind == "folder" and not path:
        raise ValueError("a folder lease needs a folder")
    now = now or datetime.now()
    state = load_state()
    base_map = state.setdefault("base", {})
    if app_id not in base_map:  # remember the app's own overrides before the first lease
        f = overrides_dir() / app_id
        base_map[app_id] = f.read_text() if f.exists() else None
    if kind in ("internet", "no-internet"):  # one network rule at a time
        state["leases"] = [l for l in state["leases"]
                           if not (l["app_id"] == app_id and l["kind"] in ("internet", "no-internet"))]
    lease = Lease(app_id, kind, (now + timedelta(minutes=minutes)).isoformat(timespec="seconds")
                  if minutes else None, path, now.isoformat(timespec="seconds"))
    state.setdefault("leases", []).append(asdict(lease))
    mine = [l for l in active(state, now) if l.app_id == app_id]
    _apply(app_id, base_map[app_id], mine, runner)
    save_state(state)
    return lease


def revoke(app_id: str, kind: str | None = None, now: datetime | None = None, runner=run) -> int:
    """End leases for an app now (all, or one kind). Returns how many ended."""
    state = load_state()
    before = len(state.get("leases", []))
    state["leases"] = [l for l in state.get("leases", [])
                       if not (l["app_id"] == app_id and (kind is None or l["kind"] == kind))]
    ended = before - len(state["leases"])
    _settle(state, {app_id}, now, runner)
    save_state(state)
    return ended


def _settle(state: dict, apps: set[str], now: datetime | None, runner) -> None:
    for app_id in apps:
        mine = [l for l in active(state, now) if l.app_id == app_id]
        base = state.get("base", {}).get(app_id)
        if app_id in state.get("base", {}):
            _apply(app_id, base, mine, runner)
        if not mine:
            state.get("base", {}).pop(app_id, None)


def expire(now: datetime | None = None, runner=run) -> list[Lease]:
    """End leases whose time is up. Run every minute by scouthub-leases.timer."""
    now = now or datetime.now()
    state = load_state()
    all_leases = [Lease(**raw) for raw in state.get("leases", [])]
    ended = [l for l in all_leases if l.ends is not None and l.ends <= now]
    if not ended:
        return []
    state["leases"] = [asdict(l) for l in all_leases if l not in ended]
    _settle(state, {l.app_id for l in ended}, now, runner)
    save_state(state)
    for lease in ended:
        notify_ended(lease)
    return ended


def running_apps() -> set[str]:
    try:
        out = run(["flatpak", "ps", "--columns=application"], timeout=10)
    except CommandError:
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def notify_ended(lease: Lease) -> None:
    msg = f"{KINDS[lease.kind][0]} access for {lease.app_id} has ended."
    if lease.app_id in running_apps():
        msg += " The app is still open: close it to end access now."
    try:
        subprocess.run(["notify-send", "-a", "SCOUTHUB", "Permission lease ended", msg],
                       timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass
