"""Keep cyclic garbage collection out of Qt-heavy operations.

CPython may start a cyclic collection on any allocation.  The crash log of a
long Gating session shows the process aborting with ``RPC_E_DISCONNECTED``
(``0x80010108``) while the innermost frame is ``Garbage-collecting`` inside
pyqtgraph's ``ScatterPlotItem.updateSpots``, and twice inside the Save path
(``copy.deepcopy`` / ``_encode_paths``).  Finalising PySide6 objects there can
call into Windows COM with a disconnected RPC endpoint; that native exception
aborts the process instead of surfacing as a Python error.

:func:`_defer_gc` turns the automatic collection off for the duration of such
an operation.  The collection then runs at the next allocation after the
operation finished, when Qt is not in the middle of building an item.
"""
from __future__ import annotations

import gc
import threading
from contextlib import contextmanager

# ``gc.disable`` is process-wide, so the guard is reference-counted: a nested
# block (another thread, or a call made from a worker) must not re-enable the
# collector while an outer block is still running.
_lock = threading.Lock()
_depth = 0
_was_enabled = True
# Set once the application takes over collection completely (see
# smage.app.gc_policy).  In that mode gc.enable() must never be called:
# automatic collection inside Qt is what aborts the process on Windows.
_automatic_disabled = False


def disable_automatic_gc() -> None:
    """Turn off CPython's automatic cyclic GC for the whole process.

    The UI then collects explicitly from a safe idle callback.  This is
    one-way for the lifetime of the process.
    """
    global _automatic_disabled, _was_enabled
    with _lock:
        _automatic_disabled = True
        _was_enabled = False
    gc.disable()


def automatic_gc_disabled() -> bool:
    return bool(_automatic_disabled)


@contextmanager
def _defer_gc():
    """Do not let the cyclic GC run inside the enclosed block."""
    global _depth, _was_enabled
    with _lock:
        disabled_globally = _automatic_disabled
        if not disabled_globally:
            if _depth == 0:
                _was_enabled = gc.isenabled()
                if _was_enabled:
                    gc.disable()
            _depth += 1
    try:
        yield
    finally:
        if not disabled_globally:
            with _lock:
                _depth -= 1
                if _depth == 0 and _was_enabled:
                    gc.enable()
