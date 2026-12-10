"""Local file index for search-by-description. Only approved folders are indexed.

The index lives in the user's data folder (on SCOUTHUB's encrypted disk) and
never leaves the PC. Delete it at any time from the Assistant page.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .util import user_data_dir

TEXT_EXT = {".txt", ".md", ".csv", ".log", ".json", ".xml", ".html", ".htm", ".py", ".sh",
            ".ini", ".conf", ".yaml", ".yml", ".tex", ".rst", ".srt"}
ZIP_XML = {".odt": ["content.xml"], ".ods": ["content.xml"], ".odp": ["content.xml"],
           ".docx": ["word/document.xml"], ".xlsx": ["xl/sharedStrings.xml"],
           ".pptx": []}
SKIP_DIRS = {".git", "node_modules", ".cache", "__pycache__", ".var", ".local", ".scouthub-rewind",
             ".Trash-1000", "Trash"}
MAX_TEXT = 200_000
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
STOPWORDS = set("""a an the from of in on at to for with my me i find where is are was were
show open file files document documents that this it about last which what please named called
some any one by get can you""".split())

KIND_WORDS = {
    "photo": [".jpg", ".jpeg", ".png", ".heic", ".webp"], "picture": [".jpg", ".jpeg", ".png", ".heic", ".webp"],
    "image": [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"], "pdf": [".pdf"],
    "spreadsheet": [".ods", ".xlsx", ".xls", ".csv"], "presentation": [".odp", ".pptx", ".ppt"],
    "video": [".mp4", ".mkv", ".webm", ".mov"], "song": [".mp3", ".flac", ".ogg", ".m4a"],
    "music": [".mp3", ".flac", ".ogg", ".m4a"], "letter": [".odt", ".docx", ".doc", ".pdf"],
}


@dataclass
class Hit:
    path: str
    name: str
    snippet: str
    mtime: datetime
    size: int


def db_path() -> Path:
    return user_data_dir() / "index.sqlite"


def connect(path: Path | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(str(path or db_path()))
    con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS files USING fts5("
                "path UNINDEXED, name, body, mtime UNINDEXED, size UNINDEXED, "
                "tokenize='unicode61 remove_diacritics 2')")
    return con


def _strip_xml(data: bytes) -> str:
    text = data.decode("utf-8", errors="ignore")
    text = re.sub(r"<text:tab/>|<w:tab/>", " ", text)
    text = re.sub(r"</(text:p|w:p|a:p|si)>", "\n", text)
    return re.sub(r"<[^>]+>", " ", text)


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext in TEXT_EXT:
            with open(path, "rb") as fh:
                return fh.read(MAX_TEXT).decode("utf-8", errors="ignore")
        if ext in ZIP_XML:
            with zipfile.ZipFile(path) as z:
                names = ZIP_XML[ext] or [n for n in z.namelist()
                                         if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
                return " ".join(_strip_xml(z.read(n)) for n in names if n in z.namelist())[:MAX_TEXT]
        if ext == ".pdf" and shutil.which("pdftotext"):
            out = subprocess.run(["pdftotext", "-l", "20", "-q", str(path), "-"],
                                 capture_output=True, timeout=20)
            return out.stdout.decode("utf-8", errors="ignore")[:MAX_TEXT]
    except (OSError, zipfile.BadZipFile, KeyError, subprocess.TimeoutExpired):
        return ""
    return ""


def readable_name(path: Path) -> str:
    """'invoice_plumber-2026.pdf' -> 'invoice plumber 2026 pdf' (helps matching)."""
    return re.sub(r"[_\-.]+", " ", path.name)


def build_index(folders: list[Path], con: sqlite3.Connection | None = None,
                progress=None) -> int:
    """(Re)index approved folders. Unchanged files are skipped. Returns files indexed."""
    con = con or connect()
    known = {row[0]: row[1] for row in con.execute("SELECT path, mtime FROM files")}
    seen: set[str] = set()
    count = 0
    for folder in folders:
        folder = Path(folder).expanduser()
        if not folder.is_dir():
            continue
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for fname in files:
                if fname.startswith("."):
                    continue
                p = Path(root) / fname
                try:
                    st = p.stat()
                except OSError:
                    continue
                key = str(p)
                seen.add(key)
                if key in known and float(known[key]) == st.st_mtime:
                    continue
                con.execute("DELETE FROM files WHERE path = ?", (key,))
                con.execute("INSERT INTO files(path, name, body, mtime, size) VALUES (?,?,?,?,?)",
                            (key, readable_name(p), extract_text(p), st.st_mtime, st.st_size))
                count += 1
                if progress and count % 50 == 0:
                    progress(count)
    for gone in set(known) - seen:
        con.execute("DELETE FROM files WHERE path = ?", (gone,))
    con.commit()
    return count


def parse_query(query: str, now: datetime | None = None):
    """Split a description into search words, a date range and file kinds."""
    now = now or datetime.now()
    words = re.findall(r"[\w']+", query.lower())
    start = end = None
    kinds: list[str] = []
    terms: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if w in MONTHS and not (w == "may" and nxt in ("be", "have")):
            m = MONTHS[w]
            year = now.year if m <= now.month else now.year - 1
            if nxt.isdigit() and len(nxt) == 4:
                year = int(nxt)
                i += 1
            start = datetime(year, m, 1)
            end = datetime(year + (m == 12), m % 12 + 1, 1)
        elif w == "yesterday":
            day = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            start, end = day, day + timedelta(days=1)
        elif w == "today":
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + timedelta(days=1)
        elif w == "week" and i > 0 and words[i - 1] == "last":
            start, end = now - timedelta(days=7), now
        elif w == "month" and i > 0 and words[i - 1] == "last":
            start, end = now - timedelta(days=31), now
        elif w == "year" and i > 0 and words[i - 1] == "last":
            start, end = now - timedelta(days=366), now
        elif w.rstrip("s") in KIND_WORDS:
            kinds.extend(KIND_WORDS[w.rstrip("s")])
        elif w.isdigit() and len(w) == 4 and 1990 < int(w) < 2100 and start is None:
            start, end = datetime(int(w), 1, 1), datetime(int(w) + 1, 1, 1)
            terms.append(w)
        elif w not in STOPWORDS and len(w) > 1:
            terms.append(w)
        i += 1
    return terms, start, end, kinds


def search(query: str, con: sqlite3.Connection | None = None, limit: int = 10,
           now: datetime | None = None) -> list[Hit]:
    con = con or connect()
    terms, start, end, kinds = parse_query(query, now)
    if terms:
        fts = " OR ".join(f'"{t}"*' for t in terms)
        sql = ("SELECT path, name, snippet(files, 2, '«', '»', '…', 12), mtime, size "
               "FROM files WHERE files MATCH ? ORDER BY bm25(files, 0.0, 6.0, 1.0) LIMIT 200")
        rows = con.execute(sql, (fts,)).fetchall()
    else:
        rows = con.execute("SELECT path, name, '', mtime, size FROM files "
                           "ORDER BY CAST(mtime AS REAL) DESC LIMIT 200").fetchall()
    hits = []
    for path, name, snip, mtime, size in rows:
        when = datetime.fromtimestamp(float(mtime))
        if start and not (start <= when < end):
            continue
        if kinds and Path(path).suffix.lower() not in kinds:
            continue
        hits.append(Hit(path, Path(path).name, " ".join((snip or "").split()), when, int(size)))
        if len(hits) >= limit:
            break
    return hits


def passages(path: str, terms: list[str], con: sqlite3.Connection | None = None,
             max_chars: int = 1500) -> str:
    """Text around the search words in one file (for answers and the local model)."""
    con = con or connect()
    row = con.execute("SELECT body FROM files WHERE path = ?", (path,)).fetchone()
    if not row or not row[0]:
        return ""
    body = " ".join(row[0].split())
    low = body.lower()
    spans = []
    for t in terms:
        idx = low.find(t.lower())
        if idx >= 0:
            spans.append(body[max(0, idx - 300): idx + 500])
    text = " … ".join(spans) if spans else body[:max_chars]
    return text[:max_chars]


def delete_index() -> None:
    p = db_path()
    if p.exists():
        p.unlink()
