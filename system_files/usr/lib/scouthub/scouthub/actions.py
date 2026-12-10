"""The Assistant's fixed list of system actions.

The Assistant never runs arbitrary commands. It can only propose one of these
actions. Each action describes exactly what it will change and whether it can
be undone; the interface shows that as an approval card, and nothing runs
until the user approves. Completed actions are logged so they can be undone.
"""
from __future__ import annotations

import configparser
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .util import CommandError, run, user_data_dir


@dataclass
class Proposal:
    action: str
    params: dict
    title: str              # "Set volume to 40%"
    changes: list[str]      # bullet lines for the approval card
    reversible: bool
    undo_note: str


@dataclass
class Done:
    action: str
    params: dict
    title: str
    when: str
    undo: dict = field(default_factory=dict)   # data needed to undo


# ------------------------------------------------------------ volume ---

def current_volume() -> tuple[float, bool] | None:
    try:
        out = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    except CommandError:
        return None
    m = re.search(r"Volume:\s*([\d.]+)", out)
    return (float(m.group(1)), "MUTED" in out) if m else None


def _volume(params, dry=False):
    pct = max(0, min(150, int(params["percent"])))
    if dry:
        cur = current_volume()
        now = f"{round(cur[0] * 100)}%" if cur else "unknown"
        return Proposal("volume", {"percent": pct}, f"Set volume to {pct}%",
                        [f"Speaker volume: {now} → {pct}%"], True, "You can undo this.")
    before = current_volume()
    run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct / 100:.2f}"])
    return {"volume": before[0] if before else None}


def _volume_undo(data):
    if data.get("volume") is not None:
        run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{data['volume']:.2f}"])


def _mute(params, dry=False):
    on = bool(params.get("on", True))
    if dry:
        return Proposal("mute", {"on": on}, "Mute sound" if on else "Turn sound back on",
                        ["Speakers: " + ("muted" if on else "on")], True, "You can undo this.")
    before = current_volume()
    run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if on else "0"])
    return {"muted": before[1] if before else None}


def _mute_undo(data):
    if data.get("muted") is not None:
        run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if data["muted"] else "0"])


# ------------------------------------------------------------- theme ---

def current_color_scheme() -> str:
    cfg = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cfg.read(Path.home() / ".config" / "kdeglobals")
        return cfg.get("General", "ColorScheme", fallback="BreezeLight")
    except configparser.Error:
        return "BreezeLight"


def _theme(params, dry=False):
    scheme = "BreezeDark" if params.get("dark", True) else "BreezeLight"
    if dry:
        return Proposal("theme", {"dark": params.get("dark", True)},
                        "Use the dark look" if scheme == "BreezeDark" else "Use the light look",
                        [f"Colors: {current_color_scheme()} → {scheme}"], True, "You can undo this.")
    before = current_color_scheme()
    run(["plasma-apply-colorscheme", scheme])
    return {"scheme": before}


def _theme_undo(data):
    if data.get("scheme"):
        run(["plasma-apply-colorscheme", data["scheme"]])


# ------------------------------------------------------------- focus ---

def _focus(params, dry=False):
    minutes = max(5, min(480, int(params.get("minutes", 60))))
    if dry:
        return Proposal("focus", {"minutes": minutes}, f"Focus for {minutes} minutes",
                        ["Notifications are held back (Do Not Disturb)",
                         "Apps you allowed in Notification settings still get through",
                         f"Ends automatically in {minutes} minutes"], True, "You can end it early.")
    from . import focus
    focus.start(minutes)
    return {}


def _focus_undo(_data):
    from . import focus
    focus.stop()


# ------------------------------------------------- app internet block ---

def _block_net(params, dry=False):
    app = params["app_id"]
    if dry:
        return Proposal("block-internet", {"app_id": app}, f"Block internet for {app}",
                        [f"{app} can't use the internet or local network",
                         "Takes effect the next time the app opens"], True, "You can undo this.")
    from . import leases
    leases.grant(app, "no-internet", None)
    return {"app_id": app}


def _block_net_undo(data):
    from . import leases
    leases.revoke(data["app_id"], "no-internet")


ACTIONS = {
    "volume": (_volume, _volume_undo),
    "mute": (_mute, _mute_undo),
    "theme": (_theme, _theme_undo),
    "focus": (_focus, _focus_undo),
    "block-internet": (_block_net, _block_net_undo),
}


def propose(action: str, params: dict) -> Proposal:
    return ACTIONS[action][0](params, dry=True)


def log_path() -> Path:
    return user_data_dir() / "assistant-actions.json"


def history() -> list[Done]:
    try:
        return [Done(**d) for d in json.loads(log_path().read_text())]
    except (OSError, ValueError, TypeError):
        return []


def execute(proposal: Proposal) -> Done:
    """Run an approved proposal and log it for undo."""
    undo_data = ACTIONS[proposal.action][0](proposal.params, dry=False) or {}
    done = Done(proposal.action, proposal.params, proposal.title,
                datetime.now().isoformat(timespec="seconds"), undo_data)
    items = [asdict(d) for d in history()][-49:] + [asdict(done)]
    log_path().write_text(json.dumps(items, indent=2))
    return done


def undo_last() -> Done | None:
    items = history()
    if not items:
        return None
    last = items.pop()
    ACTIONS[last.action][1](last.undo)
    log_path().write_text(json.dumps([asdict(d) for d in items], indent=2))
    return last
