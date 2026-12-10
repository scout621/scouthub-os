import json
import os
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scouthub import capsules, filetools, leases, resources, safeopen, switchcheck


# ---------------------------------------------------------------- leases ---

def test_lease_grant_expire_restores_original_override(isolated_home):
    calls = []
    runner = lambda cmd, **k: calls.append(cmd) or ""  # noqa: E731
    ov = leases.overrides_dir() / "org.example.Cam"
    ov.parent.mkdir(parents=True)
    ov.write_text("[Context]\nfilesystems=xdg-music;\n")
    now = datetime(2026, 12, 10, 12, 0)
    lease = leases.grant("org.example.Cam", "camera", 60, now=now, runner=runner)
    assert calls[-1] == ["flatpak", "override", "--user", "--device=all", "--socket=pulseaudio", "org.example.Cam"]
    assert "ends in 60 min" in lease.describe(now)
    leases.grant("org.example.Cam", "folder", 30, path="/home/x/Project", now=now, runner=runner)
    assert len(leases.active(leases.load_state(), now)) == 2
    ended = leases.expire(now + timedelta(minutes=31), runner=runner)
    assert [l.kind for l in ended] == ["folder"]
    assert calls[-1][3] == "--device=all"        # camera lease re-applied on top of the original
    leases.expire(now + timedelta(minutes=61), runner=runner)
    assert ov.read_text() == "[Context]\nfilesystems=xdg-music;\n"
    assert leases.load_state()["base"] == {}


def test_lease_without_original_override_is_removed_cleanly(isolated_home):
    runner = lambda cmd, **k: ""  # noqa: E731
    leases.grant("org.example.App", "no-internet", None, runner=runner)
    (leases.overrides_dir() / "org.example.App").write_text("written by flatpak")
    assert leases.revoke("org.example.App", "no-internet", runner=runner) == 1
    assert not (leases.overrides_dir() / "org.example.App").exists()


def test_internet_rules_replace_each_other(isolated_home):
    runner = lambda cmd, **k: ""  # noqa: E731
    leases.grant("org.a.B", "no-internet", None, runner=runner)
    leases.grant("org.a.B", "internet", 10, runner=runner)
    kinds = [l.kind for l in leases.active(leases.load_state())]
    assert kinds == ["internet"]


def test_folder_lease_needs_path():
    with pytest.raises(ValueError):
        leases.grant("org.a.B", "folder", 10, runner=lambda *a, **k: "")


# ------------------------------------------------------------- resources ---

def test_resource_parsing_and_args():
    units = resources.parse_units(
        "app-flatpak-org.mozilla.firefox-12345.scope loaded active running Firefox\n"
        "app-org.kde.dolphin-4242.scope loaded active running Dolphin\n"
        "session-2.scope loaded active running Session\n")
    assert units == ["app-flatpak-org.mozilla.firefox-12345.scope", "app-org.kde.dolphin-4242.scope"]
    assert resources.friendly_name(units[0]) == "firefox"
    assert resources.friendly_name(units[1]) == "dolphin"
    assert resources.limit_args(2048, 50, "low") == ["MemoryHigh=1843M", "MemoryMax=2048M",
                                                     "CPUQuota=50%", "CPUWeight=20"]
    assert resources.parse_show("MemoryCurrent=123\nCPUWeight=100\n") == {"MemoryCurrent": "123", "CPUWeight": "100"}


# -------------------------------------------------------------- safe open ---

def test_safe_open_sandbox_has_no_network_and_no_home(tmp_path):
    cmd = safeopen.sandbox_command(["okular"], "invoice.pdf", tmp_path, uid=1000,
                                   env={"WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/1000"})
    assert cmd[0] == "bwrap" and "--unshare-all" in cmd and "--clearenv" in cmd
    joined = " ".join(cmd)
    assert "--tmpfs /home" in joined and f"--bind {tmp_path} /home/sandbox/SafeOpen" in joined
    assert "--share-net" not in joined and cmd[-1] == "/home/sandbox/SafeOpen/invoice.pdf"
    assert "--ro-bind /usr /usr" in joined


# --------------------------------------------------------------- capsules ---

XBEL = """<?xml version="1.0" encoding="UTF-8"?>
<xbel version="1.0">
  <bookmark href="file://{a}" added="2026-12-10T09:00:00Z" modified="{recent}" visited="{recent}"/>
  <bookmark href="file://{b}" added="2026-12-01T09:00:00Z" modified="2026-12-01T09:00:00Z" visited="2026-12-01T09:00:00Z"/>
  <bookmark href="https://example.com" modified="{recent}"/>
</xbel>"""


def test_recent_files_and_capsule_roundtrip(tmp_path, isolated_home):
    proj = isolated_home / "Project"
    proj.mkdir()
    a = proj / "plan file.odt"
    a.write_text("plan")
    b = proj / "old.txt"
    b.write_text("old")
    (proj / "assets").mkdir()
    (proj / "assets" / "logo.svg").write_text("<svg/>")
    recent = (datetime.now().astimezone() - timedelta(minutes=10)).isoformat()
    xbel = tmp_path / "recent.xbel"
    xbel.write_text(XBEL.format(a=str(a).replace(" ", "%20"), b=b, recent=recent))
    assert capsules.recent_files(xbel) == [str(a)]

    cap = capsules.Capsule("Q4 accounts", files=[str(a), str(proj / "gone.txt")],
                           folders=[str(proj / "assets")], urls=["https://example.com"],
                           apps=["org.libreoffice.LibreOffice", "kate.desktop"])
    capsules.save(cap)
    assert capsules.load_all()[0].name == "Q4 accounts"
    opened = []
    problems = capsules.open_capsule(cap, launcher=opened.append)
    assert problems == [f"Not found: {proj / 'gone.txt'}"]
    assert ["xdg-open", "https://example.com"] in opened

    out = tmp_path / "q4.scouthub"
    rep = capsules.export_capsule(cap, out)
    assert str(a) in rep.copied and any("gone.txt" in s for s, _ in rep.skipped)
    assert any(s == "kate.desktop" for s, _ in rep.skipped)

    target = tmp_path / "otherpc"
    cap2, rep2 = capsules.import_capsule(out, target, checker=lambda app: False)
    assert rep2.missing_apps == ["org.libreoffice.LibreOffice"]
    assert Path(cap2.files[0]).read_text() == "plan"
    assert (Path(cap2.folders[0]) / "logo.svg").read_text() == "<svg/>"


def test_capsule_import_blocks_path_traversal(tmp_path):
    evil = tmp_path / "evil.scouthub"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("manifest.json", json.dumps({"name": "x"}))
        z.writestr("../../escaped.txt", "pwned")
    _cap, rep = capsules.import_capsule(evil, tmp_path / "in", checker=lambda a: True)
    assert not (tmp_path / "escaped.txt").exists()
    assert rep.skipped and "unsafe" in rep.skipped[0][1]


# -------------------------------------------------------------- file tools ---

def test_duplicates_with_different_names(tmp_path):
    payload = os.urandom(5000)
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "IMG_001.jpg").write_bytes(payload)
    (tmp_path / "copy of holiday.jpg").write_bytes(payload)
    (tmp_path / "different.jpg").write_bytes(payload[:-1] + b"x")
    (tmp_path / "tiny1").write_bytes(b"x")
    (tmp_path / "tiny2").write_bytes(b"x")
    groups = filetools.find_duplicates([tmp_path])
    assert len(groups) == 1 and {p.name for p in groups[0]} == {"IMG_001.jpg", "copy of holiday.jpg"}


def test_cleanup_plan_preview_and_apply(isolated_home):
    cache = isolated_home / ".cache" / "someapp"
    cache.mkdir(parents=True)
    (cache / "blob").write_bytes(b"0" * 4096)
    trash = isolated_home / ".local/share/Trash/files"
    trash.mkdir(parents=True)
    (trash / "old.doc").write_bytes(b"1" * 100)
    dl = isolated_home / "Downloads"
    dl.mkdir()
    old = dl / "setup.exe"
    old.write_bytes(b"2" * 1000)
    past = time.time() - 400 * 86400
    os.utime(old, (past, past))
    (dl / "new.pdf").write_bytes(b"3")
    plan = filetools.cleanup_plan(isolated_home)
    keys = {i.key: i for i in plan}
    assert set(keys) == {"cache", "trash", "old-downloads"}
    assert keys["old-downloads"].paths == [old] and keys["old-downloads"].reversible
    assert not keys["cache"].reversible
    filetools.apply_cleanup(keys["cache"])
    assert not cache.exists()
    filetools.apply_cleanup(keys["trash"])
    assert list(trash.iterdir()) == []


def test_source_trail_reads_download_origin(tmp_path):
    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF")
    try:
        os.setxattr(f, "user.xdg.origin.url", b"https://example.org/report.pdf")
    except OSError:
        pytest.skip("filesystem without user xattrs")
    facts = dict(filetools.source_trail(f, versions=3).facts)
    assert facts["Downloaded from"] == "https://example.org/report.pdf"
    assert facts["Earlier versions in Rewind"] == "3"


# ------------------------------------------------------------ switch check ---

def test_switch_check_rates_and_groups(tmp_path):
    programs = [
        {"DisplayName": "Google Chrome", "DisplayVersion": "131"},
        {"DisplayName": "Microsoft Office Home and Business 2021"},
        {"DisplayName": "Microsoft Visual C++ 2015-2022 Redistributable (x64)"},
        {"DisplayName": "Adobe Photoshop 2025"},
        {"DisplayName": "VALORANT"},
        {"DisplayName": "Riot Vanguard"},
        {"DisplayName": "7-Zip 24.08 (x64)"},
        {"DisplayName": "Omega Tax Pro 2026"},
        {"DisplayName": "Norton 360"},
        {"DisplayName": "Reset Utility"},
    ]
    report = tmp_path / "SwitchCheck-report.json"
    report.write_text(json.dumps({"programs": programs}), encoding="utf-8-sig")
    rated = switchcheck.rate(switchcheck.load_programs(report), switchcheck.load_db())
    tiers = {r.product: r.tier for r in rated}
    assert tiers["Google Chrome"] == "native"
    assert tiers["Microsoft Office"] == "web"
    assert tiers["Adobe Photoshop"] == "vm"
    assert tiers["Valorant"] == "blocked" and sum(r.product == "Valorant" for r in rated) == 1
    assert tiers["7-Zip"] == "replace"
    assert tiers["Antivirus"] == "not-needed"
    assert tiers["Omega Tax Pro 2026"] == "unknown"      # not mistaken for MEGA
    assert tiers["Reset Utility"] == "unknown"           # not mistaken for ESET
    assert any(r.tier == "not-needed" and "Visual C++" in r.name for r in rated)
    text = switchcheck.report_text(rated)
    assert text.index("Works on SCOUTHUB") < text.index("Won't work")


def test_switch_check_reads_powershell_utf16(tmp_path):
    p = tmp_path / "r.json"
    p.write_bytes(json.dumps([{"DisplayName": "VLC media player"}]).encode("utf-16"))
    assert switchcheck.load_programs(p)[0]["DisplayName"] == "VLC media player"
