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


@contextmanager
def _defer_gc():
    """Do not let the cyclic GC run inside the enclosed block."""
    global _depth, _was_enabled
    with _lock:
        if _depth == 0:
            _was_enabled = gc.isenabled()
            if _was_enabled:
                gc.disable()
        _depth += 1
    try:
        yield
    finally:
        with _lock:
            _depth -= 1
            if _depth == 0 and _was_enabled:
                gc.enable()
