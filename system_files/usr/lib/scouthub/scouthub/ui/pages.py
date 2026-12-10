"""The pages of SCOUTHUB Home: Home, Rewind, Assistant, Diagnostics, Apps, Tools."""
from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from .. import (actions, capsules, diagnostics, dictation, filetools, focus, leases, llm,
                offlinepack, receipts, resources, rewind, safeopen, search_index, spaces,
                switchcheck, timeline)
from ..util import human_ago, human_size
from .answer import AnswerView
from .common import (LEVEL_ICONS, Toaster, boxed_list, button, choose_file, confirm, group,
                     open_path, open_setting, page_scroller, placeholder, row, run_async, spawn)


def greeting(now: datetime | None = None) -> str:
    h = (now or datetime.now()).hour
    part = "morning" if h < 12 else "afternoon" if h < 18 else "evening"
    name = GLib.get_real_name() or os.environ.get("USER", "")
    first = name.split()[0] if name and name != "Unknown" else ""
    return f"Good {part}" + (f", {first}" if first else "")


def status_line() -> str:
    parts = []
    st = rewind.status()
    if st.supported and st.latest:
        parts.append(f"Rewind saved your files {human_ago(st.latest.created)}")
    elif st.supported:
        parts.append("Rewind is ready; the first save happens within 15 minutes")
    else:
        parts.append(f"Rewind is off: {st.reason}")
    if timeline.rollback_available():
        parts.append("the previous system version is ready if you need it")
    usage = shutil.disk_usage(Path.home())
    pct = 100 * usage.free / usage.total
    parts.append(f"{human_size(usage.free)} free" + (" (getting low)" if pct < 10 else ""))
    ends = focus.status()
    if ends:
        parts.append(f"Focus on until {ends:%H:%M}")
    text = ". ".join(parts) + "."
    return text[0].upper() + text[1:]


# =================================================================== Home ===

class HomePage(Adw.Bin):
    def __init__(self, win):
        super().__init__()
        self.win = win
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(32)
        clamp = Adw.Clamp(maximum_size=900, child=box)
        scroller = Gtk.ScrolledWindow(child=clamp, vexpand=True)
        self.set_child(scroller)

        hello = Gtk.Label(label=greeting(), xalign=0)
        hello.add_css_class("title-1")
        box.append(hello)
        self.status = Gtk.Label(label="Checking your PC…", xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        box.append(self.status)

        self.search = Gtk.SearchEntry(placeholder_text="Search files, settings and actions, or ask a question")
        self.search.connect("activate", lambda e: self.answer.ask(e.get_text()))
        box.append(self.search)
        self.answer = AnswerView()
        box.append(self.answer)

        self.recent = boxed_list()
        box.append(group("Recent files", "Files you used in the last 3 days", self.recent))
        self.caps = boxed_list()
        g = group("Projects", "Project Capsules reopen a project's files, folders, pages and apps together", self.caps)
        g.set_header_suffix(button("Save current work", self.save_capsule, "flat"))
        box.append(g)
        self.refresh()

    def refresh(self) -> None:
        run_async(status_line, self.status.set_text,
                  lambda e: self.status.set_text("Couldn't check the PC's status."))
        self.recent.remove_all()
        files = capsules.recent_files(hours=72)[:8]
        if not files:
            placeholder(self.recent, "No recent files yet")
        for p in files:
            r = row(Path(p).name, str(Path(p).parent))
            r.set_activatable(True)
            r.connect("activated", lambda _r, p=p: open_path(p))
            r.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            self.recent.append(r)
        self.caps.remove_all()
        caps = capsules.load_all()
        if not caps:
            placeholder(self.caps, "No projects yet. Click “Save current work” to make one.")
        for c in caps:
            r = row(c.name, f"{len(c.files)} files · {len(c.folders)} folders · {len(c.urls)} pages · {len(c.apps)} apps")
            r.add_suffix(button("Open", lambda c=c: self._open_capsule(c), "flat"))
            self.caps.append(r)

    def _open_capsule(self, c) -> None:
        problems = capsules.open_capsule(c)
        Toaster.show(f"Opened {c.name}" + (f" ({len(problems)} items missing)" if problems else ""))

    def save_capsule(self) -> None:
        files = capsules.recent_files(hours=3)
        if not files:
            Toaster.show("No files used in the last 3 hours to save.")
            return
        entry = Adw.EntryRow(title="Project name")
        dialog = Adw.AlertDialog(heading="Save current work as a project",
                                 body=f"{len(files)} files you used in the last 3 hours will be saved.")
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def respond(_d, resp):
            if resp == "save":
                name = entry.get_text().strip() or f"Project {datetime.now():%-d %b %H.%M}"
                capsules.save(capsules.Capsule(name, files=files))
                Toaster.show(f"Saved project “{name}”")
                self.refresh()
        dialog.connect("response", respond)
        dialog.present(self.win)


# ================================================================= Rewind ===

class RewindPage(Adw.Bin):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.status_row = row("Checking Rewind…", icon="document-open-recent-symbolic")
        status_list = boxed_list()
        status_list.append(self.status_row)

        pick = row("Get an earlier version of a file", "Choose a file to see the versions Rewind kept")
        pick.add_suffix(button("Choose file…", self.pick_file, "suggested-action"))
        status_list.append(pick)
        pick_dir = row("Get an earlier version of a whole folder", "Restores a copy next to the current folder")
        pick_dir.add_suffix(button("Choose folder…", self.pick_folder))
        status_list.append(pick_dir)

        self.versions = boxed_list()
        self.versions.set_visible(False)
        self.history = boxed_list()
        refresh = button("Refresh", self.refresh, "flat", "view-refresh-symbolic")
        g_hist = group("History", "System updates, app changes and file saves. "
                       "Undo creates no risk to your files.", self.history)
        g_hist.set_header_suffix(refresh)
        self.set_child(page_scroller(
            group("Rewind", "Your home folder is saved every 15 minutes. Restores never overwrite: "
                  "the old version is placed next to the current file.", status_list),
            group("Versions", "", self.versions), g_hist))
        self.refresh()

    def refresh(self) -> None:
        def load():
            return rewind.status(), timeline.build_timeline(80)

        def show(result):
            st, events = result
            if st.supported:
                latest = f"last save {human_ago(st.latest.created)}" if st.latest else "first save soon"
                self.status_row.set_title(f"Rewind is on · {len(st.snapshots)} points in time")
                self.status_row.set_subtitle(latest)
            else:
                self.status_row.set_title("Rewind is off for files")
                self.status_row.set_subtitle(st.reason)
            self.history.remove_all()
            if not events:
                placeholder(self.history, "No history yet")
            for e in events:
                icon = {"system": "system-software-update-symbolic", "app": "application-x-addon-symbolic",
                        "files": "folder-documents-symbolic",
                        "settings": "preferences-system-symbolic"}.get(e.kind)
                r = row(e.title, f"{e.when:%-d %b %Y %H:%M} · {e.detail}", icon)
                if e.undo:
                    r.add_suffix(button(e.undo_label, lambda e=e: self.undo_event(e), "flat"))
                self.history.append(r)
        run_async(load, show, Toaster.error)

    def pick_file(self) -> None:
        choose_file(self, "Choose a file to rewind", self.show_versions)

    def pick_folder(self) -> None:
        choose_file(self, "Choose a folder to rewind", self.show_folder_versions, folder=True)

    def show_folder_versions(self, folder: Path) -> None:
        self.versions.remove_all()
        self.versions.set_visible(True)
        try:
            versions = rewind.folder_versions(folder)
        except ValueError as exc:
            placeholder(self.versions, str(exc))
            return
        if not versions:
            placeholder(self.versions, f"No earlier versions of {folder.name} yet")
            return
        for v in versions:
            r = row(f"{folder.name} as of {v.snapshot.created:%-d %b %Y %H:%M}", f"{v.files} files",
                    "folder-open-recent-symbolic")
            r.add_suffix(button("Restore a copy", lambda v=v: self.restore_folder(v, folder)))
            self.versions.append(r)

    def restore_folder(self, version, folder: Path) -> None:
        run_async(lambda: rewind.restore_folder_copy(version, folder),
                  lambda dest: Toaster.show(f"Restored as “{dest.name}”", "Open", lambda: open_path(str(dest))),
                  Toaster.error)

    def show_versions(self, path: Path) -> None:
        self.versions.remove_all()
        self.versions.set_visible(True)
        try:
            versions = rewind.file_versions(path)
        except ValueError as exc:
            placeholder(self.versions, str(exc))
            return
        if not versions:
            placeholder(self.versions, f"No earlier versions of {path.name} yet")
            return
        for v in versions:
            r = row(f"{path.name} as of {v.mtime:%-d %b %Y %H:%M}",
                    f"{human_size(v.size)} · saved by Rewind {human_ago(v.snapshot.created)}",
                    "document-open-recent-symbolic")
            r.add_suffix(button("View", lambda v=v: open_path(str(v.path)), "flat"))
            r.add_suffix(button("Restore a copy", lambda v=v: self.restore(v, path)))
            self.versions.append(r)

    def restore(self, version, original: Path) -> None:
        try:
            dest = rewind.restore_copy(version, original)
        except OSError as exc:
            Toaster.error(exc)
            return
        Toaster.show(f"Restored as “{dest.name}”", "Open", lambda: open_path(str(dest)))

    def undo_event(self, e) -> None:
        if e.kind == "system":
            body = ("SCOUTHUB will start the previous system version at the next restart. "
                    "Your files and apps are not affected.")
        elif e.kind == "settings":
            body = ("The earlier version of this settings file is put back. Log out and in again to see "
                    "every change. The current version stays saved in Rewind.")
        elif e.undo_label == "Remove app":
            body = "The app is removed. Its data is kept, so reinstalling it brings your settings back."
        else:
            body = "The app goes back to its previous version. Your files are not affected."
        confirm(self.win, e.undo_label + "?", body, e.undo_label,
                lambda: run_async(lambda: subprocess.run(e.undo, check=True),
                                  lambda _r: (Toaster.show("Done. Restart to use the previous version."
                                                           if e.kind == "system" else "Done."),
                                              self.refresh()),
                                  Toaster.error),
                destructive=e.undo_label == "Remove app")


# ============================================================== Assistant ===

class AssistantPage(Adw.Bin):
    def __init__(self, win):
        super().__init__()
        self.win = win
        ask_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.entry = Gtk.SearchEntry(placeholder_text="Ask anything: “the invoice from March”, “make text bigger”…")
        self.entry.connect("activate", lambda e: self.answer.ask(e.get_text()))
        self.answer = AnswerView()
        ask_box.append(self.entry)
        ask_box.append(self.answer)

        self.folders = boxed_list()
        g_folders = group("Folders the Assistant may read",
                          "Only these folders are searched. The index stays on this PC.", self.folders)
        g_folders.set_header_suffix(button("Add folder…", self.add_folder, "flat"))

        idx = boxed_list()
        self.index_row = row("Search index", "Update after adding folders or many new files")
        self.index_row.add_suffix(button("Update now", self.reindex))
        self.index_row.add_suffix(button("Delete", self.delete_index, "flat"))
        idx.append(self.index_row)

        self.model = boxed_list()
        g_model = group("Language model (optional)",
                        "Needed only for summaries and answers about documents. Runs on this PC.", self.model)

        self.mode = Adw.ComboRow(title="Battery and speed",
                                 model=Gtk.StringList.new(["Use less battery", "Balanced", "Best answers"]))
        self.mode.set_selected({"battery": 0, "balanced": 1, "best": 2}.get(llm.load_config()["mode"], 1))
        self.mode.connect("notify::selected", self.mode_changed)
        prefs = boxed_list()
        prefs.append(self.mode)
        undo = row("Undo the Assistant's last action")
        undo.add_suffix(button("Undo", self.undo))
        prefs.append(undo)

        self.set_child(page_scroller(group("Ask", "Works offline. Online questions are labelled, never sent silently.", ask_box),
                                     g_folders, group("", "", idx), g_model, group("Settings", "", prefs)))
        self.refresh()

    def refresh(self) -> None:
        cfg = llm.load_config()
        self.folders.remove_all()
        if not cfg["folders"]:
            placeholder(self.folders, "No folders yet: the Assistant can't see any of your files")
        for f in cfg["folders"]:
            r = row(Path(f).name, f, "folder-symbolic")
            r.add_suffix(button("Remove", lambda f=f: self.remove_folder(f), "flat"))
            self.folders.append(r)
        self.model.remove_all()
        st = llm.engine_status(cfg)
        status = row("Status", st.describe(), "dialog-information-symbolic")
        self.model.append(status)
        if st.model:
            r = row("Remove the downloaded model", "Frees the disk space it uses")
            r.add_suffix(button("Remove", self.remove_model, "flat"))
            self.model.append(r)
        elif st.engine_installed:
            for m in llm.catalog():
                r = row(m["name"], f"{m['tier']} · {m['size']} · license {m['license']}")
                r.add_suffix(button("Download…", lambda m=m: self.download(m)))
                self.model.append(r)

    def add_folder(self) -> None:
        def chosen(path: Path):
            cfg = llm.load_config()
            cfg["folders"] = sorted(set(cfg["folders"]) | {str(path)})
            llm.save_config(cfg)
            self.refresh()
            self.reindex()
        choose_file(self, "Choose a folder the Assistant may read", chosen, folder=True)

    def remove_folder(self, folder: str) -> None:
        cfg = llm.load_config()
        cfg["folders"] = [f for f in cfg["folders"] if f != folder]
        llm.save_config(cfg)
        self.refresh()
        self.reindex()

    def reindex(self) -> None:
        folders = [Path(f) for f in llm.load_config()["folders"]]
        self.index_row.set_subtitle("Updating…")

        def progress(n):
            GLib.idle_add(self.index_row.set_subtitle, f"Updating… {n} files so far")
        run_async(lambda: search_index.build_index(folders, progress=progress),
                  lambda n: self.index_row.set_subtitle(f"Up to date · {n} new or changed files indexed"),
                  lambda e: self.index_row.set_subtitle(f"Couldn't update: {e}"))

    def delete_index(self) -> None:
        confirm(self.win, "Delete the search index?",
                "File search stops working until you update the index again. Your files are not touched.",
                "Delete", lambda: (search_index.delete_index(), self.index_row.set_subtitle("Deleted")), True)

    def download(self, m: dict) -> None:
        def start():
            self.model.remove_all()
            status = row(f"Downloading {m['name']}", "Starting…", "folder-download-symbolic")
            self.model.append(status)

            def progress(done, total):
                text = f"{human_size(done)} of {human_size(total)}" if total else human_size(done)
                GLib.idle_add(status.set_subtitle, text)
            run_async(lambda: llm.download(m, progress), lambda _p: (Toaster.show("Model ready"), self.refresh()),
                      lambda e: (Toaster.error(e), self.refresh()))
        confirm(self.win, f"Download {m['name']}?",
                f"{m['size']} from {m['url'].split('/')[2]}. License: {m['license']}. "
                "After this, the model runs entirely on this PC.", "Download", start)

    def remove_model(self) -> None:
        confirm(self.win, "Remove the language model?", "Summaries stop working until you download one again.",
                "Remove", lambda: (llm.remove_models(), self.refresh()), True)

    def mode_changed(self, combo, _param) -> None:
        cfg = llm.load_config()
        cfg["mode"] = ["battery", "balanced", "best"][combo.get_selected()]
        llm.save_config(cfg)

    def undo(self) -> None:
        run_async(actions.undo_last,
                  lambda last: Toaster.show(f"Undone: {last.title}" if last else "Nothing to undo"),
                  Toaster.error)


# ============================================================ Diagnostics ===

class DiagnosticsPage(Adw.Bin):
    CHECKS = [("Why is startup slow?", "startup", diagnostics.check_startup),
              ("Check my network", "network", diagnostics.check_network),
              ("Battery health", "battery", diagnostics.battery_findings),
              ("Memory", "memory", diagnostics.check_memory),
              ("Storage", "storage", diagnostics.check_storage),
              ("Drive health", "drives", diagnostics.check_drives),
              ("Heat and fans", "heat", diagnostics.heat_findings)]

    def __init__(self, win):
        super().__init__()
        self.win = win
        buttons = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3,
                              column_spacing=8, row_spacing=8)
        for label, _key, fn in self.CHECKS:
            buttons.append(button(label, lambda fn=fn, label=label: self.run(label, fn), "pill"))
        self.results = boxed_list()
        placeholder(self.results, "Choose a check above")
        report = boxed_list()
        self.private = Adw.SwitchRow(title="Include names and addresses",
                                     subtitle="Off: user name, PC name, network names and addresses are removed")
        report.append(self.private)
        save = row("Save a health report", "For a repair shop or helper. Nothing is sent anywhere.")
        save.add_suffix(button("Save…", self.save_report))
        report.append(save)
        note = Gtk.Label(label="The network check contacts your router, resolves fedoraproject.org and "
                         "opens one connection to 1.1.1.1.", xalign=0, wrap=True)
        note.add_css_class("dim-label")
        note.add_css_class("caption")
        self.set_child(page_scroller(group("Diagnostics", "Plain-English answers with a next step", buttons),
                                     group("Results", "", self.results), group("", "", note),
                                     group("Health report", "", report)))

    def run(self, label: str, fn) -> None:
        placeholder(self.results, f"{label}…")
        run_async(fn, self.show, Toaster.error)

    def show(self, findings) -> None:
        self.results.remove_all()
        if not findings:
            placeholder(self.results, "Nothing to report")
        for f in findings:
            sub = f.explanation + (f"\nNext step: {f.next_step}" if f.next_step else "")
            r = row(f.title, sub.strip(), LEVEL_ICONS.get(f.level))
            if f.action:
                r.add_suffix(button(f.action_label or "Fix", lambda f=f: self.run_action(f)))
            self.results.append(r)

    def run_action(self, f) -> None:
        confirm(self.win, f"{f.action_label}?", f.next_step, f.action_label, lambda: spawn(f.action))

    def save_report(self) -> None:
        def write(path: Path):
            def make():
                text = diagnostics.health_report(diagnostics.all_checks(), self.private.get_active())
                path.write_text(text)
                return path
            run_async(make, lambda p: Toaster.show(f"Saved {p.name}", "Open", lambda: open_path(str(p))),
                      Toaster.error)
        choose_file(self, "Save health report", write, save_name=f"SCOUTHUB-health-{datetime.now():%Y-%m-%d}.txt")


# =================================================================== Apps ===

DURATIONS = [("1 hour", 60), ("Until the end of today", -1), ("1 week", 7 * 24 * 60), ("Until I remove it", 0)]


def minutes_for(choice: int) -> int | None:
    _label, minutes = DURATIONS[choice]
    if minutes == -1:
        now = datetime.now()
        return max(1, int((now.replace(hour=23, minute=59, second=59) - now).total_seconds() // 60))
    return minutes or None


class AppsPage(Adw.Bin):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.apps = boxed_list()
        self.running = boxed_list()
        g_apps = group("Installed apps", "Install Receipts: what each app can access, temporary "
                       "permissions, internet blocking and removal", self.apps)
        g_apps.set_header_suffix(button("Refresh", self.refresh, "flat", "view-refresh-symbolic"))
        g_run = group("Open apps", "Memory use and limits. Limits end when the app closes.", self.running)
        g_run.set_header_suffix(button("Refresh", self.refresh_running, "flat", "view-refresh-symbolic"))
        self.set_child(page_scroller(g_apps, g_run))
        self.refresh()
        self.refresh_running()

    def refresh(self) -> None:
        placeholder(self.apps, "Loading apps…")

        def show(apps):
            self.apps.remove_all()
            if not apps:
                placeholder(self.apps, "No Flatpak apps installed")
            for app_id, name in apps:
                exp = Adw.ExpanderRow(title=name, subtitle=app_id, use_markup=False)
                exp.connect("notify::expanded", lambda e, _p, a=app_id: self.load_receipt(e, a)
                            if e.get_expanded() and not getattr(e, "_loaded", False) else None)
                self.apps.append(exp)
        run_async(receipts.installed_apps, show, Toaster.error)

    def load_receipt(self, exp: Adw.ExpanderRow, app_id: str) -> None:
        exp._loaded = True
        loading = row("Reading Install Receipt…")
        exp.add_row(loading)

        def show(rec: receipts.Receipt):
            exp.remove(loading)
            exp.set_subtitle(f"{rec.version} · {rec.installed_size} · from {rec.origin}")
            for level, words in rec.access:
                exp.add_row(row(words, "", LEVEL_ICONS.get(level)))
            state = leases.load_state()
            mine = [l for l in leases.active(state) if l.app_id == app_id]
            for l in mine:
                r = row(l.describe(), "Permission lease", "changes-allow-symbolic")
                r.add_suffix(button("End now", lambda k=l.kind: self.end_lease(app_id, k), "flat"))
                exp.add_row(r)
            blocked = any(l.kind == "no-internet" for l in mine)
            sw = Adw.SwitchRow(title="Block internet for this app", subtitle="Takes effect next time it opens",
                               active=blocked)
            sw.connect("notify::active", lambda s, _p: self.set_blocked(app_id, s.get_active()))
            exp.add_row(sw)
            combo = Adw.ComboRow(title="Allow for…", model=Gtk.StringList.new([d[0] for d in DURATIONS]))
            combo.add_suffix(button("Camera and mic", lambda: self.grant(app_id, "camera", combo.get_selected())))
            combo.add_suffix(button("A folder…", lambda: self.grant_folder(app_id, combo.get_selected())))
            exp.add_row(combo)
            rm = row("Remove this app")
            rm.add_suffix(button("Remove…", lambda: self.remove(rec), "destructive-action"))
            exp.add_row(rm)

        def failed(exc):
            exp.remove(loading)
            exp.add_row(row(f"Couldn't read the receipt: {exc}"))
        run_async(lambda: receipts.receipt_for(app_id), show, failed)

    def _after_lease(self, app_id: str, text: str) -> None:
        msg = text + (" Restart the app for this to take effect." if app_id in leases.running_apps() else "")
        Toaster.show(msg, timeout=6)
        self.refresh()

    def grant(self, app_id: str, kind: str, choice: int) -> None:
        run_async(lambda: leases.grant(app_id, kind, minutes_for(choice)),
                  lambda l: self._after_lease(app_id, f"Allowed: {l.describe()}."), Toaster.error)

    def grant_folder(self, app_id: str, choice: int) -> None:
        choose_file(self, "Choose the folder to share", lambda p: run_async(
            lambda: leases.grant(app_id, "folder", minutes_for(choice), str(p)),
            lambda l: self._after_lease(app_id, f"Allowed: {l.describe()}."), Toaster.error), folder=True)

    def end_lease(self, app_id: str, kind: str) -> None:
        run_async(lambda: leases.revoke(app_id, kind),
                  lambda _n: self._after_lease(app_id, "Access ended."), Toaster.error)

    def set_blocked(self, app_id: str, on: bool) -> None:
        if on:
            run_async(lambda: leases.grant(app_id, "no-internet", None),
                      lambda _l: self._after_lease(app_id, "Internet blocked."), Toaster.error)
        else:
            run_async(lambda: leases.revoke(app_id, "no-internet"),
                      lambda _n: self._after_lease(app_id, "Internet allowed again."), Toaster.error)

    def remove(self, rec: receipts.Receipt) -> None:
        def go(cmd, what):
            run_async(lambda: subprocess.run(cmd, check=True),
                      lambda _r: (Toaster.show(f"{rec.name} {what}."), self.refresh()), Toaster.error)
        confirm(self.win, f"Remove {rec.name}?",
                "Keep its data if you might install it again. Removing with data deletes its settings "
                "and files stored inside the app.",
                "Remove, keep data", lambda: go(rec.remove_cmd, "removed"),
                extra=("data", "Remove with data", lambda: go(rec.remove_with_data_cmd, "and its data removed")))

    def refresh_running(self) -> None:
        def show(apps):
            self.running.remove_all()
            if not apps:
                placeholder(self.running, "No app information available")
            for a in apps[:20]:
                limits = []
                if a.memory_max not in ("", "infinity"):
                    limits.append(f"memory limit {human_size(int(a.memory_max))}" if a.memory_max.isdigit() else "")
                if a.cpu_quota not in ("", "infinity"):
                    limits.append(f"processor limit {a.cpu_quota}")
                r = row(a.name, f"{a.memory_text} memory" + ("" if not any(limits) else " · " + ", ".join(filter(None, limits))))
                r.add_suffix(button("Limit…", lambda a=a: self.limit_dialog(a), "flat"))
                self.running.append(r)
        run_async(resources.list_apps, show, Toaster.error)

    def limit_dialog(self, app) -> None:
        mem = Adw.SpinRow.new_with_range(256, 65536, 256)
        mem.set_title("Memory limit (MB)")
        mem.set_value(2048)
        cpu = Adw.SpinRow.new_with_range(10, 800, 10)
        cpu.set_title("Processor limit (% of one core)")
        cpu.set_value(100)
        prio = Adw.ComboRow(title="Priority", model=Gtk.StringList.new(["Low", "Normal", "High"]))
        prio.set_selected(1)
        box = boxed_list()
        for w in (mem, cpu, prio):
            box.append(w)
        dialog = Adw.AlertDialog(heading=f"Limit {app.name}",
                                 body="If the app needs more memory than this, it may slow down or close.")
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clear", "Remove limits")
        dialog.add_response("apply", "Apply")
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)

        def respond(_d, resp):
            if resp == "apply":
                work = lambda: resources.set_limits(app.unit, int(mem.get_value()), int(cpu.get_value()),  # noqa: E731
                                                    ["low", "normal", "high"][prio.get_selected()])
            elif resp == "clear":
                work = lambda: resources.clear_limits(app.unit)  # noqa: E731
            else:
                return
            run_async(work, lambda _r: (Toaster.show("Limits updated"), self.refresh_running()), Toaster.error)
        dialog.connect("response", respond)
        dialog.present(self.win)


# ================================================================== Tools ===

class ToolsPage(Adw.Bin):
    def __init__(self, win):
        super().__init__()
        self.win = win

        focus_list = boxed_list()
        self.focus_minutes = Adw.SpinRow.new_with_range(5, 480, 5)
        self.focus_minutes.set_title("Focus for (minutes)")
        self.focus_minutes.set_value(60)
        self.focus_row = row("Focus", "")
        self.focus_btn = button("Start", self.toggle_focus, "suggested-action")
        self.focus_row.add_suffix(self.focus_btn)
        focus_list.append(self.focus_minutes)
        focus_list.append(self.focus_row)
        exc = row("Choose which apps may still interrupt", "Per-app setting: “Show in Do Not Disturb mode”")
        exc.add_suffix(button("Open", lambda: open_setting("kcm_notifications"), "flat"))
        focus_list.append(exc)
        self.update_focus()

        files = boxed_list()
        for title, sub, label, fn in [
            ("Safe Open", "Open an unknown file in a throwaway sandbox with no internet and no access to your files",
             "Choose file…", self.safe_open),
            ("Remove personal info before sharing", "Author names, GPS location, software details",
             "Choose file…", self.metadata),
            ("Where did this file come from?", "Source Trail: download address, dates, Rewind versions",
             "Choose file…", self.trail),
            ("Find duplicate files", "Identical files, even with different names", "Choose folder…", self.duplicates),
        ]:
            r = row(title, sub)
            r.add_suffix(button(label, fn))
            files.append(r)
        self.output = boxed_list()
        self.output.set_visible(False)

        self.cleanup = boxed_list()
        g_clean = group("Free up space", "See exactly what would be removed before anything is deleted", self.cleanup)
        g_clean.set_header_suffix(button("Check", self.refresh_cleanup, "flat", "view-refresh-symbolic"))
        placeholder(self.cleanup, "Click the refresh button to check")

        move = boxed_list()
        for title, sub, label, fn in [
            ("Switch Check", "Open the report from SwitchCheck.ps1 to see which Windows programs will work",
             "Open report…", self.switch_check),
            ("Move a project to another PC", "Export a Project Capsule with its files to one file",
             "Export…", self.export_capsule),
            ("Bring in a project", "Import a .scouthub file from another PC", "Import…", self.import_capsule),
        ]:
            r = row(title, sub)
            r.add_suffix(button(label, fn))
            move.append(r)

        # Offline Pack
        offline = boxed_list()
        r = row("Prepare an Offline Pack", "Choose files and web pages to have ready without internet. "
                "You get a list of anything that won't work offline.")
        r.add_suffix(button("New pack…", self.new_offline_pack))
        offline.append(r)
        self.packs = offline
        for pk in offlinepack.list_packs():
            pr = row(pk["name"], f"Prepared {pk['created'][:16].replace('T', ' ')}", "folder-download-symbolic")
            pr.add_suffix(button("Open", lambda f=pk["folder"]: open_path(f), "flat"))
            offline.append(pr)

        # Spaces (Work / Personal)
        self.spaces_list = boxed_list()
        g_spaces = group("Spaces", "Keep work and personal apart: each space has its own files, apps, "
                         "accounts and notifications. ~/Shared is the only folder both can use.", self.spaces_list)
        g_spaces.set_header_suffix(button("New space…", self.new_space, "flat"))
        self.refresh_spaces()

        # Dictation
        dict_list = boxed_list()
        self.dict_row = row("Dictation", dictation.status(), "audio-input-microphone-symbolic")
        dict_list.append(self.dict_row)
        if not dictation.model_path().exists() and dictation.engine():
            m = dictation.speech_model()
            dl = row(m["name"], f"{m['tier']} · {m['size']} · license {m['license']}")
            dl.add_suffix(button("Download…", lambda: self.download_speech(m)))
            dict_list.append(dl)
        else:
            go = row("Start or stop dictation", "Shortcut: Meta+H. The text is copied, ready to paste.")
            go.add_suffix(button("Dictate", self.dictate))
            dict_list.append(go)

        self.set_child(page_scroller(group("Focus", "Hold back notifications while you work", focus_list),
                                     group("Files", "", files), group("Result", "", self.output),
                                     g_clean, group("Offline", "", offline), g_spaces,
                                     group("Dictation", "Speak instead of typing. Works offline.", dict_list),
                                     group("Moving", "", move)))

    # offline pack
    def new_offline_pack(self) -> None:
        name = Adw.EntryRow(title="Pack name")
        urls = Adw.EntryRow(title="Web pages (separate with spaces)")
        files = capsules.recent_files(hours=24)
        box = boxed_list()
        for w in (name, urls):
            box.append(w)
        dialog = Adw.AlertDialog(heading="New Offline Pack",
                                 body=f"Includes the {len(files)} files you used today, plus the web pages you list. "
                                      "Pages are downloaded now.")
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("make", "Prepare")
        dialog.set_response_appearance("make", Adw.ResponseAppearance.SUGGESTED)

        def respond(_d, resp):
            if resp != "make":
                return
            title = name.get_text().strip() or f"Trip {datetime.now():%-d %b}"
            pages = urls.get_text().split()
            self.show_output(f"Preparing “{title}”…", [])

            def done(pack):
                self.show_output(f"Offline Pack “{pack.name}” is ready",
                                 [(i.source, f"{i.status}: {i.note}") for i in pack.items])
                op = row("Open the pack folder", str(pack.folder))
                op.add_suffix(button("Open", lambda: open_path(str(pack.folder)), "flat"))
                self.output.append(op)
            run_async(lambda: offlinepack.build(title, files, pages, []), done, Toaster.error)
        dialog.connect("response", respond)
        dialog.present(self.win)

    # spaces
    def refresh_spaces(self) -> None:
        self.spaces_list.remove_all()
        for sp in spaces.list_spaces():
            r = row(sp.label, f"{sp.username}" + (" · you're here now" if sp.current else ""),
                    "avatar-default-symbolic")
            if not sp.current:
                r.add_suffix(button("Switch", self.switch_space, "flat"))
            self.spaces_list.append(r)

    def switch_space(self) -> None:
        run_async(spaces.switch, None, Toaster.error)

    def new_space(self) -> None:
        import getpass
        label = Adw.EntryRow(title="Name, for example Work")
        pw = Adw.PasswordEntryRow(title="Password for the new space")
        box = boxed_list()
        box.append(label)
        box.append(pw)
        dialog = Adw.AlertDialog(heading="New space",
                                 body="A separate space with its own files, apps and accounts. "
                                      "Creating it asks for your administrator password.")
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("create", "Create")
        dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)

        def respond(_d, resp):
            if resp != "create":
                return
            name = label.get_text().strip() or "Work"
            user = spaces.suggested_username(getpass.getuser(), name)
            run_async(lambda: spaces.create_space(name, user, pw.get_text()),
                      lambda _r: (Toaster.show(f"Space “{name}” created. Use Switch to go there."),
                                  self.refresh_spaces()), Toaster.error)
        dialog.connect("response", respond)
        dialog.present(self.win)

    # dictation
    def download_speech(self, m: dict) -> None:
        def start():
            self.dict_row.set_subtitle("Downloading…")

            def progress(done, total):
                GLib.idle_add(self.dict_row.set_subtitle,
                              f"Downloading… {human_size(done)} of {human_size(total)}" if total else "Downloading…")
            run_async(lambda: llm.download(m, progress),
                      lambda _p: (self.dict_row.set_subtitle(dictation.status()), Toaster.show("Dictation is ready")),
                      Toaster.error)
        confirm(self.win, f"Download {m['name']}?", f"{m['size']} from {m['url'].split('/')[2]}. "
                f"License: {m['license']}. After this, dictation works offline.", "Download", start)

    def dictate(self) -> None:
        run_async(dictation.toggle, lambda _t: self.dict_row.set_subtitle(dictation.status()), Toaster.error)

    # focus
    def update_focus(self) -> None:
        ends = focus.status()
        self.focus_row.set_subtitle(f"On until {ends:%H:%M}" if ends else "Off")
        self.focus_btn.set_label("End focus" if ends else "Start")

    def toggle_focus(self) -> None:
        if focus.status():
            focus.stop()
        else:
            focus.start(int(self.focus_minutes.get_value()))
        GLib.timeout_add(600, lambda: (self.update_focus(), False)[1])

    # results area
    def show_output(self, title: str, lines: list[tuple[str, str]]) -> None:
        self.output.remove_all()
        self.output.set_visible(True)
        self.output.append(row(title, "", "dialog-information-symbolic"))
        for a, b in lines:
            self.output.append(row(a, b))

    def safe_open(self) -> None:
        def go(path: Path):
            Toaster.show(f"Opening {path.name} in Safe Open. It's deleted when the viewer closes.")
            run_async(lambda: safeopen.safe_open(path), None, Toaster.error)
        choose_file(self, "Choose a file to open safely", go)

    def metadata(self) -> None:
        def go(path: Path):
            def found(lines):
                self.show_output(f"Hidden details in {path.name}",
                                 [(l, "") for l in lines] or [("No personal details found", "")])
                if lines:
                    r = row("Make a cleaned copy", "The original is not changed")
                    r.add_suffix(button("Clean", lambda: run_async(
                        lambda: filetools.remove_metadata(path),
                        lambda p: Toaster.show(f"Saved {p.name}"), Toaster.error), "suggested-action"))
                    self.output.append(r)
            run_async(lambda: filetools.metadata_report(path), found, Toaster.error)
        choose_file(self, "Choose a file to check", go)

    def trail(self) -> None:
        def go(path: Path):
            try:
                n = len(rewind.file_versions(path))
            except ValueError:
                n = None
            self.show_output(f"Source Trail: {path.name}", filetools.source_trail(path, n).facts)
        choose_file(self, "Choose a file", go)

    def duplicates(self) -> None:
        def go(folder: Path):
            self.show_output(f"Looking for duplicates in {folder}…", [])

            def found(groups):
                self.output.remove_all()
                self.output.append(row(f"{len(groups)} groups of identical files", str(folder)))
                for g in groups[:30]:
                    r = row(g[0].name, f"{human_size(g[0].stat().st_size)} × {len(g)}: " +
                            ", ".join(str(p.relative_to(folder)) for p in g))
                    r.add_suffix(button("Keep one, trash others", lambda g=g: self.trash_extra(g), "flat"))
                    self.output.append(r)
            run_async(lambda: filetools.find_duplicates([folder]), found, Toaster.error)
        choose_file(self, "Choose a folder", go, folder=True)

    def trash_extra(self, g) -> None:
        keep, extra = g[0], g[1:]
        def move():
            for p in extra:
                subprocess.run(["gio", "trash", str(p)], check=False)
            Toaster.show(f"Moved {len(extra)} copies to Trash")
        confirm(self.win, f"Keep {keep.name} and move {len(extra)} copies to Trash?",
                "\n".join(str(p) for p in extra), "Move to Trash", move)

    # cleanup
    def refresh_cleanup(self) -> None:
        placeholder(self.cleanup, "Checking…")

        def show(items):
            self.cleanup.remove_all()
            if not items:
                placeholder(self.cleanup, "Nothing to clean up")
            for it in items:
                r = row(f"{it.title}: {human_size(it.size)}", it.note,
                        "user-trash-symbolic")
                r.add_suffix(button("Clean…", lambda it=it: self.clean(it)))
                self.cleanup.append(r)
        run_async(filetools.cleanup_plan, show, Toaster.error)

    def clean(self, it) -> None:
        confirm(self.win, f"Clean {it.title}?", f"Frees {human_size(it.size)}. {it.note}", "Clean",
                lambda: run_async(lambda: filetools.apply_cleanup(it),
                                  lambda _r: (Toaster.show("Cleaned"), self.refresh_cleanup()), Toaster.error),
                destructive=not it.reversible)

    # moving
    def switch_check(self) -> None:
        def go(path: Path):
            rated = switchcheck.rate(switchcheck.load_programs(path), switchcheck.load_db())
            counts = switchcheck.summary(rated)
            self.show_output("Switch Check: " + ", ".join(f"{n} {switchcheck.TIERS[t][0].lower()}"
                                                          for t, n in counts.items()), [])
            for r_ in rated:
                if r_.tier == "not-needed" and r_.advice.startswith("Windows system component"):
                    continue
                self.output.append(row(r_.product, f"{switchcheck.TIERS[r_.tier][0]} · {r_.advice}",
                                       {"native": "emblem-ok-symbolic", "web": "web-browser-symbolic",
                                        "blocked": "dialog-error-symbolic", "vm": "computer-symbolic",
                                        "unknown": "dialog-question-symbolic"}.get(r_.tier,
                                                                                    "dialog-information-symbolic")))
        choose_file(self, "Open SwitchCheck-report.json", go)

    def export_capsule(self) -> None:
        caps = capsules.load_all()
        if not caps:
            Toaster.show("Save a project on the Home page first.")
            return
        names = Gtk.StringList.new([c.name for c in caps])
        combo = Adw.ComboRow(title="Project", model=names)
        dialog = Adw.AlertDialog(heading="Export a project", body="Its files are copied into one .scouthub file.")
        box = boxed_list()
        box.append(combo)
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("next", "Choose where…")
        dialog.set_response_appearance("next", Adw.ResponseAppearance.SUGGESTED)

        def respond(_d, resp):
            if resp != "next":
                return
            cap = caps[combo.get_selected()]

            def write(dest: Path):
                def done(rep):
                    self.show_output(f"Exported “{cap.name}”: {len(rep.copied)} items",
                                     [(item, f"Not included: {why}") for item, why in rep.skipped])
                run_async(lambda: capsules.export_capsule(cap, dest), done, Toaster.error)
            choose_file(self, "Save project file", write, save_name=f"{capsules.slug(cap.name)}.scouthub")
        dialog.connect("response", respond)
        dialog.present(self.win)

    def import_capsule(self) -> None:
        def go(path: Path):
            def done(result):
                cap, rep = result
                lines = [(f"Missing app: {a}", f"Install with: flatpak install flathub {a}") for a in rep.missing_apps]
                lines += [(item, f"Skipped: {why}") for item, why in rep.skipped]
                self.show_output(f"Imported “{cap.name}” · {len(rep.copied)} files in ~/Capsules", lines)
            run_async(lambda: capsules.import_capsule(path), done, Toaster.error)
        choose_file(self, "Open a .scouthub file", go)
