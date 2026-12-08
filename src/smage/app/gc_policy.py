"""Process-wide cyclic-GC policy for the Qt UI.

Windows can abort the process with ``RPC_E_DISCONNECTED`` (0x80010108) when
CPython's automatic cyclic collection finalises PySide6 wrappers inside a Qt
call (``ScatterPlotItem.updateSpots``, ``AxisItem.paint``, save/deepcopy,
JSON loading, ...).  Automatic collection is therefore disabled and a single
idle collector runs ``gc.collect()`` only from the event loop, when no mouse
button is held and no modal/popup window is open.  Reference-counted objects
are still freed normally; only cyclic garbage waits for an idle collection.
"""
from __future__ import annotations

import gc
import time

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication

from smage.core.gc_guard import (
    automatic_gc_disabled,
    disable_automatic_gc,
)

# How often the idle check runs, and the minimum time between two actual
# collections (a check that finds the user busy is retried next time).
CHECK_INTERVAL_MS = 10_000
MIN_COLLECT_INTERVAL_S = 30.0


class _IdleGcCollector(QObject):
    """Collect cyclic garbage only while the UI is idle."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._last_collect = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_INTERVAL_MS)
        self._timer.timeout.connect(self._maybe_collect)
        self._timer.start()

    def _maybe_collect(self) -> None:
        application = QApplication.instance()
        if application is None:
            return
        try:
            if application.mouseButtons() != Qt.MouseButton.NoButton:
                return  # dragging a gate or the plot
            if application.activeModalWidget() is not None:
                return
            if application.activePopupWidget() is not None:
                return
        except RuntimeError:
            return  # the application is shutting down
        now = time.monotonic()
        if now - self._last_collect < MIN_COLLECT_INTERVAL_S:
            return
        self._last_collect = now
        gc.collect()


_collector = None


def install_gc_policy() -> None:
    """Disable automatic GC and start the idle collector (idempotent)."""
    global _collector
    disable_automatic_gc()
    if _collector is not None:
        return
    application = QApplication.instance()
    if application is None:
        return
    _collector = _IdleGcCollector(application)


def gc_policy_state() -> dict:
    """Diagnostics: the policy and the last collection time."""
    timers = []
    if _collector is not None:
        timers = [_collector.findChild(QTimer)]
    return {
        "automatic_disabled": automatic_gc_disabled(),
        "collector": _collector is not None,
        "check_ms": CHECK_INTERVAL_MS,
        "min_interval_s": MIN_COLLECT_INTERVAL_S,
        "timer_active": bool(
            timers and timers[0] is not None and timers[0].isActive()
        ),
    }
