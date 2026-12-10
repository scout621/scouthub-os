"""Resource Controls: see what each open app uses and set limits or priority.

KDE starts every app in its own systemd unit (app-<name>-<id>.scope), so
memory and processor limits can be applied to a running app with
`systemctl --user set-property --runtime`, and they end when the app closes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .util import CommandError, human_size, run

PRIORITY = {"low": 20, "normal": 100, "high": 400}


@dataclass
class AppUsage:
    unit: str
    name: str
    memory: int          # bytes, -1 unknown
    cpu_ns: int
    memory_max: str = ""
    cpu_quota: str = ""
    weight: str = ""

    @property
    def memory_text(self) -> str:
        return human_size(self.memory) if self.memory >= 0 else "unknown"


def friendly_name(unit: str) -> str:
    """'app-flatpak-org.mozilla.firefox-12345.scope' -> 'firefox'."""
    name = re.sub(r"\.(scope|service)$", "", unit)
    name = re.sub(r"^app-(flatpak-)?", "", name)
    name = re.sub(r"[-@][0-9a-f]{4,}$", "", name)
    name = re.sub(r"-\d+$", "", name)
    name = name.split("\\x2d")[0]
    if "." in name:
        name = name.split(".")[-1]
    return name.replace("_", " ")


def parse_units(text: str) -> list[str]:
    units = []
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0].startswith("app-") and parts[0].endswith((".scope", ".service")):
            units.append(parts[0])
    return units


def parse_show(text: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def _int(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def list_apps() -> list[AppUsage]:
    try:
        units = parse_units(run(["systemctl", "--user", "list-units", "--type=scope,service",
                                 "--state=running", "--no-legend", "--plain"]))
    except CommandError:
        return []
    apps = []
    for unit in units:
        try:
            props = parse_show(run(["systemctl", "--user", "show", unit, "-p", "MemoryCurrent",
                                    "-p", "CPUUsageNSec", "-p", "MemoryMax", "-p", "CPUQuotaPerSecUSec",
                                    "-p", "CPUWeight"]))
        except CommandError:
            continue
        mem = _int(props.get("MemoryCurrent", ""))
        if mem > 2 ** 62:  # systemd's "unknown"
            mem = -1
        apps.append(AppUsage(unit, friendly_name(unit), mem, max(0, _int(props.get("CPUUsageNSec", ""))),
                             props.get("MemoryMax", ""), props.get("CPUQuotaPerSecUSec", ""),
                             props.get("CPUWeight", "")))
    return sorted(apps, key=lambda a: a.memory, reverse=True)


def limit_args(memory_mb: int | None = None, cpu_percent: int | None = None,
               priority: str | None = None) -> list[str]:
    args = []
    if memory_mb is not None:
        args.append(f"MemoryHigh={int(memory_mb * 0.9)}M")
        args.append(f"MemoryMax={int(memory_mb)}M")
    if cpu_percent is not None:
        args.append(f"CPUQuota={int(cpu_percent)}%")
    if priority is not None:
        args.append(f"CPUWeight={PRIORITY[priority]}")
    return args


def set_limits(unit: str, memory_mb: int | None = None, cpu_percent: int | None = None,
               priority: str | None = None) -> None:
    args = limit_args(memory_mb, cpu_percent, priority)
    if args:
        run(["systemctl", "--user", "set-property", "--runtime", unit, *args])


def clear_limits(unit: str) -> None:
    run(["systemctl", "--user", "set-property", "--runtime", unit,
         "MemoryHigh=infinity", "MemoryMax=infinity", "CPUQuota=", "CPUWeight=100"])
