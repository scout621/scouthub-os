"""Plain-English Diagnostics: startup, network, battery, memory, storage.

Every check returns Findings: what was found, why it matters, and one next
step. Parsing is separated from running commands so it can be tested.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .util import CommandError, human_size, run

OK, INFO, WARN, PROBLEM = "ok", "info", "warning", "problem"


@dataclass
class Finding:
    level: str          # ok | info | warning | problem
    title: str
    explanation: str = ""
    next_step: str = ""
    action: list[str] = field(default_factory=list)   # optional command for a button
    action_label: str = ""


# ------------------------------------------------------------- startup ---

KNOWN_SERVICES = {
    "NetworkManager-wait-online.service": (
        "Waits until the network is connected before startup finishes.",
        "Safe to turn off on most home PCs: startup finishes while Wi-Fi connects.",
        ["pkexec", "systemctl", "disable", "NetworkManager-wait-online.service"],
        "Turn off network wait"),
    "plymouth-quit-wait.service": (
        "Time the startup screen stayed visible, usually while waiting for other parts.",
        "Usually a symptom, not a cause. Look at the next items in the list.", [], ""),
    "systemd-udev-settle.service": (
        "Waits for all hardware to be detected. Mostly needed by old storage setups.",
        "Report it: SCOUTHUB images should not need it.", [], ""),
    "dnf-makecache.service": (
        "Refreshes the software catalog.", "Runs in the background later; no action needed.", [], ""),
    "fwupd-refresh.service": (
        "Checks for firmware updates.", "Runs in the background; no action needed.", [], ""),
    "rpm-ostreed-automatic.service": (
        "Checks for SCOUTHUB system updates.", "Runs in the background; no action needed.", [], ""),
    "lvm2-monitor.service": (
        "Monitors LVM disk volumes.", "Not used by SCOUTHUB's default layout; safe to ignore.", [], ""),
    "abrtd.service": ("Collects crash reports.", "No action needed.", [], ""),
}

DURATION_RE = re.compile(r"(?:(\d+)min\s*)?(?:(\d+(?:\.\d+)?)s)?(?:(\d+)ms)?$")


def parse_duration(text: str) -> float:
    """'1min 2.345s' -> 62.345 ; '345ms' -> 0.345 ; '12.4s' -> 12.4"""
    text = text.strip()
    if not text:
        return 0.0
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(min|ms|s|h)\b", text):
        v = float(num)
        total += {"h": 3600 * v, "min": 60 * v, "s": v, "ms": v / 1000}[unit]
    return total


def parse_analyze(text: str) -> dict[str, float]:
    """Parse `systemd-analyze` 'Startup finished in ...' into parts."""
    parts: dict[str, float] = {}
    m = re.search(r"Startup finished in (.+?)(?:\n|$)", text)
    if not m:
        return parts
    body = m.group(1)
    for chunk in body.split("+"):
        chunk = chunk.strip()
        pm = re.match(r"(.+?)\s*\((\w+)\)", chunk)
        if pm:
            parts[pm.group(2)] = parse_duration(pm.group(1))
    tm = re.search(r"=\s*(.+)$", body)
    if tm:
        parts["total"] = parse_duration(tm.group(1))
    return parts


def parse_blame(text: str) -> list[tuple[float, str]]:
    rows = []
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^((?:\d+(?:\.\d+)?\s*(?:h|min|ms|s)\s*)+)\s+(\S+)$", line)
        if m:
            rows.append((parse_duration(m.group(1)), m.group(2)))
    return sorted(rows, reverse=True)


def startup_findings(analyze: str, blame: str, autostart: list[str] | None = None) -> list[Finding]:
    parts = parse_analyze(analyze)
    findings: list[Finding] = []
    total = parts.get("total", 0.0)
    if total:
        level = OK if total < 30 else WARN if total < 60 else PROBLEM
        findings.append(Finding(level, f"Startup took {total:.0f} seconds",
                                "Under 30 seconds is good for a PC with an SSD; 60 or more is slow."))
    fw = parts.get("firmware", 0.0)
    if fw > 10:
        findings.append(Finding(WARN, f"The PC's firmware (BIOS/UEFI) takes {fw:.0f} seconds",
                                "This happens before SCOUTHUB starts, so only firmware settings can fix it.",
                                "In the BIOS/UEFI settings, turn on Fast Boot and remove unused boot devices."))
    for secs, unit in parse_blame(blame)[:5]:
        if secs < 2:
            continue
        what, step, action, label = KNOWN_SERVICES.get(
            unit, (f"The service {unit} is slow to start.",
                   "If it keeps appearing, save a health report and include it when asking for help.", [], ""))
        findings.append(Finding(WARN if secs >= 5 else INFO, f"{unit} took {secs:.1f} seconds",
                                what, step, action, label))
    if autostart:
        findings.append(Finding(INFO, f"{len(autostart)} apps start automatically when you log in",
                                ", ".join(sorted(autostart)[:8]),
                                "Remove ones you don't need in Settings, Autostart.",
                                ["systemsettings", "kcm_autostart"], "Open Autostart settings"))
    if not findings:
        findings.append(Finding(INFO, "Startup timing is not available",
                                "The system did not record startup times for this boot."))
    return findings


def autostart_apps() -> list[str]:
    names = []
    for folder in (Path.home() / ".config/autostart",):
        if folder.is_dir():
            for f in folder.glob("*.desktop"):
                text = f.read_text(errors="ignore")
                if "Hidden=true" in text:
                    continue
                m = re.search(r"^Name=(.+)$", text, re.M)
                names.append(m.group(1) if m else f.stem)
    return names


def check_startup() -> list[Finding]:
    try:
        analyze = run(["systemd-analyze"], timeout=20)
        blame = run(["systemd-analyze", "blame", "--no-pager"], timeout=20)
    except CommandError as exc:
        return [Finding(INFO, "Startup timing is not available", str(exc))]
    return startup_findings(analyze, blame, autostart_apps())


# ------------------------------------------------------------- network ---

@dataclass
class NetStep:
    name: str           # link | gateway | dns | internet
    ok: bool
    detail: str = ""


def diagnose_network(steps: list[NetStep]) -> list[Finding]:
    """Pure: turn step results into one verdict, naming where the fault is."""
    s = {step.name: step for step in steps}

    def failed(name):
        return name in s and not s[name].ok

    if failed("link"):
        return [Finding(PROBLEM, "This PC is not connected to any network",
                        "Wi-Fi may be off, the password may have changed, or the cable is unplugged. "
                        + s["link"].detail,
                        "Click the network icon in the top bar and choose your network.",
                        ["systemsettings", "kcm_networkmanagement"], "Open network settings")]
    if failed("gateway"):
        return [Finding(PROBLEM, "Connected, but the router is not answering",
                        "The problem is between this PC and the router, or the router itself. "
                        + s["gateway"].detail,
                        "Restart the router (unplug for 30 seconds). If other devices also fail, contact your provider.")]
    if failed("internet") and failed("dns"):
        return [Finding(PROBLEM, "The router works, but the internet does not",
                        "This PC reaches your router, but nothing beyond it. The fault is most likely "
                        "with the router's internet connection or your provider.",
                        "Check the router's internet light, restart it, or check your provider's status page.")]
    if failed("dns"):
        return [Finding(PROBLEM, "The internet works, but website names are not found (DNS)",
                        "This PC can reach the internet by number but can't turn names like "
                        "example.com into addresses. " + s["dns"].detail,
                        "Restart the router. If it continues, set a public DNS server in network settings.",
                        ["systemsettings", "kcm_networkmanagement"], "Open network settings")]
    if failed("internet"):
        return [Finding(PROBLEM, "Website names work, but connections are blocked",
                        "Names resolve, but this PC can't open connections. A firewall, captive portal "
                        "(hotel or train Wi-Fi sign-in page) or VPN may be blocking traffic.",
                        "Open a web browser to see if a sign-in page appears.")]
    return [Finding(OK, "Network is working", " · ".join(f"{st.name}: {st.detail}" for st in steps if st.detail))]


def default_gateway(text: str | None = None) -> str | None:
    if text is None:
        try:
            text = run(["ip", "route", "show", "default"])
        except CommandError:
            return None
    m = re.search(r"default via (\S+)", text)
    return m.group(1) if m else None


def active_connections(text: str | None = None) -> list[str]:
    if text is None:
        try:
            text = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"])
        except CommandError:
            return []
    out = []
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[2] == "connected" and parts[1] not in ("loopback", "bridge", "tun"):
            name = parts[3] if len(parts) > 3 else parts[0]
            out.append(f"{name} ({parts[1]})")
    return out


def _tcp(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_network() -> list[Finding]:
    """Runs 4 tests. Contacts: your router, 1.1.1.1:443, and resolves fedoraproject.org."""
    steps: list[NetStep] = []
    conns = active_connections()
    steps.append(NetStep("link", bool(conns), ", ".join(conns) if conns else "no active connection"))
    if conns:
        gw = default_gateway()
        if gw:
            ok = subprocess.run(["ping", "-c", "1", "-W", "2", gw], capture_output=True).returncode == 0 \
                if shutil.which("ping") else True
            steps.append(NetStep("gateway", ok, f"router {gw}"))
        else:
            steps.append(NetStep("gateway", False, "no router address"))
        t0 = time.monotonic()
        try:
            socket.getaddrinfo("fedoraproject.org", 443)
            steps.append(NetStep("dns", True, f"names resolve in {1000 * (time.monotonic() - t0):.0f} ms"))
        except OSError as exc:
            steps.append(NetStep("dns", False, str(exc)))
        steps.append(NetStep("internet", _tcp("1.1.1.1", 443), "test connection to 1.1.1.1"))
    return diagnose_network(steps)


# ------------------------------------------------------------- battery ---

def battery_findings(base: Path = Path("/sys/class/power_supply")) -> list[Finding]:
    findings = []
    if not base.is_dir():
        return findings
    for bat in sorted(base.glob("BAT*")):
        def read(name):
            try:
                return (bat / name).read_text().strip()
            except OSError:
                return ""
        full = read("energy_full") or read("charge_full")
        design = read("energy_full_design") or read("charge_full_design")
        cycles = read("cycle_count")
        status = read("status")
        cap = read("capacity")
        if full and design and int(design) > 0:
            health = 100 * int(full) / int(design)
            level = OK if health >= 80 else WARN if health >= 60 else PROBLEM
            expl = (f"The battery now holds {health:.0f}% of the charge it held when new"
                    + (f", after {cycles} charge cycles." if cycles and cycles != "0" else "."))
            step = ("No action needed." if level == OK else
                    "Expect shorter battery life. Limiting charging to 80% (if your PC supports it) slows further wear."
                    if level == WARN else "Consider replacing the battery; it may also shut down unexpectedly.")
            findings.append(Finding(level, f"Battery health: {health:.0f}%", expl, step))
        if cap:
            findings.append(Finding(INFO, f"Battery is at {cap}% ({status.lower() or 'unknown'})"))
    return findings


# -------------------------------------------------------------- memory ---

def parse_meminfo(text: str) -> dict[str, int]:
    out = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            out[m.group(1)] = int(m.group(2)) * 1024
    return out


def memory_findings(meminfo: str, pressure: str = "") -> list[Finding]:
    mem = parse_meminfo(meminfo)
    total, avail = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
    if not total:
        return []
    used_pct = 100 * (total - avail) / total
    findings = [Finding(OK if used_pct < 80 else WARN if used_pct < 92 else PROBLEM,
                        f"Memory in use: {used_pct:.0f}% of {human_size(total)}",
                        f"{human_size(avail)} available for new apps.")]
    m = re.search(r"some avg10=(\d+(?:\.\d+)?)", pressure)
    if m and float(m.group(1)) > 10:
        findings.append(Finding(WARN, "Apps are competing for memory",
                                f"For {float(m.group(1)):.0f}% of the last 10 seconds, programs waited for memory.",
                                "Close large browser windows or apps you aren't using, or set limits in Apps."))
    if total < 6 * 1024 ** 3:
        findings.append(Finding(INFO, "This PC has less than 6 GB of memory",
                                "SCOUTHUB works, but the Assistant will use its smallest model and fewer apps fit at once."))
    return findings


def check_memory() -> list[Finding]:
    try:
        meminfo = Path("/proc/meminfo").read_text()
    except OSError:
        return []
    try:
        pressure = Path("/proc/pressure/memory").read_text()
    except OSError:
        pressure = ""
    return memory_findings(meminfo, pressure)


# ------------------------------------------------------------- storage ---

def storage_findings(total: int, free: int, snapshots: int = 0) -> list[Finding]:
    pct_free = 100 * free / total if total else 100
    level = OK if pct_free > 15 else WARN if pct_free > 5 else PROBLEM
    f = [Finding(level, f"{human_size(free)} free of {human_size(total)} ({pct_free:.0f}%)",
                 "Below 10% free, updates and Rewind may stop working." if level != OK else "",
                 "Open Tools, Free up space, to see what can be removed safely." if level != OK else "")]
    if snapshots:
        f.append(Finding(INFO, f"Rewind keeps {snapshots} points in time",
                         "Snapshots only store what changed, so they usually use little space."))
    return f


def check_storage() -> list[Finding]:
    from . import rewind
    target = rewind.SOURCE if rewind.SOURCE.exists() else Path.home()
    usage = shutil.disk_usage(target)
    return storage_findings(usage.total, usage.free, len(rewind.list_snapshots()))


# -------------------------------------------------------- drive health ---

def parse_udisks_dump(text: str) -> list[dict]:
    """Drives and their SMART values from `udisksctl dump` (readable without admin rights)."""
    drives: list[dict] = []
    cur: dict | None = None
    section = ""
    for line in text.splitlines():
        if re.match(r"^/org/freedesktop/UDisks2/drives/\S+:$", line):
            cur = {"id": line.rstrip(":").rsplit("/", 1)[-1]}
            drives.append(cur)
            section = ""
            continue
        if re.match(r"^/org/freedesktop/UDisks2/", line):
            cur = None
            continue
        if cur is None:
            continue
        m = re.match(r"^  (org\.freedesktop\.UDisks2\.[\w.]+):$", line)
        if m:
            section = m.group(1).rsplit(".", 1)[-1] if "Drive" in m.group(1) or "NVMe" in m.group(1) else ""
            continue
        m = re.match(r"^    (\w+):\s*(.*)$", line)
        if m and section:
            cur[f"{section}.{m.group(1)}"] = m.group(2).strip()
    return drives


def drive_findings(text: str) -> list[Finding]:
    out = []
    for d in parse_udisks_dump(text):
        name = " ".join(filter(None, [d.get("Drive.Vendor", ""), d.get("Drive.Model", "")])) or d["id"]
        if d.get("Drive.Removable") == "true" and d.get("Drive.MediaRemovable") == "true":
            continue
        failing = d.get("Ata.SmartFailing") == "true"
        warn = d.get("Controller.SmartCriticalWarning", "[]") not in ("", "[]")
        bad = int(d.get("Ata.SmartNumBadSectors", "0") or 0)
        temp_k = d.get("Ata.SmartTemperature") or d.get("Controller.SmartTemperature") or ""
        try:
            temp = float(temp_k) - 273.15 if float(temp_k) > 200 else float(temp_k)
        except ValueError:
            temp = None
        hours = None
        if d.get("Ata.SmartPowerOnSeconds", "").isdigit():
            hours = int(d["Ata.SmartPowerOnSeconds"]) // 3600
        elif d.get("Controller.SmartPowerOnHours", "").isdigit():
            hours = int(d["Controller.SmartPowerOnHours"])
        detail = ", ".join(filter(None, [f"{temp:.0f} °C" if temp else "",
                                         f"used for {hours:,} hours" if hours else ""]))
        if failing or warn:
            out.append(Finding(PROBLEM, f"{name} reports it may fail soon",
                               "The drive's own health check (SMART) reports a problem. " + detail,
                               "Copy important files to another drive now, then plan to replace this one."))
        elif bad > 0:
            out.append(Finding(WARN, f"{name} has {bad} damaged areas",
                               "A few bad sectors can be normal on old hard drives, but a rising number "
                               "means the drive is wearing out. " + detail,
                               "Make sure your backups are up to date and check again next month."))
        elif "Ata.SmartEnabled" in d or "Controller.SmartTemperature" in d:
            out.append(Finding(OK, f"{name} is healthy", detail))
    return out or [Finding(INFO, "No drive health information",
                           "This drive doesn't report health data, or it's connected through a USB adapter "
                           "that hides it.")]


def check_drives() -> list[Finding]:
    try:
        return drive_findings(run(["udisksctl", "dump"], timeout=20))
    except CommandError as exc:
        return [Finding(INFO, "Drive health is not available", str(exc))]


# ------------------------------------------------------------------ heat ---

def heat_findings(base: Path = Path("/sys/class/hwmon")) -> list[Finding]:
    temps: list[tuple[float, str]] = []
    fans: list[int] = []
    for mon in sorted(base.glob("hwmon*")):
        try:
            chip = (mon / "name").read_text().strip()
        except OSError:
            chip = mon.name
        for t in mon.glob("temp*_input"):
            try:
                temps.append((int(t.read_text()) / 1000, chip))
            except (OSError, ValueError):
                pass
        for f in mon.glob("fan*_input"):
            try:
                fans.append(int(f.read_text()))
            except (OSError, ValueError):
                pass
    cpu = [t for t in temps if t[1] in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")]
    pool = cpu or temps
    if not pool:
        return [Finding(INFO, "No temperature sensors found")]
    hottest, chip = max(pool)
    fan_text = f" Fan speed: {max(fans)} RPM." if fans else ""
    if hottest >= 90:
        return [Finding(PROBLEM, f"Processor is very hot: {hottest:.0f} °C",
                        "Above 90 °C the PC slows itself down to cool off and may switch off." + fan_text,
                        "Close heavy apps, keep air vents clear, use it on a hard surface, and have the "
                        "fan and vents cleaned if this keeps happening.",
                        ["scouthub", "home", "--page", "apps"], "See what's using the processor")]
    if hottest >= 80:
        return [Finding(WARN, f"Processor is warm: {hottest:.0f} °C",
                        "Warm under load is normal; warm when idle means something is busy or vents are blocked."
                        + fan_text,
                        "Check which apps are busy, set a processor limit for them, and keep vents clear.",
                        ["scouthub", "home", "--page", "apps"], "Open app limits")]
    return [Finding(OK, f"Temperature is normal: {hottest:.0f} °C", fan_text.strip())]


# -------------------------------------------------------- health report ---

def scrub(text: str, user: str | None = None, host: str | None = None) -> str:
    """Remove private details before a report leaves the PC."""
    user = user or os.environ.get("USER", "")
    host = host or platform.node()
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", text)
    if user:
        text = re.sub(rf"\b{re.escape(user)}\b", "<user>", text)
    if host:
        text = re.sub(rf"\b{re.escape(host)}\b", "<pc-name>", text)
    text = re.sub(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b", "<hardware-address>", text)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<ip-address>", text)
    text = re.sub(r"(SSID|ssid|network)\s*[:=]\s*\S+", r"\1: <network-name>", text)
    return text


def health_report(sections: dict[str, list[Finding]], include_private: bool = False) -> str:
    lines = [f"SCOUTHUB OS health report · {datetime.now():%Y-%m-%d %H:%M}",
             f"System: {platform.system()} {platform.release()} · {platform.machine()}", ""]
    for name, findings in sections.items():
        lines.append(f"== {name} ==")
        for f in findings:
            lines.append(f"[{f.level.upper()}] {f.title}")
            if f.explanation:
                lines.append(f"    {f.explanation}")
            if f.next_step:
                lines.append(f"    Next step: {f.next_step}")
        lines.append("")
    text = "\n".join(lines)
    return text if include_private else scrub(text)


def all_checks() -> dict[str, list[Finding]]:
    return {"Startup": check_startup(), "Network": check_network(),
            "Memory": check_memory(), "Storage": check_storage(),
            "Battery": battery_findings() or [Finding(INFO, "No battery found")],
            "Drives": check_drives(), "Heat": heat_findings()}
