"""`scouthub` command: every SCOUTHUB feature from the terminal."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _print_findings(findings) -> None:
    marks = {"ok": "✔", "info": "•", "warning": "!", "problem": "✘"}
    for f in findings:
        print(f"{marks.get(f.level, '•')} {f.title}")
        if f.explanation:
            print(f"    {f.explanation}")
        if f.next_step:
            print(f"    Next step: {f.next_step}")


def _confirm(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def cmd_rewind(a) -> int:
    from . import rewind
    if a.op == "snapshot":
        snap = rewind.create_snapshot(a.reason)
        print(f"Snapshot {snap.name} taken ({snap.reason}).")
        removed = rewind.prune()
        if removed:
            print(f"Removed {len(removed)} old snapshots.")
    elif a.op == "prune":
        print(f"Removed {len(rewind.prune())} old snapshots.")
    elif a.op == "list":
        st = rewind.status()
        if not st.supported:
            print(f"Rewind is not available: {st.reason}")
            return 1
        for s in st.snapshots:
            print(f"{s.created:%Y-%m-%d %H:%M}  {s.reason}")
    elif a.op == "versions":
        for v in rewind.file_versions(Path(a.path)):
            print(f"{v.mtime:%Y-%m-%d %H:%M}  {v.size:>10} bytes  (snapshot {v.snapshot.name})")
    elif a.op == "folder-versions":
        for v in rewind.folder_versions(Path(a.path)):
            print(f"{v.snapshot.created:%Y-%m-%d %H:%M}  {v.files} files  (snapshot {v.snapshot.name})")
    elif a.op == "restore-folder":
        versions = rewind.folder_versions(Path(a.path))
        chosen = next((v for v in versions if v.snapshot.name == a.snapshot), None) if a.snapshot \
            else (versions[0] if versions else None)
        if not chosen:
            print("No earlier version found.")
            return 1
        print(f"Restored a copy: {rewind.restore_folder_copy(chosen, Path(a.path))}")
    elif a.op == "restore":
        target = Path(a.path)
        versions = rewind.file_versions(target)
        chosen = next((v for v in versions if v.snapshot.name == a.snapshot), None) if a.snapshot \
            else (versions[0] if versions else None)
        if not chosen:
            print("No earlier version found.")
            return 1
        print(f"Restored a copy: {rewind.restore_copy(chosen, target)}")
    return 0


def cmd_timeline(a) -> int:
    from . import timeline
    for e in timeline.build_timeline(a.limit):
        undo = f"  [{e.undo_label}]" if e.undo_label else ""
        print(f"{e.when:%Y-%m-%d %H:%M}  {e.title}{undo}\n                  {e.detail}")
    return 0


def cmd_diag(a) -> int:
    from . import diagnostics as d
    if a.what == "report":
        text = d.health_report(d.all_checks(), include_private=a.private)
        out = Path(a.output or Path.home() / f"SCOUTHUB-health-{__import__('datetime').date.today()}.txt")
        out.write_text(text)
        print(text)
        print(f"Saved to {out}" + ("" if a.private else " (private details removed)"))
        return 0
    checks = {"startup": d.check_startup, "network": d.check_network, "memory": d.check_memory,
              "storage": d.check_storage, "battery": d.battery_findings, "drives": d.check_drives,
              "heat": d.heat_findings}
    _print_findings(checks[a.what]())
    return 0


def cmd_ask(a) -> int:
    from . import actions, assistant
    ans = assistant.ask(" ".join(a.query))
    print(ans.text)
    for it in ans.items:
        print(f"  • {it.title}" + (f" — {it.subtitle}" if it.subtitle else ""))
    if ans.proposal:
        p = ans.proposal
        print(f"\n{p.title}")
        for c in p.changes:
            print(f"  - {c}")
        print(f"  {p.undo_note}")
        if _confirm("Approve?"):
            actions.execute(p)
            print("Done. Say 'undo' to reverse it.")
    if ans.kind == "undo" and _confirm("Undo it?"):
        last = actions.undo_last()
        print(f"Undid: {last.title}" if last else "Nothing to undo.")
    return 0


def cmd_index(a) -> int:
    from . import llm, search_index
    cfg = llm.load_config()
    if a.add:
        cfg["folders"] = sorted(set(cfg["folders"]) | {str(Path(p).expanduser().resolve()) for p in a.add})
        llm.save_config(cfg)
    if a.remove:
        drop = {str(Path(p).expanduser().resolve()) for p in a.remove}
        cfg["folders"] = [f for f in cfg["folders"] if f not in drop]
        llm.save_config(cfg)
    if a.delete:
        search_index.delete_index()
        print("Search index deleted.")
        return 0
    if not cfg["folders"]:
        print("No folders approved. Add one: scouthub index --add ~/Documents")
        return 1
    n = search_index.build_index([Path(f) for f in cfg["folders"]])
    print(f"Indexed {n} new or changed files in: {', '.join(cfg['folders'])}")
    return 0


def cmd_model(a) -> int:
    from . import llm
    if a.op == "status":
        print(llm.engine_status().describe())
        return 0
    if a.op == "list":
        for m in llm.catalog():
            print(f"{m['id']}: {m['name']} · {m['size']} · {m['license']} · {m['tier']}")
        return 0
    if a.op == "download":
        m = next((m for m in llm.catalog() if m["id"] == a.id), None)
        if not m:
            print("Unknown model. See: scouthub model list")
            return 1
        print(f"This downloads {m['name']} ({m['size']}, license {m['license']}) from:\n  {m['url']}")
        if not _confirm("Download now?"):
            return 1

        def progress(done, total):
            pct = f"{100 * done // total}%" if total else f"{done // (1 << 20)} MB"
            print(f"\r  {pct}", end="", flush=True)
        llm.download(m, progress)
        print("\nModel ready. The Assistant can now summarize approved documents.")
        return 0
    if a.op == "remove":
        llm.remove_models()
        print("Models removed.")
    if a.op == "idle-check":
        if llm.idle_check():
            print("Model unloaded (idle).")
    return 0


def cmd_receipt(a) -> int:
    from . import receipts
    if not a.app:
        for app_id, name in receipts.installed_apps():
            print(f"{name:30} {app_id}")
        return 0
    r = receipts.receipt_for(a.app)
    print(f"{r.name} {r.version}\n  {r.app_id} · {r.installed_size} · from {r.origin} ({r.installation})")
    print(f"  Runtime: {r.runtime}\n  Access:")
    for level, words in r.access:
        print(f"    [{level}] {words}")
    print(f"  Remove: {' '.join(r.remove_cmd)}")
    return 0


def cmd_lease(a) -> int:
    from . import leases
    if a.op == "list":
        for l in leases.active(leases.load_state()):
            print(f"{l.app_id}: {l.describe()}")
    elif a.op == "grant":
        l = leases.grant(a.app, a.kind, a.minutes, a.path or "")
        print(f"{a.app}: {l.describe()}")
        if a.app in leases.running_apps():
            print("The app is open: restart it for this to take effect.")
    elif a.op == "revoke":
        print(f"Ended {leases.revoke(a.app, a.kind)} lease(s). Restart the app for this to take effect.")
    elif a.op == "expire":
        for l in leases.expire():
            print(f"Ended: {l.app_id} {l.kind}")
    return 0


def cmd_focus(a) -> int:
    from . import focus
    if a.minutes == 0:
        print("Focus ended." if focus.stop() else "Focus was not on.")
    else:
        focus.start(a.minutes)
        print(f"Focus on for {a.minutes} minutes.")
    return 0


def cmd_limits(a) -> int:
    from . import resources
    if not a.unit:
        for app in resources.list_apps():
            print(f"{app.name:28} {app.memory_text:>10}  {app.unit}")
        return 0
    if a.clear:
        resources.clear_limits(a.unit)
    else:
        resources.set_limits(a.unit, a.memory, a.cpu, a.priority)
    print("Limits updated (until the app closes).")
    return 0


def cmd_safeopen(a) -> int:
    from . import safeopen
    return safeopen.safe_open(Path(a.file))


def cmd_capsule(a) -> int:
    from . import capsules
    if a.op == "list":
        for c in capsules.load_all():
            print(f"{c.name}: {len(c.files)} files, {len(c.folders)} folders, {len(c.urls)} pages, {len(c.apps)} apps")
    elif a.op == "save":
        files = a.files or capsules.recent_files()
        c = capsules.Capsule(a.name, files=[str(Path(f).resolve()) for f in files],
                             folders=[str(Path(f).resolve()) for f in (a.folders or [])],
                             urls=a.urls or [], apps=a.apps or [])
        print(f"Saved {capsules.save(c)}")
    elif a.op == "open":
        c = next((c for c in capsules.load_all() if c.name == a.name), None)
        if not c:
            print("No capsule with that name.")
            return 1
        for p in capsules.open_capsule(c):
            print(p)
    elif a.op == "export":
        c = next((c for c in capsules.load_all() if c.name == a.name), None)
        if not c:
            print("No capsule with that name.")
            return 1
        rep = capsules.export_capsule(c, Path(a.dest))
        print(f"Exported {len(rep.copied)} items to {a.dest}")
        for item, why in rep.skipped:
            print(f"  Not included: {item} ({why})")
    elif a.op == "import":
        c, rep = capsules.import_capsule(Path(a.dest))
        print(f"Imported capsule '{c.name}' ({len(rep.copied)} files).")
        for app in rep.missing_apps:
            print(f"  Missing app: {app}  → flatpak install flathub {app}")
        for item, why in rep.skipped:
            print(f"  Skipped: {item} ({why})")
    return 0


def cmd_files(a) -> int:
    from . import filetools, rewind
    from .util import human_size
    if a.op == "trail":
        try:
            n = len(rewind.file_versions(Path(a.path)))
        except ValueError:
            n = None
        for label, value in filetools.source_trail(Path(a.path), n).facts:
            print(f"{label}: {value}")
    elif a.op == "duplicates":
        for g in filetools.find_duplicates([Path(p) for p in (a.paths or [Path.home()])])[:30]:
            print(f"{human_size(g[0].stat().st_size)} × {len(g)}")
            for p in g:
                print(f"   {p}")
    elif a.op == "cleanup":
        plan = filetools.cleanup_plan()
        print(filetools.describe_plan(plan))
        for item in plan:
            if _confirm(f"Clean '{item.title}' ({human_size(item.size)})?"):
                filetools.apply_cleanup(item)
    elif a.op == "metadata":
        for p in a.paths:
            for line in filetools.metadata_report(Path(p)):
                print(f"  {line}")
            if _confirm(f"Make a cleaned copy of {p}?"):
                print(f"  → {filetools.remove_metadata(Path(p))}")
    return 0


def cmd_switch(a) -> int:
    from . import switchcheck
    print(switchcheck.report_text(switchcheck.rate(switchcheck.load_programs(Path(a.file)),
                                                   switchcheck.load_db())))
    return 0


def cmd_dictate(_a) -> int:
    from . import dictation
    text = dictation.toggle()
    if text:
        print(text)
    return 0


def cmd_spaces(a) -> int:
    from . import spaces
    import getpass
    if a.op == "list":
        for sp in spaces.list_spaces():
            print(f"{sp.label:20} {sp.username}" + ("  (current)" if sp.current else ""))
    elif a.op == "create":
        name = a.name or "Work"
        user = spaces.suggested_username(getpass.getuser(), name)
        pw = getpass.getpass(f"Password for the new space '{name}' ({user}): ")
        spaces.create_space(name, user, pw)
        print(f"Created space {name} ({user}). Switch with: scouthub spaces switch")
    elif a.op == "switch":
        spaces.switch()
    return 0


def cmd_offline(a) -> int:
    from . import capsules, offlinepack
    if a.op == "list":
        for pk in offlinepack.list_packs():
            print(f"{pk['name']}: {pk['folder']}")
        return 0
    files = a.files if a.files is not None else capsules.recent_files(hours=24)
    pack = offlinepack.build(a.name or "Offline Pack", [str(Path(f).resolve()) for f in files],
                             a.urls or [], a.apps or [])
    print(offlinepack.report(pack))
    print(f"Saved in {pack.folder}")
    return 0


def cmd_ui(a) -> int:
    from .ui import app
    return app.main(page=getattr(a, "page", None), palette=a.cmd == "palette",
                    first_run=getattr(a, "first_run", False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="scouthub", description="SCOUTHUB OS tools")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("home", help="open SCOUTHUB Home")
    s.add_argument("--page", default=None)
    s.add_argument("--first-run", action="store_true")
    s.set_defaults(func=cmd_ui)
    s = sub.add_parser("palette", help="open the command palette")
    s.set_defaults(func=cmd_ui, page=None)

    s = sub.add_parser("rewind", help="file snapshots")
    s.add_argument("op", choices=["snapshot", "prune", "list", "versions", "restore",
                                  "folder-versions", "restore-folder"])
    s.add_argument("path", nargs="?")
    s.add_argument("--snapshot")
    s.add_argument("--reason", default="scheduled")
    s.set_defaults(func=cmd_rewind)

    s = sub.add_parser("timeline", help="history of system, app and file changes")
    s.add_argument("--limit", type=int, default=40)
    s.set_defaults(func=cmd_timeline)

    s = sub.add_parser("diag", help="plain-English diagnostics")
    s.add_argument("what", choices=["startup", "network", "memory", "storage", "battery", "drives",
                                    "heat", "report"])
    s.add_argument("--private", action="store_true", help="keep names and addresses in the report")
    s.add_argument("--output")
    s.set_defaults(func=cmd_diag)

    s = sub.add_parser("ask", help="ask the offline Assistant")
    s.add_argument("query", nargs="+")
    s.set_defaults(func=cmd_ask)

    s = sub.add_parser("index", help="update the file search index")
    s.add_argument("--add", nargs="*")
    s.add_argument("--remove", nargs="*")
    s.add_argument("--delete", action="store_true")
    s.set_defaults(func=cmd_index)

    s = sub.add_parser("model", help="manage the optional local language model")
    s.add_argument("op", choices=["status", "list", "download", "remove", "idle-check"])
    s.add_argument("id", nargs="?")
    s.set_defaults(func=cmd_model)

    s = sub.add_parser("receipt", help="Install Receipt for an app")
    s.add_argument("app", nargs="?")
    s.set_defaults(func=cmd_receipt)

    s = sub.add_parser("lease", help="Permission Leases")
    s.add_argument("op", choices=["list", "grant", "revoke", "expire"])
    s.add_argument("app", nargs="?")
    s.add_argument("--kind", choices=["camera", "microphone", "folder", "internet", "no-internet"])
    s.add_argument("--minutes", type=int)
    s.add_argument("--path")
    s.set_defaults(func=cmd_lease)

    s = sub.add_parser("focus", help="Focus mode (0 = end)")
    s.add_argument("minutes", type=int)
    s.set_defaults(func=cmd_focus)

    s = sub.add_parser("limits", help="Resource Controls for open apps")
    s.add_argument("unit", nargs="?")
    s.add_argument("--memory", type=int, help="MB")
    s.add_argument("--cpu", type=int, help="percent of one core")
    s.add_argument("--priority", choices=["low", "normal", "high"])
    s.add_argument("--clear", action="store_true")
    s.set_defaults(func=cmd_limits)

    s = sub.add_parser("safe-open", help="open a file in a throwaway sandbox")
    s.add_argument("file")
    s.set_defaults(func=cmd_safeopen)

    s = sub.add_parser("capsule", help="Project Capsules and Workspace Transfer")
    s.add_argument("op", choices=["list", "save", "open", "export", "import"])
    s.add_argument("name", nargs="?")
    s.add_argument("--files", nargs="*")
    s.add_argument("--folders", nargs="*")
    s.add_argument("--urls", nargs="*")
    s.add_argument("--apps", nargs="*")
    s.add_argument("--dest")
    s.set_defaults(func=cmd_capsule)

    s = sub.add_parser("files", help="Source Trail, duplicates, cleanup, metadata")
    s.add_argument("op", choices=["trail", "duplicates", "cleanup", "metadata"])
    s.add_argument("paths", nargs="*")
    s.set_defaults(func=cmd_files)

    s = sub.add_parser("dictate", help="start or stop offline dictation (Meta+H)")
    s.set_defaults(func=cmd_dictate)

    s = sub.add_parser("spaces", help="Work/Personal spaces")
    s.add_argument("op", choices=["list", "create", "switch"])
    s.add_argument("name", nargs="?")
    s.set_defaults(func=cmd_spaces)

    s = sub.add_parser("offline-pack", help="prepare files and web pages for no internet")
    s.add_argument("op", choices=["build", "list"])
    s.add_argument("name", nargs="?")
    s.add_argument("--files", nargs="*")
    s.add_argument("--urls", nargs="*")
    s.add_argument("--apps", nargs="*")
    s.set_defaults(func=cmd_offline)

    s = sub.add_parser("switch-check", help="rate a Windows PC's programs")
    s.add_argument("file")
    s.set_defaults(func=cmd_switch)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "files" and args.op == "trail":
        if not args.paths:
            print("usage: scouthub files trail FILE")
            return 2
        args.path = args.paths[0]
    if args.cmd == "lease" and args.op in ("grant", "revoke") and not args.app:
        print("Name the app id, e.g. org.mozilla.firefox")
        return 2
    if args.cmd == "lease" and args.op == "grant" and not args.kind:
        print("Choose --kind camera, microphone, folder, internet or no-internet")
        return 2
    try:
        return args.func(args) or 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # show a plain message instead of a traceback
        if os.environ.get("SCOUTHUB_DEBUG"):
            raise
        print(f"SCOUTHUB: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
