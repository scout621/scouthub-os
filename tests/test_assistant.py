import os
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from scouthub import actions, assistant, errors, llm, search_index


@pytest.fixture
def docs(isolated_home):
    d = isolated_home / "Documents"
    d.mkdir()
    inv = d / "invoice_plumber.txt"
    inv.write_text("Invoice from Jensen Plumbing. Repair of kitchen sink. Total 240 EUR.")
    os.utime(inv, (datetime(2026, 3, 14).timestamp(),) * 2)
    notes = d / "biology notes.txt"
    notes.write_text("Lecture 4: photosynthesis turns light energy into chemical energy in chloroplasts.")
    with zipfile.ZipFile(d / "letter.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:t>Dear landlord, the heating is broken."
                                        "</w:t></w:p></w:document>")
    with zipfile.ZipFile(d / "budget.ods", "w") as z:
        z.writestr("content.xml", "<office><text:p>Rent</text:p><text:p>Electricity</text:p></office>")
    cfg = llm.load_config()
    cfg["folders"] = [str(d)]
    llm.save_config(cfg)
    search_index.build_index([d])
    return d


def test_index_finds_by_description_and_month(docs):
    hits = search_index.search("the invoice from the plumber in March", now=datetime(2026, 12, 10))
    assert [h.name for h in hits] == ["invoice_plumber.txt"]
    assert search_index.search("plumber in June", now=datetime(2026, 12, 10)) == []
    assert search_index.search("heating landlord")[0].name == "letter.docx"
    assert search_index.search("electricity spreadsheet")[0].name == "budget.ods"


def test_index_skips_unchanged_and_forgets_deleted(docs):
    assert search_index.build_index([docs]) == 0
    (docs / "budget.ods").unlink()
    search_index.build_index([docs])
    assert search_index.search("electricity") == []


def test_parse_query():
    terms, start, end, kinds = search_index.parse_query("photos from last week", datetime(2026, 12, 10))
    assert kinds and ".jpg" in kinds and start == datetime(2026, 12, 3) and "photos" not in terms
    terms, start, _e, _k = search_index.parse_query("report march 2025")
    assert start == datetime(2025, 3, 1) and terms == ["report"]


def test_online_questions_are_labelled_and_not_fetched():
    a = assistant.ask("What's the weather in Berlin tomorrow?")
    assert a.kind == "online" and "Nothing was sent" in a.text


def test_settings_by_outcome():
    a = assistant.ask("make text bigger, it's hard to read")
    assert a.kind == "settings" and a.items[0].target == "kcm_kscreen"
    assert assistant.ask("my bluetooth headphones won't pair").items[0].target == "kcm_bluetooth"


def test_errors_explained():
    a = assistant.ask("touch: cannot touch '/usr/bin/x': Read-only file system")
    assert a.kind == "error" and "toolbox" in a.items[0].subtitle
    assert errors.explain("curl: (6) Could not resolve host: example.com")[0].next_step.startswith("Run Diagnostics")


def test_files_answer(docs):
    a = assistant.ask("find my biology lecture notes")
    assert a.kind == "files" and a.items[0].title == "biology notes.txt"


def test_document_question_without_model_quotes_passages(docs):
    a = assistant.ask("Summarize what my notes say about photosynthesis", use_model=False)
    assert a.kind == "document" and "chloroplasts" in a.text and "Without a local model" in a.text


def test_actions_need_approval_and_describe_changes(monkeypatch):
    monkeypatch.setattr(actions, "current_volume", lambda: (0.8, False))
    a = assistant.ask("set volume to 40%")
    assert a.kind == "action" and a.proposal.params == {"percent": 40}
    assert a.proposal.changes == ["Speaker volume: 80% → 40%"] and a.proposal.reversible
    f = assistant.ask("focus for 2 hours").proposal
    assert f.action == "focus" and f.params == {"minutes": 120}


def test_execute_and_undo(monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "run", lambda cmd, **k: calls.append(cmd) or "Volume: 0.80")
    monkeypatch.setattr(actions, "current_volume", lambda: (0.8, False))
    p = actions.propose("volume", {"percent": 30})
    done = actions.execute(p)
    assert calls[-1][-1] == "0.30" and done.undo == {"volume": 0.8}
    assert assistant.ask("undo").kind == "undo"
    undone = actions.undo_last()
    assert undone.title == "Set volume to 30%" and calls[-1][-1] == "0.80"
    assert actions.history() == []


def test_block_internet_for_named_app(monkeypatch):
    from scouthub import receipts
    monkeypatch.setattr(receipts, "installed_apps", lambda: [("com.spotify.Client", "Spotify")])
    a = assistant.ask("block internet for spotify")
    assert a.proposal.action == "block-internet" and a.proposal.params["app_id"] == "com.spotify.Client"


def test_llm_refuses_remote_endpoints(monkeypatch):
    assert llm.is_local("http://127.0.0.1:8080") and not llm.is_local("https://api.example.com")
    cfg = llm.load_config()
    cfg["llm"]["endpoint"] = "https://api.example.com"
    llm.save_config(cfg)
    with pytest.raises(PermissionError):
        llm.chat([{"role": "user", "content": "hi"}])
    assert llm.ping("https://api.example.com") is False


def test_no_folders_gives_guidance():
    assert "choose which folders" in assistant.ask("quarterly tax spreadsheet zebra").text
