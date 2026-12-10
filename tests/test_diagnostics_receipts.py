from pathlib import Path

from scouthub import diagnostics as d
from scouthub import receipts


ANALYZE = ("Startup finished in 12.104s (firmware) + 3.221s (loader) + 1.902s (kernel) + 4.551s (initrd) "
           "+ 1min 2.345s (userspace) = 1min 24.123s \ngraphical.target reached after 58.2s in userspace.\n")
BLAME = """\
     31.442s NetworkManager-wait-online.service
1min 2.100s plymouth-quit-wait.service
      2.501s some-vendor-thing.service
       345ms systemd-journald.service
"""


def test_durations():
    assert d.parse_duration("1min 2.345s") == 62.345
    assert abs(d.parse_duration("345ms") - 0.345) < 1e-9
    assert d.parse_duration("12.4s") == 12.4


def test_parse_analyze_and_blame():
    parts = d.parse_analyze(ANALYZE)
    assert parts["firmware"] == 12.104 and round(parts["total"], 3) == 84.123
    blame = d.parse_blame(BLAME)
    assert blame[0] == (62.1, "plymouth-quit-wait.service")
    assert (31.442, "NetworkManager-wait-online.service") in blame


def test_startup_findings_are_plain_and_actionable():
    f = d.startup_findings(ANALYZE, BLAME, ["Dropbox", "Steam"])
    titles = [x.title for x in f]
    assert titles[0] == "Startup took 84 seconds" and f[0].level == d.PROBLEM
    assert any("firmware" in t for t in titles)
    nm = next(x for x in f if x.title.startswith("NetworkManager-wait-online"))
    assert nm.action[-1] == "NetworkManager-wait-online.service" and "Turn off" in nm.action_label
    assert f[-1].title.startswith("2 apps start automatically")


def test_network_verdicts_name_the_faulty_part():
    S = d.NetStep
    assert "not connected" in d.diagnose_network([S("link", False)])[0].title
    assert "router is not answering" in d.diagnose_network([S("link", True), S("gateway", False)])[0].title
    v = d.diagnose_network([S("link", True), S("gateway", True), S("dns", False), S("internet", True)])
    assert "DNS" in v[0].title
    v = d.diagnose_network([S("link", True), S("gateway", True), S("dns", False), S("internet", False)])
    assert "internet does not" in v[0].title
    v = d.diagnose_network([S("link", True), S("gateway", True), S("dns", True), S("internet", False)])
    assert "blocked" in v[0].title
    assert d.diagnose_network([S("link", True), S("gateway", True), S("dns", True), S("internet", True)])[0].level == d.OK


def test_gateway_and_connections_parsing():
    assert d.default_gateway("default via 192.168.1.1 dev wlp2s0 proto dhcp metric 600\n") == "192.168.1.1"
    assert d.default_gateway("") is None
    conns = d.active_connections("wlp2s0:wifi:connected:Home-5G\nlo:loopback:connected (externally):lo\n"
                                 "enp3s0:ethernet:unavailable:\n")
    assert conns == ["Home-5G (wifi)"]


def test_battery_health(tmp_path):
    bat = tmp_path / "BAT0"
    bat.mkdir()
    for name, val in {"energy_full": "37000000", "energy_full_design": "50000000", "cycle_count": "412",
                      "status": "Discharging", "capacity": "64"}.items():
        (bat / name).write_text(val)
    f = d.battery_findings(tmp_path)
    assert f[0].title == "Battery health: 74%" and f[0].level == d.WARN and "412" in f[0].explanation
    assert f[1].title == "Battery is at 64% (discharging)"


def test_memory_findings():
    meminfo = "MemTotal:        8000000 kB\nMemAvailable:     400000 kB\n"
    f = d.memory_findings(meminfo, "some avg10=23.50 avg60=10.00 avg300=2.00 total=1\n")
    assert f[0].level == d.PROBLEM
    assert any("competing" in x.title for x in f)


def test_report_removes_private_details():
    text = ("user maria on maria-laptop at 192.168.1.20, mac 3c:52:82:aa:bb:cc, "
            "mail maria@example.com, SSID: HomeNet")
    out = d.scrub(text, user="maria", host="maria-laptop")
    for secret in ("maria", "192.168.1.20", "3c:52:82", "example.com", "HomeNet"):
        assert secret not in out


PERMS = """[Context]
shared=network;ipc;
sockets=x11;wayland;pulseaudio;
devices=all;
filesystems=home;xdg-download:ro;!host;/media;

[Session Bus Policy]
org.freedesktop.Flatpak=talk
org.freedesktop.secrets=talk
"""


def test_permissions_in_plain_words_most_serious_first():
    out = receipts.translate_permissions(PERMS)
    levels = [l for l, _ in out]
    assert levels == sorted(levels, key=lambda l: receipts.LEVEL_ORDER[l])
    words = " | ".join(w for _, w in out)
    assert "every file in your home folder" in words
    assert "Can run programs outside its sandbox" in words
    assert "including camera, microphone" in words
    assert "Downloads folder (read-only)" in words.replace("Can read your Downloads", "Downloads")
    assert "/media" in words


def test_sandboxed_app_says_so():
    assert receipts.translate_permissions("[Context]\nsockets=wayland;\n") == [
        ("low", "Shows windows with Wayland (isolated from other apps)")]
    assert receipts.translate_permissions("") == [("low", "No special access: it stays inside its sandbox")]


def test_parse_info():
    info = receipts.parse_info("\nKrita - Digital painting\n\n          ID: org.kde.krita\n"
                               "     Version: 5.3.1\n   Installed: 412.5 MB\n     Runtime: org.kde.Platform/x86_64/6.9\n")
    assert info["title"] == "Krita" and info["version"] == "5.3.1" and info["installed"] == "412.5 MB"
