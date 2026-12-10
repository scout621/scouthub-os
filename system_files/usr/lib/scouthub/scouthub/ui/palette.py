"""Command palette (Meta+Space): apps, settings, files, system actions and the Assistant."""
from __future__ import annotations

import re

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import assistant, search_index
from .answer import AnswerView
from .common import boxed_list, open_path, open_setting, row, run_async, spawn

SYSTEM_ACTIONS = [
    ("Lock the screen", "lock", ["loginctl", "lock-session"]),
    ("Rewind a file or the system", "rewind history undo restore", ["scouthub", "home", "--page", "rewind"]),
    ("Run diagnostics", "diagnostics slow problem fix check network battery", ["scouthub", "home", "--page", "diagnostics"]),
    ("Focus for 60 minutes", "focus do not disturb quiet", ["scouthub", "focus", "60"]),
    ("End focus", "focus off stop", ["scouthub", "focus", "0"]),
    ("Free up space", "clean space disk full storage", ["scouthub", "home", "--page", "tools"]),
    ("App permissions and receipts", "apps permissions camera microphone remove uninstall", ["scouthub", "home", "--page", "apps"]),
    ("Open the Assistant", "assistant ask help", ["scouthub", "home", "--page", "assistant"]),
    ("Software (install apps)", "install software store apps", ["plasma-discover"]),
    ("System settings", "settings preferences", ["systemsettings"]),
]


def score(query: str, *texts: str) -> int:
    q = query.lower().strip()
    best = 0
    for t in texts:
        t = (t or "").lower()
        if not t:
            continue
        if t.startswith(q):
            best = max(best, 100)
        elif re.search(rf"\b{re.escape(q)}", t):
            best = max(best, 70)
        elif q in t:
            best = max(best, 40)
    return best


class Palette(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="SCOUTHUB", default_width=680, default_height=460)
        self.set_decorated(False)
        self.apps = [a for a in Gio.AppInfo.get_all() if a.should_show()]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(14)
        self.entry = Gtk.SearchEntry(placeholder_text="Type to find apps, settings, files and actions, or ask…",
                                     hexpand=True)
        self.entry.add_css_class("title-3")
        self.entry.connect("search-changed", lambda *_: self.update())
        self.entry.connect("activate", lambda *_: self.activate_first())
        self.results = boxed_list()
        self.results.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.results.connect("row-activated", lambda _lb, r: getattr(r, "_run", lambda: None)())
        self.answer = AnswerView()
        self.answer.set_visible(False)
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        inner.append(self.results)
        inner.append(self.answer)
        scroller.set_child(inner)
        box.append(self.entry)
        box.append(scroller)
        hint = Gtk.Label(label="Enter: open first result · Esc: close · everything stays on this PC", xalign=0)
        hint.add_css_class("dim-label")
        hint.add_css_class("caption")
        box.append(hint)
        self.set_content(box)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self._pending = 0
        self.update()

    def on_key(self, _ctl, keyval, _code, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def add(self, title: str, subtitle: str, icon: str | Gio.Icon | None, action) -> Adw.ActionRow:
        r = row(title, subtitle)
        if isinstance(icon, Gio.Icon):
            r.add_prefix(Gtk.Image.new_from_gicon(icon))
        elif icon:
            r.add_prefix(Gtk.Image.new_from_icon_name(icon))
        r.set_activatable(True)
        r._run = lambda: (action(), self.close())
        self.results.append(r)
        return r

    def update(self) -> None:
        q = self.entry.get_text().strip()
        self.results.remove_all()
        self.answer.set_visible(False)
        if not q:
            for title, _words, cmd in SYSTEM_ACTIONS[:6]:
                self.add(title, "Action", "system-run-symbolic", lambda c=cmd: spawn(c))
            return
        apps = sorted(((score(q, a.get_display_name(), a.get_executable() or ""), a) for a in self.apps),
                      key=lambda x: -x[0])
        for s, a in apps[:5]:
            if s:
                self.add(a.get_display_name(), "App", a.get_icon(), lambda a=a: a.launch([], None))
        for s, entry in assistant.match_settings(q):
            self.add(entry["title"], f"Setting · {entry['technical']}", "preferences-system-symbolic",
                     lambda k=entry["kcm"]: open_setting(k))
        for title, words, cmd in SYSTEM_ACTIONS:
            if score(q, title, words) >= 40:
                self.add(title, "Action", "system-run-symbolic", lambda c=cmd: spawn(c))
        ask_row = self.add(f"Ask the Assistant: “{q}”", "Answers offline, on this PC",
                           "dialog-question-symbolic", lambda: None)
        ask_row._run = lambda: self.ask(q)
        # files: debounce, search in background
        self._pending += 1
        ticket = self._pending
        GLib.timeout_add(250, lambda: self._search_files(q, ticket))

    def _search_files(self, q: str, ticket: int) -> bool:
        if ticket != self._pending or len(q) < 3:
            return False

        def show(hits):
            if ticket != self._pending:
                return
            for h in hits:
                self.add(h.name, f"File · {h.mtime:%-d %b %Y} · {h.path}", "text-x-generic-symbolic",
                         lambda p=h.path: open_path(p))
        run_async(lambda: search_index.search(q, limit=5), show, lambda _e: None)
        return False

    def activate_first(self) -> None:
        first = self.results.get_row_at_index(0)
        if first is not None and hasattr(first, "_run"):
            first._run()

    def ask(self, q: str) -> None:
        self.results.remove_all()
        self.answer.set_visible(True)
        self.answer.ask(q)
