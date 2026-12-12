"""Display-name helpers (file-mode renames, Feature source names).

Qt-free: they read the workflow through the context.
"""
from __future__ import annotations

from pathlib import Path


def _comp_file_name(ctx, path, task_id=None) -> str:
    rec = ctx._file_record(path)
    name = rec.get("name", "") if rec is not None else Path(str(path)).name
    if task_id:
        name = ctx._rename_file_name(task_id, path, name)
    return name


def _display_core(ctx, path, task_id=None) -> str:
    """Display name without a real file extension (``.tif``, ``.fcs``).

    ``Path.stem`` is not usable here: ``raw.ome_Mask`` would lose
    ``.ome_Mask`` (it looks like a suffix but is part of the sample name).
    Only strip a short alphanumeric extension.
    """
    name = _comp_file_name(ctx, path, task_id)
    suffix = Path(name).suffix
    if suffix and 1 < len(suffix) <= 6 and suffix[1:].isalnum():
        return name[: -len(suffix)]
    return name


def _name_match_score(first: str, second: str) -> int:
    """Length of the shared name when one extends the other, else 0.

    The names pair at a separator boundary: ``cells`` pairs with
    ``cells_Mask`` (a feature table built from the image) and with
    ``cells.ome.tiff`` once its extension is dropped, but ``cells`` does not
    pair with an unrelated ``cells2``.
    """
    if not first or not second:
        return 0
    short, long = (
        (first, second) if len(first) <= len(second) else (second, first)
    )
    if not long.startswith(short):
        return 0
    if len(short) == len(long):
        return len(short)
    return len(short) if long[len(short)] in "_-. " else 0


def _rename_file_name(ctx, task_id, parquet_path, name):
    """Apply upstream file-mode renames to a display name."""
    if not task_id or not parquet_path:
        return name
    path = str(parquet_path)
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "rename":
            continue
        params = task.get("params") or {}
        if params.get("mode", "file") != "file":
            continue
        new = (params.get("file") or {}).get("rename", {}).get(path)
        if new:
            name = new
    return name
