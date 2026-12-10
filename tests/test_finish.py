import json
import os
import pwd
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scouthub import diagnostics as d
from scouthub import dictation, llm, offlinepack, rewind, spaces, timeline


# ------------------------------------------------------- folder + settings ---

@pytest.fixture
def snaps(tmp_path, monkeypatch):
    src = tmp_path / "var-home"
    root = src / ".scouthub-rewind"
    monkeypatch.setattr(rewind, "SOURCE", src)
    monkeypatch.setattr(rewind, "SNAP_ROOT", root)
    (src / "maria" / "Thesis").mkdir(parents=True)
    (src / "maria" / "Thesis" / "ch1.odt").write_text("now")
    base = datetime(2026, 12, 10, 9, 0)
    for i, (ch1, theme) in enumerate([("v1", "BreezeLight"), ("v1", "BreezeLight"), ("v2", "BreezeDark")]):
        when = base + timedelta(minutes=15 * i)
        home = root / when.strftime(rewind.NAME_FMT) / "maria"
        (home / "Thesis").mkdir(parents=True)
        (home / "Thesis" / "ch1.odt").write_text(ch1)
        os.utime(home / "Thesis" / "ch1.odt", (when.timestamp() - (0 if ch1 == "v2" else 900 * i),) * 2)
        (home / ".config").mkdir(parents=True)
        kg = home / ".config" / "kdeglobals"
        kg.write_text(f"[General]\nColorScheme={theme}\n")
        os.utime(kg, ((base + timedelta(minutes=30 if theme == "BreezeDark" else 0)).timestamp(),) * 2)
    return src


def test_folder_versions_and_restore(snaps):
    folder = snaps / "maria" / "Thesis"
    versions = rewind.folder_versions(folder)
    assert len(versions) == 2 and versions[0].files == 1      # identical listings merged
    dest = rewind.restore_folder_copy(versions[-1], folder)
    assert (dest / "ch1.odt").read_text() == "v1" and (folder / "ch1.odt").read_text() == "now"
    assert "(from " in dest.name


def test_settings_changes_on_timeline(snaps):
    changes = rewind.settings_changes("maria")
    assert [c.what for c in changes] == ["Appearance, colors and fonts"]
    assert "BreezeLight" in changes[0].before.read_text()
    ev = timeline.settings_events("maria", home="/var/home/maria")
    assert ev[0].kind == "settings" and ev[0].undo[0] == "cp" and ev[0].undo[-1] == "/var/home/maria/.config/kdeglobals"


# -------------------------------------------------------------- drives/heat ---

UDISKS = """\
/org/freedesktop/UDisks2/block_devices/sda:
  org.freedesktop.UDisks2.Block:
    Device:                     /dev/sda
/org/freedesktop/UDisks2/drives/WDC_WD10EZEX_WD123:
  org.freedesktop.UDisks2.Drive:
    Model:                      WDC WD10EZEX
    Vendor:
    Removable:                  false
  org.freedesktop.UDisks2.Drive.Ata:
    SmartEnabled:               true
    SmartFailing:               false
    SmartNumBadSectors:         12
    SmartPowerOnSeconds:        90000000
    SmartTemperature:           311.15
/org/freedesktop/UDisks2/drives/Samsung_SSD_980_S64:
  org.freedesktop.UDisks2.Drive:
    Model:                      Samsung SSD 980
    Removable:                  false
  org.freedesktop.UDisks2.NVMe.Controller:
    SmartCriticalWarning:       []
    SmartPowerOnHours:          4123
    SmartTemperature:           309
/org/freedesktop/UDisks2/drives/Dying_Disk:
  org.freedesktop.UDisks2.Drive:
    Model:                      Old Disk
  org.freedesktop.UDisks2.Drive.Ata:
    SmartEnabled:               true
    SmartFailing:               true
"""


def test_drive_health():
    f = d.drive_findings(UDISKS)
    by = {x.title.split(" ")[0]: x for x in f}
    assert f[0].level == d.WARN and "12 damaged areas" in f[0].title and "25,000 hours" in f[0].explanation
    assert any(x.level == d.OK and "Samsung SSD 980 is healthy" == x.title for x in f)
    assert any(x.level == d.PROBLEM and "Old Disk" in x.title for x in f)
    assert by


def test_heat(tmp_path):
    mon = tmp_path / "hwmon0"
    mon.mkdir()
    (mon / "name").write_text("k10temp\n")
    (mon / "temp1_input").write_text("92800\n")
    (mon / "fan1_input").write_text("4200\n")
    other = tmp_path / "hwmon1"
    other.mkdir()
    (other / "name").write_text("nvme\n")
    (other / "temp1_input").write_text("99000\n")
    f = d.heat_findings(tmp_path)
    assert f[0].level == d.PROBLEM and "93 °C" in f[0].title and "4200 RPM" in f[0].explanation
    (mon / "temp1_input").write_text("45000\n")
    assert d.heat_findings(tmp_path)[0].level == d.OK


# ------------------------------------------------------------- offline pack ---

MOUNTS = """/dev/mapper/luks / btrfs rw 0 0
/dev/mapper/luks /var/home btrfs rw 0 0
//nas/share /mnt/nas cifs rw 0 0
/dev/sdb1 /run/media/maria/USB vfat rw 0 0
"""


def test_offline_pack(tmp_path, isolated_home):
    local = isolated_home / "plan.txt"
    local.write_text("plan")
    assert offlinepack.needs_copy(local, MOUNTS) == ""
    assert offlinepack.needs_copy(Path("/mnt/nas/x.pdf"), MOUNTS) == "on a network share"
    assert offlinepack.mount_type(Path("/run/media/maria/USB/a"), MOUNTS) == "vfat"

    pages = {
        "https://example.org/guide": (b'<html><head><link rel="stylesheet" href="/s.css"></head><body>'
                                      b'<h1>Guide</h1><img src="map.png"><script>track()</script></body></html>',
                                      "text/html"),
        "https://example.org/s.css": (b"h1{color:green}", "text/css"),
        "https://example.org/map.png": (b"\x89PNG fake", "image/png"),
    }

    def fetch(url, limit=0):
        if url not in pages:
            raise OSError("not found")
        return pages[url]

    pack = offlinepack.build("Trip", [str(local), str(tmp_path / "missing.txt")],
                             ["https://example.org/guide", "https://example.org/nothing", "ftp://x"],
                             ["com.spotify.Client", "org.gnome.Maps"], fetch=fetch,
                             perms=lambda a: "[Context]\nshared=network;", mounts_text=MOUNTS)
    status = {i.source: i.status for i in pack.items}
    assert status[str(local)] == "ready" and status[str(tmp_path / "missing.txt")] == "failed"
    assert status["https://example.org/guide"] == "saved" and status["https://example.org/nothing"] == "failed"
    assert status["com.spotify.Client"] == "limited"
    saved = Path(next(i.local for i in pack.items if i.source == "https://example.org/guide")).read_text()
    assert "data:image/png;base64" in saved and "h1{color:green}" in saved and "track()" not in saved
    assert "Saved by SCOUTHUB" in saved
    assert "Works only partly offline" in (pack.folder / "README.txt").read_text()
    assert offlinepack.list_packs()[0]["name"] == "Trip"


# ------------------------------------------------------------------ spaces ---

def test_spaces_list_and_names():
    P = pwd.struct_passwd
    entries = [P(("root", "x", 0, 0, "root", "/root", "/bin/bash")),
               P(("maria", "x", 1000, 1000, "Maria Berg", "/var/home/maria", "/bin/bash")),
               P(("maria-work", "x", 1001, 1001, "Work", "/var/home/maria-work", "/bin/bash")),
               P(("svc", "x", 1002, 1002, "", "/", "/sbin/nologin"))]
    sp = spaces.list_spaces(entries, me="maria")
    assert [s.username for s in sp] == ["maria", "maria-work"] and sp[0].current
    assert spaces.suggested_username("maria", "Work") == "maria-work"
    assert spaces.suggested_username("maria", "Personal Stuff!") == "maria-personal-stuff"
    with pytest.raises(ValueError):
        spaces.create_space("Work", "Bad Name", "longpassword")
    with pytest.raises(ValueError):
        spaces.create_space("Work", "maria-work", "short")


# --------------------------------------------------------------- dictation ---

def test_dictation_text_and_status(monkeypatch):
    assert dictation.clean_text("  Hello [BLANK_AUDIO]  world \n") == "Hello world"
    assert dictation.speech_model()["license"] == "MIT"
    monkeypatch.setattr(dictation, "engine", lambda: None)
    assert "not installed" in dictation.status()
    monkeypatch.setattr(dictation, "engine", lambda: "whisper-cli")
    assert "Download the speech model" in dictation.status()
    assert [m["id"] for m in llm.catalog()] == ["essential"]       # speech model kept separate


def test_llm_idle_check(monkeypatch):
    calls = []
    import subprocess

    class R:
        returncode = 0
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: calls.append(cmd) or R())
    (llm.user_data_dir() / "llm-last-used").write_text(str(1000.0))
    assert llm.idle_check(now=1000.0 + 11 * 60) is True
    assert calls[-1] == ["systemctl", "--user", "stop", "scouthub-llm.service"]
    assert llm.idle_check(now=1000.0 + 60) is False


def test_branding_files_exist():
    root = Path(__file__).resolve().parents[1] / "system_files/usr/share"
    assert (root / "icons/hicolor/scalable/apps/scouthub-logo.svg").exists()
    assert (root / "wallpapers/SCOUTHUB/contents/images/3840x2160.png").stat().st_size > 10000
    assert json.loads((root / "wallpapers/SCOUTHUB/metadata.json").read_text())["KPlugin"]["Id"] == "SCOUTHUB"
