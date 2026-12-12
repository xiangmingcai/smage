"""Region (table) module: detect and manage regions in a two-column plane.

A Region is a set of `in`/`out` rings in the data coordinates of the chosen
X/Y columns.  Detection bins events into a grid over a per-file percentile
range, takes a median of the events in each bin as its value, and traces the
thresholded bins into polygons.  Convert writes
one 0/1 column per Region into a companion parquet, so downstream modules see
regions as ordinary numeric columns.
"""
from __future__ import annotations

import copy
import math
import queue
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QKeySequence,
    QPainterPath,
    QPen,
    QPolygonF,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QDialog,
    QFrame,
    QGraphicsItem,
    QGraphicsPathItem,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
import numpy as np
import pyqtgraph as pg

from smage.core.constants import MODULE_STATE_MODIFIED
from smage.core.gates import (
    _gate_geometry,
    _gate_source_ids,
    _resolve_gates_for_file,
)
from smage.core.region_detection import (
    _mask_region,
    _region_parts_raster,
    region_parts_mask,
    signal_expansion,
)
from smage.core.scale_math import (
    _apply_scale_transform,
    _inverse_scale_value,
)
from smage.data import columns as _data_columns
from smage.data import files as _data_files
from smage.data import gate_refs as _data_gate_refs
from smage.data import naming as _data_naming
from smage.data import outputs as _data_outputs
from smage.data import regions as _data_regions
from smage.widgets import image_level as _widgets_image_level
from smage.widgets import panels as _widgets_panels
from smage.widgets import picker as _widgets_picker
from smage.widgets.controls import (
    _NoWheelComboBox,
    _NoWheelDoubleSpinBox,
    _NoWheelSpinBox,
)
from smage.widgets.gate_editor.canvas import (
    _GatePolygonROI,
    _GateViewBox,
    _NoClickScatter,
)
from smage.widgets.plot import overlay as _widgets_plot_overlay
from smage.widgets.plot import renderer as _widgets_plot_renderer
from smage.widgets.plot_axes import _make_fit_plot_item, _make_sci_axis
from smage.widgets.resources import _lock_pixmap


_REGION_COLORS = [
    (0, 114, 178), (213, 94, 0), (0, 158, 115), (204, 121, 167),
    (230, 159, 0), (86, 180, 233), (240, 228, 66), (0, 0, 0),
]
_GATE_PEN = "#2b6cb0"
_GATE_SELECTED_PEN = "#e53935"
_REGION_LOG_LIMIT = 10000
# Marks a Region row whose Sample/Sub-region children have not been built
# yet (they are created when the row is expanded).
_REGION_PENDING_ROLE = int(Qt.ItemDataRole.UserRole) + 1
# Above this many vertices, Edit boundary asks before building the handles.
_REGION_ANCHOR_WARN_LIMIT = 100
# Grid used to combine a drawn Region in/out polygon with a Sub-region: the
# mask spans the rings plus the polygon, sampled this many cells across its
# longer side.  Table coordinates have no pixel grid of their own.
_RT_EDIT_GRID = 512


class _RegionTree(QTreeWidget):
    """Regions tree whose columns can be dragged to any width.

    The five columns (Region, Show, Convert as channel, Status, Downstream
    visible) start at a 4:1:2:1:1 ratio of the panel width; the ratio is
    applied once, when the tree is first laid out, and the user's own widths
    are kept after that.
    """

    _COLUMN_RATIO = (4, 1, 2, 1, 1)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._ratio_pending = True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._ratio_pending:
            QTimer.singleShot(0, self._apply_column_ratio)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._ratio_pending:
            QTimer.singleShot(0, self._apply_column_ratio)

    def _apply_column_ratio(self) -> None:
        if not self._ratio_pending or not self.isVisible():
            return
        width = self.viewport().width()
        if width <= 0:
            return
        self._ratio_pending = False
        # Leave room for the vertical scrollbar so the columns do not make a
        # horizontal scrollbar appear by a few pixels.
        width = max(
            0, width - self.verticalScrollBar().sizeHint().width()
        )
        if width <= 0:
            return
        total = sum(self._COLUMN_RATIO)
        widths = [width * part // total for part in self._COLUMN_RATIO]
        widths[-1] = width - sum(widths[:-1])
        for column, column_width in enumerate(widths):
            self.setColumnWidth(column, max(24, int(column_width)))


def _region_default_preview_channel(ctx, path, task_id, axes) -> str | None:
    """A sensible channel to colour the preview by (not an axis column)."""
    columns = _region_numeric_columns(ctx, path, task_id) if path else []
    used = {axes.get("x"), axes.get("y")}
    for name in columns:
        if name not in used:
            return name
    return columns[0] if columns else None


def _region_image_records(ctx, task_id):
    """Table files this module can use (image files belong to Region)."""
    return [
        rec for rec in _data_files._available_files(ctx, task_id)
        if rec.get("parquet")
        and not _data_outputs._seg_is_image_file(ctx, rec)
    ]


def _region_axis_configs(page):
    """(x_config, y_config) display transforms of the chosen axes."""
    axes = page._region_axes or {}
    x_cfg = dict(axes.get("x_scale") or {"method": "linear"})
    y_cfg = dict(axes.get("y_scale") or {"method": "linear"})
    return x_cfg, y_cfg


def _region_forward(values, config):
    """Data values -> plot-space values for one axis (arrays or scalars)."""
    return _apply_scale_transform(values, config)


def _region_inverse_value(value, config):
    """Plot-space value -> data value for one axis."""
    return _inverse_scale_value(float(value), [config])


def _region_inverse_array(values, config):
    """Plot-space values -> data values for one axis (vectorised)."""
    arr = np.asarray(values, dtype="float64")
    method = (config or {}).get("method", "linear")
    if method == "log10":
        with np.errstate(over="ignore", invalid="ignore"):
            return np.sign(arr) * np.power(10.0, np.abs(arr))
    if method == "arcsinh":
        try:
            cofactor = float((config or {}).get("param") or 5.0)
        except (TypeError, ValueError):
            cofactor = 5.0
        with np.errstate(over="ignore", invalid="ignore"):
            return np.sign(arr) * np.sinh(np.abs(arr)) * cofactor
    return arr


def _region_forward_point(page, x, y):
    x_cfg, y_cfg = _region_axis_configs(page)
    return (
        float(_region_forward(np.float64(x), x_cfg)),
        float(_region_forward(np.float64(y), y_cfg)),
    )


def _region_inverse_point(page, x, y):
    x_cfg, y_cfg = _region_axis_configs(page)
    return (
        _region_inverse_value(x, x_cfg),
        _region_inverse_value(y, y_cfg),
    )


def _region_forward_ring(page, ring):
    """A ring of data-coordinate points in plot coordinates."""
    if not ring:
        return []
    x_cfg, y_cfg = _region_axis_configs(page)
    pts = np.asarray(ring, dtype="float64")
    xs = _region_forward(pts[:, 0], x_cfg)
    ys = _region_forward(pts[:, 1], y_cfg)
    return [[float(px), float(py)] for px, py in zip(xs, ys)]


def _region_file_name(ctx, path, task_id) -> str:
    try:
        return _data_naming._comp_file_name(ctx, path, task_id)
    except Exception:  # noqa: BLE001
        return Path(str(path)).name


def _region_numeric_columns(ctx, path, task_id) -> list:
    """Numeric column names of one file, including generated columns."""
    names = list(_data_columns._columns_for(ctx, path, task_id) or [])
    try:
        import pyarrow.parquet as pq

        schema = pq.ParquetFile(str(path)).schema
        numeric = {
            field.name for field in schema
            if field.type in (
                "int8", "int16", "int32", "int64",
                "uint8", "uint16", "uint32", "uint64",
                "float", "double", "halffloat",
            ) or str(field.type).startswith(("int", "uint", "float", "double"))
        }
    except Exception:  # noqa: BLE001
        return names
    # Generated columns (unmix, masks, gate labels) are not in the parquet
    # schema but are numeric; keep any name that is not a stored string.
    stored = {
        field.name for field in schema
        if field.name in names
    }
    return [name for name in names if name in numeric or name not in stored]


def _region_default_axes(ctx, path, task_id) -> dict:
    columns = _region_numeric_columns(ctx, path, task_id) if path else []
    x_name = "x" if "x" in columns else (columns[0] if columns else None)
    y_name = "y" if "y" in columns else (
        columns[1] if len(columns) > 1 else (columns[0] if columns else None)
    )
    return {
        "x": x_name,
        "y": y_name,
        "x_scale": {"method": "linear"},
        "y_scale": {"method": "linear"},
    }


def _region_default_signal(ctx, path, task_id, axes) -> str | None:
    columns = _region_numeric_columns(ctx, path, task_id) if path else []
    skip = {axes.get("x"), axes.get("y")}
    for name in columns:
        if name not in skip:
            return name
    return columns[0] if columns else None



def _region_default_style(index: int) -> dict:
    color = _REGION_COLORS[index % len(_REGION_COLORS)]
    edge = tuple(max(0, int(c * 0.75)) for c in color)
    return {
        "fill": list(color),
        "fill_opacity": 0.25,
        "edge": list(edge),
        "edge_width": 2.0,
    }


def _region_style_for(region) -> dict:
    style = dict(region.get("style") or {})
    fill = style.get("fill") or [0, 114, 178]
    edge = style.get("edge") or fill
    return {
        "fill": list(fill),
        "edge": list(edge),
        "fill_opacity": float(style.get("fill_opacity", 0.25)),
        "edge_width": float(style.get("edge_width", 2.0)),
    }


def _region_next_name(store) -> str:
    highest = 0
    for region in store.get("regions") or []:
        name = str(region.get("name") or "")
        if name.startswith("Region "):
            try:
                highest = max(highest, int(name.split(" ", 1)[1]))
            except ValueError:
                pass
    return f"Region {highest + 1}"


def _region_unique_name(store, name: str, exclude_id=None) -> str:
    used = {
        str(region.get("name") or "")
        for region in store.get("regions") or []
        if str(region.get("id")) != str(exclude_id or "")
    }
    if name not in used:
        return name
    index = 2
    while f"{name} {index}" in used:
        index += 1
    return f"{name} {index}"


def _region_mark_dirty(ctx, page) -> None:
    page._region_dirty = True
    ctx._module_set_state(page, MODULE_STATE_MODIFIED)
    page._region_save_btn.setEnabled(not page._region_locked)


def _region_update_save_btn(page) -> None:
    page._region_save_btn.setEnabled(
        page._region_dirty and not page._region_locked
    )


# ---------------------------------------------------------------------------
# Page construction
# ---------------------------------------------------------------------------

def _build_region_page(ctx, name: str, task_def: dict, locked: bool) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    bar = QFrame()
    bar.setObjectName("moduleBar")
    tl = QHBoxLayout(bar)
    tl.setContentsMargins(12, 6, 12, 6)
    tl.setSpacing(4)
    tl.addWidget(QLabel(
        f"<b>{_data_files._module_display_title(ctx, task_def.get('id'), name)}</b>"
    ))
    if locked:
        icon = QLabel()
        icon.setPixmap(_lock_pixmap())
        icon.setFixedSize(14, 14)
        icon.setToolTip("Locked — a downstream generate module saved data")
        tl.addWidget(icon)
        draft = QLabel("Draft (locked)")
        draft.setStyleSheet("color: #b58900; font-weight: bold;")
        tl.addWidget(draft)
    tl.addStretch()
    save_btn = QPushButton("Save")
    save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    save_btn.setEnabled(not locked)
    close_btn = QPushButton("Close")
    close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    close_btn.clicked.connect(lambda _=False: _region_close(ctx, page))
    tl.addWidget(save_btn)
    tl.addWidget(close_btn)
    layout.addWidget(bar)

    notice = QLabel(
        "Regions are areas of the X/Y plane. Each converted Region becomes a "
        "0/1 column for downstream modules: click Convert, then tick "
        "Downstream visible. Show only changes the plot overlay."
    )
    notice.setWordWrap(True)
    notice.setStyleSheet(
        "color: #6b7785; padding: 6px 12px 0 12px; font-size: 8.5pt;"
    )
    layout.addWidget(notice)

    page._region_task_def = task_def
    page._region_task_id = task_def.get("id")
    page._region_locked = locked
    page._region_dirty = False
    page._region_save_btn = save_btn
    params = task_def.setdefault("params", {})
    store = _data_regions._region_store_load(ctx, task_def)
    page._region_store = store
    page._region_params = params
    records = _region_image_records(ctx, task_def.get("id"))
    by_path = {rec.get("parquet"): rec for rec in records}
    files = params.get("files")
    if files is None:
        # A new module starts empty; the user chooses the table files.
        files = []
        params["files"] = files
    page._region_files = [
        str(path) for path in files if str(path) in by_path
    ]
    store["files"] = list(page._region_files)
    params["files"] = list(page._region_files)
    first = page._region_files[0] if page._region_files else None
    page._region_axes = copy.deepcopy(params.get("axes") or {})
    if not page._region_axes.get("x") or not page._region_axes.get("y"):
        page._region_axes = _region_default_axes(
            ctx, first, page._region_task_id
        )
    # Axes are linear only: the table module no longer offers transforms, and
    # stored transforms from an earlier version are dropped.
    page._region_axes["x_scale"] = {"method": "linear"}
    page._region_axes["y_scale"] = {"method": "linear"}
    params["axes"] = page._region_axes
    page._region_detect = copy.deepcopy(params.get("detect") or {})
    saved_detect_files = [
        str(path) for path in (page._region_detect.get("files") or [])
        if str(path) in page._region_files
    ]
    page._region_detect_files = saved_detect_files or list(
        page._region_files
    )
    if "signal" not in page._region_detect:
        # Older copies stored the channel under "channel".
        page._region_detect["signal"] = page._region_detect.pop(
            "channel", None
        )
    page._region_detect.setdefault("grid_w", 256)
    page._region_detect.setdefault("grid_h", 256)
    page._region_detect.setdefault("range_lo", 0.1)
    page._region_detect.setdefault("range_hi", 99.9)
    # A module saved before the Bin value option existed carries the old
    # defaults (Expand 2, Otsu). Move those untouched values to the new
    # defaults; anything the user changed is kept as it is.
    legacy = "cell_value" not in page._region_detect
    page._region_detect.setdefault("cell_value", "median_all")
    page._region_detect.setdefault("show_grid", False)
    page._region_detect.setdefault("cutoff_top", 5.0)
    page._region_detect.setdefault("min_events", 1)
    page._region_detect.setdefault("smooth", 1.0)
    page._region_detect.setdefault("expand", 1)
    page._region_detect.setdefault("fill_holes", True)
    page._region_detect.setdefault("fill_max_area", 0)
    page._region_detect.setdefault("min_area", 50)
    page._region_detect.setdefault("tolerance", 0.0)
    page._region_detect.setdefault("threshold", 0.0)
    page._region_detect.setdefault("percentile", 95.0)
    page._region_detect.setdefault("threshold_mode", "percentile")
    if legacy:
        if int(page._region_detect.get("expand") or 2) == 2:
            page._region_detect["expand"] = 1
        if (
            page._region_detect.get("threshold_mode") == "otsu"
            and float(page._region_detect.get("percentile") or 70.0) == 70.0
        ):
            page._region_detect["threshold_mode"] = "percentile"
            page._region_detect["percentile"] = 95.0
    page._region_detect.setdefault("files", list(page._region_detect_files))
    if page._region_detect.get("signal") is None:
        page._region_detect["signal"] = _region_default_signal(
            ctx, first, page._region_task_id, page._region_axes
        )
    page._region_snapshot = copy.deepcopy(params)
    page._region_store_snapshot = copy.deepcopy(store)
    page._region_log_lines = list(params.get("log") or [])
    page._region_selected_gate_id = None
    page._region_selected_region_id = None
    page._region_selected_sample = None
    page._region_selected_sub_id = None
    # Every selected Sub-region: {"region": id, "sample": path, "sub": id}.
    page._region_selected_subs = []
    page._region_gate_tool = None
    page._region_region_tool = None
    page._region_region_target = None
    page._region_gate_rois = {}
    page._region_overlay_items = []
    # (region id, sub-region id) -> overlay item, for the move tool, and the
    # cached geometry/style used to update only what changed.
    page._region_overlay_items_by_sub = {}
    page._region_overlay_meta = {}
    page._region_grid_items = []
    page._region_move_mode = False
    page._region_move_drag = None
    # Set for the click a drawing tool uses, so the scene's follow-up
    # selection click does not jump the tree.
    page._region_click_consumed = False
    page._region_edit_rois = []
    # Set only by the Region tree's "Edit boundary" action.  Selecting a
    # Sub-region otherwise just highlights it; building anchor handles for a
    # complex boundary is expensive and can freeze the window.
    page._region_edit_boundary = None
    page._region_channel_buttons = {}
    page._region_channel_checks = {}
    page._region_channel_state = None
    page._region_channel_token = 0
    # Records whose files are deleted only after the next successful save, so
    # closing a module without saving cannot destroy a still-referenced mask.
    page._region_channel_orphans = []
    page._region_channel_worker = _RegionChannelWorker()
    page._region_channel_timer = QTimer(page)
    page._region_channel_timer.setInterval(120)
    page._region_channel_timer.timeout.connect(
        lambda: _region_poll_channel(ctx, page)
    )
    page._region_overlay_file = None
    page._region_updating = False
    page._region_clipboard = None
    page._region_detect_token = 0
    page._region_detect_message = ""
    page._region_detect_worker = _RegionDetectWorker()
    page._region_detect_timer = QTimer(page)
    page._region_detect_timer.setInterval(120)
    page._region_detect_timer.timeout.connect(
        lambda: _region_poll_detect(ctx, page)
    )
    plot_type = str(params.get("preview_plot_type") or "scatter")
    if plot_type not in ("scatter", "overlay"):
        plot_type = "scatter"
    stored_filter = params.get("preview_filter")
    if not isinstance(stored_filter, dict):
        stored_filter = None
    page._region_preview = {
        "file": first,
        "file_name": _region_file_name(ctx, first, page._region_task_id)
        if first else None,
        "channel": params.get("preview_channel"),
        "channel_min": params.get("preview_min"),
        "channel_max": params.get("preview_max"),
        "plot_type": plot_type,
        "palette": params.get("preview_palette") or "",
        "label_transparent": params.get("preview_label_transparent"),
        "fixed_point_size": bool(params.get("preview_fixed_point_size", False)),
        "point_size": params.get("preview_point_size"),
        "filter": stored_filter,
        "layers": [
            dict(layer) for layer in params.get("preview_layers") or []
            if isinstance(layer, dict)
        ],
    }
    # A copied module can carry preview refs to the source Gating task, and
    # a rebuilt gate tree can change gate ids: re-attach them to this
    # module's own ancestors before the page is built.
    _region_heal_preview_refs(ctx, page)
    if not page._region_preview["channel"]:
        page._region_preview["channel"] = _region_default_preview_channel(
            ctx, first, page._region_task_id, page._region_axes
        )
    page._region_need_fit = True

    content = QWidget()
    content.setStyleSheet("background: #f5f8fb;")
    cl = QHBoxLayout(content)
    cl.setContentsMargins(12, 12, 12, 12)
    cl.setSpacing(12)

    left = _region_left_panel(ctx, page)
    middle = _region_middle_panel(ctx, page)
    right = _region_right_panel(ctx, page)

    split = QSplitter(Qt.Orientation.Horizontal)
    split.setChildrenCollapsible(False)
    split.addWidget(left)
    split.addWidget(middle)
    split.addWidget(right)
    split.setStretchFactor(0, 3)
    split.setStretchFactor(1, 6)
    split.setStretchFactor(2, 2)
    split.setSizes([420, 840, 280])
    page._region_main_ratio = (3, 6, 2)
    page._region_main_split = split
    cl.addWidget(split, 1)
    layout.addWidget(content, 1)

    save_btn.clicked.connect(lambda _=False: _region_save_now(ctx, page))
    _region_update_save_btn(page)
    _region_rebuild_files(ctx, page)
    _region_rebuild_gate_tree(ctx, page)
    _region_rebuild_region_tree(ctx, page)
    _region_rebuild_settings(ctx, page)
    _region_rebuild_detect_panel(ctx, page)
    _region_switch_file(ctx, page, page._region_preview.get("file"))
    QTimer.singleShot(0, lambda: _region_rebuild_detect_panel(ctx, page))
    return page


def _region_left_panel(ctx, page) -> QWidget:
    panel = QWidget()
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)

    files_panel = _widgets_panels._build_panel_frame(ctx)
    fl = QVBoxLayout(files_panel)
    fl.setContentsMargins(10, 8, 10, 10)
    fl.setSpacing(4)
    fl.addWidget(QLabel("<b>Data files</b>"))
    select = QPushButton("Select files…")
    select.setCursor(Qt.CursorShape.PointingHandCursor)
    select.setEnabled(not page._region_locked)
    select.clicked.connect(lambda _=False: _region_select_files(ctx, page))
    fl.addWidget(select)
    from PySide6.QtWidgets import QListWidget, QAbstractItemView
    file_list = QListWidget()
    file_list.setMinimumHeight(40)
    file_list.setStyleSheet(
        "QListWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
    )
    file_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    file_list.itemClicked.connect(
        lambda item: _region_switch_file(
            ctx, page, item.data(Qt.ItemDataRole.UserRole)
        )
    )
    fl.addWidget(file_list, 1)
    count = QLabel("")
    count.setStyleSheet("color: #6b7785;")
    fl.addWidget(count)
    page._region_files_list = file_list
    page._region_files_count = count

    # Data files and Axes are two independent panels, side by side because
    # they describe the same plane, but each with its own frame.
    axes_panel = _region_axes_panel(ctx, page)
    top_row = QSplitter(Qt.Orientation.Horizontal)
    top_row.setChildrenCollapsible(False)
    top_row.addWidget(files_panel)
    top_row.addWidget(axes_panel)
    top_row.setStretchFactor(0, 1)
    top_row.setStretchFactor(1, 1)
    top_row.setSizes([220, 260])
    page._region_files_row = top_row
    page._region_axes_panel = axes_panel
    left_split = QSplitter(Qt.Orientation.Vertical)
    left_split.setChildrenCollapsible(False)
    left_split.addWidget(top_row)
    page._region_left_split = left_split

    gates_panel = _widgets_panels._build_panel_frame(ctx)
    gl = QVBoxLayout(gates_panel)
    gl.setContentsMargins(10, 8, 10, 10)
    gl.setSpacing(4)
    gl.addWidget(QLabel("<b>Detection gates</b>"))
    hint = QLabel("The selected gate limits where regions are detected.")
    hint.setWordWrap(True)
    hint.setStyleSheet("color: #6b7785; font-size: 8pt;")
    gl.addWidget(hint)
    gate_tree = QTreeWidget()
    gate_tree.setHeaderHidden(True)
    gate_tree.setStyleSheet(
        "QTreeWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
    )
    gate_tree.itemSelectionChanged.connect(
        lambda: _region_on_gate_selection(ctx, page)
    )
    gate_tree.itemDoubleClicked.connect(
        lambda item, col: _region_rename_gate(ctx, page, item)
    )
    gate_tree.itemChanged.connect(
        lambda item, col: _region_gate_item_changed(ctx, page, item, col)
    )
    gate_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    gate_tree.customContextMenuRequested.connect(
        lambda pos: _region_gate_menu(ctx, page, pos)
    )
    gl.addWidget(gate_tree, 1)
    page._region_gate_tree = gate_tree
    left_split.addWidget(gates_panel)

    regions_panel = _widgets_panels._build_panel_frame(ctx)
    rl = QVBoxLayout(regions_panel)
    rl.setContentsMargins(10, 8, 10, 10)
    rl.setSpacing(4)
    rl.addWidget(QLabel("<b>Regions</b>"))
    region_tree = _RegionTree()
    region_tree.setColumnCount(5)
    region_tree.setHeaderLabels([
        "Region", "Show", "Convert as channel", "Status",
        "Downstream visible",
    ])
    # Shift and Ctrl select several Sub-regions for a combined highlight,
    # copy or delete.
    region_tree.setSelectionMode(
        QAbstractItemView.SelectionMode.ExtendedSelection
    )
    region_tree.setSelectionBehavior(
        QAbstractItemView.SelectionBehavior.SelectRows
    )
    # Fallback widths until the tree is laid out; _RegionTree replaces them
    # with its 4:1:2:1:1 ratio of the panel width.
    region_tree.setColumnWidth(0, 190)
    region_tree.setColumnWidth(1, 44)
    region_tree.setColumnWidth(2, 118)
    region_tree.setColumnWidth(3, 92)
    region_tree.setColumnWidth(4, 112)
    header = region_tree.header()
    header.setStretchLastSection(False)
    # Every border can be dragged, so the user can widen a column (the
    # convert and status headers are long) and keep that width.
    for _column in range(5):
        header.setSectionResizeMode(
            _column, QHeaderView.ResizeMode.Interactive
        )
    region_tree.setStyleSheet(
        "QTreeWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
    )
    region_tree.itemSelectionChanged.connect(
        lambda: _region_on_region_selection(ctx, page)
    )
    region_tree.itemChanged.connect(
        lambda item, col: _region_on_region_item_changed(ctx, page, item, col)
    )
    region_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    region_tree.customContextMenuRequested.connect(
        lambda pos: _region_region_menu(ctx, page, pos)
    )
    region_tree.itemExpanded.connect(
        lambda item: _region_on_tree_expanded(ctx, page, item)
    )
    region_tree.itemCollapsed.connect(
        lambda item: _region_on_tree_expanded(ctx, page, item)
    )
    rl.addWidget(region_tree, 1)
    add_region = QPushButton("Add New Region")
    add_region.setCursor(Qt.CursorShape.PointingHandCursor)
    add_region.setEnabled(not page._region_locked)
    add_region.clicked.connect(lambda _=False: _region_add_region(ctx, page))
    rl.addWidget(add_region)
    page._region_tree = region_tree
    page._region_add_btn = add_region
    left_split.addWidget(regions_panel)
    left_split.setStretchFactor(0, 1)
    left_split.setStretchFactor(1, 1)
    left_split.setStretchFactor(2, 3)
    left_split.setSizes([120, 120, 360])
    page._region_left_ratio = (1, 1, 3)
    lay.addWidget(left_split, 1)
    return panel


def _region_axes_panel(ctx, page) -> QWidget:
    """X/Y column and transform settings, as its own panel."""
    host = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(host)
    lay.setContentsMargins(10, 8, 10, 10)
    lay.setSpacing(4)
    lay.addWidget(QLabel("<b>Axes</b>"))
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(4)
    grid.setVerticalSpacing(3)
    grid.setColumnStretch(1, 1)
    page._region_axes_combos = {}
    for row, (axis, label) in enumerate((("x", "X"), ("y", "Y"))):
        grid.addWidget(QLabel(label), row, 0)
        column = _NoWheelComboBox()
        grid.addWidget(column, row, 1)
        column.currentIndexChanged.connect(
            lambda _=0, a=axis: _region_on_axis_column(ctx, page, a)
        )
        page._region_axes_combos[axis] = column
    lay.addLayout(grid)
    hint = QLabel(
        "Regions are drawn in these two columns. Detection uses each "
        "file's own range."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet("color: #6b7785; font-size: 8pt;")
    lay.addWidget(hint)
    lay.addStretch()
    _region_rebuild_axes(ctx, page)
    return host


def _region_rebuild_axes(ctx, page) -> None:
    """Fill the axis combos with the numeric columns of the current file."""
    path = page._region_preview.get("file")
    columns = (
        _region_numeric_columns(ctx, path, page._region_task_id)
        if path else []
    )
    enabled = not page._region_locked
    for axis, combo in (page._region_axes_combos or {}).items():
        combo.blockSignals(True)
        combo.clear()
        combo.addItems([str(name) for name in columns])
        current = page._region_axes.get(axis)
        index = combo.findText(str(current)) if current else -1
        if index < 0 and not current and columns:
            index = 0 if axis == "x" else min(1, len(columns) - 1)
            page._region_axes[axis] = columns[index]
        # A file missing the chosen column leaves the combo blank instead of
        # silently switching the plane the Regions were drawn in.
        combo.setCurrentIndex(index)
        combo.setEnabled(enabled and bool(columns))
        combo.blockSignals(False)


def _region_any_samples(page) -> bool:
    for region in page._region_store.get("regions") or []:
        if region.get("samples"):
            return True
    return False


def _region_on_axis_column(ctx, page, axis) -> None:
    combo = page._region_axes_combos[axis]
    name = combo.currentText() or None
    if not name or name == page._region_axes.get(axis):
        return
    if _region_any_samples(page):
        reply = QMessageBox.question(
            ctx.host, "Change axis",
            "Changing an axis column changes the plane the Regions were "
            "drawn in, so every Region of this module will be cleared.\n\n"
            "Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            combo.blockSignals(True)
            old = page._region_axes.get(axis)
            index = combo.findText(str(old)) if old else -1
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)
            return
        page._region_store["regions"] = []
        page._region_selected_region_id = None
        page._region_selected_sample = None
        page._region_selected_sub_id = None
        page._region_selected_subs = []
        page._region_params["channels"] = {}
        page._region_params["outputs"] = {}
        _region_rebuild_region_tree(ctx, page)
        _region_style_panel_from_selection(ctx, page)
    page._region_axes[axis] = name
    page._region_params["axes"] = page._region_axes
    used = {page._region_axes.get("x"), page._region_axes.get("y")}
    if page._region_detect.get("signal") in used:
        page._region_detect["signal"] = _region_default_signal(
            ctx, page._region_preview.get("file"),
            page._region_task_id, page._region_axes,
        )
    _region_mark_dirty(ctx, page)
    _region_rebuild_detect_panel(ctx, page)
    page._region_need_fit = True
    _region_render_image(ctx, page)
    _region_sync_gate_rois(ctx, page)
    _region_render_overlays(ctx, page)


def _region_middle_panel(ctx, page) -> QWidget:
    panel = QWidget()
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)

    image_panel = _widgets_panels._build_panel_frame(ctx)
    top_lay = QVBoxLayout(image_panel)
    top_lay.setContentsMargins(0, 0, 0, 0)
    top_lay.setSpacing(0)

    tools = QWidget()
    tools.setStyleSheet(
        "background: #fbfcfe; border-bottom: 1px solid #e3e8ef;"
    )
    tl = QHBoxLayout(tools)
    tl.setContentsMargins(10, 8, 10, 8)
    tl.setSpacing(6)
    tl.addWidget(QLabel("<b>Tools</b>"))
    tl.addWidget(QLabel("<b>Gating tools</b>"))
    page._region_tool_buttons = {}
    from smage.widgets.plot_axes import _gate_tool_icon
    for text, key in (
        ("Rectangle", "rect"),
        ("Ellipse", "ellipse"),
        ("Polygon", "polygon"),
    ):
        btn = QPushButton()
        btn.setIcon(_gate_tool_icon(key))
        btn.setToolTip(text)
        btn.setFixedSize(30, 30)
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setEnabled(not page._region_locked)
        btn.clicked.connect(
            lambda _=False, k=key: _region_set_gate_tool(ctx, page, k)
        )
        tl.addWidget(btn)
        page._region_tool_buttons[key] = btn
    tl.addSpacing(12)
    tl.addWidget(QLabel("<b>Region tools</b>"))
    page._region_region_buttons = {}
    for text, key in (
        ("Region in", "region_in"),
        ("Region out", "region_out"),
    ):
        btn = QPushButton(text)
        btn.setToolTip(
            "Add a filled polygon to the selected Region."
            if key == "region_in" else
            "Remove the drawn polygon from the selected Sub-region."
        )
        btn.setFixedHeight(30)
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setEnabled(not page._region_locked)
        btn.clicked.connect(
            lambda _=False, k=key: _region_set_region_tool(ctx, page, k)
        )
        tl.addWidget(btn)
        page._region_region_buttons[key] = btn
    move_btn = QPushButton("Region move")
    move_btn.setToolTip(
        "Drag the selected Sub-region with the mouse; click again to stop."
    )
    move_btn.setFixedHeight(30)
    move_btn.setCheckable(True)
    move_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    move_btn.setEnabled(not page._region_locked)
    move_btn.clicked.connect(
        lambda _=False: _region_toggle_move(ctx, page)
    )
    tl.addWidget(move_btn)
    page._region_move_btn = move_btn
    tl.addStretch()
    top_lay.addWidget(tools)
    escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), page)
    escape.activated.connect(lambda: _region_cancel_drawing(ctx, page))
    page._region_escape = escape

    viewbox = _GateViewBox(
        on_gate_created=lambda tool, roi: _region_on_gate_created(
            ctx, page, tool, roi
        ),
        on_empty_click=lambda: None,
        on_move_drag=lambda ev: _region_move_drag(ctx, page, ev),
    )
    viewbox.gate_color = _GATE_PEN
    plot_item = _make_fit_plot_item(viewbox=viewbox)
    plot_widget = pg.PlotWidget(plotItem=plot_item)
    plot_widget.setBackground("#ffffff")
    plot_widget.showGrid(x=True, y=True, alpha=0.2)
    plot_widget.getPlotItem().setAxisItems({
        "bottom": _make_sci_axis("bottom"),
        "left": _make_sci_axis("left"),
    })
    viewbox.setMouseEnabled(True, True)
    # The Region image has no context-menu actions yet; remove pyqtgraph's
    # built-in View All / Mouse Mode / Export menu from a right-click.
    viewbox.setMenuEnabled(False)
    plot_item.setMenuEnabled(False)
    plot_widget._gate_cache_data = True
    plot_item._on_fit = lambda: _region_fit_image(page)
    try:
        plot_item.autoBtn.clicked.disconnect()
    except (RuntimeError, TypeError):
        pass
    plot_item.autoBtn.clicked.connect(lambda _=None: _region_fit_image(page))
    plot_widget.setMinimumSize(240, 220)
    page._region_plot_widget = plot_widget
    page._region_viewbox = viewbox
    viewbox.toolClicked.connect(lambda: _region_note_tool_click(page))
    # Delete / Backspace undo the last polygon anchor while drawing.  They
    # are scoped to the plot and stay disabled otherwise, so text fields and
    # pyqtgraph's Backspace zoom history keep their normal behaviour.
    page._region_anchor_shortcuts = []
    for key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
        shortcut = QShortcut(QKeySequence(key), plot_widget)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.setEnabled(False)
        shortcut.activated.connect(
            lambda: _region_delete_last_anchor(page)
        )
        page._region_anchor_shortcuts.append(shortcut)
    # Space adds an anchor at the cursor.  It is parented to the page (not
    # the plot) so it still works while the Region in / out button has the
    # keyboard focus, and it only consumes Space while a polygon is being
    # drawn; it never starts a pan or any other mouse action.
    space = QShortcut(QKeySequence(Qt.Key.Key_Space), page)
    space.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    space.setAutoRepeat(False)
    space.setEnabled(False)
    space.activated.connect(lambda: _region_add_anchor_at_hover(page))
    page._region_anchor_shortcuts.append(space)
    plot_widget.scene().sigMouseClicked.connect(
        lambda event: _region_on_image_click(ctx, page, event)
    )
    top_lay.addWidget(plot_widget, 1)

    detect_panel = _widgets_panels._build_panel_frame(ctx)
    dl = QVBoxLayout(detect_panel)
    dl.setContentsMargins(10, 8, 10, 8)
    dl.setSpacing(4)
    dl.addWidget(QLabel("<b>Detect Region</b>"))
    detect_body = QWidget()
    bl = QVBoxLayout(detect_body)
    bl.setContentsMargins(0, 0, 0, 0)
    bl.setSpacing(4)
    page._region_detect_host = QWidget()
    page._region_detect_layout = QVBoxLayout(page._region_detect_host)
    page._region_detect_layout.setContentsMargins(0, 0, 0, 0)
    page._region_detect_layout.setSpacing(4)
    bl.addWidget(page._region_detect_host)
    page._region_detect_status = QLabel("")
    page._region_detect_status.setWordWrap(True)
    page._region_detect_status.setStyleSheet("color: #6b7785;")
    bl.addWidget(page._region_detect_status)
    # The form stays scrollable inside its own panel, so the splitter can
    # still reach the 3:1 image/detection ratio.
    detect_scroll = QScrollArea()
    detect_scroll.setWidgetResizable(True)
    detect_scroll.setFrameShape(QFrame.Shape.NoFrame)
    # Scoped selectors keep the transparent rule from reaching QToolTip,
    # whose palette would otherwise turn black.
    detect_scroll.setObjectName("regionDetectScroll")
    detect_scroll.setStyleSheet(
        "QScrollArea#regionDetectScroll { background: transparent; }"
    )
    detect_scroll.setWidget(detect_body)
    page._region_detect_scroll = detect_scroll
    dl.addWidget(detect_scroll, 1)
    middle_split = QSplitter(Qt.Orientation.Vertical)
    middle_split.setChildrenCollapsible(False)
    middle_split.addWidget(image_panel)
    middle_split.addWidget(detect_panel)
    middle_split.setStretchFactor(0, 3)
    middle_split.setStretchFactor(1, 1)
    middle_split.setSizes([600, 200])
    page._region_middle_split = middle_split
    lay.addWidget(middle_split, 1)
    return panel


def _region_right_panel(ctx, page) -> QWidget:
    panel = QWidget()
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)

    settings_panel = _widgets_panels._build_panel_frame(ctx)
    sl0 = QVBoxLayout(settings_panel)
    sl0.setContentsMargins(10, 8, 10, 10)
    sl0.setSpacing(6)
    sl0.addWidget(QLabel("<b>Plot settings</b>"))
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setObjectName("regionSettingsScroll")
    scroll.setStyleSheet(
        "QScrollArea#regionSettingsScroll { background: transparent; }"
    )
    host = QWidget()
    host.setObjectName("regionSettingsHost")
    host.setStyleSheet(
        "QWidget#regionSettingsHost { background: transparent; }"
    )
    settings = QVBoxLayout(host)
    settings.setContentsMargins(0, 0, 0, 0)
    settings.setSpacing(6)
    scroll.setWidget(host)
    sl0.addWidget(scroll, 1)
    page._region_settings_layout = settings

    style_panel = _widgets_panels._build_panel_frame(ctx)
    sl = QVBoxLayout(style_panel)
    sl.setContentsMargins(10, 8, 10, 10)
    sl.setSpacing(4)
    sl.addWidget(QLabel("<b>Region setting</b>"))
    fill_row = QHBoxLayout()
    fill_row.addWidget(QLabel("Fill"))
    fill_btn = QPushButton()
    fill_btn.setFixedSize(28, 20)
    fill_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    fill_btn.clicked.connect(lambda _=False: _region_pick_style(ctx, page, "fill"))
    fill_row.addWidget(fill_btn)
    fill_row.addWidget(QLabel("Opacity"))
    opacity = QSlider(Qt.Orientation.Horizontal)
    opacity.setRange(0, 100)
    opacity.setValue(25)
    opacity.valueChanged.connect(
        lambda value: _region_set_style(ctx, page, "fill_opacity", value / 100.0)
    )
    fill_row.addWidget(opacity, 1)
    sl.addLayout(fill_row)
    edge_row = QHBoxLayout()
    edge_row.addWidget(QLabel("Edge"))
    edge_btn = QPushButton()
    edge_btn.setFixedSize(28, 20)
    edge_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    edge_btn.clicked.connect(lambda _=False: _region_pick_style(ctx, page, "edge"))
    edge_row.addWidget(edge_btn)
    edge_row.addWidget(QLabel("Width"))
    width = _NoWheelSpinBox()
    width.setRange(0, 12)
    width.setValue(2)
    width.valueChanged.connect(
        lambda value: _region_set_style(
            ctx, page, "edge_width", float(value)
        )
    )
    edge_row.addWidget(width)
    edge_row.addStretch()
    sl.addLayout(edge_row)
    reset = QPushButton("Reset to default")
    reset.setCursor(Qt.CursorShape.PointingHandCursor)
    reset.clicked.connect(lambda _=False: _region_reset_style(ctx, page))
    sl.addWidget(reset)
    page._region_fill_btn = fill_btn
    page._region_edge_btn = edge_btn
    page._region_opacity = opacity
    page._region_edge_width = width
    page._region_style_widgets = [
        fill_btn, edge_btn, opacity, width, reset,
    ]
    log_panel = _widgets_panels._build_panel_frame(ctx)
    ll = QVBoxLayout(log_panel)
    ll.setContentsMargins(10, 8, 10, 10)
    ll.setSpacing(4)
    ll.addWidget(QLabel("<b>Log</b>"))
    log_box = _widgets_panels._log_widget(
        "Detection progress appears here…"
    )
    for line in getattr(page, "_region_log_lines", []):
        log_box.appendPlainText(line)
    log_box.verticalScrollBar().setValue(
        log_box.verticalScrollBar().maximum()
    )
    ll.addWidget(log_box, 1)
    page._region_log = log_box

    right_split = QSplitter(Qt.Orientation.Vertical)
    right_split.setChildrenCollapsible(False)
    right_split.addWidget(settings_panel)
    right_split.addWidget(style_panel)
    right_split.addWidget(log_panel)
    right_split.setStretchFactor(0, 3)
    right_split.setStretchFactor(1, 1)
    right_split.setStretchFactor(2, 1)
    right_split.setSizes([450, 150, 150])
    page._region_right_split = right_split
    lay.addWidget(right_split, 1)
    return panel


# ---------------------------------------------------------------------------
# Files, preview image and settings
# ---------------------------------------------------------------------------

def _region_select_files(ctx, page) -> None:
    records = _region_image_records(ctx, page._region_task_id)
    names = [rec.get("name", "") for rec in records]
    by_name = {rec.get("name", ""): rec.get("parquet") for rec in records}
    current = [
        _region_file_name(ctx, path, page._region_task_id)
        for path in page._region_files
    ]
    chosen = _widgets_picker._pick_items_dialog(
        ctx, "Select table files", names, current, "Filter files…",
    )
    if chosen is None:
        return
    page._region_files = [
        str(by_name[name]) for name in chosen if by_name.get(name)
    ]
    page._region_store["files"] = list(page._region_files)
    page._region_params["files"] = list(page._region_files)
    kept = [
        path for path in page._region_detect_files
        if path in page._region_files
    ]
    page._region_detect_files = kept or list(page._region_files)
    page._region_detect["files"] = list(page._region_detect_files)
    if page._region_preview.get("file") not in page._region_files:
        page._region_preview["file"] = (
            page._region_files[0] if page._region_files else None
        )
    _region_mark_dirty(ctx, page)
    _region_rebuild_files(ctx, page)
    _region_rebuild_detect_panel(ctx, page)
    _region_rebuild_region_tree(ctx, page)
    _region_switch_file(ctx, page, page._region_preview.get("file"))


def _region_rebuild_files(ctx, page) -> None:
    from PySide6.QtWidgets import QListWidgetItem

    file_list = page._region_files_list
    file_list.clear()
    for path in page._region_files:
        item = QListWidgetItem(
            _region_file_name(ctx, path, page._region_task_id)
        )
        item.setData(Qt.ItemDataRole.UserRole, str(path))
        file_list.addItem(item)
    page._region_files_count.setText(
        f"{len(page._region_files)} table file(s)"
    )


def _region_switch_file(ctx, page, path) -> None:
    if path not in page._region_files:
        path = page._region_files[0] if page._region_files else None
    previous = page._region_preview.get("file")
    if page._region_move_mode and path != previous:
        # The selected Sub-region belongs to the old file's Sample.
        _region_stop_move(page)
    page._region_preview["file"] = path
    page._region_preview["file_name"] = (
        _region_file_name(ctx, path, page._region_task_id) if path else None
    )
    file_list = getattr(page, "_region_files_list", None)
    if file_list is not None:
        for index in range(file_list.count()):
            if file_list.item(index).data(Qt.ItemDataRole.UserRole) == path:
                file_list.setCurrentRow(index)
                break
    _region_rebuild_axes(ctx, page)
    columns = _region_numeric_columns(
        ctx, path, page._region_task_id
    ) if path else []
    if page._region_preview.get("channel") not in columns:
        page._region_preview["channel"] = _region_default_preview_channel(
            ctx, path, page._region_task_id, page._region_axes
        )
        page._region_preview["channel_min"] = None
        page._region_preview["channel_max"] = None
    _region_rebuild_settings(ctx, page)
    _region_rebuild_detect_panel(ctx, page)
    if path != previous:
        # Only a different file needs a fresh fit; re-selecting the current
        # file keeps the zoom the user chose.
        page._region_need_fit = True
    _region_render_image(ctx, page)


def _region_render_image(ctx, page) -> None:
    """Draw the scatter preview and the Region/gate overlays."""
    plot_widget = page._region_plot_widget
    preview = page._region_preview
    path = preview.get("file")
    if not path:
        _region_drop_view_items(page)
        plot_widget.clear()
        plot_widget.setTitle(
            "Select a table file", color="#6b7785", size="10pt"
        )
        return
    x_name = page._region_axes.get("x")
    y_name = page._region_axes.get("y")
    if not x_name or not y_name:
        _region_drop_view_items(page)
        plot_widget.clear()
        plot_widget.setTitle(
            "Choose the X and Y columns", color="#c0392b", size="10pt"
        )
        return
    max_points = 50_000
    plot_type = preview.get("plot_type") or "scatter"
    channel = preview.get("channel") if plot_type == "scatter" else None
    columns = [x_name, y_name]
    if channel and channel not in columns:
        columns.append(channel)
    ready = ctx._pool_ready(
        path, page._region_task_id, columns, max_points=max_points
    )
    if ready is None:
        pending = ctx._pool_pending_keys(
            path, page._region_task_id, columns,
            max_points=max_points,
        )
        if pending and any(k in ctx._pool_failed for k in pending):
            plot_widget.setTitle(
                "The X/Y columns are not available in this file",
                color="#c0392b", size="10pt",
            )
            return
        if pending:
            def redraw(_ctx=ctx, _page=page):
                try:
                    _region_render_image(_ctx, _page)
                except RuntimeError:
                    pass  # the page was closed while the pool was building

            ctx._pool_register(pending[0], redraw)
        plot_widget.setTitle(
            "Loading data…", color="#6b7785", size="10pt"
        )
        return
    _indices, arrays = ready
    from smage.core.settings import _setting

    try:
        point_limit = int(_setting("plot", "max_points", 50000) or 50000)
    except (TypeError, ValueError):
        point_limit = 50000
    point_limit = max(1000, point_limit)
    # An overlay/plain filter keeps the same rows in every redraw: only the
    # points inside the selected gate (and its ancestors) are drawn.
    filter_mask = None
    if preview.get("filter"):
        filter_mask, filter_error = ctx._figure_filter_mask(
            preview, page._region_task_id
        )
        if filter_error:
            _region_drop_view_items(page)
            plot_widget.clear()
            plot_widget.setTitle(
                filter_error, color="#c0392b", size="10pt"
            )
            return
    # clear() does not remove items added to the viewbox (Region overlays,
    # gate ROIs), so remove them explicitly first.
    _region_drop_view_items(page)
    plot_widget.clear()
    x_cfg, y_cfg = _region_axis_configs(page)
    x = _region_forward(
        np.asarray(arrays[x_name], dtype="float64"), x_cfg
    )
    y = _region_forward(
        np.asarray(arrays[y_name], dtype="float64"), y_cfg
    )
    keep = np.isfinite(x) & np.isfinite(y)
    if filter_mask is not None:
        mask_values = np.asarray(filter_mask, dtype=bool)
        if _indices.size and int(_indices.max()) < mask_values.size:
            keep = keep & mask_values[_indices]
    keep_index = np.flatnonzero(keep)
    # The pool holds far more rows than the scatter should draw; painting
    # hundreds of thousands of points blocks the window on every repaint.
    if keep_index.size > point_limit:
        keep_index = keep_index[:point_limit]
    x = x[keep_index]
    y = y[keep_index]
    brush = pg.mkBrush(60, 90, 140, 90)
    if plot_type == "overlay":
        colors = ctx._figure_overlay_point_colors(
            {"layers": preview.get("layers") or []},
            page._region_task_id, path, int(keep_index.size), keep,
            _indices, True, None, point_limit,
        )
        brush = [
            pg.mkBrush(int(r), int(g), int(b)) for r, g, b in colors
        ]
    elif channel and channel in arrays:
        from smage.core.settings import _default_palette
        from smage.widgets.colormap import (
            _figure_colormap, _label_indices, _label_transparent_mask,
        )

        values = np.asarray(arrays[channel], dtype="float64")[keep_index]
        cmap = _figure_colormap(
            preview.get("palette") or _default_palette()
        )
        label_colors = getattr(cmap, "label_colors", None)
        if label_colors:
            # Discrete mask/label values: colour by the value itself, not by
            # its position between Min and Max; Scale is display-only and
            # would destroy the integer identity.
            indices, finite_mask = _label_indices(values)
            hidden = _label_transparent_mask(
                values, preview.get("label_transparent")
            )
            brushes_by_index = {}
            brush = []
            for position, index in enumerate(indices):
                key = (
                    None
                    if (not finite_mask[position] or hidden[position])
                    else int(index)
                )
                entry = brushes_by_index.get(key)
                if entry is None:
                    if key is None:
                        entry = pg.mkBrush(0, 0, 0, 0)
                    else:
                        rgb = label_colors[key]
                        entry = pg.mkBrush(rgb[0], rgb[1], rgb[2], 200)
                    brushes_by_index[key] = entry
                brush.append(entry)
        else:
            # The pool holds pipeline values; Scale transforms are display-only.
            for config in _widgets_plot_renderer._figure_axis_scale_configs(
                ctx, page._region_task_id, path, channel
            ):
                values = _apply_scale_transform(values, config)
            lo = preview.get("channel_min")
            hi = preview.get("channel_max")
            finite = values[np.isfinite(values)]
            auto_lo = float(finite.min()) if finite.size else 0.0
            auto_hi = float(finite.max()) if finite.size else 1.0
            lo = auto_lo if lo is None else float(lo)
            hi = auto_hi if hi is None else float(hi)
            if not np.isfinite(lo):
                lo = auto_lo
            if not np.isfinite(hi) or hi <= lo:
                hi = lo + 1.0
            levels = cmap.map(np.linspace(0.0, 1.0, 256), mode="byte")
            palette = [
                pg.mkBrush(int(r), int(g), int(b)) for r, g, b, _a in levels
            ]
            norm = np.clip((np.nan_to_num(values, nan=lo) - lo) / (hi - lo),
                           0.0, 1.0)
            index = np.clip((norm * 255).astype(np.int64), 0, 255)
            brush = [palette[int(i)] for i in index]
    if preview.get("fixed_point_size"):
        point_size = _widgets_plot_renderer._point_size_px(
            preview.get("point_size")
        )
    else:
        point_size = _widgets_plot_renderer.POINT_SIZE_DEFAULT
    # A plain ScatterPlotItem accepts clicks that land on a spot, which would
    # stop the polygon tools from placing an anchor there: the ViewBox never
    # sees the click.  Figure and Gating use the same click-transparent
    # scatter for this reason.
    scatter = _NoClickScatter(
        x=x, y=y, size=point_size, pen=pg.mkPen(None), brush=brush,
    )
    scatter.setZValue(1)
    # Cache the rendered points: moving a Region ROI or repainting the panel
    # then blits the cached pixmap instead of painting every point again.
    scatter.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
    plot_widget.addItem(scatter)
    page._region_scatter_item = scatter
    plot_widget.setTitle("")
    item = plot_widget.getPlotItem()
    item.setLabel("bottom", str(x_name))
    item.setLabel("left", str(y_name))
    ctx._figure_set_original_ticks(
        plot_widget, "bottom",
        [x_cfg] if x_cfg.get("method") != "linear" else [], x,
    )
    ctx._figure_set_original_ticks(
        plot_widget, "left",
        [y_cfg] if y_cfg.get("method") != "linear" else [], y,
    )
    if getattr(page, "_region_need_fit", False):
        page._region_need_fit = False
        vb = plot_widget.getPlotItem().getViewBox()
        if x.size:
            pad_x = (float(np.nanmax(x)) - float(np.nanmin(x))) * 0.02 or 1.0
            pad_y = (float(np.nanmax(y)) - float(np.nanmin(y))) * 0.02 or 1.0
            vb.setRange(
                xRange=(float(np.nanmin(x)) - pad_x,
                        float(np.nanmax(x)) + pad_x),
                yRange=(float(np.nanmin(y)) - pad_y,
                        float(np.nanmax(y)) + pad_y),
                padding=0,
            )
    _region_sync_gate_rois(ctx, page)
    _region_render_overlays(ctx, page)
    _region_render_grid(ctx, page)


def _region_set_image_levels(ctx, page, low, high) -> None:
    """Min/Max of the preview channel (plot units; None = automatic)."""
    preview = page._region_preview
    preview["channel_min"] = low
    preview["channel_max"] = high
    page._region_params["preview_min"] = low
    page._region_params["preview_max"] = high
    _region_mark_dirty(ctx, page)
    _region_render_image(ctx, page)


def _region_fit_image(page) -> None:
    page._region_need_fit = True
    plot_widget = page._region_plot_widget
    vb = plot_widget.getPlotItem().getViewBox()
    try:
        vb.enableAutoRange()
    except Exception:  # noqa: BLE001
        pass


def _region_heal_preview_refs(ctx, page) -> None:
    """Re-attach preview gate refs to this module's own Gating ancestors.

    A copied module can reference the source Gating task, and a rebuilt gate
    tree can change gate ids.  Resolve within the current chain (message:
    task/gate, then gate name, then gate id) and drop what no longer exists,
    instead of showing another branch's gates.  The healed settings are kept
    in memory; they are written when the module is saved.
    """
    plot = {
        "filter": page._region_preview.get("filter"),
        "layers": page._region_preview.get("layers") or [],
    }
    if not _data_gate_refs.heal_gate_refs_in_plot(
        ctx, page._region_task_id, plot
    ):
        return
    page._region_preview["filter"] = plot.get("filter")
    page._region_preview["layers"] = plot.get("layers") or []
    params = page._region_params
    params["preview_filter"] = page._region_preview["filter"]
    params["preview_layers"] = [
        dict(layer) for layer in page._region_preview["layers"]
    ]


def _region_sync_preview_params(ctx, page) -> None:
    """Copy the preview plot settings into the saved module params."""
    preview = page._region_preview
    params = page._region_params
    params["preview_plot_type"] = preview.get("plot_type")
    params["preview_palette"] = preview.get("palette")
    params["preview_label_transparent"] = preview.get("label_transparent")
    params["preview_fixed_point_size"] = bool(
        preview.get("fixed_point_size")
    )
    params["preview_point_size"] = preview.get("point_size")
    params["preview_filter"] = preview.get("filter")
    params["preview_layers"] = [
        dict(layer) for layer in preview.get("layers") or []
    ]


def _region_preview_changed(ctx, page) -> None:
    """A plot setting changed: persist it, mark dirty and redraw."""
    _region_sync_preview_params(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_image(ctx, page)


def _region_rebuild_settings(ctx, page) -> None:
    layout = getattr(page, "_region_settings_layout", None)
    if layout is None:
        return
    _widgets_panels._clear_settings_layout(ctx, layout)
    preview = page._region_preview
    enabled = not page._region_locked
    layout.addWidget(QLabel("File"))
    file_combo = _NoWheelComboBox()
    for path in page._region_files:
        file_combo.addItem(
            _region_file_name(ctx, path, page._region_task_id), path
        )
    if preview.get("file") is not None:
        index = file_combo.findData(preview["file"])
        if index >= 0:
            file_combo.setCurrentIndex(index)
    file_combo.setEnabled(enabled)
    layout.addWidget(_widgets_panels._file_nav_row(ctx, file_combo, enabled))

    layout.addWidget(QLabel("Plot type"))
    plot_combo = _NoWheelComboBox()
    plot_combo.addItem("Scatter", "scatter")
    plot_combo.addItem("Overlay", "overlay")
    plot_combo.setCurrentIndex(
        max(0, plot_combo.findData(preview.get("plot_type") or "scatter"))
    )
    plot_combo.setEnabled(enabled)
    layout.addWidget(plot_combo)

    # The filter is shared by both plot types; it is kept when the file
    # changes.
    layout.addWidget(QLabel("Filter"))
    filter_combo = _NoWheelComboBox()
    filter_combo.addItem("None", None)
    current_filter = preview.get("filter") or {}
    filter_options = _widgets_plot_overlay._overlay_filter_options(
        ctx, page._region_task_id
    )
    selected_filter = 0
    for index, (label, value) in enumerate(filter_options, start=1):
        filter_combo.addItem(label, value)
        if (
            value.get("task_id") == current_filter.get("task_id")
            and value.get("gate_id") == current_filter.get("gate_id")
        ):
            selected_filter = index
    filter_combo.setCurrentIndex(selected_filter)
    filter_combo.setEnabled(enabled)
    layout.addWidget(filter_combo)

    plot_type = preview.get("plot_type") or "scatter"
    channel_combo = None
    palette_combo = None
    if plot_type == "overlay":
        # Gate layers, colours and point size, identical to Figure's
        # overlay plot settings.
        _widgets_plot_overlay._overlay_settings(
            ctx, layout, preview, enabled, page._region_task_id,
            on_change=lambda: _region_preview_changed(ctx, page),
            on_rebuild=lambda: _region_rebuild_settings(ctx, page),
        )
    else:
        layout.addWidget(QLabel("Channel"))
        channel_combo = _NoWheelComboBox()
        channel_combo.addItem("(none)", None)
        rec = _widgets_plot_renderer._figure_record(ctx, preview.get("file"))
        parquet = rec.get("parquet") if rec else preview.get("file")
        columns = _region_numeric_columns(
            ctx, parquet, page._region_task_id
        ) if parquet else []
        axes = {page._region_axes.get("x"), page._region_axes.get("y")}
        for name in columns:
            if name in axes:
                continue
            channel_combo.addItem(str(name), str(name))
        channel = preview.get("channel")
        index = channel_combo.findData(channel) if channel else 0
        channel_combo.setCurrentIndex(max(0, index))
        channel_combo.setEnabled(enabled and bool(columns))
        layout.addWidget(channel_combo)

        channel_now = channel_combo.currentData()
        configs = _widgets_plot_renderer._figure_axis_scale_configs(
            ctx, page._region_task_id, parquet, channel_now
        ) if channel_now else []
        # A sampled distribution keeps the histogram instant on large
        # tables; the level controls use it for Auto set and Reset too.
        hist_values = None
        if channel_now and parquet:
            try:
                rows = ctx._data_row_count(parquet)
                sample_idx = _rt_sample_indices(
                    rows, 200_000, _rt_seed(parquet)
                )
                sampled = _data_columns._column_data(
                    ctx, page._region_task_id, parquet, [channel_now],
                    sample_indices=sample_idx,
                )
                hist_values = sampled.get(channel_now)
            except Exception:  # noqa: BLE001 - the histogram is optional
                hist_values = None
        _widgets_image_level._image_level_controls(
            ctx, layout, channel_now,
            preview.get("channel_min"), preview.get("channel_max"), enabled,
            on_minmax=lambda lo, hi: _region_set_image_levels(ctx, page, lo, hi),
            task_id=page._region_task_id,
            parquet_path=parquet,
            configs=configs,
            values=hist_values,
        )
        hint = QLabel(
            "Points are coloured by the channel between Min and Max; "
            "detection always reads the file through the pipeline."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6b7785; font-size: 8pt;")
        layout.addWidget(hint)

        from smage.core.settings import _default_palette

        layout.addWidget(QLabel("Palette"))
        palette_combo = _NoWheelComboBox()
        ctx._populate_palette_combo(
            palette_combo, preview.get("palette") or _default_palette()
        )
        palette_combo.setEnabled(enabled)
        layout.addWidget(palette_combo)

        # Random labels colours by integer value; one value can be hidden.
        transparent_row = QWidget()
        trow = QHBoxLayout(transparent_row)
        trow.setContentsMargins(0, 0, 0, 0)
        trow.setSpacing(6)
        trow.addWidget(QLabel("Transparent value"))
        transparent_edit = QLineEdit()
        transparent_edit.setPlaceholderText("none")
        transparent_edit.setFixedWidth(72)
        value = preview.get("label_transparent")
        transparent_edit.setText("" if value is None else str(value))
        transparent_edit.setEnabled(enabled)
        transparent_edit.setToolTip(
            "Label value drawn invisible with the Random labels palette. "
            "Leave empty to colour every value."
        )
        trow.addWidget(transparent_edit)
        trow.addStretch()
        layout.addWidget(transparent_row)

        def sync_transparent_row():
            from smage.widgets.colormap import _is_label_palette

            transparent_row.setVisible(
                _is_label_palette(preview.get("palette"))
            )

        sync_transparent_row()

        def on_transparent():
            text = transparent_edit.text().strip()
            if not text:
                preview.pop("label_transparent", None)
            else:
                try:
                    preview["label_transparent"] = float(text)
                except ValueError:
                    return
            _region_preview_changed(ctx, page)

        transparent_edit.editingFinished.connect(on_transparent)
        _widgets_plot_overlay._point_size_settings(
            ctx, layout, preview, enabled,
            on_change=lambda: _region_preview_changed(ctx, page),
        )
    layout.addStretch()

    def on_file():
        _region_switch_file(ctx, page, file_combo.currentData())

    def on_plot_type(_=0):
        kind = plot_combo.currentData() or "scatter"
        if kind == preview.get("plot_type"):
            return
        preview["plot_type"] = kind
        page._region_params["preview_plot_type"] = kind
        _region_mark_dirty(ctx, page)
        _region_rebuild_settings(ctx, page)
        _region_render_image(ctx, page)

    def on_filter(_=0):
        preview["filter"] = filter_combo.currentData()
        _region_preview_changed(ctx, page)

    def on_channel(_index=0):
        preview["channel"] = channel_combo.currentData()
        preview["channel_min"] = None
        preview["channel_max"] = None
        page._region_params["preview_channel"] = preview["channel"]
        page._region_params["preview_min"] = None
        page._region_params["preview_max"] = None
        _region_mark_dirty(ctx, page)
        _region_rebuild_settings(ctx, page)
        _region_render_image(ctx, page)

    def on_palette(_index=0):
        preview["palette"] = (
            palette_combo.currentData() or palette_combo.currentText()
        )
        sync_transparent_row()
        _region_preview_changed(ctx, page)

    file_combo.currentIndexChanged.connect(lambda _=0: on_file())
    plot_combo.currentIndexChanged.connect(on_plot_type)
    filter_combo.currentIndexChanged.connect(on_filter)
    if channel_combo is not None:
        channel_combo.currentIndexChanged.connect(on_channel)
    if palette_combo is not None:
        palette_combo.currentIndexChanged.connect(on_palette)
    page._region_file_combo = file_combo
    page._region_channel_combo = channel_combo
    page._region_plot_combo = plot_combo
    page._region_filter_combo = filter_combo
    page._region_palette_combo = palette_combo


# ---------------------------------------------------------------------------
# Internal detection gate tree
# ---------------------------------------------------------------------------

def _region_gate_by_id(page, gate_id):
    for gate in page._region_store.get("gates") or []:
        if str(gate.get("id")) == str(gate_id):
            return gate
    return None


def _region_gate_children(page, gate_id):
    return [
        gate for gate in page._region_store.get("gates") or []
        if str(gate.get("parent")) == str(gate_id)
    ]


def _region_rebuild_gate_tree(ctx, page) -> None:
    tree = page._region_gate_tree
    tree.blockSignals(True)
    tree.clear()
    root = QTreeWidgetItem(["Root (whole plane)"])
    root.setData(0, Qt.ItemDataRole.UserRole, None)
    tree.addTopLevelItem(root)
    by_parent = {}
    for gate in page._region_store.get("gates") or []:
        by_parent.setdefault(str(gate.get("parent") or ""), []).append(gate)
    for gate in by_parent.get("", []):
        _region_add_gate_item(page, tree, root, gate, by_parent)
    tree.expandAll()
    tree.blockSignals(False)
    selected = page._region_selected_gate_id
    if selected:
        item = _region_find_gate_item(tree, selected)
        if item is not None:
            tree.setCurrentItem(item)
    else:
        tree.setCurrentItem(root)


def _region_add_gate_item(page, tree, parent, gate, by_parent) -> None:
    item = QTreeWidgetItem([str(gate.get("name") or "Gate")])
    item.setData(0, Qt.ItemDataRole.UserRole, str(gate.get("id")))
    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
    if gate.get("type") in ("not", "and", "or"):
        item.setToolTip(0, "Boolean gate: selects the combined points.")
    per_file = page._region_store.get("per_file") or {}
    if str(gate.get("id")) in per_file:
        item.setToolTip(
            0, "Geometry is adjusted separately for each file."
        )
        font = item.font(0)
        font.setItalic(True)
        item.setFont(0, font)
    parent.addChild(item)
    for child in by_parent.get(str(gate.get("id")), []):
        _region_add_gate_item(page, tree, item, child, by_parent)


def _region_find_gate_item(tree, gate_id):
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        if str(item.data(0, Qt.ItemDataRole.UserRole)) == str(gate_id):
            return item
        stack.extend(item.child(i) for i in range(item.childCount()))
    return None


def _region_on_gate_selection(ctx, page) -> None:
    tree = page._region_gate_tree
    item = tree.currentItem()
    gate_id = item.data(0, Qt.ItemDataRole.UserRole) if item else None
    page._region_selected_gate_id = gate_id
    _region_style_gate_rois(page)


def _region_rename_gate(ctx, page, item) -> None:
    if item is None:
        return
    if not item.data(0, Qt.ItemDataRole.UserRole):
        return
    page._region_gate_tree.editItem(item, 0)


def _region_gate_item_changed(ctx, page, item, column) -> None:
    if column != 0 or page._region_updating:
        return
    gate_id = item.data(0, Qt.ItemDataRole.UserRole)
    if not gate_id:
        return
    gate = _region_gate_by_id(page, gate_id)
    if gate is None:
        return
    text = item.text(0).strip()
    if not text:
        page._region_updating = True
        item.setText(0, str(gate.get("name") or "Gate"))
        page._region_updating = False
        return
    gate["name"] = text
    _region_mark_dirty(ctx, page)


def _region_gate_menu(ctx, page, pos) -> None:
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QMenu
    item = page._region_gate_tree.itemAt(pos)
    if item is None:
        return
    gate_id = item.data(0, Qt.ItemDataRole.UserRole)
    gate = _region_gate_by_id(page, gate_id) if gate_id else None
    menu = QMenu(ctx.host)
    rename = menu.addAction("Rename")
    delete = menu.addAction("Delete gate")
    delete.setEnabled(bool(gate_id))
    if gate is not None:
        bool_menu = menu.addMenu("Boolean gating")
        not_act = bool_menu.addAction("NOT")
        and_act = bool_menu.addAction("AND")
        or_act = bool_menu.addAction("OR")
        menu.addSeparator()
        per_file = page._region_store.get("per_file") or {}
        perfile_act = QAction("Per-file gate", menu)
        perfile_act.setCheckable(True)
        perfile_act.setChecked(str(gate_id) in per_file)
        perfile_act.setEnabled(gate.get("type") not in ("not", "and", "or"))
        perfile_act.setToolTip(
            "Adjust this gate's position and size separately for each file."
        )
        menu.addAction(perfile_act)
        unify_act = QAction("Apply one file to all…", menu)
        unify_act.setEnabled(gate.get("type") not in ("not", "and", "or"))
        unify_act.setToolTip(
            "Copy this gate's shape from one selected file to every "
            "selected file."
        )
        menu.addAction(unify_act)
    chosen = menu.exec(page._region_gate_tree.viewport().mapToGlobal(pos))
    if chosen is rename:
        _region_gate_tree_edit(page, item)
    elif chosen is delete and gate_id:
        _region_delete_gate(ctx, page, gate_id)
    elif gate is not None and chosen is not_act:
        _region_add_not_gate(ctx, page, gate_id)
    elif gate is not None and chosen is and_act:
        _region_add_and_or_gate(ctx, page, gate_id, "and")
    elif gate is not None and chosen is or_act:
        _region_add_and_or_gate(ctx, page, gate_id, "or")
    elif gate is not None and chosen is perfile_act:
        _region_toggle_per_file(ctx, page, gate_id)
    elif gate is not None and chosen is unify_act:
        _region_unify_gate(ctx, page, gate_id)


def _region_gate_tree_edit(page, item) -> None:
    tree = page._region_gate_tree
    tree.setCurrentItem(item)
    tree.editItem(item, 0)


def _region_boolean_dependents(page, gate_id) -> list:
    """Bool gates that use `gate_id` as a source."""
    target = str(gate_id)
    return [
        gate for gate in page._region_store.get("gates") or []
        if target in {str(source) for source in _gate_source_ids(gate)}
    ]


def _region_delete_gate(ctx, page, gate_id) -> None:
    children = _region_gate_children(page, gate_id)
    if children:
        QMessageBox.information(
            ctx.host, "Region",
            "This gate has child gates. Delete the children first.",
        )
        return
    dependents = _region_boolean_dependents(page, gate_id)
    if dependents:
        names = ", ".join(
            str(gate.get("name") or gate.get("id"))
            for gate in dependents[:3]
        )
        QMessageBox.information(
            ctx.host, "Region",
            f"This gate is used by the boolean gate {names}. "
            "Delete that gate first.",
        )
        return
    _region_remove_gate_roi(page, gate_id)
    page._region_store["gates"] = [
        gate for gate in page._region_store.get("gates") or []
        if str(gate.get("id")) != str(gate_id)
    ]
    (page._region_store.get("per_file") or {}).pop(str(gate_id), None)
    page._region_selected_gate_id = None
    _region_rebuild_gate_tree(ctx, page)
    _region_style_gate_rois(page)
    _region_mark_dirty(ctx, page)


def _region_select_gate(ctx, page, gate_id) -> None:
    page._region_selected_gate_id = str(gate_id) if gate_id else None
    item = (
        _region_find_gate_item(page._region_gate_tree, gate_id)
        if gate_id else None
    )
    if item is not None:
        page._region_gate_tree.setCurrentItem(item)


def _region_add_not_gate(ctx, page, gate_id) -> None:
    """Create a 'NOT <gate>' sibling that selects points outside the gate."""
    gate = _region_gate_by_id(page, gate_id)
    if gate is None:
        return
    new_id = uuid4().hex
    page._region_store.setdefault("gates", []).append({
        "id": new_id,
        "name": f"NOT {gate.get('name') or gate_id}",
        "type": "not",
        "source": str(gate.get("id")),
        "parent": gate.get("parent"),
    })
    _region_rebuild_gate_tree(ctx, page)
    _region_select_gate(ctx, page, new_id)
    _region_sync_gate_rois(ctx, page)
    _region_mark_dirty(ctx, page)


def _region_boolean_candidates(page, gate_id) -> list:
    """Sibling gates that can be combined with `gate_id`."""
    gate = _region_gate_by_id(page, gate_id)
    if gate is None:
        return []
    parent = gate.get("parent")
    return [
        other for other in page._region_store.get("gates") or []
        if str(other.get("id")) != str(gate_id)
        and other.get("parent") == parent
    ]


def _region_add_and_or_gate(ctx, page, gate_id, op, source_ids=None) -> None:
    """Create '<A> AND/OR <B> …' from `gate_id` and sibling gates."""
    gate = _region_gate_by_id(page, gate_id)
    if gate is None:
        return
    sources = [gate]
    if source_ids is None:
        siblings = _region_boolean_candidates(page, gate_id)
        if not siblings:
            QMessageBox.information(
                ctx.host, f"{op.upper()} gate",
                "This gate has no sibling gates at the same level.",
            )
            return
        dialog = QDialog(ctx.host)
        dialog.setWindowTitle(f"{op.upper()} gate")
        dlg_layout = QVBoxLayout(dialog)
        dlg_layout.addWidget(QLabel(
            f"Select the sibling gates to {op.upper()} with "
            f"'{gate.get('name')}':"
        ))
        checkboxes = []
        for sibling in siblings:
            box = QCheckBox(str(sibling.get("name") or sibling.get("id")))
            checkboxes.append((sibling, box))
            dlg_layout.addWidget(box)
        buttons = QHBoxLayout()
        ok_btn = QPushButton("OK")
        cancel_btn = QPushButton("Cancel")
        buttons.addStretch()
        buttons.addWidget(ok_btn)
        buttons.addWidget(cancel_btn)
        dlg_layout.addLayout(buttons)
        chosen = []

        def accept() -> None:
            chosen.extend(
                sibling for sibling, box in checkboxes if box.isChecked()
            )
            dialog.accept()

        ok_btn.clicked.connect(accept)
        cancel_btn.clicked.connect(dialog.reject)
        if (
            dialog.exec() != QDialog.DialogCode.Accepted
            or not chosen
        ):
            return
        sources.extend(chosen)
    else:
        by_id = {
            str(other.get("id")): other
            for other in page._region_store.get("gates") or []
        }
        for source_id in source_ids:
            other = by_id.get(str(source_id))
            if other is not None and other is not gate:
                sources.append(other)
        if len(sources) < 2:
            return
    sep = " AND " if op == "and" else " OR "
    new_id = uuid4().hex
    page._region_store.setdefault("gates", []).append({
        "id": new_id,
        "name": sep.join(
            str(item.get("name") or item.get("id")) for item in sources
        ),
        "type": op,
        "sources": [str(item.get("id")) for item in sources],
        "parent": gate.get("parent"),
    })
    _region_rebuild_gate_tree(ctx, page)
    _region_select_gate(ctx, page, new_id)
    _region_sync_gate_rois(ctx, page)
    _region_mark_dirty(ctx, page)


def _region_toggle_per_file(ctx, page, gate_id) -> None:
    """Enable/disable per-file geometry for one gate (its type never changes)."""
    gate = _region_gate_by_id(page, gate_id)
    if gate is None or gate.get("type") in ("not", "and", "or"):
        return
    per_file = page._region_store.setdefault("per_file", {})
    key = str(gate.get("id"))
    if key in per_file:
        per_file.pop(key, None)
    else:
        per_file[key] = {}
    _region_rebuild_gate_tree(ctx, page)
    _region_sync_gate_rois(ctx, page)
    _region_mark_dirty(ctx, page)


def _region_unify_gate(ctx, page, gate_id) -> None:
    """Copy one file's shape for this gate to every selected file."""
    gate = _region_gate_by_id(page, gate_id)
    if gate is None or gate.get("type") in ("not", "and", "or"):
        return
    files = page._region_files or []
    if not files:
        QMessageBox.information(
            ctx.host, "Apply one file to all", "Select data files first."
        )
        return
    names = [
        _region_file_name(ctx, path, page._region_task_id)
        for path in files
    ]
    chosen_name, ok = QInputDialog.getItem(
        ctx.host, "Apply one file to all",
        "Copy this gate's shape from:", names, 0, False,
    )
    if not ok:
        return
    file_key = str(files[names.index(chosen_name)])
    resolved = _resolve_gates_for_file(
        [gate], page._region_store.get("per_file") or {}, file_key
    )[0]
    geometry = _gate_geometry(resolved)
    if not geometry:
        return
    gate.update(copy.deepcopy(geometry))
    (page._region_store.get("per_file") or {}).pop(str(gate.get("id")), None)
    _region_rebuild_gate_tree(ctx, page)
    _region_sync_gate_rois(ctx, page)
    _region_mark_dirty(ctx, page)


def _region_gate_mouse(page, pass_through: bool) -> None:
    """Let drawing clicks pass through the detection-gate ROIs.

    pyqtgraph hands a click to the topmost item whose hover accepted it, and
    a movable ROI accepts clicks over its shape.  An anchor placed on a gate
    would therefore never reach the ViewBox.  The ROIs (and a polygon gate's
    line segments) are made non-movable while a drawing tool is active and
    restored when it ends.
    """
    saved = getattr(page, "_region_gate_mouse_saved", None)
    if not pass_through:
        for kind, item, value in saved or []:
            try:
                if kind == "movable":
                    item.translatable = value
                else:
                    item.setVisible(value)
            except RuntimeError:
                pass  # the ROI was rebuilt while drawing
        page._region_gate_mouse_saved = []
        return
    if saved is None:
        saved = []
        page._region_gate_mouse_saved = saved
    known = {id(item) for _kind, item, _value in saved}
    for roi in list((page._region_gate_rois or {}).values()):
        items = [(roi, "movable", roi.translatable)]
        try:
            items += [
                (segment, "movable", segment.translatable)
                for segment in getattr(roi, "segments", None) or []
            ]
        except (AttributeError, RuntimeError):
            pass
        try:
            # A handle accepts drags even when its ROI is not movable, so it
            # must be hidden while a drawing or move drag owns the mouse.
            items += [
                (handle, "visible", handle.isVisible())
                for handle in roi.getHandles()
            ]
        except (AttributeError, RuntimeError):
            pass
        for item, kind, value in items:
            if id(item) in known:
                continue
            try:
                if kind == "movable":
                    item.translatable = False
                else:
                    item.setVisible(False)
            except (AttributeError, RuntimeError):
                continue
            saved.append((kind, item, value))
            known.add(id(item))


def _region_anchor_keys(page, enabled: bool) -> None:
    """Let Delete / Backspace undo the last anchor while drawing."""
    for shortcut in getattr(page, "_region_anchor_shortcuts", []) or []:
        shortcut.setEnabled(bool(enabled))


def _region_delete_last_anchor(page) -> None:
    viewbox = getattr(page, "_region_viewbox", None)
    if viewbox is not None:
        viewbox.remove_last_polygon_point()


def _region_add_anchor_at_hover(page) -> None:
    """Space adds an anchor at the cursor; it never pans the plot."""
    viewbox = getattr(page, "_region_viewbox", None)
    if viewbox is not None:
        viewbox.add_polygon_point_at_hover()


def _region_note_tool_click(page) -> None:
    """Remember that the drawing tool used a click (cleared after the event)."""
    page._region_click_consumed = True
    QTimer.singleShot(0, lambda: _region_clear_tool_click(page))


def _region_clear_tool_click(page) -> None:
    try:
        page._region_click_consumed = False
    except RuntimeError:
        pass


def _region_stop_move(page) -> None:
    """Leave the Region move tool (safe to call at any time)."""
    page._region_move_mode = False
    page._region_move_drag = None
    button = getattr(page, "_region_move_btn", None)
    if button is not None:
        button.setChecked(False)
    viewbox = getattr(page, "_region_viewbox", None)
    if viewbox is not None:
        try:
            viewbox.set_move_tool(False)
        except (AttributeError, RuntimeError):
            pass
    _region_gate_mouse(page, False)
    plot_widget = getattr(page, "_region_plot_widget", None)
    if plot_widget is not None:
        try:
            plot_widget.viewport().unsetCursor()
        except RuntimeError:
            pass


def _region_sub_is_shown(region, sample_path, sub) -> bool:
    """True when the Region, its Sample and the Sub-region are all shown."""
    sample = (region.get("samples") or {}).get(sample_path) or {}
    return bool(
        region.get("visible", True)
        and sample.get("visible", True)
        and sub.get("visible", True)
    )


def _region_move_target(page):
    """The selected Sub-region to move, when it is visible on this file."""
    path = page._region_preview.get("file")
    region = _region_selected_region(page)
    sub_id = page._region_selected_sub_id
    sample = page._region_selected_sample
    if region is None or not sub_id or not path or not sample:
        return None, None, None
    if str(sample) != str(path):
        return None, None, None
    sub = _region_sub_by_id(region, sample, sub_id)
    if sub is None or not _region_sub_is_shown(region, sample, sub):
        return None, None, None
    return region, sub, sample


def _region_move_check(ctx, page) -> bool:
    """Validate the Region move target, with the same prompts as Region out."""
    region = _region_selected_region(page)
    sub_id = page._region_selected_sub_id
    sample = page._region_selected_sample
    path = page._region_preview.get("file")
    if region is None or not sub_id:
        QMessageBox.information(
            ctx.host, "Region move",
            "Select a Sub-region in the Region tree first.",
        )
        return False
    if not path or not sample or str(sample) != str(path):
        QMessageBox.information(
            ctx.host, "Region move",
            "Switch the plot to this Sub-region's Sample first.",
        )
        return False
    sub = _region_sub_by_id(region, sample, sub_id)
    if sub is None:
        QMessageBox.information(
            ctx.host, "Region move",
            "Select a Sub-region in the Region tree first.",
        )
        return False
    if not _region_sub_is_shown(region, sample, sub):
        QMessageBox.information(
            ctx.host, "Region move",
            "This Sub-region is hidden. Turn on Show in the Region tree "
            "to edit it.",
        )
        return False
    return True


def _region_toggle_move(ctx, page) -> None:
    if page._region_locked:
        return
    if page._region_move_mode:
        _region_stop_move(page)
        _region_set_status(page, "")
        return
    if not _region_move_check(ctx, page):
        page._region_move_btn.setChecked(False)
        return
    # Leave any drawing tool first (and restore the gate ROIs).
    _region_cancel_drawing(ctx, page)
    page._region_move_mode = True
    page._region_move_btn.setChecked(True)
    page._region_viewbox.set_move_tool(True)
    _region_gate_mouse(page, True)
    page._region_plot_widget.viewport().setCursor(
        Qt.CursorShape.CrossCursor
    )
    _region_set_status(
        page,
        "Drag the selected Sub-region with the mouse; click Region move "
        "again to stop.",
    )


def _region_translate_ring(page, ring, dx, dy) -> list:
    """Shift one ring by a view-space delta, keeping its drawn shape."""
    arr = np.asarray(ring, dtype="float64")
    if arr.ndim != 2 or arr.shape[1] != 2:
        return [list(point) for point in ring]
    x_cfg, y_cfg = _region_axis_configs(page)
    xs = _region_forward(arr[:, 0], x_cfg) + float(dx)
    ys = _region_forward(arr[:, 1], y_cfg) + float(dy)
    return [
        [float(x), float(y)]
        for x, y in zip(
            _region_inverse_array(xs, x_cfg),
            _region_inverse_array(ys, y_cfg),
        )
    ]


def _region_move_drag(ctx, page, ev) -> None:
    """Drag the selected Sub-region while the Region move tool is active."""
    if not page._region_move_mode:
        return
    viewbox = page._region_viewbox
    if ev.isStart():
        region, sub, sample = _region_move_target(page)
        if sub is None:
            page._region_move_drag = None
            return
        item = page._region_overlay_items_by_sub.get(
            (str(region.get("id")), str(sub.get("id")))
        )
        if item is None:
            # Not drawn (e.g. the preview is still loading): do not edit what
            # the user cannot see.
            page._region_move_drag = None
            return
        page._region_move_drag = {
            "region": str(region.get("id")),
            "sample": str(sample),
            "sub": sub,
            "inside": copy.deepcopy(sub.get("in") or []),
            "outside": copy.deepcopy(sub.get("out") or []),
            "start": viewbox.mapSceneToView(ev.buttonDownScenePos()),
            "item": item,
        }
        return
    drag = page._region_move_drag
    if drag is None:
        return
    point = viewbox.mapSceneToView(ev.scenePos())
    dx = float(point.x() - drag["start"].x())
    dy = float(point.y() - drag["start"].y())
    # Move the one overlay item live: the user sees the Sub-region follow the
    # cursor without touching the model or re-rendering the plot.
    item = drag.get("item")
    if item is not None:
        try:
            item.setPos(dx, dy)
        except RuntimeError:
            drag["item"] = None
    if not ev.isFinish():
        return
    page._region_move_drag = None
    if abs(dx) < 1e-12 and abs(dy) < 1e-12:
        return
    sub = drag["sub"]
    sub["in"] = [
        _region_translate_ring(page, ring, dx, dy)
        for ring in drag["inside"]
    ]
    sub["out"] = [
        _region_translate_ring(page, ring, dx, dy)
        for ring in drag["outside"]
    ]
    sub["kind"] = "region"
    # Only mark the module modified: saving stays a user action, so a long
    # drag session on a large project never blocks on disk writes.
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


def _region_clear_region_tool(page) -> None:
    page._region_region_tool = None
    page._region_region_target = None
    for button in getattr(page, "_region_region_buttons", {}).values():
        button.setChecked(False)


def _region_set_gate_tool(ctx, page, key) -> None:
    if getattr(page, "_region_edit_boundary", None):
        page._region_edit_boundary = None
        _region_clear_edit_rois(page)
    _region_stop_move(page)
    _region_clear_region_tool(page)
    active = page._region_gate_tool == key
    page._region_gate_tool = None if active else key
    page._region_viewbox.set_gate_tool(page._region_gate_tool)
    _region_gate_mouse(page, bool(page._region_gate_tool))
    _region_anchor_keys(page, page._region_gate_tool == "polygon")
    for name, button in page._region_tool_buttons.items():
        button.setChecked(name == page._region_gate_tool)
    if page._region_gate_tool:
        _region_set_status(page, "Draw the detection range on the plot.")


def _region_cancel_drawing(ctx, page) -> None:
    page._region_gate_tool = None
    _region_clear_region_tool(page)
    page._region_viewbox.set_gate_tool(None)
    _region_gate_mouse(page, False)
    _region_anchor_keys(page, False)
    _region_stop_move(page)
    for button in page._region_tool_buttons.values():
        button.setChecked(False)
    if getattr(page, "_region_edit_boundary", None):
        # Esc (or switching tools) also leaves boundary editing.
        page._region_edit_boundary = None
        _region_clear_edit_rois(page)
    _region_set_status(page, "")


def _region_region_tool_target(ctx, page, key):
    """Resolve the Region-tree target for region in/out before drawing."""
    region = _region_selected_region(page)
    if key == "region_out":
        if region is None or not page._region_selected_sub_id:
            QMessageBox.information(
                ctx.host, "Region out",
                "Select a Sub-region in the Region tree first.",
            )
            return None
        sample_path = page._region_selected_sample
        if (
            not sample_path
            or sample_path != page._region_preview.get("file")
        ):
            QMessageBox.information(
                ctx.host, "Region out",
                "Switch the plot to this Sub-region's Sample first.",
            )
            return None
        sub = _region_sub_by_id(
            region, sample_path, page._region_selected_sub_id
        )
        if sub is None:
            QMessageBox.information(
                ctx.host, "Region out",
                "Select a Sub-region in the Region tree first.",
            )
            return None
        if not sub.get("visible", True):
            QMessageBox.information(
                ctx.host, "Region out",
                "This Sub-region is hidden. Turn on Show in the Region tree "
                "to edit it.",
            )
            return None
        return {
            "region": str(region.get("id")),
            "sample": str(sample_path),
            "sub": str(sub.get("id")),
            "key": key,
        }

    if region is None:
        QMessageBox.information(
            ctx.host, "Region in",
            "Select a Region in the Region tree first.",
        )
        return None
    sample_path = (
        page._region_selected_sample
        or page._region_preview.get("file")
    )
    if not sample_path:
        QMessageBox.information(
            ctx.host, "Region in", "Select a table file first."
        )
        return None
    sample_path = str(sample_path)
    if (
        page._region_selected_sample
        and page._region_selected_sample != page._region_preview.get("file")
    ):
        QMessageBox.information(
            ctx.host, "Region in",
            "Switch the plot to this Sample first, then draw the Region.",
        )
        return None
    if (
        page._region_selected_sub_id
        and page._region_selected_sample == sample_path
    ):
        sub = _region_sub_by_id(
            region, sample_path, page._region_selected_sub_id
        )
        if sub is not None:
            if not sub.get("visible", True):
                QMessageBox.information(
                    ctx.host, "Region in",
                    "This Sub-region is hidden. Turn on Show in the Region "
                    "tree to edit it.",
                )
                return None
            return {
                "region": str(region.get("id")),
                "sample": sample_path,
                "sub": str(sub.get("id")),
                "key": key,
            }
    samples = region.setdefault("samples", {})
    if sample_path not in samples:
        samples[sample_path] = {"visible": True, "sub_regions": []}
        _region_insert_sample_item(ctx, page, region, sample_path)
    return {
        "region": str(region.get("id")),
        "sample": sample_path,
        "sub": None,
        "key": key,
    }


def _region_set_region_tool(ctx, page, key) -> None:
    if page._region_locked:
        return
    _region_stop_move(page)
    if page._region_region_tool == key:
        _region_cancel_drawing(ctx, page)
        return
    target = _region_region_tool_target(ctx, page, key)
    if target is None:
        return
    if getattr(page, "_region_edit_boundary", None):
        page._region_edit_boundary = None
        _region_clear_edit_rois(page)
    _region_clear_region_tool(page)
    page._region_gate_tool = None
    page._region_region_tool = key
    page._region_region_target = target
    page._region_viewbox.set_gate_tool("polygon")
    # Anchors may sit on a detection gate: let the click through while
    # drawing.  Delete / Backspace undo the last anchor.
    _region_gate_mouse(page, True)
    _region_anchor_keys(page, True)
    for button in page._region_tool_buttons.values():
        button.setChecked(False)
    for name, button in page._region_region_buttons.items():
        button.setChecked(name == key)
    _region_set_status(
        page,
        "Draw a filled polygon to add to the Region."
        if key == "region_in" else
        "Draw a polygon to remove it from the selected Sub-region.",
    )


def _region_ring_polygon(ring):
    """One ring as a valid shapely Polygon, or None when unusable."""
    from shapely.geometry import Polygon

    coords = []
    for point in ring or []:
        try:
            coords.append((float(point[0]), float(point[1])))
        except (TypeError, ValueError, IndexError):
            continue
    if len(coords) < 3:
        return None
    try:
        polygon = Polygon(coords)
        if not polygon.is_valid:
            polygon = polygon.buffer(0)
        if polygon.is_empty:
            return None
        return polygon
    except Exception:  # noqa: BLE001 - a malformed ring is skipped
        return None


def _region_rings_geometry(inside, outside):
    """A Sub-region's even-odd rings as one shapely geometry.

    XOR matches ``region_parts_mask``: a ring inside an odd number of other
    rings is a hole, and an island inside a hole is filled again.
    """
    geometry = None
    for ring in list(inside or []) + list(outside or []):
        polygon = _region_ring_polygon(ring)
        if polygon is None:
            continue
        geometry = (
            polygon if geometry is None
            else geometry.symmetric_difference(polygon)
        )
    if geometry is None or geometry.is_empty:
        return None
    return geometry


def _region_geometry_rings(geometry):
    """``(in_rings, out_rings)`` of a shapely geometry, even-odd safe.

    Each polygon exterior becomes an ``in`` ring and its interiors become
    ``out`` rings; islands are separate polygons, which the even-odd fill
    already reads correctly.
    """
    polygons = []

    def collect(part):
        if part.geom_type == "Polygon":
            polygons.append(part)
        elif hasattr(part, "geoms"):
            for child in part.geoms:
                collect(child)

    collect(geometry)

    def ring_points(ring):
        coords = [[float(x), float(y)] for x, y in ring.coords]
        if len(coords) > 1 and coords[0] == coords[-1]:
            coords.pop()
        return coords if len(coords) >= 3 else None

    inside = []
    outside = []
    for polygon in polygons:
        exterior = ring_points(polygon.exterior)
        if exterior is not None:
            inside.append(exterior)
        for interior in polygon.interiors:
            hole = ring_points(interior)
            if hole is not None:
                outside.append(hole)
    return inside, outside


def _region_retessellate(inside, outside, polygon=None, add=True):
    """Combine a drawn polygon with a Sub-region's even-odd rings.

    Region in unions the polygon into the filled area and Region out
    subtracts it.  The boolean runs on the exact data coordinates with
    shapely, so every boundary the edit does not touch keeps its vertices;
    the old raster round-trip re-quantised the whole ring on a 512-cell
    grid, which visibly shifted an unchanged Sub-region.
    """
    try:
        import shapely  # noqa: F401 - availability check
    except Exception:  # noqa: BLE001 - keep editing usable without shapely
        return _region_retessellate_raster(inside, outside, polygon, add)
    try:
        current = _region_rings_geometry(inside, outside)
        drawn = _region_ring_polygon(polygon) if polygon else None
        if drawn is None:
            # An unusable drawn polygon changes nothing (Region out must not
            # read this as "the whole Sub-region was cut away").
            if current is None:
                return None
            result = current
        elif add:
            result = drawn if current is None else current.union(drawn)
        else:
            if current is None:
                return None
            result = current.difference(drawn)
        if result.is_empty:
            return None
        result_inside, result_outside = _region_geometry_rings(result)
        if not result_inside:
            return None
        return {
            "kind": "region",
            "in": result_inside,
            "out": result_outside,
        }
    except Exception:  # noqa: BLE001 - never break an edit on a bad ring
        return None


def _region_retessellate_raster(inside, outside, polygon=None, add=True):
    """Fallback for environments without shapely: mask round-trip.

    Table coordinates have no pixel grid, so this quantises the existing
    boundary to an ``_RT_EDIT_GRID`` cell grid; it is only used when the
    exact shapely path is unavailable.
    """
    points = [
        list(point)
        for ring in list(inside or []) + list(outside or [])
        for point in ring
    ]
    if polygon:
        points.extend(list(point) for point in polygon)
    arr = np.asarray(points, dtype="float64") if points else None
    if arr is None or arr.ndim != 2 or arr.shape[1] != 2:
        return None
    arr = arr[np.isfinite(arr).all(axis=1)]
    if arr.shape[0] < 3:
        return None
    x_lo, y_lo = float(arr[:, 0].min()), float(arr[:, 1].min())
    x_hi, y_hi = float(arr[:, 0].max()), float(arr[:, 1].max())
    span = max(x_hi - x_lo, y_hi - y_lo)
    if not math.isfinite(span) or span <= 0.0:
        return None
    scale = span / float(_RT_EDIT_GRID)
    # Two empty cells on each side keep every traced contour closed.
    x_origin = x_lo - 2.0 * scale
    y_origin = y_lo - 2.0 * scale
    width = int(math.ceil((x_hi - x_origin) / scale)) + 2
    height = int(math.ceil((y_hi - y_origin) / scale)) + 2

    def to_grid(ring):
        # Pillow's rasteriser draws a polygon shifted by -0.5 pixel so that a
        # vertex at an integer coordinate falls on that pixel's centre; the
        # +0.5 here cancels it, so pixel i stands for the data value at
        # x_origin + i * scale and a boundary lands within half a cell.
        return [
            ((float(point[0]) - x_origin) / scale + 0.5,
             (float(point[1]) - y_origin) / scale + 0.5)
            for point in ring
        ]

    mask = _region_parts_raster(
        [{
            "in": [to_grid(ring) for ring in (inside or [])],
            "out": [to_grid(ring) for ring in (outside or [])],
        }],
        width, height,
    )
    if polygon:
        poly_mask = _region_parts_raster(
            [{"in": [to_grid(polygon)]}], width, height
        )
        mask = mask | poly_mask if add else mask & ~poly_mask
    if not mask.any():
        return None
    # One grid cell of simplification matches one pixel in the image module.
    part = _mask_region(mask, 0.0, 0.0, 1.0)
    if part is None:
        return None

    def to_data(ring):
        return [
            [x_origin + float(px) * scale, y_origin + float(py) * scale]
            for px, py in ring
        ]

    return {
        "kind": "region",
        "in": [to_data(ring) for ring in part["in"]],
        "out": [to_data(ring) for ring in part["out"]],
    }


def _region_on_region_shape(ctx, page, key, roi) -> None:
    """Combine a drawn polygon with the selected Region's area.

    Like the image Region, an ``in`` polygon is unioned into the filled
    area and an ``out`` polygon is subtracted from it; the boundary is
    re-traced afterwards, so the result does not depend on ring order.
    """
    target = page._region_region_target
    points = _region_roi_geometry("polygon", roi).get("points") or []
    try:
        page._region_viewbox.removeItem(roi)
    except Exception:  # noqa: BLE001
        pass
    _region_cancel_drawing(ctx, page)
    if target is None or len(points) < 3:
        return
    region = _region_region_by_id(page, target["region"])
    if region is None:
        return
    sample = (region.get("samples") or {}).get(target["sample"])
    if sample is None:
        return
    polygon = [
        list(_region_inverse_point(page, point[0], point[1]))
        for point in points
    ]

    sub = None
    if target.get("sub"):
        sub = _region_sub_by_id(
            region, target["sample"], target["sub"]
        )
    created_sub = False
    deleted_sub = False
    if key == "region_out":
        if sub is None:
            return
        part = _region_retessellate(
            sub.get("in") or [], sub.get("out") or [],
            polygon, add=False,
        )
        if part is None:
            QMessageBox.information(
                ctx.host, "Region out",
                "This Region out removed the whole Sub-region; it will be "
                "deleted.",
            )
            sample["sub_regions"] = [
                item for item in sample.get("sub_regions") or []
                if item is not sub
            ]
            page._region_selected_sub_id = None
            deleted_sub = True
        else:
            sub["kind"] = "region"
            sub["in"] = part["in"]
            sub["out"] = part["out"]
            page._region_selected_region_id = region["id"]
            page._region_selected_sample = target["sample"]
            page._region_selected_sub_id = sub["id"]
    else:
        if sub is None:
            part = _region_retessellate([], [], polygon, add=True)
            if part is None:
                return
            sub = {
                "id": uuid4().hex,
                "name": _region_next_sub_name(sample),
                "visible": True,
                "kind": "region",
                "in": part["in"],
                "out": part["out"],
            }
            sample.setdefault("sub_regions", []).append(sub)
            created_sub = True
        else:
            part = _region_retessellate(
                sub.get("in") or [], sub.get("out") or [],
                polygon, add=True,
            )
            if part is None:
                return
            sub["kind"] = "region"
            sub["in"] = part["in"]
            sub["out"] = part["out"]
        page._region_selected_region_id = region["id"]
        page._region_selected_sample = target["sample"]
        page._region_selected_sub_id = sub["id"]

    # Update only the affected tree rows; rebuilding all Regions made each
    # edit slow in projects with hundreds of them.
    if created_sub:
        _region_insert_sub_item(ctx, page, region, target["sample"], sub)
    elif deleted_sub:
        _region_refresh_region_children(ctx, page, region)
    _region_select_tree_item(ctx, page)
    _region_style_panel_from_selection(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


def _region_on_gate_created(ctx, page, tool, roi) -> None:
    if page._region_region_tool is not None:
        _region_on_region_shape(ctx, page, page._region_region_tool, roi)
        return
    if page._region_locked:
        try:
            page._region_viewbox.removeItem(roi)
        except Exception:  # noqa: BLE001
            pass
        return
    parent = page._region_selected_gate_id or None
    gate_id = uuid4().hex
    geometry = _region_gate_data_geometry(
        page, _region_roi_geometry(tool, roi)
    )
    if not geometry:
        return
    gate = {
        "id": gate_id,
        "name": _region_next_gate_name(page),
        "type": tool,
        "parent": parent,
    }
    gate.update(geometry)
    page._region_store.setdefault("gates", []).append(gate)
    page._region_viewbox.removeItem(roi)
    _region_rebuild_gate_tree(ctx, page)
    page._region_selected_gate_id = gate_id
    item = _region_find_gate_item(page._region_gate_tree, gate_id)
    if item is not None:
        page._region_gate_tree.setCurrentItem(item)
    _region_sync_gate_rois(ctx, page)
    _region_style_gate_rois(page)
    _region_cancel_drawing(ctx, page)
    _region_mark_dirty(ctx, page)


def _region_next_gate_name(page) -> str:
    names = {
        str(gate.get("name") or "")
        for gate in page._region_store.get("gates") or []
    }
    index = 1
    while f"Gate {index}" in names:
        index += 1
    return f"Gate {index}"


def _region_gate_plot_geometry(page, gate) -> dict:
    """A gate's stored (data) geometry in plot coordinates."""
    gate_type = gate.get("type")
    if gate_type in ("rect", "ellipse"):
        pos = gate.get("pos") or [0.0, 0.0]
        size = gate.get("size") or [0.0, 0.0]
        x0, y0 = _region_forward_point(page, pos[0], pos[1])
        x1, y1 = _region_forward_point(
            page, pos[0] + size[0], pos[1] + size[1]
        )
        return {
            "pos": [min(x0, x1), min(y0, y1)],
            "size": [abs(x1 - x0), abs(y1 - y0)],
        }
    if gate_type == "polygon":
        points = gate.get("points") or []
        return {
            "points": [
                list(_region_forward_point(page, point[0], point[1]))
                for point in points
            ]
        }
    return {}


def _region_gate_data_geometry(page, geometry) -> dict:
    """Plot-coordinate gate geometry back in data coordinates."""
    if not geometry:
        return {}
    if "pos" in geometry and "size" in geometry:
        pos = geometry["pos"]
        size = geometry["size"]
        x0, y0 = _region_inverse_point(page, pos[0], pos[1])
        x1, y1 = _region_inverse_point(
            page, pos[0] + size[0], pos[1] + size[1]
        )
        return {
            "pos": [min(x0, x1), min(y0, y1)],
            "size": [abs(x1 - x0), abs(y1 - y0)],
        }
    if "points" in geometry:
        return {
            "points": [
                list(_region_inverse_point(page, point[0], point[1]))
                for point in geometry.get("points") or []
            ]
        }
    return {}


def _region_roi_geometry(tool, roi) -> dict:
    if tool in ("rect", "ellipse"):
        return {
            "pos": [roi.pos().x(), roi.pos().y()],
            "size": [roi.size().x(), roi.size().y()],
        }
    if tool == "polygon":
        ox = roi.pos().x()
        oy = roi.pos().y()
        points = [
            [point.x() + ox, point.y() + oy]
            for point in roi.getState()["points"]
        ]
        if len(points) >= 3:
            return {"points": points}
    return {}


def _region_sync_gate_rois(ctx, page) -> None:
    for roi in list(page._region_gate_rois.values()):
        try:
            page._region_viewbox.removeItem(roi)
        except Exception:  # noqa: BLE001
            pass
    page._region_gate_rois = {}
    if page._region_locked:
        return
    selected = page._region_selected_gate_id
    gates = page._region_store.get("gates") or []
    resolved = _resolve_gates_for_file(
        gates, page._region_store.get("per_file") or {},
        page._region_preview.get("file"),
    )
    for gate, shown in zip(gates, resolved):
        gate_id = str(gate.get("id"))
        pen_color = (
            _GATE_SELECTED_PEN if gate_id == str(selected)
            else _GATE_PEN
        )
        pen = pg.mkPen(
            pen_color, width=2.5 if gate_id == str(selected) else 1.5
        )
        gate_type = gate.get("type")
        plot_geometry = _region_gate_plot_geometry(page, shown)
        try:
            if gate_type == "rect":
                roi = pg.RectROI(
                    plot_geometry.get("pos", [0, 0]),
                    plot_geometry.get("size", [1, 1]),
                    pen=pen, handlePen=pen,
                )
            elif gate_type == "ellipse":
                roi = pg.EllipseROI(
                    plot_geometry.get("pos", [0, 0]),
                    plot_geometry.get("size", [1, 1]),
                    pen=pen, handlePen=pen,
                )
            elif gate_type == "polygon":
                points = plot_geometry.get("points") or []
                if len(points) < 3:
                    continue
                roi = _GatePolygonROI(
                    [tuple(point) for point in points],
                    closed=True, pen=pen, handlePen=pen,
                )
            else:
                continue
        except Exception:  # noqa: BLE001
            continue
        roi.setZValue(30)
        page._region_viewbox.addItem(roi, ignoreBounds=True)
        roi.sigRegionChanged.connect(
            lambda r=roi, g=gate: _region_on_gate_roi_changed(ctx, page, g, r)
        )
        page._region_gate_rois[gate_id] = roi
    # Rebuilt ROIs are new items: keep them click-through while a drawing
    # tool is still active.
    if page._region_region_tool or page._region_gate_tool:
        _region_gate_mouse(page, True)


def _region_on_gate_roi_changed(ctx, page, gate, roi) -> None:
    if page._region_updating:
        return
    geometry = _region_gate_data_geometry(
        page, _region_roi_geometry(gate.get("type"), roi)
    )
    if not geometry:
        return
    gate_id = str(gate.get("id"))
    per_file = page._region_store.setdefault("per_file", {})
    file_key = page._region_preview.get("file")
    if gate_id in per_file and file_key:
        per_file[gate_id][str(file_key)] = copy.deepcopy(geometry)
    else:
        gate.update(geometry)
    _region_mark_dirty(ctx, page)


def _region_remove_gate_roi(page, gate_id) -> None:
    roi = page._region_gate_rois.pop(str(gate_id), None)
    if roi is not None:
        try:
            page._region_viewbox.removeItem(roi)
        except Exception:  # noqa: BLE001
            pass


def _region_style_gate_rois(page) -> None:
    selected = page._region_selected_gate_id
    for gate_id, roi in page._region_gate_rois.items():
        color = _GATE_SELECTED_PEN if str(gate_id) == str(selected) else _GATE_PEN
        pen = pg.mkPen(color, width=2.5 if str(gate_id) == str(selected) else 1.5)
        try:
            roi.setPen(pen)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Region tree
# ---------------------------------------------------------------------------

def _region_item_key(item):
    return item.data(0, Qt.ItemDataRole.UserRole) if item else None


def _region_tree_state_key(kind, region_id, sample_path=None) -> str:
    """Stable key of one Region-tree row in the saved expansion state."""
    if kind == "region":
        return f"region:{region_id}"
    return f"sample:{region_id}:{sample_path}"


def _region_tree_state(page) -> dict:
    state = page._region_params.get("tree_expanded")
    if not isinstance(state, dict):
        state = {}
        page._region_params["tree_expanded"] = state
    return state


def _region_capture_tree_state(page) -> None:
    """Store every row's expanded flag before the module is saved."""
    tree = page._region_tree
    state = _region_tree_state(page)
    for index in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(index)
        key = _region_item_key(item)
        if not key:
            continue
        state[_region_tree_state_key("region", key[1])] = bool(
            item.isExpanded()
        )
        for child_index in range(item.childCount()):
            child = item.child(child_index)
            child_key = _region_item_key(child)
            if child_key and child_key[0] == "sample":
                state[_region_tree_state_key(
                    "sample", child_key[1], child_key[2]
                )] = bool(child.isExpanded())


def _region_on_tree_expanded(ctx, page, item) -> None:
    """Build hidden children on demand, remember the state and allow Save."""
    key = _region_item_key(item)
    if (
        key and key[0] == "region" and item.isExpanded()
        and item.data(0, _REGION_PENDING_ROLE)
    ):
        region = _region_region_by_id(page, key[1])
        if region is not None:
            _region_ensure_region_children(ctx, page, item, region)
    _region_capture_tree_state(page)
    _region_mark_dirty(ctx, page)


def _region_new_sub_item(region, sample_path, sub) -> QTreeWidgetItem:
    """One Sub-region row of the Region tree."""
    sub_item = QTreeWidgetItem([
        str(sub.get("name") or "Sub-region"), "", "", "", "",
    ])
    sub_item.setData(
        0, Qt.ItemDataRole.UserRole,
        (
            "sub", str(region.get("id")), str(sample_path),
            str(sub.get("id")),
        ),
    )
    sub_item.setFlags(
        sub_item.flags() | Qt.ItemFlag.ItemIsEditable
        | Qt.ItemFlag.ItemIsUserCheckable
    )
    sub_item.setCheckState(
        1,
        Qt.CheckState.Checked
        if sub.get("visible", True)
        else Qt.CheckState.Unchecked,
    )
    return sub_item


def _region_new_sample_item(ctx, page, region, sample_path, sample,
                            expansion) -> QTreeWidgetItem:
    """One Sample row, with its Sub-region rows."""
    sample_item = QTreeWidgetItem([
        _region_file_name(ctx, sample_path, page._region_task_id),
        "", "", "", "",
    ])
    sample_item.setData(
        0, Qt.ItemDataRole.UserRole,
        ("sample", str(region.get("id")), str(sample_path), None),
    )
    sample_item.setFlags(
        sample_item.flags() | Qt.ItemFlag.ItemIsUserCheckable
    )
    sample_item.setCheckState(
        1,
        Qt.CheckState.Checked
        if sample.get("visible", True)
        else Qt.CheckState.Unchecked,
    )
    sample_item.setExpanded(bool(expansion.get(
        _region_tree_state_key(
            "sample", region.get("id"), sample_path
        ), False
    )))
    for sub in sample.get("sub_regions") or []:
        sample_item.addChild(_region_new_sub_item(region, sample_path, sub))
    return sample_item


def _region_fill_region_item(ctx, page, item, region, expansion) -> None:
    """Create the Sample and Sub-region rows of one Region."""
    for sample_path, sample in (region.get("samples") or {}).items():
        item.addChild(_region_new_sample_item(
            ctx, page, region, sample_path, sample, expansion
        ))


def _region_add_region_item(ctx, page, region, expansion,
                            index=None) -> QTreeWidgetItem:
    """Add one top-level Region row (channel cells and lazy children)."""
    tree = page._region_tree
    item = QTreeWidgetItem([
        str(region.get("name") or "Region"), "", "", "", "",
    ])
    if index is None:
        tree.addTopLevelItem(item)
    else:
        tree.insertTopLevelItem(index, item)
    item.setData(
        0, Qt.ItemDataRole.UserRole,
        ("region", str(region.get("id")), None, None),
    )
    item.setFlags(
        item.flags() | Qt.ItemFlag.ItemIsEditable
        | Qt.ItemFlag.ItemIsUserCheckable
    )
    item.setCheckState(
        1,
        Qt.CheckState.Checked if region.get("visible", True)
        else Qt.CheckState.Unchecked,
    )
    expanded = bool(expansion.get(
        _region_tree_state_key("region", region.get("id")), False
    ))
    item.setExpanded(expanded)
    _region_build_channel_cells(ctx, page, item, region)
    if expanded:
        _region_fill_region_item(ctx, page, item, region, expansion)
    else:
        # Building thousands of hidden rows on every tree refresh stalled the
        # window; collapsed Regions get their children on expand.
        item.setData(0, _REGION_PENDING_ROLE, True)
        _region_add_pending_child(item)
    return item


def _region_ensure_region_children(ctx, page, item, region) -> None:
    """Build a collapsed Region's hidden rows on demand."""
    if not item.data(0, _REGION_PENDING_ROLE):
        return
    tree = page._region_tree
    tree.blockSignals(True)
    # A collapsed Region keeps one placeholder child so the expand arrow is
    # drawn; it is replaced by the real Sample rows here.
    while item.childCount():
        item.takeChild(0)
    _region_fill_region_item(
        ctx, page, item, region, _region_tree_state(page)
    )
    item.setData(0, _REGION_PENDING_ROLE, False)
    tree.blockSignals(False)


def _region_add_pending_child(item) -> None:
    """Give a lazily built Region row a child, so its expand arrow shows.

    QTreeWidget only draws the expander for items that have at least one
    child. A collapsed Region is built on expand, so without this placeholder
    the arrow disappeared and the Region could no longer be opened.
    """
    placeholder = QTreeWidgetItem(["", "", "", "", ""])
    placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
    placeholder.setData(0, Qt.ItemDataRole.UserRole, None)
    item.addChild(placeholder)


def _region_find_region_item(page, region_id):
    tree = page._region_tree
    for top in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(top)
        key = _region_item_key(item)
        if key and key[0] == "region" and str(key[1]) == str(region_id):
            return item
    return None


def _region_find_sample_item(region_item, region_id, sample_path):
    for index in range(region_item.childCount()):
        child = region_item.child(index)
        key = _region_item_key(child)
        if (
            key and key[0] == "sample"
            and str(key[1]) == str(region_id)
            and str(key[2]) == str(sample_path)
        ):
            return child
    return None


def _region_refresh_region_children(ctx, page, region) -> None:
    """Rebuild only one Region's children (after a row was deleted)."""
    region_item = _region_find_region_item(page, region.get("id"))
    if region_item is None:
        return
    tree = page._region_tree
    expansion = _region_tree_state(page)
    expanded = bool(expansion.get(
        _region_tree_state_key("region", region.get("id")), False
    )) or bool(region_item.isExpanded())
    tree.blockSignals(True)
    while region_item.childCount():
        region_item.takeChild(0)
    if expanded:
        _region_fill_region_item(ctx, page, region_item, region, expansion)
        region_item.setData(0, _REGION_PENDING_ROLE, False)
        region_item.setExpanded(True)
    else:
        region_item.setData(0, _REGION_PENDING_ROLE, True)
        _region_add_pending_child(region_item)
    tree.blockSignals(False)


def _region_insert_sample_item(ctx, page, region, sample_path) -> None:
    """Show a newly created Sample row without rebuilding the whole tree."""
    region_item = _region_find_region_item(page, region.get("id"))
    if region_item is None:
        return
    if region_item.data(0, _REGION_PENDING_ROLE):
        # The children are built from the store on expand, which has it.
        return
    if _region_find_sample_item(
        region_item, region.get("id"), sample_path
    ) is not None:
        return
    sample = (region.get("samples") or {}).get(sample_path) or {}
    item = _region_new_sample_item(
        ctx, page, region, sample_path, sample, _region_tree_state(page)
    )
    tree = page._region_tree
    tree.blockSignals(True)
    region_item.addChild(item)
    tree.blockSignals(False)


def _region_insert_sub_item(ctx, page, region, sample_path, sub) -> None:
    """Show a newly created Sub-region row without rebuilding the tree."""
    region_item = _region_find_region_item(page, region.get("id"))
    if region_item is None:
        return
    if region_item.data(0, _REGION_PENDING_ROLE):
        return
    sample_item = _region_find_sample_item(
        region_item, region.get("id"), sample_path
    )
    if sample_item is None:
        # The tree does not have the Sample row yet: refresh this Region only.
        _region_refresh_region_children(ctx, page, region)
        return
    tree = page._region_tree
    tree.blockSignals(True)
    sample_item.addChild(_region_new_sub_item(region, sample_path, sub))
    tree.blockSignals(False)


def _region_rebuild_region_tree(ctx, page) -> None:
    tree = page._region_tree
    tree.blockSignals(True)
    tree.clear()
    page._region_channel_buttons = {}
    page._region_channel_checks = {}
    expansion = _region_tree_state(page)
    for region in page._region_store.get("regions") or []:
        _region_add_region_item(ctx, page, region, expansion)
    tree.blockSignals(False)
    _region_select_tree_item(ctx, page)


def _region_select_tree_item(ctx, page) -> None:
    tree = page._region_tree
    # With ExtendedSelection, reusing the tree rows keeps earlier selected
    # Sub-regions selected; a programmatic selection must replace them.
    tree.blockSignals(True)
    tree.clearSelection()
    tree.blockSignals(False)
    target = page._region_selected_sub_id
    for top in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(top)
        key = _region_item_key(item)
        if key and key[1] == str(page._region_selected_region_id or ""):
            if target is None and key[0] == "region":
                tree.setCurrentItem(item)
                return
            region = _region_region_by_id(page, key[1])
            if region is not None:
                _region_ensure_region_children(ctx, page, item, region)
            item.setExpanded(True)
            for child_i in range(item.childCount()):
                child = item.child(child_i)
                ckey = _region_item_key(child)
                if (
                    target is None and ckey and ckey[2] == page._region_selected_sample
                    and ckey[0] == "sample"
                ):
                    child.setExpanded(True)
                    tree.setCurrentItem(child)
                    return
                for sub_i in range(child.childCount()):
                    sub = child.child(sub_i)
                    skey = _region_item_key(sub)
                    if skey and skey[3] == target:
                        child.setExpanded(True)
                        tree.setCurrentItem(sub)
                        return


def _region_channels_locked(ctx, page) -> bool:
    """Conversion/visibility is off for a locked module or its draft copy."""
    return bool(
        page._region_locked
        or str(page._region_task_id)
        in getattr(ctx, "_draft_task_ids", ())
    )


def _region_output_path(ctx, page, path):
    """The companion parquet of one source file (relative + absolute)."""
    stem = Path(str(path)).stem
    rel = _data_files._module_rel(
        ctx, page._region_task_id, f"{stem}_regions.parquet"
    )
    return rel, ctx.project.path / rel


def _region_cached_columns(page, ctx, rel) -> set:
    """Column names of one companion parquet, cached by its file stamp.

    The Region status is recomputed for every tree rebuild; opening the same
    parquet once per sample made Convert (and opening the module) slow on a
    module with hundreds of files.
    """
    cache = getattr(page, "_region_schema_cache", None)
    if cache is None:
        cache = {}
        page._region_schema_cache = cache
    path = ctx.project.path / str(rel)
    try:
        st = path.stat()
        key = (str(rel), int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return set()
    if key in cache:
        return cache[key]
    try:
        import pyarrow.parquet as pq

        columns = set(pq.ParquetFile(path).schema.names)
    except Exception:  # noqa: BLE001
        columns = set()
    if len(cache) > 256:
        cache.clear()
    cache[key] = columns
    return columns


def _region_cached_row_count(page, ctx, path):
    """Rows of a data file, cached by its stamp (None when unreadable)."""
    cache = getattr(page, "_region_rows_cache", None)
    if cache is None:
        cache = {}
        page._region_rows_cache = cache
    try:
        st = Path(str(path)).stat()
        key = (str(path), int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return None
    if key in cache:
        return cache[key]
    try:
        import pyarrow.parquet as pq

        count = int(pq.ParquetFile(path).metadata.num_rows)
    except Exception:  # noqa: BLE001
        count = None
    if len(cache) > 256:
        cache.clear()
    cache[key] = count
    return count


def _region_seed_schema_cache(page, ctx, records) -> None:
    """Cache freshly written companion columns without re-opening them.

    The conversion record already lists the columns it wrote; reading each
    parquet's schema again at finish made a many-file Convert pause.
    """
    cache = getattr(page, "_region_schema_cache", None)
    if cache is None:
        cache = {}
        page._region_schema_cache = cache
    for record in (records or {}).values():
        if not isinstance(record, dict) or not record.get("rel"):
            continue
        columns = record.get("columns")
        if not isinstance(columns, list):
            continue
        try:
            st = (ctx.project.path / str(record["rel"])).stat()
        except OSError:
            continue
        key = (str(record["rel"]), int(st.st_size), int(st.st_mtime_ns))
        cache[key] = {str(name) for name in columns}


def _region_channel_status(ctx, page, region) -> dict:
    """Derive the Convert / Status / checkbox state of one Region."""
    region_id = str(region.get("id"))
    samples = [str(path) for path in (region.get("samples") or {})]
    total = len(samples)
    entry = (
        ((page._region_params.get("channels") or {}).get(region_id))
        or {}
    )
    records = entry.get("files") or {}
    outputs = page._region_params.get("outputs") or {}
    valid = 0
    stale = 0
    details = []
    for path in samples:
        rec = records.get(path)
        name = _region_file_name(ctx, path, page._region_task_id)
        if not isinstance(rec, dict) or not rec.get("rel"):
            details.append(f"{name}: not converted")
            continue
        output = outputs.get(path) or {}
        column = str(region.get("name") or "")
        if (
            not isinstance(output, dict)
            or output.get("rel") != rec.get("rel")
        ):
            details.append(f"{name}: output is missing")
            continue
        present = _region_cached_columns(page, ctx, rec.get("rel"))
        if column not in present:
            details.append(f"{name}: output is missing")
            continue
        rows_now = _region_cached_row_count(page, ctx, path)
        if rec.get("rows") is not None and rows_now is not None and (
            int(rec.get("rows")) != int(rows_now)
        ):
            details.append(f"{name}: the file has changed")
            continue
        valid += 1
        if rec.get("region_signature") != (
            _data_regions._region_geometry_signature(region, path)
        ):
            stale += 1
            details.append(f"{name}: boundary changed")
        else:
            details.append(
                f"{name}: {int(rec.get('inside') or 0):,} events inside"
            )
    state = getattr(page, "_region_channel_state", None)
    converting = bool(
        state and str(state.get("region_id")) == region_id
    )
    error = str(entry.get("last_error") or "")
    if converting:
        text = (
            f"Converting {int(state.get('done') or 0)}/"
            f"{int(state.get('total') or total)}"
        )
        color = "#2b6cb0"
    elif total == 0:
        text, color = "No Samples", "#6b7785"
    elif valid == 0 and error:
        text, color = "Failed", "#c0392b"
    elif valid == 0:
        text, color = "Not converted", "#6b7785"
    elif valid < total:
        text, color = f"Partial ({valid}/{total})", "#b58900"
    elif stale:
        text, color = "Needs update", "#b58900"
    else:
        text, color = "Converted", "#2f855a"
    if error:
        details.append(error)
    locked = _region_channels_locked(ctx, page)
    can_convert = bool(not locked and total > 0 and not converting)
    checkbox_enabled = bool(
        not locked and total > 0 and valid == total and not converting
    )
    return {
        "text": text,
        "color": color,
        "tooltip": "\n".join(details) or "No Samples",
        "button_text": "Reconvert" if valid else "Convert",
        "button_enabled": can_convert,
        "checkbox_enabled": checkbox_enabled,
        "visible": bool(entry.get("downstream_visible")),
        "valid": valid,
        "total": total,
        "stale": stale,
    }


def _region_build_channel_cells(ctx, page, item, region) -> None:
    """Add the Convert button, Status and Downstream visible controls."""
    status = _region_channel_status(ctx, page, region)
    region_id = str(region.get("id"))
    button = QPushButton(status["button_text"])
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setEnabled(status["button_enabled"])
    button.setToolTip(
        "Write this Region as a 0/1 channel for every file that has a Sample."
    )
    button.clicked.connect(
        lambda _=False, rid=region_id: _region_convert_channel(
            ctx, page, rid
        )
    )
    page._region_tree.setItemWidget(item, 2, button)
    page._region_channel_buttons[region_id] = button

    item.setText(3, status["text"])
    item.setToolTip(3, status["tooltip"])
    item.setForeground(3, QBrush(QColor(status["color"])))

    check = QCheckBox()
    check.setChecked(status["visible"])
    check.setEnabled(status["checkbox_enabled"])
    check.setToolTip(
        "Expose this converted Region to downstream modules as a channel."
    )
    check.setStyleSheet("margin-left: 14px;")
    check.toggled.connect(
        lambda checked, rid=region_id: _region_set_downstream_visible(
            ctx, page, rid, checked
        )
    )
    page._region_tree.setItemWidget(item, 4, check)
    page._region_channel_checks[region_id] = check


def _region_set_downstream_visible(ctx, page, region_id, checked) -> None:
    if _region_channels_locked(ctx, page):
        return
    region = _region_region_by_id(page, region_id)
    if region is None:
        return
    status = _region_channel_status(ctx, page, region)
    if checked and not status["checkbox_enabled"]:
        check = page._region_channel_checks.get(str(region_id))
        if check is not None:
            check.blockSignals(True)
            check.setChecked(not checked)
            check.blockSignals(False)
        return
    entry = _data_regions._region_channel_entry(
        page._region_params, region_id, create=True
    )
    if entry is None:
        return
    entry["downstream_visible"] = bool(checked)
    _region_save_now(ctx, page)
    _region_log(
        ctx, page,
        f"Region '{region.get('name')}' downstream visible = "
        f"{'yes' if checked else 'no'}.",
    )


def _region_drop_output_columns(ctx, records) -> None:
    """Remove orphaned Region columns from their companion parquets."""
    import pandas as pd

    if ctx.project is None:
        return
    by_rel = {}
    for record in records or ():
        if not isinstance(record, dict):
            continue
        rel = record.get("rel")
        column = record.get("column")
        if rel and column:
            by_rel.setdefault(str(rel), set()).add(str(column))
    for rel, columns in by_rel.items():
        path = ctx.project.path / rel
        if not path.is_file():
            continue
        try:
            frame = pd.read_parquet(path)
        except Exception:  # noqa: BLE001
            continue
        drop = [name for name in columns if name in frame.columns]
        if not drop:
            continue
        frame = frame.drop(columns=drop)
        if not len(frame.columns):
            try:
                path.unlink()
            except OSError:
                pass
            continue
        frame.to_parquet(path, index=False)


def _region_delete_channel_record(ctx, rec) -> None:
    """Delete one converted channel parquet and its index pyramid."""
    if not isinstance(rec, dict) or ctx.project is None:
        return
    rel = rec.get("path")
    if not rel:
        return
    path = ctx.project.path / rel
    try:
        path.unlink()
    except OSError:
        pass
    shutil.rmtree(Path(str(path) + ".imgidx"), ignore_errors=True)


def _region_walk_tasks(tasks):
    for task in tasks:
        yield task
        yield from _region_walk_tasks(task.get("children") or [])


def _region_channel_names_in_use(ctx, page=None) -> set:
    """Channel names that would collide for this Region module.

    A converted Region publishes a column per file, so only the files this
    module converts matter; scanning every task × every project file made
    Rename and "new Region" freeze on a project with hundreds of files.
    Published Region names from every module are still included.
    """
    names = set()
    if ctx.project is None:
        return names
    tasks = list(_region_walk_tasks(ctx.project.workflow.get("tasks") or []))
    for task in tasks:
        if task.get("type") not in ("region", "region_table"):
            continue
        channels = (task.get("params") or {}).get("channels") or {}
        if not channels:
            continue
        store = _data_regions._region_store_load(ctx, task)
        by_id = {
            str(region.get("id")): region
            for region in store.get("regions") or []
        }
        for region_id, entry in channels.items():
            if not isinstance(entry, dict):
                continue
            if not entry.get("downstream_visible"):
                continue
            region = by_id.get(str(region_id))
            if region is not None:
                names.add(str(region.get("name") or region_id))
    if page is not None:
        task_id = page._region_task_id
        for path in getattr(page, "_region_files", None) or []:
            try:
                names.update(
                    str(column)
                    for column in ctx._columns_for(path, task_id)
                )
            except Exception:  # noqa: BLE001
                continue
    return names


def _region_channel_name_conflict(ctx, page, name) -> bool:
    name = str(name or "").strip()
    if not name:
        return False
    return name in _region_channel_names_in_use(ctx, page)


def _region_free_region_name(ctx, page, base, exclude_id=None) -> str:
    """A Region name that collides with no Region or channel name."""
    base = str(base or "Region").strip() or "Region"
    used = _region_channel_names_in_use(ctx, page)
    region_names = {
        str(region.get("name") or "")
        for region in page._region_store.get("regions") or []
        if str(region.get("id")) != str(exclude_id or "")
    }
    candidate = base
    index = 1
    while candidate in used or candidate in region_names:
        index += 1
        candidate = f"{base} {index}"
    return candidate


def _region_convert_channel(ctx, page, region_id) -> None:
    """Convert one Region to 0/1 channels on all files it has a Sample on."""
    if _region_channels_locked(ctx, page):
        return
    if getattr(page, "_region_channel_state", None):
        QMessageBox.information(
            ctx.host, "Convert Region",
            "A Region conversion is already running.",
        )
        return
    region = _region_region_by_id(page, region_id)
    if region is None:
        return
    samples = [str(path) for path in (region.get("samples") or {})]
    name = str(region.get("name") or region_id)
    if not samples:
        QMessageBox.information(
            ctx.host, "Convert Region",
            "This Region has no Samples to convert.",
        )
        return
    # A name conflict with a data column is checked in the background before
    # the first file is written, so pressing Convert never scans the project
    # on the UI thread.
    # Persist the tree first so the geometry signatures match what is drawn.
    _region_save_now(ctx, page)
    x_name = page._region_axes.get("x")
    y_name = page._region_axes.get("y")
    jobs = [{
        "path": path,
        "x": x_name,
        "y": y_name,
        "column": name,
    } for path in samples]
    page._region_channel_token += 1
    token = page._region_channel_token
    page._region_channel_state = {
        "token": token,
        "region_id": str(region_id),
        "name": name,
        "total": len(jobs),
        "done": 0,
        "records": {},
        "errors": {},
    }
    _region_log(
        ctx, page,
        f"===== Convert Region '{name}' as channel — {len(jobs)} file(s) =====",
    )
    page._region_channel_worker.request(
        token, ctx, page._region_task_id, str(region_id),
        copy.deepcopy(region), name, jobs,
    )
    page._region_channel_timer.start()
    # Do not rebuild the tree from inside the Convert button's click signal:
    # the rebuild deletes that button.  Only the status cell changes here.
    QTimer.singleShot(
        0, lambda: _region_update_convert_status(ctx, page)
    )


def _region_update_convert_status(ctx, page) -> None:
    """Update the converting Region's row without rebuilding the tree.

    Rebuilding the tree for every finished file re-read the companion
    parquet and the data row count for every sample, which made Convert
    freeze on a module with many files.
    """
    state = getattr(page, "_region_channel_state", None)
    if not state:
        return
    region_id = str(state.get("region_id"))
    tree = page._region_tree
    for index in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(index)
        key = _region_item_key(item)
        if not key or str(key[1]) != region_id:
            continue
        item.setText(
            3,
            f"Converting {int(state.get('done') or 0)}/"
            f"{int(state.get('total') or 0)}",
        )
        item.setForeground(3, QBrush(QColor("#2b6cb0")))
        button = page._region_channel_buttons.get(region_id)
        if button is not None:
            button.setEnabled(False)
        check = page._region_channel_checks.get(region_id)
        if check is not None:
            check.setEnabled(False)
        return


def _region_poll_channel(ctx, page) -> None:
    state = getattr(page, "_region_channel_state", None)
    if not state:
        page._region_channel_timer.stop()
        return
    finished = False
    for message in page._region_channel_worker.poll():
        if not message:
            continue
        kind = message[0]
        token = message[1] if len(message) > 1 else None
        if token != state["token"]:
            continue
        if kind == "file":
            _, _token, path, record, error, seconds = message[:6]
            name = _region_file_name(
                ctx, path, page._region_task_id
            )
            state["done"] = int(state.get("done") or 0) + 1
            if error:
                state["errors"][str(path)] = str(error)
                _region_log(ctx, page, f"✗ {name}: {error}")
            else:
                state["records"][str(path)] = record
                inside = int((record or {}).get("inside") or 0)
                _region_log(
                    ctx, page,
                    f"{name}: {inside:,} events inside — "
                    f"{float(seconds):.2f} s",
                )
            _region_update_convert_status(ctx, page)
        elif kind == "conflict":
            _, _token, name, path = message[:4]
            state["conflict"] = (str(name), str(path))
            _region_log(
                ctx, page,
                f"✗ Region '{name}' was not converted: it is already a "
                f"column in {_region_file_name(ctx, path, page._region_task_id)}.",
            )
        elif kind == "done":
            finished = True
    if finished:
        page._region_channel_timer.stop()
        _region_finish_channel(ctx, page)


def _region_finish_channel(ctx, page) -> None:
    state = page._region_channel_state
    page._region_channel_state = None
    if not state:
        return
    conflict = state.get("conflict")
    if conflict:
        # The background preflight refused the conversion before writing any
        # file; report it and restore the row.
        name, path = conflict
        QMessageBox.warning(
            ctx.host, "Convert Region",
            f"'{name}' is already a column in "
            f"{_region_file_name(ctx, path, page._region_task_id)}. "
            "Rename the Region first.",
        )
        _region_rebuild_region_tree(ctx, page)
        return
    region_id = str(state.get("region_id"))
    entry = _data_regions._region_channel_entry(
        page._region_params, region_id, create=True
    )
    if entry is not None:
        old_files = dict(entry.get("files") or {})
        files = dict(old_files)
        files.update(state.get("records") or {})
        region = _region_region_by_id(page, region_id)
        samples = (
            {str(path) for path in (region.get("samples") or {})}
            if region is not None else set()
        )
        entry["files"] = {
            path: record for path, record in files.items()
            if path in samples
        }
        _region_seed_schema_cache(page, ctx, entry["files"])
        outputs = page._region_params.setdefault("outputs", {})
        for path, record in entry["files"].items():
            if not isinstance(record, dict):
                continue
            outputs[str(path)] = {
                "rel": record.get("rel"),
                "columns": list(
                    record.get("columns") or [record.get("column")]
                ),
                "signature": "",
            }
        for path, old_record in old_files.items():
            new_record = entry["files"].get(path)
            if (
                isinstance(new_record, dict)
                and new_record.get("path") == old_record.get("path")
            ):
                continue
            if isinstance(old_record, dict):
                page._region_channel_orphans.append(old_record)
        errors = state.get("errors") or {}
        entry["last_error"] = (
            "; ".join(
                f"{Path(str(path)).name}: {message}"
                for path, message in list(errors.items())[:3]
            ) if errors else ""
        )
    errors = state.get("errors") or {}
    if errors:
        _region_log(
            ctx, page,
            f"✗ Region '{state.get('name')}' conversion finished with "
            f"{len(errors)} error(s).",
        )
    else:
        _region_log(
            ctx, page,
            f"✓ Region '{state.get('name')}' converted "
            f"({len(state.get('records') or {})} file(s)).",
        )
    _region_refresh_outputs(ctx, page)
    _region_save_now(ctx, page)
    _region_rebuild_region_tree(ctx, page)


def _region_refresh_outputs(ctx, page) -> None:
    """Rebuild each file's converted-column list and output signature.

    The companion parquet holds one column per converted, downstream-visible
    Region; the signature ties that set to the Region geometry, so downstream
    stops listing a column the moment its boundary changes.
    """
    if ctx.project is None:
        return
    store = page._region_store
    params = page._region_params
    channels = params.get("channels") or {}
    outputs = params.setdefault("outputs", {})
    by_id = {
        str(region.get("id")): region
        for region in store.get("regions") or []
    }
    for path in page._region_files:
        rec = outputs.get(path)
        if not isinstance(rec, dict) or not rec.get("rel"):
            continue
        names = []
        for region_id, entry in channels.items():
            if not isinstance(entry, dict):
                continue
            if not entry.get("downstream_visible"):
                continue
            region = by_id.get(str(region_id))
            if region is None:
                continue
            if path not in (region.get("samples") or {}):
                continue
            if not (entry.get("files") or {}).get(path):
                continue
            names.append(str(region.get("name") or region_id))
        present = _region_cached_columns(page, ctx, rec["rel"])
        rec["columns"] = sorted(
            name for name in set(names) if name in present
        )
        rec["signature"] = _data_regions._region_table_signature(
            store, channels, path
        )


def _region_on_region_selection(ctx, page) -> None:
    tree = page._region_tree
    item = tree.currentItem()
    key = _region_item_key(item)
    if not key:
        return
    if page._region_region_tool is not None:
        _region_cancel_drawing(ctx, page)
    kind, region_id, sample_path, sub_id = key
    page._region_selected_region_id = region_id
    page._region_selected_sample = sample_path
    page._region_selected_sub_id = sub_id
    selected_subs = {}
    for selected in tree.selectedItems():
        skey = _region_item_key(selected)
        if not skey or skey[0] != "sub":
            continue
        entry = (str(skey[1]), str(skey[2]), str(skey[3]))
        selected_subs[entry] = {
            "region": entry[0], "sample": entry[1], "sub": entry[2],
        }
    if kind == "sub":
        entry = (str(region_id), str(sample_path), str(sub_id))
        selected_subs.setdefault(entry, {
            "region": entry[0], "sample": entry[1], "sub": entry[2],
        })
    page._region_selected_subs = list(selected_subs.values())
    if sample_path and sample_path != page._region_preview.get("file"):
        # Selecting a row of the file already shown must not re-render (and
        # re-fit) the plot: clicking a Sub-region keeps the current zoom.
        _region_switch_file(ctx, page, sample_path)
    _region_style_panel_from_selection(ctx, page)
    _region_render_overlays(ctx, page)


def _region_on_region_item_changed(ctx, page, item, column) -> None:
    if page._region_updating:
        return
    key = _region_item_key(item)
    if not key:
        return
    kind, region_id, sample_path, sub_id = key
    region = _region_region_by_id(page, region_id)
    if region is None:
        return
    if column == 1:
        checked = item.checkState(1) == Qt.CheckState.Checked
        if kind == "region":
            region["visible"] = checked
        elif kind == "sample":
            sample = (region.get("samples") or {}).get(sample_path)
            if sample is not None:
                sample["visible"] = checked
        elif kind == "sub":
            sub = _region_sub_by_id(region, sample_path, sub_id)
            if sub is not None:
                sub["visible"] = checked
        if kind in ("sample", "sub") and sample_path:
            # Clicking the Show checkbox must also show that file. Otherwise
            # the image stays on the previous sample and keeps drawing its
            # Regions while the user is looking at a different tree row.
            page._region_selected_region_id = region_id
            page._region_selected_sample = sample_path
            page._region_selected_sub_id = (
                sub_id if kind == "sub" else None
            )
            page._region_selected_subs = (
                [{
                    "region": str(region_id),
                    "sample": str(sample_path),
                    "sub": str(sub_id),
                }] if kind == "sub" else []
            )
            if page._region_preview.get("file") != sample_path:
                _region_switch_file(ctx, page, sample_path)
            _region_style_panel_from_selection(ctx, page)
        _region_mark_dirty(ctx, page)
        _region_render_overlays(ctx, page)
        return
    if column == 0:
        name = item.text(0).strip()
        if kind == "region":
            old_name = str(region.get("name") or "Region")
            name = name or "Region"
            other_names = {
                str(other.get("name") or "")
                for other in page._region_store.get("regions") or []
                if str(other.get("id")) != str(region_id)
            }
            if name != old_name and (
                name in other_names
                or _region_channel_name_conflict(ctx, page, name)
            ):
                QMessageBox.warning(
                    ctx.host, "Rename Region",
                    f"'{name}' is already used as a Region or channel name. "
                    "Choose another name.",
                )
                page._region_tree.blockSignals(True)
                item.setText(0, old_name)
                page._region_tree.blockSignals(False)
                return
            region["name"] = name
            item.setText(0, name)
        elif kind == "sub":
            sub = _region_sub_by_id(region, sample_path, sub_id)
            if sub is not None:
                sub["name"] = name or "Sub-region"
                item.setText(0, sub["name"])
        _region_mark_dirty(ctx, page)


def _region_region_by_id(page, region_id):
    for region in page._region_store.get("regions") or []:
        if str(region.get("id")) == str(region_id):
            return region
    return None


def _region_sub_by_id(region, sample_path, sub_id):
    sample = (region.get("samples") or {}).get(sample_path) or {}
    for sub in sample.get("sub_regions") or []:
        if str(sub.get("id")) == str(sub_id):
            return sub
    return None


def _region_selected_region(page):
    return _region_region_by_id(page, page._region_selected_region_id)


def _region_prune_edit_boundary(page, path=None) -> None:
    """Drop the edit state when the selection or preview file moved away."""
    edit = getattr(page, "_region_edit_boundary", None)
    if not edit:
        return
    current_file = (
        path if path is not None else page._region_preview.get("file")
    )
    if (
        str(edit.get("region")) != str(page._region_selected_region_id or "")
        or str(edit.get("sample")) != str(page._region_selected_sample or "")
        or str(edit.get("sub")) != str(page._region_selected_sub_id or "")
        or str(edit.get("sample")) != str(current_file or "")
        or len(getattr(page, "_region_selected_subs", None) or []) > 1
    ):
        page._region_edit_boundary = None


def _region_editing_sub(page, path):
    """The Sub-region whose anchors are shown, if Edit boundary was used."""
    edit = getattr(page, "_region_edit_boundary", None)
    if not edit or str(edit.get("sample")) != str(path or ""):
        return None
    region = _region_selected_region(page)
    if region is None or not region.get("visible", True):
        return None
    sample = (region.get("samples") or {}).get(path)
    if sample is None or not sample.get("visible", True):
        return None
    sub = _region_sub_by_id(region, path, edit.get("sub"))
    if sub is None or not sub.get("visible", True):
        return None
    return sub


def _region_start_edit_boundary(ctx, page, key) -> None:
    """Boundary anchors are not available for table Regions.

    Unlike an image Region there is no pixel grid to re-trace an edited
    boundary against, so the polygon tools are the editing method: draw a
    Region in polygon to add area and a Region out polygon to cut it.
    """
    QMessageBox.information(
        ctx.host, "Edit boundary",
        "Table Regions are edited with the Region in / Region out tools: "
        "draw a polygon to add area, or a Region out polygon to cut it.",
    )


def _region_start_rename(page, item) -> None:
    """Start inline editing of a Region or Sub-region name."""
    if item is None:
        return
    tree = page._region_tree
    tree.clearSelection()
    tree.setCurrentItem(item)
    tree.editItem(item, 0)


def _region_region_menu(ctx, page, pos) -> None:
    from PySide6.QtWidgets import QMenu
    tree = page._region_tree
    item = tree.itemAt(pos)
    key = _region_item_key(item)
    selected_keys = [
        selected for selected in (
            _region_item_key(sel) for sel in tree.selectedItems()
        ) if selected
    ]
    if key is None:
        multi_keys = []
    elif key in selected_keys:
        multi_keys = selected_keys
    else:
        multi_keys = [key]
    sub_keys = [selected for selected in multi_keys if selected[0] == "sub"]
    multi_subs = (
        key is not None and key[0] == "sub" and len(sub_keys) > 1
    )
    menu = QMenu(ctx.host)
    rename = menu.addAction("Rename")
    menu.addSeparator()
    add_sample = menu.addAction("Add Sample…")
    add_sub = menu.addAction("Add Sub-region")
    edit_boundary = menu.addAction("Edit boundary…")
    menu.addSeparator()
    copy = menu.addAction("Copy Branch")
    paste = menu.addAction("Paste Branch")
    menu.addSeparator()
    delete = menu.addAction("Delete")
    kind = key[0] if key else None
    rename.setEnabled(
        kind in ("region", "sub") and not page._region_locked
    )
    add_sample.setEnabled(kind == "region" and not page._region_locked)
    add_sub.setEnabled(kind == "sample" and not page._region_locked)
    edit_boundary.setEnabled(kind == "sub" and not page._region_locked)
    copy.setEnabled(kind in ("region", "sample", "sub"))
    clip_kind = (page._region_clipboard or {}).get("kind")
    paste.setEnabled(
        page._region_clipboard is not None and not page._region_locked
        and (
            clip_kind == "region" and kind in (None, "region")
            or clip_kind in ("sub", "subs") and kind in ("sample", "sub")
            or clip_kind == "sample" and kind in ("region", "sample", "sub")
        )
    )
    delete.setEnabled(kind is not None and not page._region_locked)
    chosen = menu.exec(tree.viewport().mapToGlobal(pos))
    if chosen is rename and kind in ("region", "sub"):
        _region_start_rename(page, item)
    elif chosen is add_sample and kind == "region":
        _region_add_sample(ctx, page, key[1])
    elif chosen is add_sub and kind == "sample":
        _region_arm_subregion(ctx, page, key[1], key[2])
    elif chosen is edit_boundary and kind == "sub":
        _region_start_edit_boundary(ctx, page, key)
    elif chosen is copy:
        if multi_subs:
            _region_copy_subs(page, sub_keys)
        else:
            _region_copy(ctx, page, key)
    elif chosen is paste:
        _region_paste(ctx, page, key)
    elif chosen is delete:
        if multi_subs:
            _region_delete_subs(ctx, page, sub_keys)
        else:
            _region_delete(ctx, page, key)


def _region_add_region(ctx, page) -> None:
    region = {
        "id": uuid4().hex,
        "name": _region_free_region_name(
            ctx, page, _region_next_name(page._region_store)
        ),
        "visible": True,
        "style": _region_default_style(
            len(page._region_store.get("regions") or [])
        ),
        "samples": {},
    }
    page._region_store.setdefault("regions", []).append(region)
    page._region_selected_region_id = region["id"]
    page._region_selected_sample = None
    page._region_selected_sub_id = None
    # Insert just the new row: rebuilding every Region here made "Add New
    # Region" slow in projects with hundreds of Regions.
    tree = page._region_tree
    tree.blockSignals(True)
    _region_add_region_item(ctx, page, region, _region_tree_state(page))
    tree.blockSignals(False)
    _region_select_tree_item(ctx, page)
    _region_style_panel_from_selection(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


def _region_add_sample(ctx, page, region_id) -> None:
    region = _region_region_by_id(page, region_id)
    if region is None:
        return
    existing = set((region.get("samples") or {}).keys())
    names = [
        _region_file_name(ctx, path, page._region_task_id)
        for path in page._region_files if path not in existing
    ]
    by_name = {
        _region_file_name(ctx, path, page._region_task_id): path
        for path in page._region_files if path not in existing
    }
    if not names:
        QMessageBox.information(
            ctx.host, "Region", "Every selected image file is already in this Region."
        )
        return
    chosen = _widgets_picker._pick_items_dialog(
        ctx, "Add Sample", names, [], "Filter files…",
    )
    if not chosen:
        return
    samples = region.setdefault("samples", {})
    for name in chosen:
        path = by_name.get(name)
        if not path:
            continue
        samples[path] = {"visible": True, "sub_regions": []}
        _region_insert_sample_item(ctx, page, region, path)
    _region_mark_dirty(ctx, page)


def _region_arm_subregion(ctx, page, region_id, sample_path) -> None:
    page._region_selected_region_id = str(region_id)
    page._region_selected_sample = str(sample_path)
    page._region_selected_sub_id = None
    page._region_selected_subs = []
    _region_set_region_tool(ctx, page, "region_in")


def _region_next_sub_name(sample) -> str:
    names = {str(sub.get("name") or "") for sub in sample.get("sub_regions") or []}
    index = 1
    while f"Sub-region {index}" in names:
        index += 1
    return f"Sub-region {index}"


def _region_copy(ctx, page, key) -> None:
    kind = key[0]
    region = _region_region_by_id(page, key[1])
    if region is None:
        return
    if kind == "region":
        page._region_clipboard = {
            "kind": "region",
            "region": copy.deepcopy(region),
        }
    elif kind == "sample":
        sample = (region.get("samples") or {}).get(key[2])
        if sample is not None:
            page._region_clipboard = {
                "kind": "sample",
                "sample": str(key[2]),
                "data": copy.deepcopy(sample),
            }
    elif kind == "sub":
        sub = _region_sub_by_id(region, key[2], key[3])
        if sub is not None:
            page._region_clipboard = {
                "kind": "sub", "sub": copy.deepcopy(sub),
            }


def _region_copy_subs(page, keys) -> None:
    """Copy several selected Sub-regions as one clipboard branch."""
    subs = []
    for key in keys:
        region = _region_region_by_id(page, key[1])
        if region is None:
            continue
        sub = _region_sub_by_id(region, key[2], key[3])
        if sub is not None:
            subs.append(copy.deepcopy(sub))
    if subs:
        page._region_clipboard = {"kind": "subs", "subs": subs}


def _region_paste(ctx, page, key) -> None:
    clip = page._region_clipboard
    if not clip:
        return
    if clip.get("kind") == "region":
        source = clip.get("region") or {}
        region = copy.deepcopy(source)
        region["id"] = uuid4().hex
        region["name"] = _region_free_region_name(
            ctx, page, f"{source.get('name', 'Region')} copy"
        )
        for sample in (region.get("samples") or {}).values():
            for sub in sample.get("sub_regions") or []:
                sub["id"] = uuid4().hex
        page._region_store.setdefault("regions", []).append(region)
        page._region_selected_region_id = region["id"]
        page._region_selected_sample = None
        page._region_selected_sub_id = None
        _region_rebuild_region_tree(ctx, page)
        _region_mark_dirty(ctx, page)
        _region_render_overlays(ctx, page)
        return
    if clip.get("kind") == "sample":
        if not key or key[0] not in ("region", "sample", "sub"):
            return
        region = _region_region_by_id(page, key[1])
        if region is None:
            return
        sample_path = str(clip.get("sample") or "")
        if not sample_path:
            return
        samples = region.get("samples")
        if samples is None:
            samples = {}
            region["samples"] = samples
        if sample_path in samples:
            name = _region_file_name(
                ctx, sample_path, page._region_task_id
            )
            QMessageBox.information(
                ctx.host, "Paste Branch",
                f"Region '{region.get('name') or 'Region'}' already contains "
                f"Sample '{name}'.",
            )
            return
        if sample_path not in page._region_files:
            QMessageBox.information(
                ctx.host, "Paste Branch",
                "The file of this Sample is not one of this Region module's "
                "image files.",
            )
            return
        sample = copy.deepcopy(clip.get("data") or {})
        sub_regions = list(sample.get("sub_regions") or [])
        for sub in sub_regions:
            sub["id"] = uuid4().hex
        sample["sub_regions"] = sub_regions
        samples[sample_path] = sample
        page._region_selected_region_id = str(key[1])
        page._region_selected_sample = sample_path
        page._region_selected_sub_id = None
        _region_rebuild_region_tree(ctx, page)
        _region_mark_dirty(ctx, page)
        _region_render_overlays(ctx, page)
        return
    if clip.get("kind") in ("sub", "subs"):
        if not key or key[0] not in ("sample", "sub"):
            return
        region = _region_region_by_id(page, key[1])
        if region is None:
            return
        sample = (region.get("samples") or {}).get(key[2])
        if sample is None:
            return
        sources = (
            [clip.get("sub") or {}]
            if clip.get("kind") == "sub"
            else list(clip.get("subs") or [])
        )
        pasted = []
        for source in sources:
            sub = copy.deepcopy(source or {})
            sub["id"] = uuid4().hex
            sub["name"] = _region_next_sub_name(sample)
            sample.setdefault("sub_regions", []).append(sub)
            pasted.append(sub)
        if not pasted:
            return
        page._region_selected_region_id = key[1]
        page._region_selected_sample = key[2]
        page._region_selected_sub_id = pasted[-1]["id"]
        _region_rebuild_region_tree(ctx, page)
        _region_mark_dirty(ctx, page)
        _region_render_overlays(ctx, page)


def _region_delete(ctx, page, key) -> None:
    kind, region_id, sample_path, sub_id = key
    region = _region_region_by_id(page, region_id)
    if region is None:
        return
    if kind == "region":
        channels = page._region_params.get("channels") or {}
        channel_entry = channels.pop(str(region_id), None)
        if isinstance(channel_entry, dict):
            page._region_channel_orphans.extend(
                (channel_entry.get("files") or {}).values()
            )
        page._region_store["regions"] = [
            item for item in page._region_store.get("regions") or []
            if str(item.get("id")) != str(region_id)
        ]
        page._region_selected_region_id = None
        page._region_selected_sample = None
        page._region_selected_sub_id = None
    elif kind == "sample":
        (region.get("samples") or {}).pop(sample_path, None)
        entry = (page._region_params.get("channels") or {}).get(
            str(region_id)
        )
        if isinstance(entry, dict):
            record = (entry.get("files") or {}).pop(
                str(sample_path), None
            )
            if isinstance(record, dict):
                page._region_channel_orphans.append(record)
        page._region_selected_sample = None
        page._region_selected_sub_id = None
    elif kind == "sub":
        sample = (region.get("samples") or {}).get(sample_path) or {}
        sample["sub_regions"] = [
            item for item in sample.get("sub_regions") or []
            if str(item.get("id")) != str(sub_id)
        ]
        page._region_selected_sub_id = None
    page._region_selected_subs = []
    _region_rebuild_region_tree(ctx, page)
    _region_style_panel_from_selection(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


def _region_delete_subs(ctx, page, keys) -> None:
    """Delete several selected Sub-regions in one step."""
    groups = {}
    for key in keys:
        groups.setdefault((str(key[1]), str(key[2])), set()).add(
            str(key[3])
        )
    for (region_id, sample_path), ids in groups.items():
        region = _region_region_by_id(page, region_id)
        if region is None:
            continue
        sample = (region.get("samples") or {}).get(sample_path)
        if sample is None:
            continue
        sample["sub_regions"] = [
            sub for sub in sample.get("sub_regions") or []
            if str(sub.get("id")) not in ids
        ]
    page._region_selected_sub_id = None
    page._region_selected_subs = []
    _region_rebuild_region_tree(ctx, page)
    _region_style_panel_from_selection(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


# ---------------------------------------------------------------------------
# Region drawing
# ---------------------------------------------------------------------------

def _region_clear_edit_rois(page) -> None:
    for entry in list(getattr(page, "_region_edit_rois", []) or []):
        try:
            page._region_viewbox.removeItem(entry["roi"])
        except Exception:  # noqa: BLE001
            pass
    page._region_edit_rois = []


def _region_clear_overlays(page) -> None:
    for item in page._region_overlay_items:
        try:
            page._region_viewbox.removeItem(item)
        except Exception:  # noqa: BLE001
            pass
    page._region_overlay_items = []
    page._region_overlay_items_by_sub = {}
    page._region_overlay_meta = {}
    _region_clear_edit_rois(page)


def _region_drop_view_items(page) -> None:
    """Remove every item this module put into the plot's viewbox.

    ``PlotItem.clear()`` removes the plot's own items but not viewbox
    children such as the Region overlays and gate ROIs.  Rebuilding the
    scatter without removing them first left the old overlays on screen and
    added another copy on every render, so an unchecked Show looked like it
    did nothing.
    """
    for item in list(getattr(page, "_region_overlay_items", []) or []):
        try:
            page._region_viewbox.removeItem(item)
        except Exception:  # noqa: BLE001
            pass
    page._region_overlay_items = []
    page._region_overlay_items_by_sub = {}
    page._region_overlay_meta = {}
    for roi in list(getattr(page, "_region_gate_rois", {}).values()):
        try:
            page._region_viewbox.removeItem(roi)
        except Exception:  # noqa: BLE001
            pass
    page._region_gate_rois = {}
    for item in list(getattr(page, "_region_grid_items", []) or []):
        try:
            page._region_viewbox.removeItem(item)
        except Exception:  # noqa: BLE001
            pass
    page._region_grid_items = []
    _region_clear_edit_rois(page)


def _region_on_image_click(ctx, page, event) -> None:
    """Select the Sub-region under a left click in the image."""
    if event.button() != Qt.MouseButton.LeftButton:
        return
    if (
        page._region_gate_tool or page._region_region_tool
        or page._region_move_mode
    ):
        return
    if getattr(page, "_region_click_consumed", False):
        # The active tool used this click (for example it closed the polygon
        # being drawn): selecting under it would jump the tree unexpectedly.
        page._region_click_consumed = False
        return
    for roi in getattr(page, "_region_gate_rois", {}).values():
        try:
            if roi.sceneBoundingRect().contains(event.scenePos()):
                return
        except RuntimeError:
            continue
    viewbox = page._region_viewbox
    if not viewbox.sceneBoundingRect().contains(event.scenePos()):
        return
    point = viewbox.mapSceneToView(event.scenePos())
    path = page._region_preview.get("file")
    if not path:
        return
    data_x, data_y = _region_inverse_point(page, point.x(), point.y())
    x = np.asarray([float(data_x)], dtype="float64")
    y = np.asarray([float(data_y)], dtype="float64")
    for region in page._region_store.get("regions") or []:
        if not region.get("visible", True):
            continue
        sample = (region.get("samples") or {}).get(path)
        if sample is None or not sample.get("visible", True):
            continue
        for sub in sample.get("sub_regions") or []:
            if not sub.get("visible", True):
                continue
            if not sub.get("in"):
                continue
            # Cheap prefilter: only the Sub-regions whose drawn path covers
            # the click need the exact point-in-polygon test.
            overlay = page._region_overlay_items_by_sub.get(
                (str(region.get("id")), str(sub.get("id")))
            )
            if overlay is not None:
                try:
                    bounds = overlay.path().boundingRect().translated(
                        overlay.pos()
                    )
                    if not bounds.contains(point):
                        continue
                except RuntimeError:
                    overlay = None
            part = [{
                "in": sub.get("in") or [],
                "out": sub.get("out") or [],
            }]
            if not bool(region_parts_mask(part, x, y)[0]):
                continue
            page._region_selected_region_id = str(region.get("id"))
            page._region_selected_sample = str(path)
            page._region_selected_sub_id = str(sub.get("id"))
            page._region_selected_subs = [{
                "region": str(region.get("id")),
                "sample": str(path),
                "sub": str(sub.get("id")),
            }]
            # Selecting changes no data: point at the existing row instead of
            # rebuilding the whole tree.
            _region_select_tree_item(ctx, page)
            _region_style_panel_from_selection(ctx, page)
            item = page._region_tree.currentItem()
            if item is not None:
                page._region_tree.scrollToItem(item)
            _region_render_overlays(ctx, page)
            return


def _region_sub_path(page, inside, outside) -> QPainterPath:
    """One Sub-region's plot-coordinate path (even-odd rings)."""
    path_item = QPainterPath()
    path_item.setFillRule(Qt.FillRule.OddEvenFill)
    for ring in list(inside) + list(outside):
        if len(ring) < 3:
            continue
        plot_ring = _region_forward_ring(page, ring)
        path_item.addPolygon(QPolygonF([
            QPointF(float(x), float(y)) for x, y in plot_ring
        ]))
        path_item.closeSubpath()
    return path_item


def _region_overlay_style_key(style, is_selected) -> tuple:
    return (
        tuple(int(value) for value in style["fill"]),
        tuple(int(value) for value in style["edge"]),
        round(float(style["fill_opacity"]), 4),
        round(float(style["edge_width"]), 4),
        bool(is_selected),
    )


def _region_apply_overlay_style(item, style, is_selected) -> None:
    fill = style["fill"]
    edge = style["edge"]
    opacity = max(0.0, min(1.0, style["fill_opacity"]))
    item.setBrush(
        QBrush(QColor(int(fill[0]), int(fill[1]), int(fill[2]),
                      int(round(opacity * 255))))
    )
    # Use the chosen width exactly; selecting a Region must not silently
    # clamp widths 0–2 to 3 px.
    width = max(0.0, float(style["edge_width"]))
    if is_selected:
        # Selection only highlights the boundary; anchors are built by Edit
        # boundary, so a complex Sub-region stays cheap.
        item.setPen(QPen(QColor("#ffd166"), max(2.5, width + 1.5)))
    elif width > 0:
        item.setPen(QPen(
            QColor(int(edge[0]), int(edge[1]), int(edge[2])), width,
        ))
    else:
        item.setPen(QPen(Qt.PenStyle.NoPen))


def _region_render_overlays(ctx, page) -> None:
    """Update the overlay items in place; only what changed is rebuilt.

    Rebuilding every Sub-region path on each selection made clicking a
    Region in a project with hundreds of Regions visibly slow.  The rings
    are compared by object identity (every edit assigns new lists), so a
    plain selection change only updates the pen of the affected items.
    """
    if not hasattr(page, "_region_viewbox"):
        return
    path = page._region_preview.get("file")
    _region_prune_edit_boundary(page, path)
    meta = getattr(page, "_region_overlay_meta", None)
    if meta is None:
        meta = {}
        page._region_overlay_meta = meta
    if not path:
        _region_clear_overlays(page)
        return
    regions = page._region_store.get("regions") or []
    total = max(1, len(regions))
    kept = set()
    for index, region in enumerate(regions):
        if not region.get("visible", True):
            continue
        sample = (region.get("samples") or {}).get(path)
        if sample is None or not sample.get("visible", True):
            continue
        style = _region_style_for(region)
        region_id = str(region.get("id"))
        selected_subs = {
            str(entry.get("sub"))
            for entry in (getattr(page, "_region_selected_subs", None) or [])
            if str(entry.get("sample")) == str(path)
            and str(entry.get("region")) == region_id
        }
        if (
            page._region_selected_sub_id
            and page._region_selected_sample == path
            and region_id == str(page._region_selected_region_id or "")
        ):
            selected_subs.add(str(page._region_selected_sub_id))
        for sub in sample.get("sub_regions") or []:
            if not sub.get("visible", True):
                continue
            inside = sub.get("in")
            if inside is None:
                inside = sub["in"] = []
            outside = sub.get("out")
            if outside is None:
                outside = sub["out"] = []
            if not any(
                len(ring) >= 3 for ring in list(inside) + list(outside)
            ):
                continue
            key = (region_id, str(sub.get("id")))
            kept.add(key)
            is_selected = str(sub.get("id")) in selected_subs
            style_key = _region_overlay_style_key(style, is_selected)
            z_value = (
                10 + (total - index) * 0.01
                + (0.5 if is_selected else 0.0)
            )
            entry = meta.get(key)
            item = page._region_overlay_items_by_sub.get(key)
            if item is None or entry is None:
                item = QGraphicsPathItem(
                    _region_sub_path(page, inside, outside)
                )
                item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                _region_apply_overlay_style(item, style, is_selected)
                item.setZValue(z_value)
                page._region_viewbox.addItem(item, ignoreBounds=True)
                page._region_overlay_items.append(item)
                page._region_overlay_items_by_sub[key] = item
                meta[key] = {
                    "in": inside, "out": outside,
                    "style": style_key, "z": z_value,
                }
                continue
            if entry["in"] is not inside or entry["out"] is not outside:
                # The move tool shifts the item live; the rebuilt path is in
                # data coordinates again, so reset the offset first.
                item.setPos(0.0, 0.0)
                item.setPath(_region_sub_path(page, inside, outside))
                entry["in"] = inside
                entry["out"] = outside
            if entry["style"] != style_key:
                _region_apply_overlay_style(item, style, is_selected)
                entry["style"] = style_key
            if entry["z"] != z_value:
                item.setZValue(z_value)
                entry["z"] = z_value
    for key in list(page._region_overlay_items_by_sub):
        if key in kept:
            continue
        item = page._region_overlay_items_by_sub.pop(key)
        meta.pop(key, None)
        try:
            page._region_viewbox.removeItem(item)
        except Exception:  # noqa: BLE001
            pass
        try:
            page._region_overlay_items.remove(item)
        except ValueError:
            pass

    _region_clear_edit_rois(page)
    sub = _region_editing_sub(page, path)
    if sub is not None:
        region = _region_selected_region(page)
        if region is not None:
            for kind in ("in", "out"):
                for ring_index, ring in enumerate(sub.get(kind) or []):
                    if len(ring) < 3:
                        continue
                    try:
                        pen = pg.mkPen(
                            "#ff9f43" if kind == "out" else "#ffffff",
                            width=2,
                            style=(
                                Qt.PenStyle.DashLine if kind == "out"
                                else Qt.PenStyle.SolidLine
                            ),
                        )
                        roi = _GatePolygonROI(
                            [tuple(point) for point in ring],
                            closed=True, pen=pen,
                            handlePen=pg.mkPen(
                                "#ff9f43" if kind == "out" else "#ffffff",
                                width=1,
                            ),
                        )
                        roi.setZValue(40)
                        page._region_viewbox.addItem(
                            roi, ignoreBounds=True
                        )
                        signal = getattr(
                            roi, "sigRegionChangeFinished",
                            roi.sigRegionChanged,
                        )
                        signal.connect(
                            lambda r=roi, reg=region, s=sub, k=kind,
                            i=ring_index: _region_on_subregion_ring_changed(
                                ctx, page, reg, s, k, i, r
                            )
                        )
                        page._region_edit_rois.append({
                            "roi": roi, "kind": kind, "index": ring_index,
                        })
                    except Exception:  # noqa: BLE001
                        continue


def _region_on_subregion_ring_changed(
        ctx, page, region, sub, kind, index, roi) -> None:
    """Keep an edited ring (boundary editing is not enabled for tables)."""
    if page._region_updating:
        return
    points = _region_roi_geometry("polygon", roi).get("points") or []
    if len(points) < 3:
        return
    rings = list(sub.get(kind) or [])
    if not (0 <= index < len(rings)):
        return
    rings[index] = [
        list(_region_inverse_point(page, point[0], point[1]))
        for point in points
    ]
    sub[kind] = rings
    _region_select_tree_item(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


def _region_style_panel_from_selection(ctx, page) -> None:
    region = _region_selected_region(page)
    widgets = page._region_style_widgets
    enabled = region is not None and not page._region_locked
    for widget in widgets:
        widget.setEnabled(enabled)
    if region is None:
        return
    style = _region_style_for(region)
    page._region_updating = True
    try:
        page._region_opacity.setValue(int(round(style["fill_opacity"] * 100)))
        page._region_edge_width.setValue(int(round(style["edge_width"])))
        fill = style["fill"]
        edge = style["edge"]
        page._region_fill_btn.setStyleSheet(
            f"background: rgb({fill[0]},{fill[1]},{fill[2]});"
            "border: 1px solid #888;"
        )
        page._region_edge_btn.setStyleSheet(
            f"background: rgb({edge[0]},{edge[1]},{edge[2]});"
            "border: 1px solid #888;"
        )
    finally:
        page._region_updating = False


def _region_set_style(ctx, page, key, value) -> None:
    if page._region_updating:
        return
    region = _region_selected_region(page)
    if region is None or page._region_locked:
        return
    style = _region_style_for(region)
    style[key] = value
    region["style"] = style
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


def _region_pick_style(ctx, page, key) -> None:
    region = _region_selected_region(page)
    if region is None or page._region_locked:
        return
    style = _region_style_for(region)
    color = QColor(*style[key])
    chosen = QColorDialog.getColor(color, ctx.host, "Region color")
    if not chosen.isValid():
        return
    style[key] = [chosen.red(), chosen.green(), chosen.blue()]
    if key == "fill":
        edge = chosen.darker(130)
        style["edge"] = [edge.red(), edge.green(), edge.blue()]
    region["style"] = style
    _region_style_panel_from_selection(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


def _region_reset_style(ctx, page) -> None:
    region = _region_selected_region(page)
    if region is None or page._region_locked:
        return
    index = next(
        (
            i for i, item in enumerate(page._region_store.get("regions") or [])
            if item is region
        ),
        0,
    )
    region["style"] = _region_default_style(index)
    _region_style_panel_from_selection(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)


# ---------------------------------------------------------------------------
# Detection panel and background detection
# ---------------------------------------------------------------------------

def _region_detect_columns(ctx, page) -> list:
    """Numeric columns usable as the detection signal (axes excluded)."""
    files = list(page._region_detect_files)
    if not files:
        return []
    common = None
    for path in files:
        columns = set(
            _region_numeric_columns(ctx, path, page._region_task_id)
        )
        common = columns if common is None else common & columns
    axes = {page._region_axes.get("x"), page._region_axes.get("y")}
    return sorted((common or set()) - {name for name in axes if name})


def _region_rebuild_detect_panel(ctx, page) -> None:
    layout = getattr(page, "_region_detect_layout", None)
    if layout is None:
        return
    scroll = getattr(page, "_region_detect_scroll", None)
    keep_scroll = (
        scroll.verticalScrollBar().value() if scroll is not None else None
    )
    _widgets_panels._clear_layout(ctx, layout)
    detect = page._region_detect
    enabled = not page._region_locked and not _region_detect_running(page)
    _region_set_status(
        page, getattr(page, "_region_detect_message", "")
    )
    hint = lambda text: _widgets_panels._param_hint(ctx, text)
    files_row = QHBoxLayout()
    files_row.setSpacing(6)
    files_btn = QPushButton(
        f"All {len(page._region_files)} files"
        if len(page._region_detect_files) == len(page._region_files)
        else f"{len(page._region_detect_files)} / "
             f"{len(page._region_files)} files"
    )
    files_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    files_btn.setEnabled(enabled and bool(page._region_files))
    files_btn.setToolTip("Choose which files detection runs on.")
    files_btn.clicked.connect(
        lambda _=False: _region_choose_detect_files(ctx, page)
    )
    files_row.addWidget(files_btn)
    files_row.addStretch()
    layout.addLayout(files_row)
    page._region_detect_files_btn = files_btn
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(6)
    grid.setVerticalSpacing(2)
    grid.setColumnStretch(1, 1)
    row = 0

    def add_row(label, widget, text, extra=None):
        nonlocal row
        if label:
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(widget, row, 1)
            if extra is not None:
                grid.addWidget(extra, row, 2)
        else:
            grid.addWidget(widget, row, 0, 1, 3)
        row += 1
        grid.addWidget(hint(text), row, 0, 1, 3)
        row += 1

    columns = _region_detect_columns(ctx, page)
    signal_combo = _NoWheelComboBox()
    for column in columns:
        signal_combo.addItem(str(column))
    signal = detect.get("signal")
    if signal not in columns:
        signal = columns[0] if columns else None
        detect["signal"] = signal
    if signal in columns:
        signal_combo.setCurrentIndex(columns.index(signal))
    signal_combo.setEnabled(enabled and bool(columns))
    add_row(
        "Signal column", signal_combo,
        "Only events above this column's cut-off take part in a bin's value.",
    )

    grid_w = _NoWheelSpinBox()
    grid_w.setRange(16, 4096)
    grid_w.setValue(int(detect.get("grid_w") or 256))
    grid_h = _NoWheelSpinBox()
    grid_h.setRange(16, 4096)
    grid_h.setValue(int(detect.get("grid_h") or 256))
    for widget in (grid_w, grid_h):
        widget.setEnabled(enabled)
    cells = QWidget()
    cells_row = QHBoxLayout(cells)
    cells_row.setContentsMargins(0, 0, 0, 0)
    cells_row.setSpacing(4)
    cells_row.addWidget(grid_w)
    cells_row.addWidget(QLabel("×"))
    cells_row.addWidget(grid_h)
    cells_row.addWidget(QLabel("bins"))
    show_grid = QCheckBox("Show")
    show_grid.setToolTip("Draw the detection grid on the plot.")
    show_grid.setChecked(bool(detect.get("show_grid", False)))
    show_grid.setEnabled(enabled)
    cells_row.addWidget(show_grid)
    cells_row.addStretch()
    add_row(
        "Grid", cells,
        "Detection resolution over the X/Y range. A one-bin ring around the "
        "range holds the events outside it.",
    )

    range_lo = _NoWheelDoubleSpinBox()
    range_lo.setRange(0.0, 49.0)
    range_lo.setDecimals(2)
    range_lo.setValue(float(detect.get("range_lo", 0.1)))
    range_lo.setSuffix(" %")
    range_hi = _NoWheelDoubleSpinBox()
    range_hi.setRange(51.0, 100.0)
    range_hi.setDecimals(2)
    range_hi.setValue(float(detect.get("range_hi", 99.9)))
    range_hi.setSuffix(" %")
    for widget in (range_lo, range_hi):
        widget.setEnabled(enabled)
    range_widget = QWidget()
    range_row = QHBoxLayout(range_widget)
    range_row.setContentsMargins(0, 0, 0, 0)
    range_row.setSpacing(4)
    range_row.addWidget(range_lo)
    range_row.addWidget(range_hi)
    range_row.addStretch()
    add_row(
        "Axis range", range_widget,
        "Each file's X/Y range is taken between these percentiles, so files "
        "with very different ranges are each covered in full.",
    )

    cell_value = _NoWheelComboBox()
    cell_value.addItem("Median (all events)", "median_all")
    cell_value.addItem("Median above cut-off", "median_above")
    cell_value.setCurrentIndex(max(0, cell_value.findData(
        detect.get("cell_value", "median_all")
    )))
    cell_value.setEnabled(enabled)
    add_row(
        "Bin value", cell_value,
        "How a bin's value is measured. All events suits cell/object-level "
        "tables; above the cut-off suits dense pixel-level tables.",
    )

    cell_mode = cell_value.currentData() or "median_all"
    cutoff = _NoWheelDoubleSpinBox()
    cutoff.setRange(0.0, 100.0)
    cutoff.setDecimals(2)
    cutoff.setValue(float(detect.get("cutoff_top", 5.0)))
    cutoff.setSuffix(" %")
    cutoff.setEnabled(enabled and cell_mode == "median_above")
    add_row(
        "Signal cut-off top", cutoff,
        "Only used by 'Median above cut-off': per file, the signal value at "
        "this top percentage is the cut-off, and a bin's value is the "
        "median of its events above it. A larger percentage lowers the "
        "cut-off, so more events are used; a smaller one keeps only the "
        "brightest.",
    )

    min_events = _NoWheelSpinBox()
    min_events.setRange(1, 1_000_000)
    min_events.setValue(int(detect.get("min_events") or 1))
    min_events.setEnabled(enabled)
    add_row(
        "Min events/bin", min_events,
        "Bins with fewer events (of the chosen kind) are treated as empty.",
    )

    smooth = _NoWheelDoubleSpinBox()
    smooth.setRange(0.0, 20.0)
    smooth.setDecimals(2)
    smooth.setSingleStep(0.25)
    smooth.setValue(float(detect.get("smooth") or 0.0))
    smooth.setEnabled(enabled)
    add_row(
        "Smooth", smooth,
        "Gaussian blur radius in bins, weighted by each bin's event count. "
        "0 disables smoothing.",
    )

    expand = _NoWheelSpinBox()
    expand.setRange(0, 100)
    expand.setValue(int(detect.get("expand") or 0))
    expand.setEnabled(enabled)
    add_row(
        "Expand", expand,
        "Grow every detected object by this many bins to join nearby "
        "pieces.",
    )

    fill = QCheckBox("Fill holes")
    fill.setChecked(bool(detect.get("fill_holes", True)))
    fill.setEnabled(enabled)
    fill_area = _NoWheelSpinBox()
    fill_area.setRange(0, 10_000_000)
    fill_area.setValue(int(detect.get("fill_max_area") or 0))
    fill_area.setSuffix(" bins")
    fill_area.setEnabled(enabled and fill.isChecked())
    fill_widget = QWidget()
    fill_row = QHBoxLayout(fill_widget)
    fill_row.setContentsMargins(0, 0, 0, 0)
    fill_row.setSpacing(6)
    fill_row.addWidget(fill)
    fill_row.addWidget(QLabel("max"))
    fill_row.addWidget(fill_area)
    fill_row.addStretch()
    add_row(
        None, fill_widget,
        "Fill enclosed gaps. 0 fills every hole; a positive value only fills "
        "holes up to that many bins.",
    )

    min_area = _NoWheelSpinBox()
    min_area.setRange(0, 10_000_000)
    min_area.setValue(int(detect.get("min_area") or 0))
    min_area.setSuffix(" bins")
    min_area.setEnabled(enabled)
    add_row(
        "Min area", min_area,
        "Objects smaller than this many bins are discarded.",
    )

    tolerance = _NoWheelDoubleSpinBox()
    tolerance.setRange(0.0, 100.0)
    tolerance.setDecimals(2)
    tolerance.setValue(float(detect.get("tolerance") or 0.0))
    tolerance.setSuffix(" bins")
    tolerance.setEnabled(enabled)
    add_row(
        "Tolerance", tolerance,
        "Polygon simplification in bins. Larger values give fewer vertices.",
    )

    mode = _NoWheelComboBox()
    mode.addItem("Auto (Otsu)", "otsu")
    mode.addItem("Percentile", "percentile")
    mode.addItem("Manual", "manual")
    mode.setCurrentIndex(max(0, mode.findData(
        detect.get("threshold_mode", "percentile")
    )))
    mode.setEnabled(enabled)
    threshold = _NoWheelDoubleSpinBox()
    threshold.setDecimals(3)
    threshold.setRange(-1e12, 1e12)
    threshold.setValue(float(detect.get("threshold") or 0.0))
    threshold.setEnabled(
        enabled and detect.get("threshold_mode") == "manual"
    )
    percentile = _NoWheelDoubleSpinBox()
    percentile.setRange(0.0, 100.0)
    percentile.setDecimals(1)
    percentile.setValue(float(detect.get("percentile", 95.0)))
    percentile.setSuffix(" %")
    percentile.setEnabled(
        enabled and detect.get("threshold_mode") == "percentile"
    )
    mode_widget = QWidget()
    mode_row = QHBoxLayout(mode_widget)
    mode_row.setContentsMargins(0, 0, 0, 0)
    mode_row.setSpacing(4)
    mode_row.addWidget(mode)
    mode_row.addWidget(threshold)
    mode_row.addWidget(percentile)
    add_row(
        "Bin threshold", mode_widget,
        "How the bin values are cut into regions: Otsu or a percentile per "
        "file, or one manual value for every file. A larger percentile or "
        "value raises the cut-off, so fewer bins pass; a smaller one lets "
        "more bins through.",
    )

    layout.addLayout(grid)

    buttons = QHBoxLayout()
    buttons.setSpacing(6)
    detect_btn = QPushButton("Detect Region")
    detect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    detect_btn.setEnabled(enabled and bool(columns))
    detect_btn.clicked.connect(
        lambda _=False: _region_start_detect(ctx, page)
    )
    buttons.addWidget(detect_btn)
    buttons.addStretch()
    layout.addLayout(buttons)

    def store(*_args):
        detect["signal"] = signal_combo.currentText() or None
        selected_cell = cell_value.currentData() or "median_all"
        detect["cell_value"] = selected_cell
        cutoff.setEnabled(enabled and selected_cell == "median_above")
        detect["grid_w"] = int(grid_w.value())
        detect["grid_h"] = int(grid_h.value())
        detect["show_grid"] = bool(show_grid.isChecked())
        lo = float(range_lo.value())
        hi = float(range_hi.value())
        if hi <= lo:
            hi = min(100.0, lo + 0.1)
            range_hi.blockSignals(True)
            range_hi.setValue(hi)
            range_hi.blockSignals(False)
        detect["range_lo"] = lo
        detect["range_hi"] = hi
        detect["cutoff_top"] = float(cutoff.value())
        detect["min_events"] = int(min_events.value())
        detect["smooth"] = float(smooth.value())
        detect["expand"] = int(expand.value())
        detect["fill_holes"] = bool(fill.isChecked())
        detect["fill_max_area"] = int(fill_area.value())
        detect["min_area"] = int(min_area.value())
        detect["tolerance"] = float(tolerance.value())
        selected_mode = mode.currentData() or "otsu"
        detect["threshold_mode"] = selected_mode
        detect["threshold"] = float(threshold.value())
        detect["percentile"] = float(percentile.value())
        threshold.setEnabled(enabled and selected_mode == "manual")
        percentile.setEnabled(enabled and selected_mode == "percentile")
        fill_area.setEnabled(enabled and fill.isChecked())
        _region_mark_dirty(ctx, page)

    def refresh_grid(*_args):
        # Keep the flag current here as well: this slot may run before the
        # shared store() slot, and the redraw decision must not lag behind.
        page._region_detect["show_grid"] = bool(show_grid.isChecked())
        # Turning the grid off must redraw once to remove the drawn lines;
        # after that, parameter edits with the grid hidden need no redraw.
        if page._region_detect.get("show_grid") or page._region_grid_items:
            _region_schedule_render(ctx, page)

    for widget in (grid_w, grid_h, range_lo, range_hi, show_grid):
        for name in ("valueChanged", "currentIndexChanged", "toggled"):
            signal_out = getattr(widget, name, None)
            if signal_out is not None:
                signal_out.connect(refresh_grid)

    for widget in (
        signal_combo, cell_value, grid_w, grid_h, range_lo, range_hi,
        show_grid, cutoff, min_events, smooth, expand, fill, fill_area,
        min_area, tolerance, mode, threshold, percentile,
    ):
        for name in ("valueChanged", "currentIndexChanged", "toggled"):
            signal_out = getattr(widget, name, None)
            if signal_out is not None:
                signal_out.connect(store)
    page._region_detect_btn = detect_btn
    page._region_signal_combo = signal_combo
    if scroll is not None and keep_scroll is not None:
        bar = scroll.verticalScrollBar()

        def restore_scroll(_bar=bar, _pos=keep_scroll):
            try:
                _bar.setValue(min(_pos, _bar.maximum()))
            except RuntimeError:
                pass

        restore_scroll()
        QTimer.singleShot(0, restore_scroll)


def _region_choose_detect_files(ctx, page) -> None:
    names = [
        _region_file_name(ctx, path, page._region_task_id)
        for path in page._region_files
    ]
    by_name = {
        _region_file_name(ctx, path, page._region_task_id): path
        for path in page._region_files
    }
    current = [
        _region_file_name(ctx, path, page._region_task_id)
        for path in page._region_detect_files
    ]
    chosen = _widgets_picker._pick_items_dialog(
        ctx, "Files for detection", names, current, "Filter files…",
    )
    if chosen is None:
        return
    page._region_detect_files = [
        by_name[name] for name in chosen if by_name.get(name)
    ]
    page._region_detect["files"] = list(page._region_detect_files)
    _region_mark_dirty(ctx, page)
    _region_rebuild_detect_panel(ctx, page)


def _region_detect_running(page) -> bool:
    return bool(getattr(page, "_region_detect_state", None))


def _region_detect_status_text(page) -> str:
    return (
        "Detection runs inside the selected gate and each run creates a new "
        "Region."
    )


def _region_set_status(page, text: str) -> None:
    page._region_detect_message = str(text or "")
    label = getattr(page, "_region_detect_status", None)
    if label is not None:
        label.setText(
            page._region_detect_message or _region_detect_status_text(page)
        )


def _region_store_log(page) -> None:
    """Keep the detection log in params (and the unsaved snapshot)."""
    lines = list(getattr(page, "_region_log_lines", []))
    params = getattr(page, "_region_params", None)
    if params is not None:
        params["log"] = lines
    snapshot = getattr(page, "_region_snapshot", None)
    if isinstance(snapshot, dict):
        snapshot["log"] = lines


def _region_log(ctx, page, text: str, timestamp: str | None = None) -> None:
    """Append a timestamped, user-readable line to the Region log."""
    ts = timestamp or datetime.now().strftime("%H:%M:%S.%f")[:-3]
    lines = getattr(page, "_region_log_lines", None)
    if lines is None:
        lines = []
        page._region_log_lines = lines
    for line in str(text or "").splitlines():
        if line.strip():
            lines.append(f"[{ts}] {line}")
    if len(lines) > _REGION_LOG_LIMIT:
        del lines[:-_REGION_LOG_LIMIT]
    _region_store_log(page)
    box = getattr(page, "_region_log", None)
    if box is not None:
        for line in str(text or "").splitlines():
            if line.strip():
                box.appendPlainText(f"[{ts}] {line}")
        bar = box.verticalScrollBar()
        bar.setValue(bar.maximum())


def _region_start_detect(ctx, page) -> None:
    if page._region_locked or _region_detect_running(page):
        return
    detect = page._region_detect
    files = list(page._region_detect_files)
    x_name = page._region_axes.get("x")
    y_name = page._region_axes.get("y")
    signal = detect.get("signal")
    if not files:
        QMessageBox.information(
            ctx.host, "Detect Region",
            "Select at least one file for detection.",
        )
        return
    if not x_name or not y_name:
        QMessageBox.information(
            ctx.host, "Detect Region",
            "Choose the X and Y columns in the Axes panel first.",
        )
        return
    if not signal:
        QMessageBox.information(
            ctx.host, "Detect Region",
            "Choose the signal column first.",
        )
        return
    x_cfg, y_cfg = _region_axis_configs(page)
    job = {
        "ctx": ctx,
        "task_id": page._region_task_id,
        "files": files,
        "x": x_name,
        "y": y_name,
        "x_scale": copy.deepcopy(x_cfg),
        "y_scale": copy.deepcopy(y_cfg),
        "signal": signal,
        "grid_w": int(detect.get("grid_w") or 256),
        "grid_h": int(detect.get("grid_h") or 256),
        "range_lo": float(detect.get("range_lo", 0.1)),
        "range_hi": float(detect.get("range_hi", 99.9)),
        "cell_value": detect.get("cell_value", "median_all"),
        "cutoff_top": float(detect.get("cutoff_top", 5.0)),
        "min_events": int(detect.get("min_events") or 1),
        "smooth": float(detect.get("smooth") or 0.0),
        "expand": int(detect.get("expand") or 0),
        "fill_holes": bool(detect.get("fill_holes", True)),
        "fill_max_area": int(detect.get("fill_max_area") or 0),
        "min_area": int(detect.get("min_area") or 0),
        "tolerance": float(detect.get("tolerance") or 0.0),
        "threshold_mode": detect.get("threshold_mode", "percentile"),
        "percentile": float(detect.get("percentile") or 95.0),
        "threshold": float(detect.get("threshold") or 0.0),
        "gates": copy.deepcopy(page._region_store.get("gates") or []),
        "per_file": copy.deepcopy(page._region_store.get("per_file") or {}),
        "gate_id": page._region_selected_gate_id,
    }
    page._region_detect_token += 1
    token = page._region_detect_token
    page._region_detect_state = {
        "token": token,
        "files": files,
        "results": {},
        "errors": {},
        "total": len(files),
        "done": 0,
    }
    _region_set_status(page, "Detection started; see the log below.")
    _region_log(
        ctx, page,
        f"===== Region detection — {x_name} / {y_name}, signal "
        f"'{signal}', grid {job['grid_w']}×{job['grid_h']}, "
        f"{len(files)} file(s) =====",
    )
    page._region_detect_worker.request(token, job)
    page._region_detect_timer.start()
    # No plot repaint while detection runs: the preview does not change and a
    # repaint of a dense scatter only competes with the worker for the CPU.
    plot_widget = getattr(page, "_region_plot_widget", None)
    if plot_widget is not None:
        plot_widget.setUpdatesEnabled(False)
    _region_rebuild_detect_panel(ctx, page)


def _region_poll_detect(ctx, page) -> None:
    state = getattr(page, "_region_detect_state", None)
    if not state:
        page._region_detect_timer.stop()
        return
    messages = page._region_detect_worker.poll()
    finished = False
    for message in messages:
        if not message:
            continue
        kind = message[0]
        token = message[1] if len(message) > 1 else None
        if token != state["token"]:
            continue
        if kind == "progress":
            stamp = message[5] if len(message) > 5 else None
            _, _token, index, total, _text = message[:5]
            files = state.get("files") or []
            path = files[index] if 0 <= index < len(files) else None
            name = (
                _region_file_name(ctx, path, page._region_task_id)
                if path else "file"
            )
            _region_log(
                ctx, page, f"→ Detecting {name} ({index + 1}/{total})…",
                timestamp=stamp,
            )
        elif kind == "step":
            _, _token, path, stamp, text = message
            name = _region_file_name(
                ctx, path, page._region_task_id
            )
            _region_log(
                ctx, page, f"{name}: {text}", timestamp=stamp
            )
        elif kind == "file":
            _, _token, path, parts, error = message[:5]
            used_threshold = (
                message[5] if len(message) > 5 else None
            )
            stats = message[6] if len(message) > 6 else {}
            state["results"][path] = parts or []
            if error:
                state["errors"][path] = error
            state["done"] += 1
            name = _region_file_name(
                ctx, path, page._region_task_id
            )
            if error:
                _region_log(ctx, page, f"✗ {name}: {error}")
            else:
                detail = f"{len(parts or [])} sub-region(s)"
                if used_threshold is not None:
                    detail += (
                        f", bin threshold {float(used_threshold):.6g}"
                    )
                _region_log(
                    ctx, page, f"✓ {name}: {detail}",
                )
                if stats:
                    _region_log(
                        ctx, page,
                        f"   {name}: {stats.get('cells', 0):,} bins with "
                        f"data, {stats.get('qualifying', 0):,} events used "
                        f"for the bin values; clamped to the edge ring "
                        f"{stats.get('clamped', 0):,} "
                        f"({stats.get('clamped_pct', 0.0):.2f}%), beyond it "
                        f"{stats.get('beyond', 0):,} "
                        f"({stats.get('beyond_pct', 0.0):.2f}%)",
                    )
        elif kind == "done":
            finished = True
    if finished:
        page._region_detect_timer.stop()
        _region_finish_detect(ctx, page)


def _region_finish_detect(ctx, page) -> None:
    state = getattr(page, "_region_detect_state", None)
    page._region_detect_state = None
    plot_widget = getattr(page, "_region_plot_widget", None)
    if plot_widget is not None:
        plot_widget.setUpdatesEnabled(True)
        plot_widget.update()
    if not state:
        _region_rebuild_detect_panel(ctx, page)
        return
    results = state.get("results") or {}
    errors = state.get("errors") or {}
    if not results or (
        errors and not any(bool(value) for value in results.values())
    ):
        detail = "; ".join(
            f"{_region_file_name(ctx, path, page._region_task_id)}: {message}"
            for path, message in list(errors.items())[:3]
        )
        _region_log(
            ctx, page,
            "Detection failed." + (f" {detail}" if detail else ""),
        )
        _region_set_status(
            page,
            "Detection failed." + (f"\n{detail}" if detail else ""),
        )
        _region_rebuild_detect_panel(ctx, page)
        return
    store = page._region_store
    index = len(store.get("regions") or [])
    region = {
        "id": uuid4().hex,
        "name": _region_free_region_name(
            ctx, page, _region_next_name(store)
        ),
        "visible": True,
        "style": _region_default_style(index),
        "samples": {},
    }
    total_polygons = 0
    for path in state.get("files") or []:
        parts = results.get(path) or []
        sub_regions = []
        for number, part in enumerate(parts, start=1):
            inside = part.get("in") or []
            if not inside:
                continue
            sub_regions.append({
                "id": uuid4().hex,
                "name": f"Sub-region {number}",
                "visible": True,
                "kind": "region",
                "in": inside,
                "out": list(part.get("out") or []),
            })
        total_polygons += len(sub_regions)
        region["samples"][str(path)] = {
            "visible": True,
            "sub_regions": sub_regions,
        }
    store.setdefault("regions", []).append(region)
    expansion = _region_tree_state(page)
    expansion[_region_tree_state_key("region", region["id"])] = True
    for path in region.get("samples") or {}:
        expansion[_region_tree_state_key(
            "sample", region["id"], path
        )] = True
    page._region_selected_region_id = region["id"]
    page._region_selected_sample = None
    page._region_selected_sub_id = None
    summary = (
        f"Created {region['name']} with {total_polygons} sub-region(s)."
        + (
            f" {len(errors)} file(s) could not be processed."
            if errors else ""
        )
    )
    _region_set_status(page, summary)
    _region_log(ctx, page, summary)
    _region_rebuild_region_tree(ctx, page)
    _region_style_panel_from_selection(ctx, page)
    _region_mark_dirty(ctx, page)
    _region_render_overlays(ctx, page)
    _region_rebuild_detect_panel(ctx, page)


class _RegionChannelWorker:
    """Background conversion of table Regions to 0/1 output columns."""

    def __init__(self) -> None:
        self._jobs = queue.Queue()
        self._results = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, token, ctx, task_id, region_id, region, name, jobs) -> None:
        self._jobs.put((
            token, ctx, task_id, region_id, region, str(name), list(jobs)
        ))

    def poll(self):
        out = []
        while True:
            try:
                out.append(self._results.get_nowait())
            except queue.Empty:
                break
        return out

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        from smage.data import columns as _columns

        while not self._stop.is_set():
            try:
                (token, ctx, task_id, region_id, region, name,
                 jobs) = self._jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                # Check the channel name against every file's columns here,
                # not on the UI thread: with hundreds of files the scan took
                # long enough to freeze the window when Convert was pressed.
                conflict = ""
                for job in jobs:
                    if self._stop.is_set():
                        return
                    path = str(job.get("path"))
                    try:
                        if name in _columns._columns_for(
                            ctx, path, task_id
                        ):
                            conflict = path
                            break
                    except Exception:  # noqa: BLE001
                        continue
                if conflict:
                    self._results.put(("conflict", token, name, conflict))
                    self._results.put(("done", token))
                    continue
                for job in jobs:
                    if self._stop.is_set():
                        return
                    started = time.perf_counter()
                    path = str(job.get("path"))
                    try:
                        record = self._convert_file(
                            ctx, task_id, job, region
                        )
                        self._results.put((
                            "file", token, path, record, None,
                            time.perf_counter() - started,
                        ))
                    except Exception as exc:  # noqa: BLE001
                        self._results.put((
                            "file", token, path, None, str(exc),
                            time.perf_counter() - started,
                        ))
                self._results.put(("done", token))
            except Exception:  # noqa: BLE001
                self._results.put(("done", token))

    @staticmethod
    def _convert_file(ctx, task_id, job, region):
        import pandas as pd

        from smage.core.region_detection import region_parts_mask
        from smage.data import columns as _columns
        from smage.data import files as _data_files
        from smage.data import regions as _regions

        path = str(job.get("path"))
        x_name = job.get("x")
        y_name = job.get("y")
        column = str(job.get("column") or "")
        values = _columns._column_data(
            ctx, task_id, path, [x_name, y_name]
        )
        if x_name not in values or y_name not in values:
            raise RuntimeError(
                f"columns '{x_name}' / '{y_name}' are not available"
            )
        x = np.asarray(values[x_name], dtype="float64")
        y = np.asarray(values[y_name], dtype="float64")
        parts = _regions._region_parts(region, path)
        inside = region_parts_mask(list(parts or []), x, y)
        column_values = inside.astype("int8")
        stem = Path(path).stem
        rel = _data_files._module_rel(
            ctx, task_id, f"{stem}_regions.parquet"
        )
        abs_path = ctx.project.path / rel
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        frame = None
        if abs_path.is_file():
            try:
                frame = pd.read_parquet(abs_path)
            except Exception:  # noqa: BLE001
                frame = None
        if frame is None or len(frame) != len(column_values):
            frame = pd.DataFrame({column: column_values})
        else:
            frame[column] = column_values
        frame.to_parquet(abs_path, index=False)
        return {
            "rel": rel,
            "column": column,
            "columns": [str(name) for name in frame.columns],
            "region_signature": (
                _regions._region_geometry_signature(region, path)
            ),
            "rows": int(len(column_values)),
            "inside": int(np.count_nonzero(inside)),
        }


_RT_SAMPLE_ROWS = 200_000
_RT_DETECT_MAX_ROWS = 10_000_000


def _rt_seed(path) -> int:
    import hashlib

    return int.from_bytes(
        hashlib.sha1(str(path).encode("utf-8")).digest()[:8], "big"
    )


def _rt_sample_indices(n: int, count: int, seed: int):
    """Deterministic stratified row indices (one per equal block), or None.

    None means "read the whole file": the request covers every row.
    """
    n = int(n or 0)
    count = int(count or 0)
    if n <= 0 or count <= 0 or count >= n:
        return None
    rng = np.random.default_rng(seed)
    block = n / float(count)
    positions = np.floor(
        np.arange(count, dtype="float64") * block
        + rng.random(count) * block
    ).astype(np.int64)
    return np.clip(positions, 0, n - 1)


def _rt_percentile_range(values, lo_pct: float, hi_pct: float):
    """(lo, hi) of the finite values at the given percentiles, or None."""
    finite = np.asarray(values, dtype="float64")
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return None
    lo, hi = np.percentile(finite, [lo_pct, hi_pct])
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        center = float(np.median(finite))
        half = max(0.5, abs(center) * 0.01)
        lo, hi = center - half, center + half
    return float(lo), float(hi)


def _rt_grid_geometry(ctx, task_id, path, x_name, y_name, x_cfg, y_cfg,
                      range_lo, range_hi, width, height):
    """The detection grid of one file, from the same sample the detector uses.

    Returns a dict with the percentile range, the bin size and the bin
    counts (including the one-bin ring), or None when the columns cannot be
    read.
    """
    from smage.core.scale_math import _apply_scale_transform
    from smage.data import columns as _columns

    n = int(ctx._data_row_count(path) or 0)
    if n <= 0:
        return None
    sample_idx = _rt_sample_indices(n, _RT_SAMPLE_ROWS, _rt_seed(path))
    values = _columns._column_data(
        ctx, task_id, path, [x_name, y_name], sample_indices=sample_idx
    )
    if x_name not in values or y_name not in values:
        return None
    sx = _apply_scale_transform(
        np.asarray(values[x_name], dtype="float64"), x_cfg
    )
    sy = _apply_scale_transform(
        np.asarray(values[y_name], dtype="float64"), y_cfg
    )
    x_range = _rt_percentile_range(sx, range_lo, range_hi)
    y_range = _rt_percentile_range(sy, range_lo, range_hi)
    if x_range is None or y_range is None:
        return None
    return {
        "x_lo": x_range[0],
        "x_hi": x_range[1],
        "y_lo": y_range[0],
        "y_hi": y_range[1],
        "cell_w": (x_range[1] - x_range[0]) / width,
        "cell_h": (y_range[1] - y_range[0]) / height,
        "width": int(width),
        "height": int(height),
    }


def _region_schedule_render(ctx, page) -> None:
    """Debounced scatter redraw (used while the grid overlay follows inputs)."""
    timer = getattr(page, "_region_grid_timer", None)
    if timer is None:
        timer = QTimer(page)
        timer.setSingleShot(True)
        timer.setInterval(150)
        timer.timeout.connect(lambda: _region_render_image(ctx, page))
        page._region_grid_timer = timer
    timer.start()


def _region_render_grid(ctx, page) -> None:
    """Draw the detection grid (W×H bins plus the one-bin ring)."""
    detect = page._region_detect
    if not detect.get("show_grid"):
        return
    path = page._region_preview.get("file")
    x_name = page._region_axes.get("x")
    y_name = page._region_axes.get("y")
    if not path or not x_name or not y_name:
        return
    try:
        width = int(max(16, min(4096, int(detect.get("grid_w") or 256))))
        height = int(max(16, min(4096, int(detect.get("grid_h") or 256))))
        range_lo = float(detect.get("range_lo", 0.1))
        range_hi = float(detect.get("range_hi", 99.9))
    except (TypeError, ValueError):
        return
    x_cfg, y_cfg = _region_axis_configs(page)
    key = (
        str(path), str(x_name), str(y_name),
        round(range_lo, 4), round(range_hi, 4), width, height,
    )
    cache = getattr(page, "_region_grid_cache", None)
    if cache is None:
        cache = {}
        page._region_grid_cache = cache
    geometry = cache.get(key)
    if geometry is None:
        try:
            geometry = _rt_grid_geometry(
                ctx, page._region_task_id, path, x_name, y_name,
                x_cfg, y_cfg, range_lo, range_hi, width, height,
            )
        except Exception:  # noqa: BLE001 - the grid is a preview aid
            geometry = None
        if len(cache) > 8:
            cache.clear()
        cache[key] = geometry
    if geometry is None:
        return
    ex0 = geometry["x_lo"] - geometry["cell_w"]
    ey0 = geometry["y_lo"] - geometry["cell_h"]
    cols = geometry["width"] + 2
    rows = geometry["height"] + 2
    xs = [
        _region_forward_point(page, ex0 + i * geometry["cell_w"], 0.0)[0]
        for i in range(cols + 1)
    ]
    ys = [
        _region_forward_point(page, 0.0, ey0 + j * geometry["cell_h"])[1]
        for j in range(rows + 1)
    ]
    path_item = QPainterPath()
    for x_plot in xs:
        path_item.moveTo(x_plot, ys[0])
        path_item.lineTo(x_plot, ys[-1])
    for y_plot in ys:
        path_item.moveTo(xs[0], y_plot)
        path_item.lineTo(xs[-1], y_plot)
    item = QGraphicsPathItem(path_item)
    pen = QPen(QColor(110, 122, 145, 120))
    pen.setCosmetic(True)
    pen.setWidthF(1.0)
    item.setPen(pen)
    item.setBrush(Qt.BrushStyle.NoBrush)
    item.setZValue(0)  # behind the points and the Region overlays
    item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
    page._region_viewbox.addItem(item, ignoreBounds=True)
    page._region_grid_items.append(item)


def _rt_parts_to_data(parts, ex0, cw, x_cfg, ey0, ch, y_cfg):
    """Grid-bin contours -> polygons in data coordinates.

    Bin index g has its centre at ``ex0 + (g + 0.5) * cell``; the axis
    inverse transform turns that display-space position back into the data
    value the region is stored in.
    """
    def convert(ring):
        if not ring:
            return []
        # One vectorised conversion per ring: the per-vertex version spent
        # hundreds of milliseconds in Python for a detection with many
        # contours and blocked the window while it ran.
        arr = np.asarray(ring, dtype="float64")
        dx = ex0 + (arr[:, 0] + 0.5) * cw
        dy = ey0 + (arr[:, 1] + 0.5) * ch
        xs = np.asarray(_region_inverse_array(dx, x_cfg), dtype="float64")
        ys = np.asarray(_region_inverse_array(dy, y_cfg), dtype="float64")
        return np.column_stack([xs, ys]).tolist()

    out = []
    for part in parts or ():
        inside = [convert(ring) for ring in part.get("in") or []]
        outside = [convert(ring) for ring in part.get("out") or []]
        if not inside:
            continue
        out.append({"kind": "region", "in": inside, "out": outside})
    return out


class _RegionDetectWorker:
    """Background Signal Expansion detection for Region (table)."""

    def __init__(self) -> None:
        self._jobs = queue.Queue()
        self._results = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, token, job) -> None:
        self._jobs.put((token, job))

    def poll(self):
        out = []
        while True:
            try:
                out.append(self._results.get_nowait())
            except queue.Empty:
                break
        return out

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                token, job = self._jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            files = list(job.get("files") or [])
            total = len(files)
            try:
                for index, path in enumerate(files):
                    if self._stop.is_set():
                        return
                    name = Path(str(path)).name
                    self._results.put((
                        "progress", token, index, total,
                        f"Detecting {name} ({index + 1}/{total})…",
                        datetime.now().strftime("%H:%M:%S.%f")[:-3],
                    ))

                    def report(step, seconds, detail="", _path=path):
                        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                        text = str(step)
                        if detail:
                            text += f" ({detail})"
                        if seconds is not None:
                            text += f" — {float(seconds):.3f} s"
                        self._results.put((
                            "step", token, str(_path), stamp, text,
                        ))

                    started_file = time.perf_counter()
                    used_threshold = None
                    stats = {}
                    try:
                        parts, error, used_threshold, stats = (
                            self._detect_file(job, path, report)
                        )
                    except Exception as exc:  # noqa: BLE001
                        parts, error = [], str(exc)
                    report("total", time.perf_counter() - started_file)
                    self._results.put((
                        "file", token, str(path), parts, error,
                        used_threshold, stats,
                    ))
                self._results.put(("done", token))
            except Exception as exc:  # noqa: BLE001
                self._results.put((
                    "progress", token, 0, max(1, total),
                    f"Detection failed: {exc}",
                ))
                self._results.put(("done", token))

    @staticmethod
    def _detect_file(job, path, report):
        from smage.core.scale_math import _apply_scale_transform
        from smage.data import columns as _columns

        ctx = job["ctx"]
        task_id = job["task_id"]
        x_name = job["x"]
        y_name = job["y"]
        signal = job["signal"]
        x_cfg = job.get("x_scale") or {"method": "linear"}
        y_cfg = job.get("y_scale") or {"method": "linear"}
        started = time.perf_counter()
        n = int(ctx._data_row_count(path) or 0)
        if n <= 0:
            return [], "the file has no rows", None, {}
        seed = _rt_seed(path)
        sample_idx = _rt_sample_indices(n, _RT_SAMPLE_ROWS, seed)
        try:
            sample = _columns._column_data(
                ctx, task_id, path, [x_name, y_name, signal],
                sample_indices=sample_idx,
            )
        except Exception as exc:  # noqa: BLE001
            return [], f"could not read the columns: {exc}", None, {}
        missing = [
            name for name in (x_name, y_name, signal)
            if name not in sample
        ]
        if missing:
            return [], f"column(s) not available: {', '.join(missing)}", None, {}
        sx = _apply_scale_transform(
            np.asarray(sample[x_name], dtype="float64"), x_cfg
        )
        sy = _apply_scale_transform(
            np.asarray(sample[y_name], dtype="float64"), y_cfg
        )
        range_lo = float(job.get("range_lo", 0.1))
        range_hi = float(job.get("range_hi", 99.9))
        x_range = _rt_percentile_range(sx, range_lo, range_hi)
        y_range = _rt_percentile_range(sy, range_lo, range_hi)
        if x_range is None or y_range is None:
            return [], "the X/Y columns have no finite values", None, {}
        x_lo, x_hi = x_range
        y_lo, y_hi = y_range
        sv = np.asarray(sample[signal], dtype="float64")
        finite_signal = sv[np.isfinite(sv)]
        cell_mode = str(job.get("cell_value") or "median_all")
        cut_top = float(job.get("cutoff_top", 5.0))
        if (
            cell_mode == "median_above"
            and finite_signal.size and 0.0 < cut_top < 100.0
        ):
            cut = float(np.percentile(finite_signal, 100.0 - cut_top))
            cut_text = f"signal cut-off {cut:.6g}"
        else:
            # Every finite signal value takes part in the bin median.
            cut = -float("inf")
            cut_text = "no signal cut-off"
        report(
            "sample", time.perf_counter() - started,
            f"{finite_signal.size:,} events (sampled); X "
            f"{x_lo:.6g}…{x_hi:.6g}, Y {y_lo:.6g}…{y_hi:.6g}, "
            f"{cut_text}",
        )

        started = time.perf_counter()
        if n > _RT_DETECT_MAX_ROWS:
            full_idx = _rt_sample_indices(
                n, _RT_DETECT_MAX_ROWS, seed ^ 0x5DEECE66D
            )
            values = _columns._column_data(
                ctx, task_id, path, [x_name, y_name, signal],
                sample_indices=full_idx,
            )
            read_note = (
                f"{len(values.get(x_name, [])):,} of {n:,} events "
                "(sampled for memory)"
            )
        else:
            values = _columns._column_data(
                ctx, task_id, path, [x_name, y_name, signal]
            )
            read_note = f"{n:,} events"
        missing = [
            name for name in (x_name, y_name, signal)
            if name not in values
        ]
        if missing:
            return [], f"column(s) not available: {', '.join(missing)}", None, {}
        fx = _apply_scale_transform(
            np.asarray(values[x_name], dtype="float64"), x_cfg
        )
        fy = _apply_scale_transform(
            np.asarray(values[y_name], dtype="float64"), y_cfg
        )
        fv = np.asarray(values[signal], dtype="float64")
        report("read data", time.perf_counter() - started, read_note)

        started = time.perf_counter()
        width = int(max(16, min(4096, int(job.get("grid_w") or 256))))
        height = int(max(16, min(4096, int(job.get("grid_h") or 256))))
        cell_w = (x_hi - x_lo) / width
        cell_h = (y_hi - y_lo) / height
        ex0 = x_lo - cell_w          # outer edge of the one-cell ring
        ey0 = y_lo - cell_h
        ok = np.isfinite(fx) & np.isfinite(fy) & np.isfinite(fv)
        with np.errstate(invalid="ignore", divide="ignore"):
            gx = np.floor((fx - ex0) / cell_w)
            gy = np.floor((fy - ey0) / cell_h)
        bad = ~np.isfinite(gx) | ~np.isfinite(gy)
        gx = np.clip(np.nan_to_num(gx, nan=0.0), 0, width + 1).astype(
            np.int64
        )
        gy = np.clip(np.nan_to_num(gy, nan=0.0), 0, height + 1).astype(
            np.int64
        )
        ok &= ~bad
        qualifying = ok & (fv > cut)
        cells = gy * (width + 2) + gx
        total_cells = (width + 2) * (height + 2)
        counts = np.bincount(cells[qualifying], minlength=total_cells)
        cell_values = np.full(total_cells, np.nan, dtype="float64")
        if bool(qualifying.any()):
            import pandas as pd

            frame = pd.DataFrame({
                "c": cells[qualifying],
                "v": fv[qualifying],
            })
            medians = frame.groupby("c", sort=False)["v"].median()
            cell_values[medians.index.to_numpy()] = medians.to_numpy()
        counts = counts.reshape(height + 2, width + 2)
        cell_values = cell_values.reshape(height + 2, width + 2)
        min_events = max(1, int(job.get("min_events") or 1))
        if min_events > 1:
            cell_values[counts < min_events] = np.nan
        outside = ok & (
            (fx < x_lo) | (fx > x_hi) | (fy < y_lo) | (fy > y_hi)
        )
        beyond = ok & (
            (fx < ex0) | (fx > x_hi + cell_w)
            | (fy < ey0) | (fy > y_hi + cell_h)
        )
        occupied = int(np.count_nonzero(np.isfinite(cell_values)))
        report(
            "grid", time.perf_counter() - started,
            f"{width}×{height} bins (+ ring), {occupied:,} with data, "
            f"{int(np.count_nonzero(qualifying)):,} events above the cut-off",
        )

        started = time.perf_counter()
        gate_mask = None
        gates = job.get("gates") or []
        gate_id = job.get("gate_id")
        if gates and gate_id:
            from smage.core.gates import (
                _compute_gate_filter_mask,
                _resolve_gates_for_file,
            )

            resolved = _resolve_gates_for_file(
                gates, job.get("per_file") or {}, str(path)
            )
            display_x = ex0 + (np.arange(width + 2) + 0.5) * cell_w
            display_y = ey0 + (np.arange(height + 2) + 0.5) * cell_h
            data_x = _region_inverse_array(display_x, x_cfg)
            data_y = _region_inverse_array(display_y, y_cfg)
            grid_x, grid_y = np.meshgrid(data_x, data_y)
            image_gates = [{**gate, "x": "x", "y": "y"} for gate in resolved]
            try:
                mask = _compute_gate_filter_mask(
                    image_gates, gate_id, str(path), {},
                    existing={"x", "y"},
                    extra={
                        "x": grid_x.ravel(), "y": grid_y.ravel(),
                    },
                )
                if mask is not None:
                    gate_mask = np.asarray(mask, dtype=bool).reshape(
                        height + 2, width + 2
                    )
            except Exception:  # noqa: BLE001 - detection continues unclipped
                gate_mask = None
        report(
            "detection gate", time.perf_counter() - started,
            "none" if gate_mask is None else "clipped",
        )

        mode = job.get("threshold_mode") or "otsu"
        threshold = (
            float(job.get("threshold") or 0.0)
            if mode == "manual" else None
        )
        percentile = (
            float(job.get("percentile") or 0.0)
            if mode == "percentile" else None
        )
        parts, used_threshold, _mask = signal_expansion(
            cell_values, gate_mask,
            threshold=threshold,
            percentile=percentile,
            smooth=float(job.get("smooth") or 0.0),
            expand=int(job.get("expand") or 0),
            fill_holes=bool(job.get("fill_holes", True)),
            fill_max_area=int(job.get("fill_max_area") or 0),
            min_area=int(job.get("min_area") or 0),
            tolerance=float(job.get("tolerance") or 0.0),
            x_origin=0.0,
            y_origin=0.0,
            progress=report,
            weights=counts.astype("float64"),
        )
        parts_data = _rt_parts_to_data(
            parts, ex0, cell_w, x_cfg, ey0, cell_h, y_cfg
        )
        total_ok = max(1, int(np.count_nonzero(ok)))
        stats = {
            "cells": occupied,
            "qualifying": int(np.count_nonzero(qualifying)),
            "clamped": int(np.count_nonzero(outside)),
            "clamped_pct": 100.0 * float(np.count_nonzero(outside)) / total_ok,
            "beyond": int(np.count_nonzero(beyond)),
            "beyond_pct": 100.0 * float(np.count_nonzero(beyond)) / total_ok,
        }
        return parts_data, None, float(used_threshold), stats


def _region_save_now(ctx, page) -> None:
    if page._region_locked:
        return
    store = page._region_store
    store["files"] = list(page._region_files)
    _data_regions._region_store_save(ctx, page._region_task_def, store)
    params = page._region_task_def.setdefault("params", {})
    params["files"] = list(page._region_files)
    params["axes"] = copy.deepcopy(page._region_axes)
    params["detect"] = copy.deepcopy(page._region_detect)
    params["detect"]["files"] = list(page._region_detect_files)
    _region_capture_tree_state(page)
    params["preview_channel"] = page._region_preview.get("channel")
    params["preview_min"] = page._region_preview.get("channel_min")
    params["preview_max"] = page._region_preview.get("channel_max")
    _region_sync_preview_params(ctx, page)
    _region_refresh_outputs(ctx, page)
    if ctx.project is not None:
        ctx.project.save()
    # The companion parquets are shared by every Region of a file, so an
    # orphaned record removes only its own column, never the whole file.
    _region_drop_output_columns(ctx, page._region_channel_orphans)
    page._region_channel_orphans = []
    page._region_snapshot = copy.deepcopy(params)
    page._region_store_snapshot = copy.deepcopy(store)
    page._region_dirty = False
    _region_update_save_btn(page)
    ctx.statusBar().showMessage("Region saved")
    ctx._module_saved(page)


def _region_close(ctx, page) -> None:
    if page._region_dirty:
        reply = QMessageBox.question(
            ctx.host, "Close Region",
            "There are unsaved changes.\nClose without saving? Unsaved "
            "changes will be lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        page._region_task_def["params"] = page._region_snapshot
        page._region_store = page._region_store_snapshot
    _region_cleanup(ctx, page)
    ctx._close_module_page(page)


def _region_cleanup(ctx, page) -> None:
    for name in (
        "_region_detect_timer", "_region_channel_timer",
        "_region_grid_timer",
    ):
        timer = getattr(page, name, None)
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
    timer = getattr(page, "_region_img_timer", None)
    if timer is not None:
        try:
            timer.stop()
        except RuntimeError:
            pass
    for name in ("_region_detect_worker", "_region_channel_worker"):
        worker = getattr(page, name, None)
        if worker is not None:
            worker.stop()


def _region_refresh(ctx, page) -> None:
    records = _region_image_records(ctx, page._region_task_id)
    available = {rec.get("parquet") for rec in records}
    changed = False
    new_files = [
        path for path in page._region_files if path in available
    ]
    if new_files != page._region_files:
        page._region_files = new_files
        changed = True
    page._region_store["files"] = list(page._region_files)
    for region in page._region_store.get("regions") or []:
        samples = region.get("samples") or {}
        keep = {path: value for path, value in samples.items() if path in available}
        if keep != samples:
            region["samples"] = keep
            changed = True
    page._region_detect_files = [
        path for path in page._region_detect_files
        if path in page._region_files
    ] or list(page._region_files)
    page._region_detect["files"] = list(page._region_detect_files)
    if page._region_preview.get("file") not in page._region_files:
        page._region_preview["file"] = (
            page._region_files[0] if page._region_files else None
        )
        changed = True
    if changed:
        page._region_params["files"] = list(page._region_files)
        _region_mark_dirty(ctx, page)
    _region_rebuild_files(ctx, page)
    _region_rebuild_gate_tree(ctx, page)
    _region_rebuild_region_tree(ctx, page)
    _region_rebuild_settings(ctx, page)
    _region_rebuild_detect_panel(ctx, page)
    _region_switch_file(ctx, page, page._region_preview.get("file"))
