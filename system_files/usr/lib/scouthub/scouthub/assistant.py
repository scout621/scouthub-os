"""The offline Assistant: decides what a request is and answers it locally.

It can: find files by description, find settings by the outcome wanted,
explain error messages, answer questions about approved documents (with a
local model, or by quoting matching passages without one), and propose one of
the fixed actions in scouthub.actions for the user to approve. Anything that
needs current online information is labelled as such and never fetched
silently.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import actions, errors, llm, search_index
from .util import data_file

ONLINE_RE = re.compile(
    r"\b(weather|forecast|news|headlines|stock|share price|exchange rate|bitcoin|score|"
    r"who won|traffic|flight status|train times?|opening hours|latest version|election|"
    r"today'?s (news|price|weather|match|game))\b", re.I)
DOC_RE = re.compile(r"^(summari[sz]e|what (does|do|did) (my|the)|according to|in my .* what|"
                    r"tell me what .* says|what('s| is) in my)", re.I)


@dataclass
class Item:
    title: str
    subtitle: str = ""
    kind: str = ""        # file | setting | step
    target: str = ""      # path or kcm module


@dataclass
class Answer:
    kind: str             # online | action | undo | settings | error | files | document | help
    text: str
    items: list[Item] = field(default_factory=list)
    proposal: actions.Proposal | None = None
    offline: bool = True


def settings_catalog() -> list[dict]:
    return json.loads(data_file("settings.json").read_text())


def match_settings(query: str, limit: int = 3) -> list[tuple[int, dict]]:
    q = " " + " ".join(re.findall(r"[\w'-]+", query.lower())) + " "
    scored = []
    for entry in settings_catalog():
        score = 0
        for phrase in entry["words"]:
            if f" {phrase} " in q:
                score += 3 if " " in phrase else 2
        for tok in re.findall(r"\w+", entry["title"].lower()):
            if len(tok) > 3 and f" {tok} " in q:
                score += 1
        if score:
            scored.append((score, entry))
    scored.sort(key=lambda x: -x[0])
    return scored[:limit]


def _app_by_name(name: str) -> str | None:
    from . import receipts
    name = name.lower().strip()
    for app_id, title in receipts.installed_apps():
        if name and (name in title.lower() or name in app_id.lower()):
            return app_id
    return None


def detect_action(query: str) -> actions.Proposal | None:
    q = query.lower().strip()
    m = re.search(r"\bvolume\b.*?(\d{1,3})\s*%?|\b(\d{1,3})\s*%?\s*volume\b", q)
    if m:
        return actions.propose("volume", {"percent": int(m.group(1) or m.group(2))})
    if re.search(r"\b(unmute|sound (back )?on)\b", q):
        return actions.propose("mute", {"on": False})
    if re.search(r"\b(mute|silence|sound off)\b", q):
        return actions.propose("mute", {"on": True})
    if re.search(r"\b(dark (mode|theme|look)|too bright)\b", q):
        return actions.propose("theme", {"dark": True})
    if re.search(r"\blight (mode|theme|look)\b", q):
        return actions.propose("theme", {"dark": False})
    m = re.search(r"\bfocus\b(?:.*?(\d+)\s*(min|minute|minutes|h|hour|hours))?", q)
    if m and not q.startswith(("what", "how")):
        n = int(m.group(1)) if m.group(1) else 60
        if m.group(2) and m.group(2).startswith("h"):
            n *= 60
        return actions.propose("focus", {"minutes": n})
    m = re.search(r"\b(block|stop|pause) (the )?(internet|network)( access)? (for|of) (.+)$", q)
    if m:
        app = _app_by_name(m.group(6))
        if app:
            return actions.propose("block-internet", {"app_id": app})
    return None


def ask(query: str, use_model: bool = True) -> Answer:
    query = query.strip()
    if not query:
        return Answer("help", HELP)

    if ONLINE_RE.search(query) and not search_index.parse_query(query)[1]:
        return Answer("online", "This needs current online information, and SCOUTHUB's Assistant "
                      "works offline. Open the web browser to look it up. Nothing was sent anywhere.",
                      offline=True)

    if re.fullmatch(r"(undo|undo that|take that back)[.!]?", query.lower()):
        last = actions.history()[-1:] or None
        if not last:
            return Answer("help", "There's nothing from the Assistant to undo.")
        return Answer("undo", f"Undo “{last[0].title}”?")

    proposal = detect_action(query)
    if proposal:
        return Answer("action", "Here's what I would change. Nothing happens until you approve.",
                      proposal=proposal)

    if errors.looks_like_error(query) and (len(query) > 25 or query.lower().startswith(("explain", "what does", "why"))):
        found = errors.explain(query)
        if found:
            items = [Item(e.meaning, "Next step: " + e.next_step, "step") for e in found[:3]]
            return Answer("error", "Here's what that error most likely means.", items)

    if DOC_RE.search(query):
        return _document_answer(query, use_model)

    settings = match_settings(query)
    hits = []
    try:
        hits = search_index.search(query, limit=8)
    except Exception:  # index missing or unreadable
        hits = []
    if settings and settings[0][0] >= 2 and (not hits or settings[0][0] >= 3):
        items = [Item(e["title"], e["technical"], "setting", e["kcm"]) for _s, e in settings]
        return Answer("settings", "These settings match what you described.", items)
    if hits:
        items = [Item(h.name, f"{h.mtime:%-d %b %Y} · {h.path}" + (f" · {h.snippet}" if h.snippet else ""),
                      "file", h.path) for h in hits]
        return Answer("files", f"I found {len(hits)} file{'s' if len(hits) != 1 else ''} that match.", items)
    if settings:
        items = [Item(e["title"], e["technical"], "setting", e["kcm"]) for _s, e in settings]
        return Answer("settings", "These settings might help.", items)
    if not llm.load_config()["folders"]:
        return Answer("help", "I couldn't find anything. To search your files, choose which folders "
                      "I may read on the Assistant page.")
    return Answer("help", "I couldn't find a file, setting or action for that. " + HELP)


def _document_answer(query: str, use_model: bool) -> Answer:
    terms = search_index.parse_query(query)[0]
    hits = search_index.search(query, limit=3)
    if not hits:
        return Answer("document", "I couldn't find approved documents about that.")
    excerpts = [(h.name, search_index.passages(h.path, terms)) for h in hits]
    items = [Item(h.name, h.path, "file", h.path) for h in hits]
    if use_model and llm.load_config()["llm"]["enabled"] and llm.ensure_running():
        try:
            return Answer("document", llm.answer_from_documents(query, excerpts), items)
        except Exception as exc:  # model failed: fall back to quotes
            note = f"(The local model didn't answer: {exc}.) "
    else:
        note = "Without a local model I can't summarize, but here are the matching passages. "
    quoted = "\n\n".join(f"[{i}] {name}: “{text[:400]}”" for i, (name, text) in enumerate(excerpts, 1) if text)
    return Answer("document", note + "\n\n" + quoted, items)


HELP = ("Try: “the invoice from the plumber in March”, “make text bigger”, "
        "“set volume to 40%”, “focus for 90 minutes”, “block internet for Spotify”, "
        "or paste an error message.")
