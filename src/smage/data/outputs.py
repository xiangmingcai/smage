"""Output adapters exposed by analysis modules to downstream modules.

Qt-free: each adapter reads a module's saved params/outputs and returns
the columns or raster it contributes.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from smage.data import project_paths as _project_paths


def _stat_token(path) -> str:
    """File size/mtime marker for a change signature ('' when missing)."""
    if not path:
        return ""
    try:
        stat = Path(str(path)).stat()
    except OSError:
        return ""
    return f"{int(stat.st_size)}-{int(stat.st_mtime_ns)}"


def _path_keyed_record(mapping, parquet_path):
    """A record stored under a path key, tolerating a spelling difference.

    Modules record the canonical spelling they decoded from their own store,
    while a downstream reader may pass the path it received; Windows paths
    can differ in case or short-name form, so fall back to a path-key match.
    """
    if not isinstance(mapping, dict) or not parquet_path:
        return None
    record = mapping.get(str(parquet_path))
    if record is not None:
        return record
    key = _project_paths._path_key(parquet_path)
    for stored, value in mapping.items():
        if _project_paths._path_key(stored) == key:
            return value
    return None


def _append_external_for(params, parquet_path):
    """The external CSV path matched to an internal file, or None."""
    value = _path_keyed_record(params.get("matches") or {}, parquet_path)
    return value if isinstance(value, str) and value else None


def _append_params_for(ctx, task_def) -> dict:
    """Saved params of an Append task (its live snapshot while open)."""
    task_id = task_def.get("id")
    reg = ctx._module_registry.get(task_id)
    if reg is not None and reg.get("task_type") == "append":
        snapshot = getattr(reg["page"], "_app_snapshot", None)
        if isinstance(snapshot, dict):
            return snapshot
    return task_def.get("params") or {}


def _append_signature(ctx, params, parquet_path, task_id=None) -> str:
    """Change signature for one internal file's appended columns.

    Covers the key columns, the column mapping, the matched external CSV and
    the size/mtime of both files, plus any upstream sampling, so a saved
    output is stale as soon as any of them changes.
    """
    external = _append_external_for(params, parquet_path)
    payload = {
        "key_internal": params.get("key_internal"),
        "key_external": params.get("key_external"),
        "columns": params.get("columns") or [],
        "internal": _project_paths._stable_path_key(ctx, parquet_path),
        "internal_stat": _stat_token(parquet_path),
        "external": (
            _project_paths._stable_path_key(ctx, external)
            if external else external
        ),
        "external_stat": _stat_token(external),
    }
    sample = ctx._subsample_sig(task_id, parquet_path)
    if sample:
        payload["sample"] = sample
    text = json.dumps(payload, sort_keys=True)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _append_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: record} exposed by upstream Append modules.

    Each record is ``{"parquet": abs_path, "channel": name, "kind": "table"}``.
    Only outputs whose saved signature still matches are exposed, so editing
    the keys or the column mapping hides the old columns until Start Append
    runs again.
    """
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    out = {}
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "append":
            continue
        params = _append_params_for(ctx, task)
        record = _path_keyed_record(params.get("outputs") or {}, parquet_path)
        if not isinstance(record, dict) or not record.get("path"):
            continue
        if record.get("signature") != _append_signature(
            ctx, params, parquet_path, task.get("id")
        ):
            continue
        path = ctx.project.path / record["path"]
        if not path.is_file():
            continue
        for name in record.get("columns") or []:
            out.setdefault(name, {
                "parquet": str(path),
                "channel": name,
                "kind": "table",
            })
    return out


def _append_column_values(ctx, parquet_path, rec, name):
    """Row-aligned float64 values of one appended column."""
    import pandas as pd

    if not isinstance(rec, dict) or not rec.get("parquet"):
        return None
    try:
        frame = pd.read_parquet(rec["parquet"], columns=[name])
    except Exception:  # noqa: BLE001 - a missing file hides the column
        return None
    if name not in frame.columns:
        return None
    return pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype="float64")


def _seg_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: mask_path} exposed by upstream Segmentation modules.

    Only masks whose saved signature still matches the file on disk are
    exposed, so downstream modules always see the saved state.
    """
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    out = {}
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id:
            continue
        if task.get("type") != "segmentation":
            continue
        params = ctx._seg_params_for(task)
        applied = params.get("applied") or {}
        sign = applied.get(parquet_path)
        if not sign:
            continue
        path = ctx._seg_mask_file(ctx._seg_mask_record(params, parquet_path))
        if path is None or ctx._seg_signature(path) != sign:
            continue
        name = params.get("column") or "Mask"
        out.setdefault(name, path)
    return out


def _region_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: record} exposed by converted upstream Regions.

    Only Regions whose channel is converted for this file and marked
    downstream-visible are listed.  The record points at the mask parquet
    written by the Region module.
    """
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    from smage.data import regions as _regions

    out = {}
    for item in _regions._region_channel_options(ctx, task_id):
        rec = item["files"].get(str(parquet_path))
        if not isinstance(rec, dict):
            continue
        out.setdefault(item["name"], {
            "path": rec.get("abs_path"),
            "region_id": item["region_id"],
            "pixels": rec.get("pixels"),
            "kind": "region",
        })
    return out


def _region_channel_values(ctx, parquet_path, rec, name=None):
    """Per-row values of a converted Region channel (0 outside, 1 inside)."""
    if not isinstance(rec, dict):
        return None
    return _seg_mask_values(ctx, parquet_path, rec.get("path"))


def _region_channel_raster(ctx, rec, bbox, spacing):
    """One converted Region channel as (mask_2d, data_rect)."""
    if not isinstance(rec, dict):
        return None, None
    return _seg_mask_raster(ctx, rec.get("path"), bbox, spacing)


def _seg_mask_values(ctx, parquet_path, mask_path):
    """Mask labels aligned to a parquet's rows (float64, 0 where unknown)."""
    import numpy as np
    import pandas as pd

    ent = ctx._ensure_image_index(parquet_path)
    if ent is None or ent.get("manifest") is None:
        return None
    man = ent["manifest"]
    mask = ctx._seg_load_mask(mask_path)
    if mask is None:
        return None
    cache = getattr(ctx, "_seg_value_cache", None)
    if cache is None:
        cache = {}
        ctx._seg_value_cache = cache
    key = (str(parquet_path), str(mask_path))
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        df = pd.read_parquet(parquet_path, columns=["x", "y"])
    except Exception:  # noqa: BLE001
        return None
    xi = np.rint(
        df["x"].to_numpy(dtype="float64") - float(man["xmin"])
    ).astype(np.int64)
    yi = np.rint(
        df["y"].to_numpy(dtype="float64") - float(man["ymin"])
    ).astype(np.int64)
    ok = (
        (xi >= 0) & (xi < mask.shape[1])
        & (yi >= 0) & (yi < mask.shape[0])
    )
    out = np.zeros(len(df), dtype="float64")
    out[ok] = mask[yi[ok], xi[ok]].astype("float64")
    if len(cache) > 4:
        cache.clear()
    cache[key] = out
    return out


def _region_table_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: record} exposed by upstream Region (table) modules.

    The table Region module writes one companion parquet per source file with
    a 0/1 column per converted, downstream-visible Region.  A record is only
    listed while its signature still matches the module's Region geometry, so
    an edited boundary hides the column until it is converted again.
    """
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    from smage.data import regions as _regions

    out = {}
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "region_table":
            continue
        params = task.get("params") or {}
        outputs = params.get("outputs") or {}
        rec = outputs.get(str(parquet_path))
        if not isinstance(rec, dict) or not rec.get("rel"):
            # A downstream module may pass a Aggregation output path built
            # directly from its saved relative name, while the Region module
            # recorded the canonical spelling decoded from its own store.
            # Compare path keys so a case (or short-name) difference on
            # Windows cannot hide the column.
            key = _project_paths._path_key(parquet_path)
            rec = None
            for stored, value in outputs.items():
                if isinstance(value, dict) and (
                    _project_paths._path_key(stored) == key
                ):
                    rec = value
                    break
        if not isinstance(rec, dict) or not rec.get("rel"):
            continue
        path = ctx.project.path / rec["rel"]
        if not path.is_file():
            continue
        store = _regions._region_store_load(ctx, task)
        if rec.get("signature") != _regions._region_table_signature(
            store, params.get("channels") or {}, parquet_path
        ):
            continue
        for name in rec.get("columns") or []:
            out.setdefault(name, {
                "parquet": str(path),
                "path": rec["rel"],
                "channel": name,
                "kind": "region_table",
            })
    return out


def _region_table_column_values(ctx, parquet_path, rec, name):
    """Row-aligned 0/1 values of one converted table Region column."""
    import numpy as np
    import pandas as pd

    if not isinstance(rec, dict) or not rec.get("parquet"):
        return None
    try:
        df = pd.read_parquet(rec["parquet"], columns=[name])
    except Exception:  # noqa: BLE001
        return None
    if name not in df.columns:
        return None
    return df[name].to_numpy(dtype="float64")


def _seg_mask_raster(ctx, mask_path, bbox, spacing):
    """Return (label_2d, data_rect) for a mask over the visible bbox.

    Reads the mask's own raster pyramid (mode per block) so zoomed-out
    views load only the coarse level; deep zooms read raw labels.
    """
    ent = ctx._ensure_image_index(mask_path)
    if ent is None or ent.get("manifest") is None:
        return None, None
    crop, rect, _frac = ctx._image_raster(
        mask_path, ent["manifest"], bbox, spacing, "mask", None, None
    )
    return crop, rect


def _seg_is_image_file(ctx, rec) -> bool:
    """Whether an imported (processed) file holds pixel data.

    Processed records do not carry the original dimensions, so this checks
    the source file's extension, then any recorded image dimensions, then
    the presence of an image index (which the importer builds for TIFFs).
    """
    dims = rec.get("dimensions") or {}
    if dims.get("kind") == "image":
        return True
    source = str(rec.get("source") or "")
    if Path(source).suffix.lower() in (".tif", ".tiff"):
        return True
    parquet = rec.get("parquet")
    if parquet and ctx._image_load_manifest(parquet) is not None:
        return True
    return False


def _dimred_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: record} exposed by upstream Dimension Reduction modules."""
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    out = {}
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "dimred":
            continue
        params = ctx._dimred_params_for(task)
        rec = (params.get("outputs") or {}).get(parquet_path)
        if not isinstance(rec, dict) or not rec.get("path"):
            continue
        if rec.get("signature") != ctx._dimred_signature(
            params, parquet_path, task.get("id")
        ):
            continue
        path = ctx.project.path / rec["path"]
        if not path.is_file():
            continue
        for name in rec.get("columns") or []:
            out.setdefault(name, {
                "parquet": str(path),
                "channel": name,
                "kind": rec.get("kind", "table"),
            })
    return out


def _cluster_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: record} exposed by upstream Cluster modules."""
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    out = {}
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "cluster":
            continue
        params = ctx._cluster_params_for(task)
        rec = (params.get("outputs") or {}).get(parquet_path)
        if not isinstance(rec, dict) or not rec.get("path"):
            continue
        if rec.get("signature") != ctx._cluster_signature(
            params, parquet_path, task.get("id")
        ):
            continue
        path = ctx.project.path / rec["path"]
        if not path.is_file():
            continue
        for name in rec.get("columns") or []:
            out.setdefault(name, {
                "parquet": str(path),
                "channel": name,
                "kind": rec.get("kind", "table"),
            })
    return out


def _cluster_column_values(ctx, parquet_path, rec, name):
    """Row-aligned float64 values of one Cluster label column."""
    import numpy as np
    import pandas as pd

    if not isinstance(rec, dict) or not rec.get("parquet"):
        return None
    cparquet = rec["parquet"]
    if rec.get("kind") == "image":
        man = ctx._image_load_manifest(cparquet)
        if man is None:
            return None
        try:
            src = pd.read_parquet(parquet_path, columns=["x", "y"])
            cdf = pd.read_parquet(cparquet, columns=["x", "y", name])
        except Exception:  # noqa: BLE001
            return None
        xmin = float(man["xmin"])
        ymin = float(man["ymin"])
        width = int(round(float(man["xmax"]) - xmin)) + 1
        height = int(round(float(man["ymax"]) - ymin)) + 1
        cxi = np.rint(cdf["x"].to_numpy(dtype="float64") - xmin).astype(np.int64)
        cyi = np.rint(cdf["y"].to_numpy(dtype="float64") - ymin).astype(np.int64)
        grid = np.full((height, width), np.nan, dtype="float64")
        cok = (cxi >= 0) & (cxi < width) & (cyi >= 0) & (cyi < height)
        grid[cyi[cok], cxi[cok]] = cdf[name].to_numpy(dtype="float64")[cok]
        sxi = np.rint(src["x"].to_numpy(dtype="float64") - xmin).astype(np.int64)
        syi = np.rint(src["y"].to_numpy(dtype="float64") - ymin).astype(np.int64)
        sok = (sxi >= 0) & (sxi < width) & (syi >= 0) & (syi < height)
        out = np.full(len(src), np.nan, dtype="float64")
        out[sok] = grid[syi[sok], sxi[sok]]
        return out
    try:
        df = pd.read_parquet(cparquet, columns=[name])
    except Exception:  # noqa: BLE001
        return None
    return df[name].to_numpy(dtype="float64")


def _cluster_raster(ctx, rec, bbox, spacing):
    """Return (scalar_2d, data_rect) for a Cluster channel over a bbox."""
    if not isinstance(rec, dict) or not rec.get("parquet"):
        return None, None
    ent = ctx._ensure_image_index(rec["parquet"])
    if ent is None or ent.get("manifest") is None:
        return None, None
    crop, rect, _frac = ctx._image_raster(
        rec["parquet"], ent["manifest"], bbox, spacing, rec.get("channel"), None, None
    )
    return crop, rect


def _dc_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: record} exposed by upstream Data Clean modules."""
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    out = {}
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "data_clean":
            continue
        params = ctx._dc_params_for(task)
        rec = (params.get("outputs") or {}).get(parquet_path)
        if not isinstance(rec, dict) or not rec.get("path"):
            continue
        if rec.get("signature") != ctx._dc_signature(
            params, parquet_path, task.get("id")
        ):
            continue
        path = ctx.project.path / rec["path"]
        if not path.is_file():
            continue
        for name in rec.get("columns") or []:
            out.setdefault(name, {
                "parquet": str(path),
                "channel": name,
                "kind": rec.get("kind", "table"),
            })
    return out


def _dc_raster(ctx, rec, bbox, spacing):
    """Return (scalar_2d, data_rect) for a Data Clean channel over a bbox."""
    return ctx._cluster_raster(rec, bbox, spacing)


def _g2c_raster(ctx, rec, bbox, spacing):
    """Return (scalar_2d, data_rect) for a Gate2Col 0/1 channel over a bbox."""
    if not isinstance(rec, dict) or not rec.get("parquet"):
        return None, None
    ent = ctx._ensure_image_index(rec["parquet"])
    if ent is None or ent.get("manifest") is None:
        return None, None
    crop, rect, _frac = ctx._image_raster(
        rec["parquet"], ent["manifest"], bbox, spacing, rec.get("channel"), None, None
    )
    return crop, rect


def _unmix_applied_columns(ctx, task_id, parquet_path) -> dict:
    """{column_name: record} exposed by upstream generated Unmix outputs.

    Table outputs hold only the unmixed columns; image outputs hold x/y and
    the channels plus an image pyramid.  Only outputs whose saved signature
    still matches are exposed.
    """
    if not task_id or not parquet_path or ctx.project is None:
        return {}
    out = {}
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "unmix":
            continue
        params = task.get("params") or {}
        if parquet_path not in (params.get("samples") or []):
            continue
        rec = (params.get("outputs") or {}).get(parquet_path)
        if not isinstance(rec, dict) or not rec.get("path"):
            continue
        config = ctx._unmix_flow_config(task)
        if config is None:
            continue
        if rec.get("signature") != ctx._unmix_output_signature(
            task.get("id"), parquet_path, config,
            # Outputs saved before the output-dtype option were written
            # without that field in the signature; keep them usable.
            legacy=not rec.get("dtype"),
        ):
            continue
        path = ctx.project.path / rec["path"]
        if not path.is_file():
            continue
        kind = rec.get("kind", "image")
        if kind == "image" and ctx._image_load_manifest(str(path)) is None:
            continue
        for name in rec.get("columns") or []:
            out.setdefault(name, {
                "parquet": str(path),
                "channel": name,
                "kind": kind,
                "task_id": task.get("id"),
            })
    return out


def _unmix_column_values(ctx, parquet_path, rec, name):
    """Row-aligned values of one generated Unmix column."""
    import pandas as pd

    if not isinstance(rec, dict) or not rec.get("parquet"):
        return None
    try:
        frame = pd.read_parquet(rec["parquet"], columns=[name])
    except Exception:  # noqa: BLE001
        return None
    return pd.to_numeric(
        frame[name], errors="coerce"
    ).to_numpy(dtype="float64")


def _unmix_column_values_many(ctx, parquet_path, records, names):
    """Read several generated Unmix columns, grouping by companion parquet.

    N×N plots often request every unmixed channel of one file at once.  The
    old per-column helper opened the same 1–2 GB companion parquet once per
    channel; grouping the read keeps that to a single pass.
    """
    import pandas as pd

    if not isinstance(records, dict) or not names:
        return {}
    groups = {}
    for name in names:
        rec = records.get(name)
        if isinstance(rec, dict) and rec.get("parquet"):
            groups.setdefault(str(rec["parquet"]), []).append(name)
    out = {}
    for path, columns in groups.items():
        try:
            frame = pd.read_parquet(path, columns=columns)
        except Exception:  # noqa: BLE001 - fall back per column below
            for name in columns:
                arr = _unmix_column_values(
                    ctx, parquet_path, records.get(name), name
                )
                if arr is not None:
                    out[name] = arr
            continue
        for name in columns:
            if name not in frame.columns:
                continue
            series = frame[name]
            if not pd.api.types.is_numeric_dtype(series):
                series = pd.to_numeric(series, errors="coerce")
            # Numeric parquet columns can be returned as views of the one
            # DataFrame read above instead of copying every full column.
            out[name] = series.to_numpy(dtype="float64", copy=False)
    return out


def _unmix_image_outputs(ctx, task_id, parquet_path):
    """Precomputed unmixed channels: (usable, stale names) for a file."""
    if not task_id or not parquet_path or ctx.project is None:
        return {}, set()
    usable = {}
    stale = set()
    for task in ctx._task_chain(task_id):
        if task.get("id") == task_id or task.get("type") != "unmix":
            continue
        params = task.get("params") or {}
        if parquet_path not in (params.get("samples") or []):
            continue
        rec = (params.get("outputs") or {}).get(parquet_path)
        if not isinstance(rec, dict) or not rec.get("path"):
            continue
        if rec.get("kind", "image") != "image":
            continue
        names = list(rec.get("columns") or [])
        config = ctx._unmix_flow_config(task)
        path = ctx.project.path / rec["path"]
        signature = (
            ctx._unmix_output_signature(
                task.get("id"), parquet_path, config,
                legacy=not rec.get("dtype"),
            )
            if config is not None else None
        )
        if (
            config is None
            or rec.get("signature") != signature
            or not path.is_file()
            or ctx._image_load_manifest(str(path)) is None
        ):
            stale.update(names)
            continue
        for name in names:
            usable.setdefault(name, {
                "parquet": str(path), "channel": name, "kind": "image",
                # Kept so the renderer can apply the map stages that sit
                # between this Unmix module and the reading task.
                "task_id": task.get("id"),
            })
    return usable, stale


def _unmix_raster(ctx, rec, bbox, spacing):
    """Return (scalar_2d, data_rect) for a precomputed unmixed channel."""
    if not isinstance(rec, dict) or not rec.get("parquet"):
        return None, None
    ent = ctx._ensure_image_index(rec["parquet"])
    if ent is None or ent.get("manifest") is None:
        return None, None
    crop, rect, _frac = ctx._image_raster(
        rec["parquet"], ent["manifest"], bbox, spacing,
        rec.get("channel"), None, None,
    )
    return crop, rect
