"""Install Receipts (prototype, Flatpak apps): what an app added and can access."""
from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field

from .util import CommandError, run


@dataclass
class Receipt:
    app_id: str
    name: str = ""
    version: str = ""
    installed_size: str = ""
    runtime: str = ""
    origin: str = ""
    installation: str = ""
    access: list[tuple[str, str]] = field(default_factory=list)  # (level, plain words)

    @property
    def remove_cmd(self) -> list[str]:
        return ["flatpak", "uninstall", "-y", self.app_id]

    @property
    def remove_with_data_cmd(self) -> list[str]:
        return ["flatpak", "uninstall", "-y", "--delete-data", self.app_id]


FILESYSTEM_WORDS = {
    "host": ("high", "Can read and change almost all files on this PC"),
    "host-os": ("high", "Can read system programs and libraries"),
    "host-etc": ("medium", "Can read system settings files"),
    "home": ("high", "Can read and change every file in your home folder"),
    "xdg-documents": ("medium", "Can use your Documents folder"),
    "xdg-download": ("medium", "Can use your Downloads folder"),
    "xdg-music": ("low", "Can use your Music folder"),
    "xdg-pictures": ("medium", "Can use your Pictures folder"),
    "xdg-videos": ("low", "Can use your Videos folder"),
    "xdg-desktop": ("medium", "Can use your Desktop folder"),
    "xdg-run/pipewire-0": ("low", "Can use the audio and video system"),
}

SOCKET_WORDS = {
    "x11": ("medium", "Uses the older X11 display system, which lets apps see other windows"),
    "fallback-x11": ("low", "Can use X11 if Wayland is not available"),
    "wayland": ("low", "Shows windows with Wayland (isolated from other apps)"),
    "pulseaudio": ("low", "Can play sound and use the microphone"),
    "system-bus": ("high", "Can talk to all system services"),
    "session-bus": ("medium", "Can talk to all your other apps' background services"),
    "ssh-auth": ("high", "Can use your SSH keys"),
    "pcsc": ("medium", "Can use smart card readers"),
    "cups": ("low", "Can print"),
    "gpg-agent": ("high", "Can use your encryption keys"),
}

DEVICE_WORDS = {
    "all": ("high", "Can use all devices, including camera, microphone, USB and game controllers"),
    "dri": ("low", "Can use the graphics card for faster drawing"),
    "kvm": ("medium", "Can run virtual machines"),
    "shm": ("low", "Can share memory with other programs"),
    "input": ("medium", "Can read input devices such as game controllers"),
}

SHARED_WORDS = {
    "network": ("medium", "Can use the internet and your local network"),
    "ipc": ("low", "Can share memory with other apps (needed by X11)"),
}

LEVEL_ORDER = {"high": 0, "medium": 1, "low": 2}


def _items(value: str) -> list[str]:
    return [v.strip() for v in value.split(";") if v.strip()]


def translate_permissions(text: str) -> list[tuple[str, str]]:
    """Turn `flatpak info --show-permissions` output into plain sentences."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        parser.read_string(text)
    except configparser.Error:
        return []
    out: list[tuple[str, str]] = []
    ctx = parser["Context"] if parser.has_section("Context") else {}
    for item in _items(ctx.get("shared", "")):
        if item in SHARED_WORDS:
            out.append(SHARED_WORDS[item])
    for item in _items(ctx.get("sockets", "")):
        if item in SOCKET_WORDS:
            out.append(SOCKET_WORDS[item])
    for item in _items(ctx.get("devices", "")):
        if item in DEVICE_WORDS:
            out.append(DEVICE_WORDS[item])
    for item in _items(ctx.get("filesystems", "")):
        base, _, mode = item.partition(":")
        if base.startswith("!"):
            continue
        ro = mode == "ro"
        if base in FILESYSTEM_WORDS:
            level, words = FILESYSTEM_WORDS[base]
        elif base.startswith(("~/", "xdg-config", "xdg-data", "xdg-cache")):
            level, words = "medium", f"Can use the folder {base}"
        elif base.startswith("/"):
            level, words = "medium", f"Can use the system folder {base}"
        else:
            level, words = "low", f"Can use {base}"
        if ro:
            words = words.replace("read and change", "read").replace("Can use", "Can read") + " (read-only)"
            level = "low" if level == "medium" else level
        out.append((level, words))
    talk = []
    if parser.has_section("Session Bus Policy"):
        talk = [k for k, v in parser["Session Bus Policy"].items() if v in ("talk", "own")]
    if any("org.freedesktop.Flatpak" == k for k in talk):
        out.append(("high", "Can run programs outside its sandbox"))
    if any(k.startswith("org.freedesktop.secrets") for k in talk):
        out.append(("medium", "Can use your saved passwords keyring"))
    if not out:
        out.append(("low", "No special access: it stays inside its sandbox"))
    # unique, most serious first
    seen, unique = set(), []
    for level, words in sorted(out, key=lambda x: LEVEL_ORDER[x[0]]):
        if words not in seen:
            seen.add(words)
            unique.append((level, words))
    return unique


def parse_info(text: str) -> dict[str, str]:
    info = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z][A-Za-z -]+):\s*(.*)$", line)
        if m:
            info[m.group(1).strip().lower()] = m.group(2).strip()
    # The first non-empty line is "Name - summary"
    first = next((l.strip() for l in text.splitlines() if l.strip()), "")
    if first and ":" not in first:
        info.setdefault("title", first.split(" - ")[0])
    return info


def receipt_for(app_id: str) -> Receipt:
    info = parse_info(run(["flatpak", "info", app_id]))
    try:
        perms = run(["flatpak", "info", "--show-permissions", app_id])
    except CommandError:
        perms = ""
    return Receipt(
        app_id=app_id,
        name=info.get("title", app_id),
        version=info.get("version", ""),
        installed_size=info.get("installed", info.get("installed size", "")),
        runtime=info.get("runtime", ""),
        origin=info.get("origin", ""),
        installation=info.get("installation", ""),
        access=translate_permissions(perms),
    )


def installed_apps() -> list[tuple[str, str]]:
    """[(app_id, name)] of installed Flatpak apps."""
    try:
        out = run(["flatpak", "list", "--app", "--columns=application,name"])
    except CommandError:
        return []
    apps = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split("\t")]
        if parts and "." in parts[0]:
            apps.append((parts[0], parts[1] if len(parts) > 1 else parts[0]))
    return sorted(apps, key=lambda a: a[1].lower())
