"""Shows an Assistant answer: text, results, and approval cards for actions."""
from __future__ import annotations

from gi.repository import Gtk

from .. import actions, assistant
from .common import Toaster, boxed_list, button, open_path, open_setting, row, run_async


class AnswerView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.label = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.label.add_css_class("body")
        self.badge = Gtk.Label(xalign=0)
        self.badge.add_css_class("dim-label")
        self.badge.add_css_class("caption")
        self.items = boxed_list()
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.card.add_css_class("card")
        for w in (self.badge, self.label, self.items, self.card):
            self.append(w)
        self.clear()

    def clear(self) -> None:
        self.label.set_text("")
        self.badge.set_text("")
        self.items.remove_all()
        self.items.set_visible(False)
        self._clear_card()

    def _clear_card(self) -> None:
        child = self.card.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.card.remove(child)
            child = nxt
        self.card.set_visible(False)

    def ask(self, query: str) -> None:
        self.clear()
        self.label.set_text("Thinking… (on this PC, offline)")
        run_async(lambda: assistant.ask(query), self.show, self._failed)

    def _failed(self, exc) -> None:
        self.label.set_text(f"Something went wrong: {exc}")

    def show(self, ans: assistant.Answer) -> None:
        self.clear()
        self.badge.set_text("Offline · nothing left this PC" if ans.offline else "Used the internet")
        self.label.set_text(ans.text)
        for it in ans.items:
            r = row(it.title, it.subtitle)
            if it.kind == "file":
                r.add_suffix(button("Open", lambda p=it.target: open_path(p)))
            elif it.kind == "setting":
                r.add_suffix(button("Open setting", lambda k=it.target: open_setting(k)))
            self.items.append(r)
        self.items.set_visible(bool(ans.items))
        if ans.proposal:
            self._show_proposal(ans.proposal)
        elif ans.kind == "undo":
            self._show_undo()

    def _show_proposal(self, p: actions.Proposal) -> None:
        self.card.set_visible(True)
        title = Gtk.Label(label=p.title, xalign=0)
        title.add_css_class("title-3")
        title.set_margin_top(12)
        title.set_margin_start(16)
        self.card.append(title)
        for line in p.changes:
            lbl = Gtk.Label(label=f"•  {line}", xalign=0, wrap=True)
            lbl.set_margin_start(16)
            self.card.append(lbl)
        note = Gtk.Label(label=p.undo_note, xalign=0)
        note.add_css_class("dim-label")
        note.set_margin_start(16)
        self.card.append(note)
        bar = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        bar.set_margin_end(12)
        bar.set_margin_bottom(12)
        bar.append(button("Cancel", self._cancel))
        bar.append(button("Approve", lambda: self._approve(p), "suggested-action"))
        self.card.append(bar)

    def _cancel(self) -> None:
        self._clear_card()
        self.label.set_text("Cancelled. Nothing was changed.")

    def _approve(self, p: actions.Proposal) -> None:
        self._clear_card()
        self.label.set_text(f"{p.title}…")

        def done(result):
            self.label.set_text(f"Done: {result.title}.")
            Toaster.show(f"Done: {result.title}", "Undo", self._undo)

        def failed(exc):
            self.label.set_text(f"Couldn't do that: {exc}. Nothing was changed.")
        run_async(lambda: actions.execute(p), done, failed)

    def _show_undo(self) -> None:
        self.card.set_visible(True)
        bar = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        for side in ("top", "bottom", "end"):
            getattr(bar, f"set_margin_{side}")(12)
        bar.append(button("Undo", self._undo, "suggested-action"))
        self.card.append(bar)

    def _undo(self) -> None:
        def done(last):
            self._clear_card()
            msg = f"Undone: {last.title}." if last else "There's nothing to undo."
            self.label.set_text(msg)
            Toaster.show(msg)
        run_async(actions.undo_last, done, Toaster.error)
