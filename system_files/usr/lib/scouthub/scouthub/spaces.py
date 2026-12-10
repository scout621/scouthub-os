"""Work/Personal Barriers: separate spaces for one person.

Each space is its own account on the PC, so files, app data, browser sign-ins,
email accounts and notifications are fully separate (the same isolation that
keeps two people's accounts apart). A shared folder, ~/Shared, is the only
place both spaces can exchange files. Switching takes a few seconds and both
spaces keep running.
"""
from __future__ import annotations

import os
import pwd
import re
import subprocess
from dataclasses import dataclass

from .util import CommandError, run

HELPER = "/usr/libexec/scouthub/space-helper"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")


@dataclass
class Space:
    username: str
    label: str
    current: bool


def suggested_username(me: str, label: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", f"{me}-{label}".lower()).strip("-")
    return base[:31] if NAME_RE.match(base[:31]) else "space-" + re.sub(r"[^a-z0-9]", "", label.lower())[:20]


def list_spaces(entries=None, me: str | None = None) -> list[Space]:
    """Accounts on this PC that people log in to."""
    entries = entries if entries is not None else pwd.getpwall()
    me = me or pwd.getpwuid(os.getuid()).pw_name
    out = []
    for e in entries:
        if 1000 <= e.pw_uid < 60000 and not e.pw_shell.endswith(("nologin", "false")):
            label = (e.pw_gecos.split(",")[0] or e.pw_name)
            out.append(Space(e.pw_name, label, e.pw_name == me))
    return sorted(out, key=lambda s: (not s.current, s.label.lower()))


def create_space(label: str, username: str, password: str) -> None:
    """Create the account (asks for the admin password through the system dialog)."""
    if not NAME_RE.match(username):
        raise ValueError("Use 2-31 lowercase letters, numbers or dashes, starting with a letter.")
    if len(password) < 8:
        raise ValueError("Use a password of at least 8 characters.")
    proc = subprocess.run(["pkexec", HELPER, "create", username, label], input=password + "\n",
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise CommandError((proc.stderr or proc.stdout).strip() or "Couldn't create the space")


def switch() -> None:
    """Show the login screen so another space can be chosen; this one keeps running."""
    try:
        run(["busctl", "--system", "call", "org.freedesktop.DisplayManager",
             "/org/freedesktop/DisplayManager/Seat0", "org.freedesktop.DisplayManager.Seat",
             "SwitchToGreeter"], timeout=10)
    except CommandError:
        run(["loginctl", "lock-session"], timeout=10)
