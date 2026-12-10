"""Offline Pack: get ready for travel or unreliable internet.

You choose files, folders, web pages and apps. SCOUTHUB:
- copies files that live on network shares or removable drives into the pack,
  so they're available without that connection;
- saves each web page as a single HTML file with its images built in;
- checks each app and lists what won't work offline,
then writes a report of what's ready and what isn't.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import re
import shutil
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

from .util import user_data_dir

NETWORK_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "fuse.rclone", "fuse.gvfsd-fuse",
              "davfs", "fuse.onedriver"}
ONLINE_APPS = {
    "com.spotify.Client": "Spotify plays only songs you downloaded in the app (Premium).",
    "com.slack.Slack": "Slack can't send or receive messages offline.",
    "com.discordapp.Discord": "Discord needs the internet.",
    "us.zoom.Zoom": "Zoom calls need the internet.",
    "com.microsoft.Teams": "Teams needs the internet.",
}
MAX_PAGE_BYTES = 25 * 1024 * 1024


@dataclass
class PackItem:
    kind: str           # file | page | app
    source: str
    status: str         # ready | copied | saved | limited | failed
    note: str = ""
    local: str = ""


@dataclass
class Pack:
    name: str
    created: str = ""
    items: list[PackItem] = field(default_factory=list)

    @property
    def folder(self) -> Path:
        return packs_root() / re.sub(r"[^\w\- ]+", "", self.name).strip()


def packs_root() -> Path:
    p = Path.home() / "Offline Packs"
    p.mkdir(exist_ok=True)
    return p


def mount_type(path: Path, mounts_text: str | None = None) -> str:
    """File system type of the mount holding `path` (from /proc/mounts)."""
    if mounts_text is None:
        try:
            mounts_text = Path("/proc/mounts").read_text()
        except OSError:
            return ""
    best, fstype = "", ""
    real = str(Path(path).resolve())
    for line in mounts_text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mnt = parts[1].replace("\\040", " ")
        if (real == mnt or real.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):
            best, fstype = mnt, parts[2]
    return fstype


def needs_copy(path: Path, mounts_text: str | None = None) -> str:
    """Why a file must be copied to be available offline, or '' if it's already local."""
    real = str(Path(path).resolve())
    if mount_type(path, mounts_text) in NETWORK_FS or "/gvfs/" in real:
        return "on a network share"
    if real.startswith(("/run/media/", "/media/", "/mnt/")):
        return "on a removable drive"
    return ""


class _Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images: list[str] = []
        self.styles: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img" and a.get("src"):
            self.images.append(a["src"])
        if tag == "link" and "stylesheet" in (a.get("rel") or "") and a.get("href"):
            self.styles.append(a["href"])


def _fetch(url: str, limit: int = MAX_PAGE_BYTES) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "SCOUTHUB-OS Offline Pack"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(limit + 1)
        if len(data) > limit:
            raise ValueError("page is larger than 25 MB")
        return data, r.headers.get_content_type() or ""


def inline_page(html: str, base_url: str, fetch=_fetch) -> tuple[str, int, int]:
    """Embed images and stylesheets into the page. Returns (html, embedded, failed)."""
    parser = _Assets()
    parser.feed(html)
    ok = bad = 0
    for href in dict.fromkeys(parser.styles):
        try:
            css, _t = fetch(urllib.parse.urljoin(base_url, href))
            pattern = re.compile(r"<link[^>]+href=[\"']" + re.escape(href) + r"[\"'][^>]*>", re.I)
            html = pattern.sub(lambda _m, c=css: "<style>" + c.decode("utf-8", "ignore") + "</style>", html, count=1)
            ok += 1
        except Exception:
            bad += 1
    for src in dict.fromkeys(parser.images):
        if src.startswith("data:"):
            continue
        try:
            data, ctype = fetch(urllib.parse.urljoin(base_url, src), 10 * 1024 * 1024)
            ctype = ctype if ctype.startswith("image/") else (mimetypes.guess_type(src)[0] or "image/png")
            uri = f"data:{ctype};base64,{base64.b64encode(data).decode()}"
            html = html.replace(f'"{src}"', f'"{uri}"').replace(f"'{src}'", f"'{uri}'")
            ok += 1
        except Exception:
            bad += 1
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S | re.I)
    return html, ok, bad


def save_page(url: str, dest_dir: Path, fetch=_fetch) -> PackItem:
    if not url.startswith(("http://", "https://")):
        return PackItem("page", url, "failed", "Only web addresses starting with http:// or https://")
    try:
        data, ctype = fetch(url)
    except Exception as exc:
        return PackItem("page", url, "failed", f"Couldn't download: {exc}")
    name = re.sub(r"[^\w\-]+", "-", urllib.parse.urlparse(url).netloc + urllib.parse.urlparse(url).path).strip("-")[:80]
    dest_dir.mkdir(parents=True, exist_ok=True)
    if "html" not in ctype:
        ext = mimetypes.guess_extension(ctype) or ""
        out = dest_dir / f"{name}{ext}"
        out.write_bytes(data)
        return PackItem("page", url, "saved", "Saved the file", str(out))
    html, ok, bad = inline_page(data.decode("utf-8", "ignore"), url, fetch)
    banner = (f'<div style="background:#fff3cd;padding:8px;font:14px sans-serif">Saved by SCOUTHUB '
              f'Offline Pack on {datetime.now():%-d %b %Y %H:%M} from {url}. Links and videos need the internet.</div>')
    html = re.sub(r"(<body[^>]*>)", r"\1" + banner.replace("\\", "\\\\"), html, count=1, flags=re.I) \
        if re.search(r"<body", html, re.I) else banner + html
    out = dest_dir / f"{name}.html"
    out.write_text(html, encoding="utf-8")
    note = "Text and images saved." + (f" {bad} parts couldn't be saved." if bad else "")
    note += " Videos, sign-in areas and live content won't work offline."
    return PackItem("page", url, "saved" if not bad else "limited", note, str(out))


def check_app(app_id: str, permissions_text: str | None = None) -> PackItem:
    if app_id in ONLINE_APPS:
        return PackItem("app", app_id, "limited", ONLINE_APPS[app_id])
    if permissions_text is not None and "network" not in permissions_text:
        return PackItem("app", app_id, "ready", "Doesn't use the internet.")
    return PackItem("app", app_id, "ready",
                    "Uses the internet for some features: anything that syncs or streams will wait until you're online.")


def build(name: str, files: list[str], urls: list[str], apps: list[str],
          fetch=_fetch, perms=None, mounts_text: str | None = None) -> Pack:
    pack = Pack(name, datetime.now().isoformat(timespec="seconds"))
    pack.folder.mkdir(parents=True, exist_ok=True)
    for f in files:
        p = Path(f)
        if not p.exists():
            pack.items.append(PackItem("file", f, "failed", "Not found"))
            continue
        why = needs_copy(p, mounts_text)
        if not why:
            pack.items.append(PackItem("file", f, "ready", "Already on this PC", f))
            continue
        dest = pack.folder / "files" / p.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.is_dir():
                shutil.copytree(p, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(p, dest)
            pack.items.append(PackItem("file", f, "copied", f"Was {why}; copied into the pack", str(dest)))
        except OSError as exc:
            pack.items.append(PackItem("file", f, "failed", f"Couldn't copy: {exc}"))
    for u in urls:
        pack.items.append(save_page(u, pack.folder / "pages", fetch))
    for a in apps:
        text = perms(a) if perms else None
        pack.items.append(check_app(a, text))
    (pack.folder / "pack.json").write_text(json.dumps(asdict(pack), indent=2))
    (pack.folder / "README.txt").write_text(report(pack))
    _index_add(pack)
    return pack


def report(pack: Pack) -> str:
    lines = [f"Offline Pack: {pack.name}", f"Prepared {pack.created}", ""]
    groups = {"ready": "Ready offline", "copied": "Copied into the pack", "saved": "Saved for offline reading",
              "limited": "Works only partly offline", "failed": "Not available offline"}
    for status, title in groups.items():
        items = [i for i in pack.items if i.status == status]
        if items:
            lines.append(title)
            lines += [f"  - {i.source}: {i.note}" for i in items]
            lines.append("")
    return "\n".join(lines)


def _index_add(pack: Pack) -> None:
    index = user_data_dir() / "offline-packs.json"
    try:
        known = json.loads(index.read_text())
    except (OSError, ValueError):
        known = []
    known = [k for k in known if k.get("name") != pack.name] + [{"name": pack.name, "folder": str(pack.folder),
                                                                  "created": pack.created}]
    index.write_text(json.dumps(known, indent=2))


def list_packs() -> list[dict]:
    try:
        return json.loads((user_data_dir() / "offline-packs.json").read_text())
    except (OSError, ValueError):
        return []
