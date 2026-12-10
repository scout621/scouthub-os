"""Build every SCOUTHUB window with a stand-in GTK, to catch mistakes in the UI code.

This doesn't test how things look (that needs a real desktop); it runs every
constructor and the main callbacks, so typos, missing names and wrong
arguments in our own code fail here instead of on a user's PC.
"""
import importlib
import sys
import types

import pytest


class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name.isupper() or name[:1].isupper() and "_" in name:
            return f"{cls.__name__}.{name}"           # enum-like constants
        return lambda *a, **k: Fake()                    # static constructors (new_with_range, ...)


class Fake(metaclass=_Meta):
    def __init__(self, *a, **k):
        object.__setattr__(self, "_props", dict(k))
        object.__setattr__(self, "_children", [])

    def __getattr__(self, name):
        if name.startswith("get_"):
            key = name[4:]
            props = object.__getattribute__(self, "_props")
            if key in props:
                return lambda *a, **k: props[key]
            if key in ("text", "title", "label"):
                return lambda *a, **k: "test"
            if key in ("selected", "value"):
                return lambda *a, **k: 1
            if key in ("active", "expanded"):
                return lambda *a, **k: False
            return lambda *a, **k: None
        if name in ("append", "add", "add_row", "add_suffix", "add_prefix"):
            return lambda child, *a: object.__getattribute__(self, "_children").append(child)
        return lambda *a, **k: None

    def __bool__(self):
        return True


def fake_module(name):
    mod = types.ModuleType(name)

    def getattr_(attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        if attr.isupper() and len(attr) > 1:
            return 0                                    # Gdk.KEY_Escape and similar
        if attr[:1].isupper():
            cls = _Meta(attr, (Fake,), {})
            setattr(mod, attr, cls)
            return cls
        return lambda *a, **k: Fake()
    mod.__getattr__ = getattr_
    return mod


@pytest.fixture
def fake_gtk(monkeypatch):
    gi = types.ModuleType("gi")
    gi.require_version = lambda *a: None
    repo = types.ModuleType("gi.repository")
    for lib in ("Gtk", "Adw", "Gio", "GLib", "Gdk"):
        setattr(repo, lib, fake_module(lib))
    repo.GLib.idle_add = lambda fn, *a: fn(*a)
    repo.GLib.timeout_add = lambda ms, fn, *a: None
    repo.GLib.markup_escape_text = lambda t: t
    repo.GLib.get_real_name = lambda: "Maria Berg"
    repo.GLib.Error = type("GLibError", (Exception,), {})
    repo.Gio.AppInfo.get_all = staticmethod(lambda: [])
    gi.repository = repo
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repo)
    for m in [m for m in sys.modules if m.startswith("scouthub.ui")]:
        monkeypatch.delitem(sys.modules, m)
    common = importlib.import_module("scouthub.ui.common")

    class SyncThread:
        def __init__(self, target, daemon=None):
            self.target = target

        def start(self):
            self.target()
    monkeypatch.setattr(common.threading, "Thread", SyncThread)
    return repo


def test_every_page_and_window_builds(fake_gtk):
    app_mod = importlib.import_module("scouthub.ui.app")
    pages = importlib.import_module("scouthub.ui.pages")
    win = app_mod.HomeWindow(app=None, first_run=True)
    assert win is not None
    for _name, _title, _icon, cls in app_mod.PAGES:
        cls(win)
    palette = importlib.import_module("scouthub.ui.palette")
    p = palette.Palette(None)
    p.update()
    assert pages.greeting().startswith("Good")


def test_answer_view_shows_every_kind(fake_gtk, monkeypatch):
    from scouthub import actions, assistant
    answer = importlib.import_module("scouthub.ui.answer")
    view = answer.AnswerView()
    monkeypatch.setattr(actions, "current_volume", lambda: (0.5, False))
    for q in ("weather tomorrow", "make text bigger", "set volume to 20%",
              "touch: cannot touch 'x': Read-only file system", "zebra quarterly"):
        view.show(assistant.ask(q))
    view.ask("make text bigger")
    monkeypatch.setattr(actions, "run", lambda cmd, **k: "Volume: 0.50")
    view._approve(actions.propose("volume", {"percent": 30}))
    view._undo()
    view._show_undo()
    view._cancel()


def test_page_callbacks(fake_gtk, tmp_path, isolated_home):
    pages = importlib.import_module("scouthub.ui.pages")
    win = object()
    tools = pages.ToolsPage(win)
    tools.refresh_cleanup()
    tools.show_output("x", [("a", "b")])
    (tmp_path / "f.txt").write_text("hello")
    page = pages.RewindPage(win)
    page.show_versions(tmp_path / "f.txt")          # outside home: explained, no crash
    diag = pages.DiagnosticsPage(win)
    diag.show([__import__("scouthub.diagnostics", fromlist=["Finding"]).Finding("ok", "All good", "x", "y",
                                                                               ["true"], "Fix")])
    apps = pages.AppsPage(win)
    apps.refresh()
    assert pages.minutes_for(0) == 60 and pages.minutes_for(3) is None and pages.minutes_for(1) >= 1
    assert isinstance(pages.status_line(), str)
    home = pages.HomePage(win)
    home.refresh()
    asst = pages.AssistantPage(win)
    asst.refresh()
    asst.reindex()
