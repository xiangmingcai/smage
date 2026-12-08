"""Qt message handler and uncaught-exception logging."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from smage.core.settings import _settings_dir
from smage.runlog import runlog
import sys


def _install_qt_message_handler() -> None:
    """Route Qt warnings/criticals into the session log (deduplicated)."""
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    except ImportError:
        return
    seen = set()

    def _dedup_key(mode, text):
        import re

        # Object addresses (0x…) differ per widget instance but the message is
        # the same, so they are removed before deduplicating.
        normalized = re.sub(r"0x[0-9a-fA-F]+", "0x…", text)
        return (int(mode), normalized[:160])

    def handler(mode, context, message) -> None:
        try:
            if mode in (QtMsgType.QtDebugMsg, QtMsgType.QtInfoMsg):
                return
            text = str(message).strip()
            if not text:
                return
            key = _dedup_key(mode, text)
            if key in seen or len(seen) > 200:
                return
            seen.add(key)
            level = "error" if mode in (
                QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg
            ) else "warn"
            getattr(runlog, level)(
                "qt.message", text=text,
                source=str(getattr(context, "file", "") or ""),
                line=int(getattr(context, "line", 0) or 0),
            )
        except Exception:
            pass

    qInstallMessageHandler(handler)


_FAULT_HANDLER_FILE = None


def _install_faulthandler() -> None:
    """Record native crashes (segfaults/aborts) in ``fault.log``.

    Python's excepthook never sees a Qt/native crash, so without this a hard
    crash leaves no trace beyond the action log.
    """
    global _FAULT_HANDLER_FILE
    try:
        import faulthandler

        _settings_dir().mkdir(parents=True, exist_ok=True)
        handle = (_settings_dir() / "fault.log").open(
            "a", encoding="utf-8"
        )
        faulthandler.enable(file=handle, all_threads=True)
        _FAULT_HANDLER_FILE = handle
    except Exception:  # noqa: BLE001 - diagnostics must never block start-up
        pass


def _redirect_faulthandler(log_path) -> None:
    """Write native-crash stacks next to the project's session log.

    ``%APPDATA%\\Smage\\fault.log`` is easy to lose when a crash report is
    copied out of another computer; a project-local ``fault_<session>.log``
    travels with the session log.  Called through the runlog hook whenever a
    project session log opens.
    """
    global _FAULT_HANDLER_FILE
    try:
        import faulthandler

        source = Path(log_path)
        fault_path = source.with_name(f"fault_{source.stem}.log")
        fault_path.parent.mkdir(parents=True, exist_ok=True)
        handle = fault_path.open("a", encoding="utf-8")
        faulthandler.enable(file=handle, all_threads=True)
        previous = _FAULT_HANDLER_FILE
        _FAULT_HANDLER_FILE = handle
        if previous is not None:
            try:
                previous.close()
            except OSError:
                pass
    except Exception:  # noqa: BLE001 - diagnostics must never block work
        pass


def _install_excepthook() -> None:
    """Log uncaught exceptions instead of losing them in a windowless app."""

    def hook(exc_type, exc, tb):
        try:
            runlog.error("exception", exc=exc)
        except Exception:
            pass
        try:
            _settings_dir().mkdir(parents=True, exist_ok=True)
            import traceback

            with (_settings_dir() / "error.log").open("a", encoding="utf-8") as fh:
                fh.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}]\n")
                fh.write("".join(traceback.format_exception(exc_type, exc, tb)))
        except OSError:
            pass

    sys.excepthook = hook

