"""SCOUTHUB Home application window and entry point."""
from __future__ import annotations

import sys

from .common import Adw, Gio, Toaster
from . import pages

PAGES = [
    ("home", "Home", "go-home-symbolic", pages.HomePage),
    ("rewind", "Rewind", "document-open-recent-symbolic", pages.RewindPage),
    ("assistant", "Assistant", "dialog-question-symbolic", pages.AssistantPage),
    ("diagnostics", "Diagnostics", "utilities-system-monitor-symbolic", pages.DiagnosticsPage),
    ("apps", "Apps", "view-app-grid-symbolic", pages.AppsPage),
    ("tools", "Tools", "applications-utilities-symbolic", pages.ToolsPage),
]

WELCOME = ("Welcome to SCOUTHUB OS. Rewind is saving your files, every app runs in a sandbox, "
           "and the Assistant works offline. Start on the Assistant page by choosing which folders it may read.")


class HomeWindow(Adw.ApplicationWindow):
    def __init__(self, app, first_run: bool = False):
        super().__init__(application=app, title="SCOUTHUB Home", default_width=1100, default_height=780)
        self.stack = Adw.ViewStack()
        for name, title, icon, cls in PAGES:
            self.stack.add_titled_with_icon(cls(self), name, title, icon)
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        bottom = Adw.ViewSwitcherBar(stack=self.stack)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        if first_run:
            banner = Adw.Banner(title=WELCOME, revealed=True, button_label="Set up the Assistant")
            banner.connect("button-clicked", lambda b: (self.show_page("assistant"), b.set_revealed(False)))
            view.add_top_bar(banner)
        view.set_content(self.stack)
        view.add_bottom_bar(bottom)
        overlay = Adw.ToastOverlay(child=view)
        Toaster.overlay = overlay
        self.set_content(overlay)
        # narrow windows: switcher moves to the bottom
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 700sp"))
        bp.add_setter(bottom, "reveal", True)
        bp.add_setter(header, "show-title", False)
        self.add_breakpoint(bp)

    def show_page(self, name: str | None) -> None:
        if name and self.stack.get_child_by_name(name):
            self.stack.set_visible_child_name(name)


class HomeApp(Adw.Application):
    def __init__(self, palette: bool = False):
        app_id = "org.scouthub.Palette" if palette else "org.scouthub.Home"
        super().__init__(application_id=app_id, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.palette = palette
        self.first_run = False
        self.connect("command-line", self.on_command_line)

    def on_command_line(self, app, cmdline) -> int:
        args = cmdline.get_arguments()[1:]
        page = None
        if "--page" in args and args.index("--page") + 1 < len(args):
            page = args[args.index("--page") + 1]
        win = self.get_active_window()
        if self.palette:
            from .palette import Palette
            if win:
                win.close()
                return 0
            Palette(self).present()
            return 0
        if not win:
            win = HomeWindow(self, "--first-run" in args)
        win.show_page(page)
        win.present()
        return 0


WALLPAPER = "/usr/share/wallpapers/SCOUTHUB/contents/images/3840x2160.png"


def apply_branding() -> None:
    """First login: SCOUTHUB wallpaper (people can change it any time)."""
    import os
    import subprocess
    if os.path.exists(WALLPAPER):
        subprocess.run(["plasma-apply-wallpaperimage", WALLPAPER], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main(page: str | None = None, palette: bool = False, first_run: bool = False) -> int:
    argv = [sys.argv[0]]
    if page:
        argv += ["--page", page]
    if first_run:
        from ..util import user_config_dir
        marker = user_config_dir() / "welcomed"
        if marker.exists():
            return 0
        marker.write_text("1")
        argv.append("--first-run")
        apply_branding()
    return HomeApp(palette).run(argv)
