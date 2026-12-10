#!/usr/bin/env python3
"""Switch Check: rate a Windows PC's programs for moving to SCOUTHUB OS.

Input: the JSON written by windows/SwitchCheck.ps1 on the old PC.
Output: each program sorted into a compatibility tier with a next step.

This file uses only the Python standard library, so it also runs on Windows:
    python switchcheck.py SwitchCheck-report.json
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

TIERS = {
    "native": ("Works on SCOUTHUB", "Install it from the Software app."),
    "web": ("Works as a web app", "Use it in the browser, or install it as a web app."),
    "replace": ("Use a SCOUTHUB alternative", ""),
    "wine": ("May work with the Windows compatibility layer", "Test it with Bottles before relying on it."),
    "vm": ("Needs a Windows virtual machine", "Keep a Windows VM for this program, or find an alternative."),
    "blocked": ("Won't work", "The publisher blocks Linux (usually anti-cheat)."),
    "not-needed": ("Not needed on SCOUTHUB", "SCOUTHUB covers this itself."),
    "unknown": ("Not in the database yet", "Check ProtonDB or the WineHQ AppDB, or test it with Safe Open and Bottles."),
}
ORDER = list(TIERS)
SYSTEM_RE = re.compile(
    r"(microsoft visual c\+\+|\.net (framework|runtime)|windows sdk|update for|hotfix|kb\d{6,}|"
    r"redistributable|driver|chipset|realtek|intel\(r\)|amd software|nvidia (physx|graphics|hd audio)|"
    r"directx|vulkan run ?time|webview2|edge update|microsoft update health|windows pc health|"
    r"bonjour|java auto updater)", re.I)


@dataclass
class Rated:
    name: str
    version: str
    tier: str
    product: str
    advice: str


def load_db(path: Path | None = None) -> list[dict]:
    path = path or Path(__file__).resolve().parent / "data" / "compat.json"
    entries = json.loads(path.read_text(encoding="utf-8"))
    for e in entries:
        e["_re"] = re.compile(e["match"], re.I)
    return entries


def rate(programs: list[dict], db: list[dict]) -> list[Rated]:
    out: list[Rated] = []
    seen: set[str] = set()
    for prog in programs:
        name = (prog.get("DisplayName") or prog.get("name") or "").strip()
        if not name:
            continue
        version = str(prog.get("DisplayVersion") or prog.get("version") or "")
        entry = next((e for e in db if e["_re"].search(name)), None)
        if entry:
            key = entry["product"]
            tier = entry["tier"]
            advice = entry.get("advice") or TIERS[tier][1]
        elif SYSTEM_RE.search(name):
            key, tier, advice = "system:" + name, "not-needed", "Windows system component or driver."
        else:
            key, tier, advice = name.lower(), "unknown", TIERS["unknown"][1]
        if key in seen:
            continue
        seen.add(key)
        out.append(Rated(name, version, tier, entry["product"] if entry else name, advice))
    out.sort(key=lambda r: (ORDER.index(r.tier), r.product.lower()))
    return out


def summary(rated: list[Rated]) -> dict[str, int]:
    counts = {t: 0 for t in ORDER}
    for r in rated:
        counts[r.tier] += 1
    return {t: n for t, n in counts.items() if n}


def report_text(rated: list[Rated]) -> str:
    lines = ["SCOUTHUB Switch Check", "=" * 21, ""]
    counts = summary(rated)
    lines.append(", ".join(f"{n} {TIERS[t][0].lower()}" for t, n in counts.items()))
    lines.append("")
    current = None
    for r in rated:
        if r.tier != current:
            current = r.tier
            lines += ["", f"## {TIERS[r.tier][0]}"]
        lines.append(f"- {r.product}" + (f" ({r.name})" if r.name.lower() != r.product.lower() else "")
                     + f": {r.advice}")
    return "\n".join(lines) + "\n"


def load_programs(path: Path) -> list[dict]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            data = json.loads(raw.decode(enc))
            break
        except (UnicodeDecodeError, ValueError):
            continue
    else:
        raise ValueError("Could not read the Switch Check file")
    if isinstance(data, dict):
        data = data.get("programs", [])
    return data


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: switchcheck.py SwitchCheck-report.json")
        return 2
    print(report_text(rate(load_programs(Path(argv[1])), load_db())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
