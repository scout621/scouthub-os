"""Offline dictation: speak, and the text is ready to paste in any app.

Press Meta+H to start recording and again to stop. The speech is turned into
text on this PC with whisper.cpp, copied to the clipboard, and a notification
says it's ready to paste with Ctrl+V. Nothing is sent anywhere.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from .llm import models_dir
from .util import data_file

MODEL_FILE = "ggml-base.bin"


def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def state_file() -> Path:
    return runtime_dir() / "scouthub-dictation.json"


def model_path() -> Path:
    return models_dir() / MODEL_FILE


def speech_model() -> dict:
    return next(m for m in json.loads(data_file("models.json").read_text()) if m.get("kind") == "speech")


def engine() -> str | None:
    try:
        import pywhispercpp  # noqa: F401
        return "pywhispercpp"
    except ImportError:
        pass
    return "whisper-cli" if shutil.which("whisper-cli") else None


def status() -> str:
    if not engine():
        return "The speech engine (whisper.cpp) is not installed in this image."
    if not model_path().exists():
        return "Download the speech model (148 MB) to use dictation."
    return "Recording… press Meta+H again to stop." if recording() else "Ready. Press Meta+H to dictate."


def recording() -> bool:
    try:
        data = json.loads(state_file().read_text())
        os.kill(int(data["pid"]), 0)
        return True
    except (OSError, ValueError, KeyError):
        return False


def start() -> None:
    if not shutil.which("pw-record"):
        raise RuntimeError("pw-record (PipeWire) is missing.")
    wav = runtime_dir() / "scouthub-dictation.wav"
    proc = subprocess.Popen(["pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", str(wav)],
                            start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    state_file().write_text(json.dumps({"pid": proc.pid, "wav": str(wav), "started": time.time()}))
    _notify("Listening…", "Press Meta+H again when you're done.")


def stop() -> str:
    data = json.loads(state_file().read_text())
    try:
        os.kill(int(data["pid"]), signal.SIGINT)
    except OSError:
        pass
    time.sleep(0.4)
    state_file().unlink(missing_ok=True)
    wav = Path(data["wav"])
    try:
        text = transcribe(wav)
    finally:
        wav.unlink(missing_ok=True)
    return text


def clean_text(raw: str) -> str:
    text = " ".join(raw.split())
    for junk in ("[BLANK_AUDIO]", "[ Silence ]", "(silence)", "[MUSIC]"):
        text = text.replace(junk, "")
    return " ".join(text.split())


def transcribe(wav: Path) -> str:
    model = model_path()
    if not model.exists():
        raise RuntimeError("The speech model isn't downloaded yet.")
    which = engine()
    if which == "pywhispercpp":
        from pywhispercpp.model import Model
        segments = Model(str(model), print_progress=False, print_realtime=False).transcribe(str(wav))
        return clean_text(" ".join(s.text for s in segments))
    if which == "whisper-cli":
        out = subprocess.run(["whisper-cli", "-m", str(model), "-f", str(wav), "-nt", "-np", "-l", "auto"],
                             capture_output=True, text=True, timeout=600)
        return clean_text(out.stdout)
    raise RuntimeError("The speech engine (whisper.cpp) is not installed.")


def copy_to_clipboard(text: str) -> bool:
    if shutil.which("wl-copy"):
        return subprocess.run(["wl-copy"], input=text, text=True).returncode == 0
    return False


def _notify(title: str, body: str) -> None:
    subprocess.run(["notify-send", "-a", "SCOUTHUB Dictation", title, body], check=False)


def toggle() -> str:
    """Start, or stop and turn the recording into text. Returns a status message."""
    if not recording():
        if not model_path().exists() or not engine():
            msg = status()
            _notify("Dictation isn't ready", msg)
            return msg
        start()
        return "Listening…"
    text = stop()
    if not text:
        _notify("No speech heard", "Try again a little closer to the microphone.")
        return ""
    copied = copy_to_clipboard(text)
    _notify("Text ready" if copied else "Dictation", ("Paste it with Ctrl+V: " if copied else "") + text[:180])
    return text
