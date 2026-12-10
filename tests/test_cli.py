import json

from scouthub import cli


def test_help_and_basic_commands(capsys, tmp_path):
    assert cli.main(["ask", "make", "text", "bigger"]) == 0
    assert "Make text and everything bigger" in capsys.readouterr().out
    assert cli.main(["diag", "memory"]) == 0
    assert cli.main(["model", "list"]) == 0
    assert "Qwen2.5 1.5B" in capsys.readouterr().out
    report = tmp_path / "r.json"
    report.write_text(json.dumps({"programs": [{"DisplayName": "Mozilla Firefox (x64 en-US)"},
                                               {"DisplayName": "Fortnite"}]}))
    assert cli.main(["switch-check", str(report)]) == 0
    out = capsys.readouterr().out
    assert "Firefox" in out and "Won't work" in out


def test_errors_are_plain_messages(capsys):
    assert cli.main(["files", "trail", "/does/not/exist"]) == 1
    assert "SCOUTHUB:" in capsys.readouterr().err
    assert cli.main(["lease", "grant"]) == 2


def test_capsule_save_and_list(capsys, isolated_home):
    f = isolated_home / "notes.txt"
    f.write_text("x")
    assert cli.main(["capsule", "save", "Thesis", "--files", str(f), "--urls", "https://example.org"]) == 0
    assert cli.main(["capsule", "list"]) == 0
    assert "Thesis: 1 files" in capsys.readouterr().out
