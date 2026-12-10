"""Focus mode: hold back notifications for a set time (Do Not Disturb).

A small background process asks the desktop's notification server to inhibit
notifications and keeps that request open until the time runs out or the user
ends focus. Which apps may still interrupt is set per app in KDE's
Notification settings ("Show in Do Not Disturb mode").
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path


def state_file() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(base) / "scouthub-focus.json"


def status() -> datetime | None:
    """When focus ends, or None if it's off."""
    try:
        data = json.loads(state_file().read_text())
        os.kill(int(data["pid"]), 0)
        return datetime.fromisoformat(data["until"])
    except (OSError, ValueError, KeyError):
        return None


def start(minutes: int) -> None:
    stop()
    subprocess.Popen([sys.executable, "-m", "scouthub.focus", str(int(minutes))],
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent)})


def stop() -> bool:
    try:
        data = json.loads(state_file().read_text())
        os.kill(int(data["pid"]), signal.SIGTERM)
        return True
    except (OSError, ValueError, KeyError):
        return False
    finally:
        try:
            state_file().unlink()
        except OSError:
            pass


def _hold(minutes: int) -> None:
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    args = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications")
    reply = bus.call_sync(*args, "Inhibit",
                          GLib.Variant("(ssa{sv})", ("org.scouthub.Home", "Focus mode", {})),
                          GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, -1, None)
    cookie = reply.unpack()[0]
    until = datetime.now() + timedelta(minutes=minutes)
    state_file().write_text(json.dumps({"pid": os.getpid(), "until": until.isoformat()}))
    loop = GLib.MainLoop()

    def finish(*_a):
        try:
            bus.call_sync(*args, "UnInhibit", GLib.Variant("(u)", (cookie,)),
                          None, Gio.DBusCallFlags.NONE, -1, None)
        except GLib.Error:
            pass
        loop.quit()
        return False

    GLib.timeout_add_seconds(minutes * 60, finish)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, finish)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, finish)
    loop.run()
    try:
        state_file().unlink()
    except OSError:
        pass
    subprocess.run(["notify-send", "-a", "SCOUTHUB", "Focus ended",
                    "Notifications are back on."], check=False)


if __name__ == "__main__":
    _hold(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
