import json
import os
from datetime import datetime, timedelta

import pytest

from scouthub import rewind, timeline


def snap(dt, reason="scheduled"):
    return rewind.Snapshot(dt.strftime(rewind.NAME_FMT), dt, reason)


def test_name_roundtrip():
    dt = datetime(2026, 12, 10, 14, 30, 0)
    assert rewind.parse_name(dt.strftime(rewind.NAME_FMT)) == dt
    assert rewind.parse_name("not-a-snapshot") is None
    assert rewind.parse_name("2026-13-40T99-00-00") is None


def test_prune_keeps_recent_and_thins_older():
    now = datetime(2026, 12, 10, 12, 0)
    snaps = [snap(now - timedelta(minutes=15 * i)) for i in range(0, 4 * 24 * 3)]  # 3 days, every 15 min
    remove = rewind.choose_prunable(snaps, now, rewind.Policy())
    keep = [s for s in snaps if s not in remove]
    recent = [s for s in keep if now - s.created <= timedelta(hours=2)]
    assert len(recent) == 9                      # every snapshot of the last 2 hours
    hours = {s.created.strftime("%Y%m%d%H") for s in keep
             if timedelta(hours=2) < now - s.created <= timedelta(hours=48)}
    per_hour = [s for s in keep if timedelta(hours=2) < now - s.created <= timedelta(hours=48)]
    assert len(per_hour) == len(hours)           # one per hour
    assert snaps[0] in keep                       # newest always kept
    assert len(keep) < len(snaps) / 3


def test_prune_keeps_before_update_snapshots():
    now = datetime(2026, 12, 10, 12, 0)
    special = snap(now - timedelta(days=5, minutes=7), "before-update")
    normal = snap(now - timedelta(days=5, minutes=3))
    remove = rewind.choose_prunable([special, normal], now, rewind.Policy())
    assert special not in remove


def test_prune_drops_very_old_and_low_space():
    now = datetime(2026, 12, 10, 12, 0)
    ancient = snap(now - timedelta(weeks=20))
    recent = [snap(now - timedelta(days=d)) for d in range(0, 10)]
    remove = rewind.choose_prunable([ancient] + recent, now, rewind.Policy())
    assert ancient in remove
    low = rewind.choose_prunable(recent, now, rewind.Policy(), free_percent=2.0)
    assert recent[0] not in low and len(low) >= 1   # newest survives even when space is low


def test_file_versions_and_restore(tmp_path, monkeypatch):
    src = tmp_path / "var-home"
    root = src / ".scouthub-rewind"
    (src / "maria").mkdir(parents=True)
    monkeypatch.setattr(rewind, "SOURCE", src)
    monkeypatch.setattr(rewind, "SNAP_ROOT", root)
    current = src / "maria" / "budget.ods"
    current.write_text("v3")
    times = [datetime(2026, 12, 10, 10, 0), datetime(2026, 12, 10, 11, 0), datetime(2026, 12, 10, 12, 0)]
    for i, t in enumerate(times):
        d = root / t.strftime(rewind.NAME_FMT) / "maria"
        d.mkdir(parents=True)
        f = d / "budget.ods"
        f.write_text("v1" if i < 2 else "v2")
        mt = (t - timedelta(minutes=1)).timestamp() if i else t.timestamp() - 60
        os.utime(f, (mt if i != 1 else times[0].timestamp() - 60,) * 2)
    snaps = rewind.list_snapshots()
    assert len(snaps) == 3
    versions = rewind.file_versions(current, snaps)
    assert [v.path.read_text() for v in versions] == ["v2", "v1"]  # identical copies merged
    restored = rewind.restore_copy(versions[1], current)
    assert restored.read_text() == "v1" and current.read_text() == "v3"
    assert "(from " in restored.name and restored.suffix == ".ods"
    again = rewind.restore_copy(versions[1], current)
    assert again != restored                       # never overwrites an earlier restore


def test_outside_home_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(rewind, "SOURCE", tmp_path / "var-home")
    (tmp_path / "var-home").mkdir()
    with pytest.raises(ValueError):
        rewind.relative_to_source(tmp_path / "etc" / "passwd")


OSTREE = json.dumps({"deployments": [
    {"booted": False, "staged": True, "version": "45.20261209.0", "timestamp": 1765300000, "checksum": "aaa"},
    {"booted": True, "version": "45.20261202.0", "timestamp": 1764700000, "checksum": "bbb",
     "container-image-reference": "ostree-unverified-registry:ghcr.io/me/scouthub-os:latest"},
    {"booted": False, "version": "45.20261125.0", "timestamp": 1764100000, "checksum": "ccc", "pinned": True},
]})


def test_ostree_timeline():
    events = timeline.parse_ostree_status(OSTREE)
    assert len(events) == 3
    staged, booted, previous = events
    assert "starts after restart" in staged.detail and not staged.undo
    assert "running now" in booted.detail and "ghcr.io/me/scouthub-os" in booted.detail
    assert previous.undo == ["rpm-ostree", "rollback"] and "kept permanently" in previous.detail
    assert timeline.rollback_available(OSTREE)


FLATPAK = (
    "Dec  9 18:02:11\tdeploy install\torg.mozilla.firefox\tstable\tsystem\tc1\t\t146.0\n"
    "Dec 10 09:15:40\tdeploy update\torg.kde.krita\tstable\tsystem\tc3\tc2\t5.3.1\n"
    "Dec 10 09:15:41\tdeploy update\torg.kde.Platform\t6.9\tsystem\tr2\tr1\t\n"
    "Dec 10 10:00:00\tuninstall\tcom.spotify.Client\tstable\tuser\t\t\t\n"
)


def test_flatpak_timeline():
    events = timeline.parse_flatpak_history(FLATPAK, now=datetime(2026, 12, 10, 12, 0))
    titles = [e.title for e in events]
    assert titles == ["org.mozilla.firefox installed (146.0)", "org.kde.krita updated to 5.3.1",
                      "com.spotify.Client removed"]
    krita = events[1]
    assert krita.undo == ["flatpak", "update", "-y", "--system", "--commit=c2", "org.kde.krita//stable"]
    assert events[0].when.year == 2026


def test_flatpak_time_without_year_in_future_goes_back_a_year():
    events = timeline.parse_flatpak_history("Dec 31 23:00:00\tdeploy install\torg.a.B\tstable\tsystem\n",
                                            now=datetime(2027, 1, 2))
    assert events[0].when.year == 2026


def test_file_events_grouped_by_day():
    base = datetime(2026, 12, 10, 9, 0)
    snaps = [snap(base + timedelta(minutes=15 * i)) for i in range(5)] + [snap(base - timedelta(days=1))]
    ev = timeline.file_events(snaps)
    assert len(ev) == 2
    assert any("5 points" in e.title for e in ev)
