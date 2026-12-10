"""Small helpers shared by the SCOUTHUB modules."""
from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path


class CommandError(RuntimeError):
    """A system command failed or is not installed."""


def run(cmd: list[str], timeout: int = 30, check: bool = True) -> str:
    """Run a command and return its standard output as text."""
    if not shutil.which(cmd[0]):
        raise CommandError(f"{cmd[0]} is not installed")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise CommandError(f"{cmd[0]} took longer than {timeout} seconds") from exc
    if check and proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        raise CommandError(msg[-1] if msg else f"{cmd[0]} failed ({proc.returncode})")
    return proc.stdout


def human_size(num: float) -> str:
    """1536 -> '1.5 KB'."""
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024 or unit == "TB":
            if unit == "bytes":
                return f"{int(num)} bytes"
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


def human_ago(when: datetime, now: datetime | None = None) -> str:
    """A short, friendly age such as '5 minutes ago' or 'yesterday'."""
    now = now or datetime.now()
    delta = now - when
    secs = int(delta.total_seconds())
    if secs < 0:
        return "just now"
    if secs < 60:
        return "just now"
    if secs < 3600:
        m = secs // 60
        return f"{m} minute{'s' if m != 1 else ''} ago"
    if secs < 86400:
        h = secs // 3600
        return f"{h} hour{'s' if h != 1 else ''} ago"
    if delta < timedelta(days=2):
        return "yesterday"
    if delta < timedelta(days=30):
        return f"{delta.days} days ago"
    return when.strftime("%-d %b %Y")


def user_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    path = Path(base) / "scouthub"
    path.mkdir(parents=True, exist_ok=True)
    return path


def user_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    path = Path(base) / "scouthub"
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_file(name: str) -> Path:
    """Path of a file shipped in scouthub/data."""
    return Path(__file__).resolve().parent / "data" / name
