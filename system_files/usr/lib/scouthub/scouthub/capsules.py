"""Project Capsules and Workspace Transfer.

A capsule remembers a project's files, folders, web pages and apps, and
reopens them together. A capsule can be exported to a single .scouthub file
(a zip with the files and a manifest) and imported on another PC, with a
report of anything that could not come along.

Window positions are not restored yet: KDE does not let other programs place
windows on Wayland without a KWin script (planned).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .util import CommandError, run, user_data_dir

MAX_EXPORT_BYTES = 4 * 1024 ** 3


@dataclass
class Capsule:
    name: str
    files: list[str] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    apps: list[str] = field(default_factory=list)      # Flatpak app ids or .desktop ids
    notes: str = ""
    created: str = ""


@dataclass
class TransferReport:
    copied: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)   # (item, reason)
    missing_apps: list[str] = field(default_factory=list)


def capsules_dir() -> Path:
    p = user_data_dir() / "capsules"
    p.mkdir(exist_ok=True)
    return p


def slug(name: str) -> str:
    return re.sub(r"[^\w\- ]+", "", name).strip().replace(" ", "-")[:60] or "capsule"


def save(c: Capsule) -> Path:
    c.created = c.created or datetime.now().isoformat(timespec="seconds")
    path = capsules_dir() / f"{slug(c.name)}.json"
    path.write_text(json.dumps(asdict(c), indent=2))
    return path


def load_all() -> list[Capsule]:
    out = []
    for f in sorted(capsules_dir().glob("*.json")):
        try:
            out.append(Capsule(**json.loads(f.read_text())))
        except (ValueError, TypeError):
            continue
    return out


def delete(name: str) -> None:
    p = capsules_dir() / f"{slug(name)}.json"
    if p.exists():
        p.unlink()


def recent_files(xbel: Path | None = None, hours: int = 3, now: datetime | None = None) -> list[str]:
    """Files used recently, from the desktop's recently-used list."""
    xbel = xbel or Path.home() / ".local/share/recently-used.xbel"
    now = now or datetime.now()
    try:
        root = ET.parse(xbel).getroot()
    except (OSError, ET.ParseError):
        return []
    items = []
    for bm in root.iter("bookmark"):
        href = bm.get("href", "")
        stamp = bm.get("modified") or bm.get("visited") or ""
        if not href.startswith("file://"):
            continue
        try:
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
        except ValueError:
            continue
        if now - when <= timedelta(hours=hours):
            items.append((when, urllib.parse.unquote(href[len("file://"):])))
    items.sort(reverse=True)
    seen, out = set(), []
    for _w, p in items:
        if p not in seen and Path(p).exists():
            seen.add(p)
            out.append(p)
    return out


def open_capsule(c: Capsule, launcher=subprocess.Popen) -> list[str]:
    """Open everything in the capsule. Returns problems, if any."""
    problems = []
    for p in c.files + c.folders:
        if Path(p).exists():
            launcher(["xdg-open", p])
        else:
            problems.append(f"Not found: {p}")
    for u in c.urls:
        launcher(["xdg-open", u])
    for app in c.apps:
        if shutil.which("flatpak") and "." in app and not app.endswith(".desktop"):
            launcher(["flatpak", "run", app])
        else:
            launcher(["gtk-launch", app])
    return problems


def export_capsule(c: Capsule, dest: Path) -> TransferReport:
    report = TransferReport()
    total = 0
    manifest = asdict(c)
    manifest["files"], manifest["folders"] = [], []
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for i, p in enumerate(c.files):
            src = Path(p)
            if not src.is_file():
                report.skipped.append((p, "file no longer exists"))
                continue
            total += src.stat().st_size
            if total > MAX_EXPORT_BYTES:
                report.skipped.append((p, "capsule is larger than 4 GB; copy this file separately"))
                continue
            arc = f"files/{i}-{src.name}"
            z.write(src, arc)
            manifest["files"].append(arc)
            report.copied.append(p)
        for j, folder in enumerate(c.folders):
            base = Path(folder)
            if not base.is_dir():
                report.skipped.append((folder, "folder no longer exists"))
                continue
            for f in base.rglob("*"):
                if f.is_file():
                    total += f.stat().st_size
                    if total > MAX_EXPORT_BYTES:
                        report.skipped.append((str(f), "capsule is larger than 4 GB"))
                        continue
                    z.write(f, f"folders/{j}-{base.name}/{f.relative_to(base)}")
            manifest["folders"].append(f"folders/{j}-{base.name}")
            report.copied.append(folder)
        for app in c.apps:
            if not ("." in app and not app.endswith(".desktop")):
                report.skipped.append((app, "not a Flatpak app: install it manually on the other PC"))
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
    return report


def import_capsule(src: Path, target_root: Path | None = None, checker=None) -> tuple[Capsule, TransferReport]:
    target_root = target_root or Path.home() / "Capsules"
    report = TransferReport()
    with zipfile.ZipFile(src) as z:
        manifest = json.loads(z.read("manifest.json"))
        cap = Capsule(**manifest)
        dest = target_root / slug(cap.name)
        dest.mkdir(parents=True, exist_ok=True)
        files, folders = [], []
        for member in z.namelist():
            if member == "manifest.json" or member.endswith("/"):
                continue
            target = (dest / member).resolve()
            if not str(target).startswith(str(dest.resolve()) + "/"):
                report.skipped.append((member, "unsafe path in capsule, not extracted"))
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as fin, open(target, "wb") as fout:
                shutil.copyfileobj(fin, fout)
            report.copied.append(str(target))
        for arc in cap.files:
            files.append(str(dest / arc))
        for arc in cap.folders:
            folders.append(str(dest / arc))
        cap.files, cap.folders = files, folders
    checker = checker or _flatpak_installed
    report.missing_apps = [a for a in cap.apps if "." in a and not a.endswith(".desktop") and not checker(a)]
    save(cap)
    return cap, report


def _flatpak_installed(app_id: str) -> bool:
    try:
        run(["flatpak", "info", app_id])
        return True
    except CommandError:
        return False
