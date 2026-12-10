"""Shared building blocks for the SCOUTHUB interface."""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

LEVEL_ICONS = {
    "ok": "emblem-ok-symbolic",
    "info": "dialog-information-symbolic",
    "warning": "dialog-warning-symbolic",
    "problem": "dialog-error-symbolic",
    "high": "dialog-warning-symbolic",
    "medium": "dialog-information-symbolic",
    "low": "emblem-ok-symbolic",
}


def run_async(work, done=None, failed=None):
    """Run `work()` in a thread; call done(result) or failed(exc) in the UI thread."""
    def target():
        try:
            result = work()
        except Exception as exc:  # report every failure in plain words
            if failed:
                GLib.idle_add(failed, exc)
            return
        if done:
            GLib.idle_add(done, result)
    threading.Thread(target=target, daemon=True).start()


def row(title: str, subtitle: str = "", icon: str | None = None) -> Adw.ActionRow:
    r = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)
    r.set_subtitle_lines(4)
    if icon:
        r.add_prefix(Gtk.Image.new_from_icon_name(icon))
    return r


def button(label: str, callback, style: str | None = None, icon: str | None = None) -> Gtk.Button:
    b = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    if icon:
        b.set_icon_name(icon)
        b.set_tooltip_text(label)
    if style:
        b.add_css_class(style)
    b.connect("clicked", lambda *_: callback())
    return b


def boxed_list() -> Gtk.ListBox:
    lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lb.add_css_class("boxed-list")
    return lb


def group(title: str, description: str = "", child: Gtk.Widget | None = None) -> Adw.PreferencesGroup:
    g = Adw.PreferencesGroup(title=title, description=description)
    if child is not None:
        g.add(child)
    return g


def placeholder(lb: Gtk.ListBox, text: str) -> None:
    lb.remove_all()
    lb.append(row(text))


def open_path(path: str) -> None:
    Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)


def open_uri(uri: str) -> None:
    Gio.AppInfo.launch_default_for_uri(uri, None)


def open_setting(kcm: str) -> None:
    """Open a KDE settings page, or a SCOUTHUB Home page for 'scouthub:<page>'."""
    if kcm.startswith("scouthub:"):
        subprocess.Popen(["scouthub", "home", "--page", kcm.split(":", 1)[1]], start_new_session=True)
    else:
        subprocess.Popen(["systemsettings", kcm], start_new_session=True)


def spawn(cmd: list[str]) -> None:
    subprocess.Popen(cmd, start_new_session=True)


def confirm(parent: Gtk.Widget, heading: str, body: str, action_label: str, on_yes,
            destructive: bool = False, extra: tuple[str, str, object] | None = None) -> None:
    """Approval dialog. `extra` = (id, label, callback) for a second action."""
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", "Cancel")
    if extra:
        dialog.add_response(extra[0], extra[1])
        dialog.set_response_appearance(extra[0], Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.add_response("yes", action_label)
    dialog.set_response_appearance(
        "yes", Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")

    def on_response(_d, response):
        if response == "yes":
            on_yes()
        elif extra and response == extra[0]:
            extra[2]()
    dialog.connect("response", on_response)
    dialog.present(parent)


def choose_file(parent: Gtk.Widget, title: str, on_file, folder: bool = False, save_name: str | None = None) -> None:
    dialog = Gtk.FileDialog(title=title)
    if save_name:
        dialog.set_initial_name(save_name)

    def finished(d, result):
        try:
            if save_name:
                f = d.save_finish(result)
            elif folder:
                f = d.select_folder_finish(result)
            else:
                f = d.open_finish(result)
        except GLib.Error:
            return  # cancelled
        if f and f.get_path():
            on_file(Path(f.get_path()))

    window = parent.get_root() if hasattr(parent, "get_root") else parent
    if save_name:
        dialog.save(window, None, finished)
    elif folder:
        dialog.select_folder(window, None, finished)
    else:
        dialog.open(window, None, finished)


def page_scroller(*groups: Gtk.Widget) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage()
    for g in groups:
        page.add(g)
    return page


class Toaster:
    """Show short messages at the bottom of the window."""
    overlay: Adw.ToastOverlay | None = None

    @classmethod
    def show(cls, text: str, button_label: str | None = None, on_button=None, timeout: int = 4) -> None:
        if not cls.overlay:
            return
        toast = Adw.Toast(title=GLib.markup_escape_text(text), timeout=timeout)
        if button_label and on_button:
            toast.set_button_label(button_label)
            toast.connect("button-clicked", lambda *_: on_button())
        cls.overlay.add_toast(toast)

    @classmethod
    def error(cls, exc: Exception) -> None:
        cls.show(f"Couldn't finish: {exc}")
