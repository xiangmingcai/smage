"""Overlay-scatter settings shared by Figure and Region (table).

An overlay plot paints points layer over layer: each layer is a gate from an
upstream Gating module, and a point inside several layers takes the topmost
visible layer's colour.  The widgets live here so both modules show exactly
the same controls and keep the same behaviour.
"""
from __future__ import annotations

from collections import Counter

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from smage.core.settings import TOOLTIP_QSS
from smage.data import files as _data_files
from smage.data import stores as _data_stores
from smage.widgets import picker as _widgets_picker
from smage.widgets.controls import _LogStepSpinBox
from smage.widgets.plot.renderer import _point_size_px

OVERLAY_LAYER_COLORS = [
    (31, 119, 180),   # blue
    (214, 39, 40),    # red
    (44, 160, 44),    # green
    (255, 127, 14),   # orange
    (148, 103, 189),  # purple
    (23, 190, 207),   # cyan
    (227, 119, 194),  # pink
    (188, 189, 34),   # olive
    (140, 86, 75),    # brown
    (127, 127, 127),  # grey
]
OVERLAY_OTHER_COLOR = (200, 200, 200)


class _OverlayLayerTable(QTableWidget):
    """Overlay-scatter layer table whose rows can be dragged into order.

    Qt's built-in internal move rebuilds the cells and drops their widgets, so
    the drag is handled here with plain mouse events: pressing a row and
    dragging it onto another row emits ``rowMoved(source, target)`` and the
    owner rebuilds the table from its own model.
    """

    rowMoved = Signal(int, int)

    def __init__(self, rows: int = 0, columns: int = 3, parent=None) -> None:
        super().__init__(rows, columns, parent)
        self.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._drag_row = None
        self._drag_start = None
        self._dragging = False

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            index = self.indexAt(event.position().toPoint())
            self._drag_row = index.row() if index.isValid() else None
            self._drag_start = event.position().toPoint()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._drag_row is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            moved = (
                event.position().toPoint() - self._drag_start
            ).manhattanLength()
            if self._dragging or moved >= QApplication.startDragDistance():
                self._dragging = True
                self.setCursor(Qt.CursorShape.SizeVerCursor)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and self._drag_row is not None:
            source = self._drag_row
            self.unsetCursor()
            self._drag_row = None
            self._dragging = False
            target = self.indexAt(event.position().toPoint()).row()
            if target < 0:
                target = self.rowCount()
            if target > source:
                target -= 1
            if 0 <= target != source:
                self.rowMoved.emit(source, target)
            event.accept()
            return
        self._drag_row = None
        self._dragging = False
        super().mouseReleaseEvent(event)


def _overlay_gate_options(ctx, task_id, file_path) -> list:
    """Gates of one file, one entry per upstream gate."""
    if not file_path:
        return []
    options = []
    for task in _data_files._task_chain(ctx, task_id):
        if task.get("id") == task_id:
            continue
        if task.get("type") != "gating":
            continue
        for gate in _data_stores._gating_gates_for(ctx, task, file_path):
            options.append({
                "task_id": task.get("id"),
                "gate_id": gate.get("id"),
                "name": str(gate.get("name") or gate.get("id")),
                "module": str(task.get("name") or "Gating"),
            })
    counts = Counter(opt["name"] for opt in options)
    for opt in options:
        label = opt["name"]
        if counts[opt["name"]] > 1:
            # Same gate name in several gating modules: disambiguate in
            # the picker only; the layer table keeps the plain name.
            label = f"{label} ({opt['module']})"
        opt["label"] = label
    return options


def _overlay_filter_options(ctx, task_id) -> list:
    """[(display_name, {"task_id":.., "gate_id":..}), ...] upstream gates."""
    options = []
    for task in _data_files._task_chain(ctx, task_id):
        if task.get("id") == task_id:
            continue
        if task.get("type") != "gating":
            continue
        module_name = task.get("name", "Gating")
        for gate in _data_stores._gating_gates_for(ctx, task):
            options.append((
                f"{module_name} → {gate.get('name', gate.get('id'))}",
                {"task_id": task.get("id"), "gate_id": gate.get("id")},
            ))
    return options


def _overlay_pick(ctx, task_id, plot_dict, on_change, on_rebuild) -> None:
    """Choose the layers of an overlay scatter (gates, in order)."""
    options = _overlay_gate_options(ctx, task_id, plot_dict.get("file"))
    if not options:
        QMessageBox.information(
            ctx.host, "Select gates",
            "This data file has no gates from an upstream Gating module.",
        )
        return
    layers = plot_dict.setdefault("layers", [])
    existing = {
        (layer.get("task_id"), layer.get("gate_id")): layer
        for layer in layers
    }
    current = [
        opt["label"] for opt in options
        if (opt["task_id"], opt["gate_id"]) in existing
    ]
    # The picker only chooses which gates are layers (its list keeps the
    # gating order); the layer order is controlled by dragging the table.
    chosen = _widgets_picker._pick_items_dialog(ctx,
        "Select gates", [opt["label"] for opt in options], current,
        "Filter gates...",
    )
    if chosen is None:
        return
    chosen_set = set(chosen)
    by_key = {(opt["task_id"], opt["gate_id"]): opt for opt in options}
    # Keep the current table order for layers that stay selected.
    new_layers = []
    for layer in layers:
        key = (layer.get("task_id"), layer.get("gate_id"))
        opt = by_key.get(key)
        if opt is None or opt["label"] not in chosen_set:
            continue
        kept = dict(layer)
        kept["name"] = opt["name"]
        new_layers.append(kept)
    # Append newly selected gates in the picker's fixed order.
    for opt in options:
        key = (opt["task_id"], opt["gate_id"])
        if key in existing or opt["label"] not in chosen_set:
            continue
        new_layers.append({
            "task_id": opt["task_id"],
            "gate_id": opt["gate_id"],
            "name": opt["name"],
            "color": OVERLAY_LAYER_COLORS[
                len(new_layers) % len(OVERLAY_LAYER_COLORS)
            ],
            "visible": True,
        })
    plot_dict["layers"] = new_layers
    if on_rebuild is not None:
        on_rebuild()
    on_change()


def _overlay_settings(ctx, layout, plot_dict, enabled, task_id,
                      on_change, on_rebuild) -> None:
    """Layers table (gate, visibility, colour) and point size."""
    hint = QLabel(
        "Each layer is a gate. Points are painted layer over layer: when "
        "several gates contain a point, the topmost layer's colour wins. "
        "Gates may overlap."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet("color: #8a94a6; font-size: 8pt;")
    layout.addWidget(hint)

    layout.addWidget(QLabel("Layers"))
    pick_btn = QPushButton("Select gates…")
    pick_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    pick_btn.setEnabled(enabled)
    pick_btn.clicked.connect(
        lambda _=False: _overlay_pick(
            ctx, task_id, plot_dict, on_change, on_rebuild
        )
    )
    layout.addWidget(pick_btn)

    layers = plot_dict.setdefault("layers", [])
    table = _OverlayLayerTable(len(layers), 3)
    table.setHorizontalHeaderLabels(["Show", "Layer", "Color"])
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(26)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setStyleSheet(
        "QTableWidget { background: #ffffff; border: 1px solid #d0d7e2; "
        "color: #2c3a48; }"
        "QTableWidget::item:selected { background: #e1ecf9; "
        "color: #1a4a76; }"
        "QTableWidget::item:hover { background: #f0f7fe; }"
        "QHeaderView::section { background: #f5f8fb; color: #2c3a48; "
        "border: none; padding: 2px 4px; }"
        + TOOLTIP_QSS
    )
    table.setMinimumHeight(110)
    table.setMaximumHeight(220)
    table.setEnabled(enabled)
    layout.addWidget(table)

    hint_row = QLabel("Drag a row to change the layer order")
    hint_row.setStyleSheet("color: #8a94a6; font-size: 8pt;")
    layout.addWidget(hint_row)

    # Current gate names (a gate may have been renamed upstream).
    names = {}
    for opt in _overlay_gate_options(ctx, task_id, plot_dict.get("file")):
        names[(opt["task_id"], opt["gate_id"])] = opt["name"]

    syncing = {"value": False}

    def on_check(item):
        if syncing["value"]:
            return
        row = item.row()
        if item.column() != 0 or not (0 <= row < len(layers)):
            return
        layers[row]["visible"] = (
            item.checkState() == Qt.CheckState.Checked
        )
        on_change()

    for row, layer in enumerate(layers):
        key = (layer.get("task_id"), layer.get("gate_id"))
        show_item = QTableWidgetItem("")
        show_item.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
            | Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled
        )
        show_item.setCheckState(
            Qt.CheckState.Checked if layer.get("visible", True)
            else Qt.CheckState.Unchecked
        )
        table.setItem(row, 0, show_item)
        name_item = QTableWidgetItem(
            names.get(key) or str(layer.get("name") or layer.get("gate_id"))
        )
        name_item.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsDragEnabled
            | Qt.ItemFlag.ItemIsDropEnabled
        )
        table.setItem(row, 1, name_item)
        color = layer.get("color") or OVERLAY_LAYER_COLORS[
            row % len(OVERLAY_LAYER_COLORS)
        ]
        color_btn = QPushButton()
        color_btn.setFixedSize(32, 20)
        color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        color_btn.setEnabled(enabled)
        color_btn.setStyleSheet(
            f"background-color: rgb({color[0]},{color[1]},{color[2]}); "
            "border: 1px solid #555;"
        )

        def on_color(_=False, r=row, btn=color_btn):
            if not (0 <= r < len(layers)):
                return
            current = layers[r].get("color") or OVERLAY_LAYER_COLORS[
                r % len(OVERLAY_LAYER_COLORS)
            ]
            chosen = QColorDialog.getColor(
                QColor(current[0], current[1], current[2]),
                ctx.host, "Choose layer color",
            )
            if not chosen.isValid():
                return
            layers[r]["color"] = (
                chosen.red(), chosen.green(), chosen.blue()
            )
            btn.setStyleSheet(
                f"background-color: rgb({chosen.red()},"
                f"{chosen.green()},{chosen.blue()}); "
                "border: 1px solid #555;"
            )
            on_change()

        color_btn.clicked.connect(on_color)
        table.setCellWidget(row, 2, color_btn)

    table.itemChanged.connect(on_check)

    def on_move(source, target):
        if not (0 <= source < len(layers)):
            return
        layer = layers.pop(source)
        target = max(0, min(int(target), len(layers)))
        layers.insert(target, layer)
        if on_rebuild is not None:
            QTimer.singleShot(0, on_rebuild)
        on_change()

    table.rowMoved.connect(on_move)

    if not layers:
        empty = QLabel("No layers yet — use Select gates… to add some.")
        empty.setStyleSheet("color: #8a94a6;")
        layout.addWidget(empty)

    _point_size_settings(ctx, layout, plot_dict, enabled, on_change)


def _point_size_settings(ctx, layout, plot_dict, enabled, on_change) -> None:
    """Point-size row shared by scatter and overlay-scatter settings."""
    def on_point_size(v):
        plot_dict["point_size"] = _point_size_px(v)
        on_change()

    layout.addWidget(QLabel("Point size"))
    ps_row = QWidget()
    ph = QHBoxLayout(ps_row)
    ph.setContentsMargins(0, 0, 0, 0)
    ph.setSpacing(4)
    point_fixed = QCheckBox("Fixed")
    point_fixed.setChecked(plot_dict.get("fixed_point_size", False))
    point_fixed.setEnabled(enabled)
    point_fixed.setToolTip(
        "Use the size below, in screen pixels. Points stay the same size "
        "when you zoom."
    )
    point_px = _point_size_px(plot_dict.get("point_size"))
    if plot_dict.get("fixed_point_size"):
        # Migrate a data-unit size saved by an older project.
        plot_dict["point_size"] = point_px
    # Point size is in pixels: the arrows change it by one pixel, which is a
    # useful adjustment here, unlike the ×10/÷10 steps of logarithmic fields.
    point_spin = _LogStepSpinBox(
        point_px, on_point_size, step=1.0, minimum=1.0
    )
    point_spin.set_enabled(enabled and point_fixed.isChecked())
    ph.addWidget(point_fixed)
    ph.addWidget(point_spin)
    ph.addStretch()
    layout.addWidget(ps_row)

    def on_point_fixed(toggled):
        plot_dict["fixed_point_size"] = toggled
        point_spin.set_enabled(enabled and toggled)
        if toggled:
            point_px = _point_size_px(plot_dict.get("point_size"))
            point_spin.set_value(point_px)
            plot_dict["point_size"] = point_px
        on_change()

    point_fixed.toggled.connect(on_point_fixed)
