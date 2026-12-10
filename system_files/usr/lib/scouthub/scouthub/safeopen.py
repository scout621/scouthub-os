"""Safe Open: view an unknown file in a throwaway sandbox with no internet.

The file is copied into a temporary folder and opened with a viewer inside a
bubblewrap sandbox. The sandbox sees the system programs read-only, an empty
home folder, no network and no other files. When the viewer closes, the
temporary folder is deleted, so nothing the file does is kept.

This is a sandbox, not a virtual machine: it shares the Linux kernel with the
PC. It protects your files and network from the document, which covers
everyday risks; the blueprint's later release moves Safe Open to a lightweight
virtual machine for stronger isolation.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

VIEWERS = [
    ({".pdf", ".epub", ".djvu", ".xps", ".cbz"}, ["okular"]),
    ({".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg", ".heic"}, ["gwenview"]),
    ({".txt", ".md", ".csv", ".log", ".json", ".xml", ".html", ".htm", ".js", ".py", ".sh", ".bat",
      ".ps1", ".vbs", ".ini", ".cfg", ".reg"}, ["kwrite", "kate"]),
    ({".zip", ".tar", ".gz", ".xz", ".7z", ".rar", ".zst"}, ["ark"]),
]


def viewer_for(path: Path) -> list[str] | None:
    ext = path.suffix.lower()
    for exts, candidates in VIEWERS:
        if ext in exts:
            for c in candidates:
                if shutil.which(c):
                    return [c]
    return None


def sandbox_command(viewer: list[str], inner_file: str, workdir: Path,
                    uid: int | None = None, env: dict | None = None) -> list[str]:
    """Build the bubblewrap command line (pure, testable)."""
    env = env if env is not None else dict(os.environ)
    uid = os.getuid() if uid is None else uid
    run_dir = f"/run/user/{uid}"
    home = "/home/sandbox"
    wayland = env.get("WAYLAND_DISPLAY", "wayland-0")
    host_runtime = env.get("XDG_RUNTIME_DIR", run_dir)
    cmd = [
        "bwrap",
        "--unshare-all",            # no network, separate processes and users
        "--die-with-parent", "--new-session",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
        "--ro-bind", "/etc", "/etc",
        "--proc", "/proc", "--dev", "/dev",
        "--tmpfs", "/tmp", "--tmpfs", "/var", "--tmpfs", "/run",
        "--dir", run_dir, "--chmod", "0700", run_dir,
        "--ro-bind", f"{host_runtime}/{wayland}", f"{run_dir}/{wayland}",
        "--tmpfs", "/home", "--dir", home,
        "--bind", str(workdir), f"{home}/SafeOpen",
        "--chdir", f"{home}/SafeOpen",
        "--clearenv",
        "--setenv", "HOME", home,
        "--setenv", "XDG_RUNTIME_DIR", run_dir,
        "--setenv", "WAYLAND_DISPLAY", wayland,
        "--setenv", "QT_QPA_PLATFORM", "wayland",
        "--setenv", "GDK_BACKEND", "wayland",
        "--setenv", "LANG", env.get("LANG", "C.UTF-8"),
        "--setenv", "PATH", "/usr/bin",
        "--",
        *viewer, f"{home}/SafeOpen/{inner_file}",
    ]
    return cmd


def safe_open(path: Path, wait: bool = True) -> int:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if not shutil.which("bwrap"):
        raise RuntimeError("Safe Open needs bubblewrap (bwrap), which is missing from this image.")
    viewer = viewer_for(path)
    if not viewer:
        raise RuntimeError(f"Safe Open has no viewer for {path.suffix or 'this kind of'} files yet.")
    workdir = Path(tempfile.mkdtemp(prefix="scouthub-safeopen-"))
    try:
        inner = path.name
        shutil.copy2(path, workdir / inner)
        proc = subprocess.Popen(sandbox_command(viewer, inner, workdir))
        return proc.wait() if wait else 0
    finally:
        if wait:
            shutil.rmtree(workdir, ignore_errors=True)
