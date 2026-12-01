"""Figure module: the workspace of scatter, image and table cards."""
from __future__ import annotations

from PySide6.QtWidgets import QTableWidget

from smage.core.gc_guard import _defer_gc
from smage.widgets.controls import _CardProxy

from PySide6.QtCore import Signal

from PySide6.QtCore import (
    QEvent,
    QObject,
    QRect,
    QRectF,
    QSize,
    QTimer,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QRubberBand,
    QScrollArea,
    QSplitter,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from collections import Counter
from smage.core.constants import MODULE_STATE_MODIFIED
from smage.core.formatting import _format_sci
from smage.core.gates import (
    _compute_gate_filter_mask,
    _gate_chain,
    _gate_needed_columns,
)
from smage.core.pipeline import (
    _pipeline_dependencies,
    _rename_applies,
)
from smage.core.scale_math import (
    _apply_scale_transforms,
    _forward_scale_value,
    _inverse_scale_value,
    _nice_ticks,
    _round_value_candidates,
)
from smage.core.settings import (
    TOOLTIP_QSS,
    _debug_log,
    _default_palette,
    _log_exception,
    _plot_background,
    _setting,
)
from smage.widgets.colormap import _palette_names
from smage.widgets.controls import (
    _LogStepSpinBox,
    _NoWheelComboBox,
    _NoWheelSpinBox,
    _SizeField,
)
from smage.widgets.gate_editor.canvas import (
    _ClickFilter,
    _DoubleClickFilter,
    _NoClickScatter,
)
from smage.widgets.plot.renderer import FIGURE_COLOR_MODES
from smage.widgets.plot_axes import (
    _figure_default_size,
    _is_scatter_plot,
    _scatter_brush,
)
from smage.widgets.resources import _lock_pixmap
import collections
import copy
import os
import weakref
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from smage.data import columns as _data_columns
from smage.data import files as _data_files
from smage.data import sampling as _data_sampling
from smage.data import stores as _data_stores
from smage.data.workers import _ColumnSampleWorker, _FigureRasterWorker
from smage.widgets import colormap as _widgets_colormap
from smage.widgets import panels as _widgets_panels
from smage.widgets import picker as _widgets_picker
from smage.widgets.plot import export as _widgets_plot_export
from smage.widgets.plot import renderer as _widgets_plot_renderer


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


FIGURE_HISTOGRAM_MODES = [
    ("Histogram", "histogram"),
    ("Curve fit", "curve"),
    ("Overlap", "overlap"),
]


class _ZoomableGraphicsView(QGraphicsView):
    """A canvas view that zooms the whole canvas with the mouse wheel."""

    def __init__(self, scene) -> None:
        super().__init__(scene)
        self.enter_callback = None
        self.delete_callback = None
        self.unfocus_callback = None
        self.plot_wheel_cb = None
        self.plot_pan_start_cb = None
        self.plot_pan_move_cb = None
        self.plot_pan_end_cb = None
        self.rubber_select_cb = None
        self.rubber_clear_cb = None
        self.select_all_cb = None
        self._rubber_band = None
        self._rubber_origin = None
        self._rubber_ctrl = False
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor("#eef2f7"))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHints(QPainter.RenderHint.Antialiasing)

    def wheelEvent(self, event) -> None:
        # Route the wheel to a focused plot, else zoom the canvas.
        if self.plot_wheel_cb is not None:
            item = self.itemAt(event.position().toPoint())
            if self.plot_wheel_cb(item, event.angleDelta().y()):
                event.accept()
                return
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            item = self.itemAt(event.position().toPoint())
            scene_pos = self.mapToScene(event.position().toPoint())
            if self.plot_pan_start_cb is not None and self.plot_pan_start_cb(item, scene_pos):
                event.accept()
                return
            if item is None:
                if self.unfocus_callback is not None:
                    self.unfocus_callback()
                self._begin_rubber_band(event.position().toPoint(), event.modifiers())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._rubber_origin is not None:
            self._rubber_band.setGeometry(
                QRect(self._rubber_origin, event.position().toPoint()).normalized()
            )
            event.accept()
            return
        if self.plot_pan_move_cb is not None:
            scene_pos = self.mapToScene(event.position().toPoint())
            if self.plot_pan_move_cb(scene_pos):
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._rubber_origin is not None:
            self._finish_rubber_band(event.position().toPoint())
            event.accept()
            return
        if self.plot_pan_end_cb is not None and self.plot_pan_end_cb():
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _begin_rubber_band(self, view_pos, modifiers) -> None:
        self._rubber_origin = view_pos
        self._rubber_ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        if self._rubber_band is None:
            self._rubber_band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self._rubber_band.setGeometry(QRect(view_pos, QSize()))
        self._rubber_band.show()

    def _finish_rubber_band(self, view_pos) -> None:
        rect = QRect(self._rubber_origin, view_pos).normalized()
        self._rubber_origin = None
        self._rubber_band.hide()
        if rect.width() < 4 and rect.height() < 4:
            # A plain click on empty canvas: clear the selection.
            if self.rubber_clear_cb is not None:
                self.rubber_clear_cb()
            return
        top_left = self.mapToScene(rect.topLeft())
        bottom_right = self.mapToScene(rect.bottomRight())
        scene_rect = QRectF(top_left, bottom_right).normalized()
        if self.rubber_select_cb is not None:
            self.rubber_select_cb(scene_rect, self._rubber_ctrl)

    def keyPressEvent(self, event) -> None:
        if (
            event.key() == Qt.Key.Key_A
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
            and self.select_all_cb is not None
        ):
            self.select_all_cb()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.enter_callback is not None:
                self.enter_callback()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self.delete_callback is not None:
                self.delete_callback()
            event.accept()
            return
        super().keyPressEvent(event)


class _FigureCard(QFrame):
    """A bordered plot card (click to select, double-click to focus)."""

    _BASE = "#plotCard { background: #ffffff; border: 1px solid #c9d5e2; border-radius: 6px; }"
    _SELECTED = "#plotCard { background: #ffffff; border: 2px solid #4285f4; border-radius: 6px; }"
    _FOCUSED = "#plotCard { background: #ffffff; border: 2px solid #34a853; border-radius: 6px; }"

    def __init__(self, plot_widget, index: int, select_callback,
                 side_widget=None) -> None:
        super().__init__()
        self._index = index
        self._select_callback = select_callback
        self._plot_widget = plot_widget
        self._proxy = None
        self._selected = False
        self._focused = False
        self.setObjectName("plotCard")
        self.setMinimumSize(200, 200)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(0)
        if side_widget is not None:
            body = QWidget()
            bh = QHBoxLayout(body)
            bh.setContentsMargins(0, 0, 0, 0)
            bh.setSpacing(4)
            bh.addWidget(plot_widget, 1)
            bh.addWidget(side_widget, 0)
            lay.addWidget(body, 1)
        else:
            lay.addWidget(plot_widget, 1)
        self._apply_style()

    def _apply_style(self) -> None:
        if self._focused:
            self.setStyleSheet(self._FOCUSED)
        elif self._selected:
            self.setStyleSheet(self._SELECTED)
        else:
            self.setStyleSheet(self._BASE)

    def index(self) -> int:
        return self._index

    def set_index(self, index: int) -> None:
        self._index = index

    def plot_widget(self):
        return self._plot_widget

    def proxy(self):
        return self._proxy

    def select(self) -> None:
        self._select_callback(self._index)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._apply_style()

    def set_focused(self, focused: bool) -> None:
        self._focused = focused
        self._apply_style()


class _ContextMenuFilter(QObject):
    """Open the card's right-click menu from the embedded plot area.

    A right-click over the plot lands on the plot's own viewport, not on
    the card proxy, so without this filter the card menu would only open
    from the card margins.
    """

    def __init__(self, callback) -> None:
        super().__init__()
        self._callback = callback

    @staticmethod
    def _global_pos(event):
        getter = getattr(event, "globalPosition", None)
        if getter is not None:
            try:
                pos = getter()
            except TypeError:
                pos = None
            if pos is not None:
                return pos.toPoint() if hasattr(pos, "toPoint") else pos
        return event.globalPos()

    def eventFilter(self, obj, event) -> bool:
        # Only the press: some platforms also send a ContextMenu event after
        # it, which would open the menu a second time once the first closes.
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.RightButton
        ):
            self._callback(self._global_pos(event))
            return True
        return False


class _FigurePermuteDialog(QDialog):
    """Generate copies of one plot across files, an axis or filters.

    Only one dimension per run (as in OMIQ): run it again on the results to
    build a grid of, say, parameters × files.
    """

    FILE = "file"
    X_AXIS = "x"
    Y_AXIS = "y"
    FILTER = "filter"

    def __init__(self, parent, plot_type, files, columns, filters) -> None:
        super().__init__(parent)
        self.setWindowTitle("Permute")
        self.resize(560, 560)
        self._files = list(files)
        self._columns = list(columns)
        self._filters = list(filters)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        lay.addWidget(QLabel("<b>Permute by</b>"))
        radios = QGridLayout()
        radios.setHorizontalSpacing(18)
        radios.setVerticalSpacing(4)
        # Radios sharing a parent are auto-exclusive in Qt, so the dimension
        # and layout choices need separate groups or one clears the other.
        self._dimension_group = QButtonGroup(self)
        self._layout_group = QButtonGroup(self)
        self._radios = {}
        specs = [
            (self.FILE, "File", bool(self._files)),
            (self.X_AXIS, "X axis", plot_type != "image" and bool(self._columns)),
            (self.Y_AXIS, "Y axis", _is_scatter_plot(plot_type) and bool(self._columns)),
            (self.FILTER, "Filter", bool(self._filters)),
        ]
        for i, (key, label, enabled) in enumerate(specs):
            radio = QRadioButton(label)
            radio.setEnabled(bool(enabled))
            radio.toggled.connect(lambda checked: checked and self._reload_values())
            self._dimension_group.addButton(radio)
            radios.addWidget(radio, i // 2, i % 2)
            self._radios[key] = radio
        lay.addLayout(radios)

        lay.addWidget(QLabel("<b>Values</b>"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._apply_filter())
        lay.addWidget(self.search)

        self.values_list = QListWidget()
        self.values_list.setStyleSheet(
            "QListWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
        )
        self.values_list.itemChanged.connect(lambda _i: self._update_preview())
        lay.addWidget(self.values_list, 1)

        pick_row = QHBoxLayout()
        all_btn = QPushButton("Select all")
        all_btn.clicked.connect(lambda _=False: self._check_all(True))
        none_btn = QPushButton("Clear")
        none_btn.clicked.connect(lambda _=False: self._check_all(False))
        pick_row.addWidget(all_btn)
        pick_row.addWidget(none_btn)
        pick_row.addStretch()
        lay.addLayout(pick_row)

        lay.addWidget(QLabel("<b>Layout</b>"))
        self.same_row_radio = QRadioButton("Same row")
        self.new_row_radio = QRadioButton("New row")
        self._layout_group.addButton(self.same_row_radio)
        self._layout_group.addButton(self.new_row_radio)
        self.same_row_radio.setChecked(True)
        lay.addWidget(self.same_row_radio)
        lay.addWidget(self.new_row_radio)

        self.preview = QLabel("")
        self.preview.setStyleSheet("color: #6b7785;")
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = QPushButton("Permute")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok_btn)
        lay.addLayout(buttons)

        for key, radio in self._radios.items():
            if radio.isEnabled():
                radio.setChecked(True)
                break
        self._reload_values()

    # -- values --------------------------------------------------------
    def _reload_values(self) -> None:
        dimension = self.dimension()
        self.values_list.blockSignals(True)
        self.values_list.clear()
        if dimension == self.FILE:
            for path, name in self._files:
                self._add_item(str(name or path), (path, name))
        elif dimension in (self.X_AXIS, self.Y_AXIS):
            for name in self._columns:
                self._add_item(str(name), name)
        elif dimension == self.FILTER:
            for label, payload in self._filters:
                self._add_item(str(label), dict(payload))
        self.values_list.blockSignals(False)
        self._apply_filter()

    def _add_item(self, text: str, payload) -> None:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
        item.setData(Qt.ItemDataRole.UserRole, payload)
        self.values_list.addItem(item)

    def _apply_filter(self) -> None:
        query = self.search.text().strip().lower()
        for i in range(self.values_list.count()):
            item = self.values_list.item(i)
            item.setHidden(bool(query) and query not in item.text().lower())
        self._update_preview()

    def _check_all(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.values_list.blockSignals(True)
        for i in range(self.values_list.count()):
            item = self.values_list.item(i)
            if not item.isHidden():
                item.setCheckState(state)
        self.values_list.blockSignals(False)
        self._update_preview()

    def _update_preview(self) -> None:
        count = len(self.values())
        ready = count > 0 and bool(self.dimension())
        self.ok_btn.setEnabled(ready)
        if count:
            self.preview.setText(
                f"{count} new plot(s) will be created; the template stays."
            )
        else:
            self.preview.setText("Select at least one value.")

    # -- results -------------------------------------------------------
    def dimension(self) -> str:
        for key, radio in self._radios.items():
            if radio.isChecked():
                return key
        return ""

    def values(self) -> list:
        out = []
        for i in range(self.values_list.count()):
            item = self.values_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole))
        return out

    def new_row(self) -> bool:
        return self.new_row_radio.isChecked()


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


_FIG_LOG_LIMIT = 500


def _figure_log_panel(ctx, page, task_def) -> QWidget:
    """The module log shown below the plot settings.

    Its lines live in the Figure task's params, so they are saved with the
    module and survive closing/reopening the page (and never get overwritten
    by a settings rebuild).
    """
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(8, 6, 8, 8)
    lay.setSpacing(4)
    lay.addWidget(QLabel("<b>Log</b>"))
    log = QPlainTextEdit()
    log.setReadOnly(True)
    log.setPlaceholderText("Batch save progress appears here…")
    log.setStyleSheet(
        "background: #1e1e1e; color: #d4d4d4; "
        "font-family: Consolas, monospace; font-size: 9pt;"
    )
    lines = list((task_def.get("params") or {}).get("log") or [])
    page._fig_log_lines = lines
    for line in lines:
        log.appendPlainText(line)
    lay.addWidget(log, 1)
    page._fig_log_edit = log
    return panel


def _figure_log(ctx, page, text) -> None:
    """Append timestamped lines to the module log (stored in its params)."""
    ts = datetime.now().strftime("%H:%M:%S")
    lines = getattr(page, "_fig_log_lines", None)
    if lines is None:
        lines = []
        page._fig_log_lines = lines
    added = []
    for line in str(text).splitlines():
        if line.strip():
            entry = f"[{ts}] {line}"
            lines.append(entry)
            added.append(entry)
    if len(lines) > _FIG_LOG_LIMIT:
        del lines[:-_FIG_LOG_LIMIT]
    task_def = getattr(page, "_fig_task_def", None)
    if task_def is not None:
        task_def.setdefault("params", {})["log"] = list(lines)
    box = getattr(page, "_fig_log_edit", None)
    if box is not None:
        for entry in added:
            box.appendPlainText(entry)


def _build_figure_page(ctx, name: str, task_def: dict, locked: bool) -> QWidget:
    """Build the Figure page: Figures canvas (3) | Settings (1)."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    # Toolbar with a Save button (figure changes are saved only on click).
    bar = QFrame()
    bar.setObjectName("moduleBar")
    tl = QHBoxLayout(bar)
    tl.setContentsMargins(12, 6, 12, 6)
    tl.setSpacing(4)
    tl.addWidget(QLabel(f"<b>{_data_files._module_display_title(ctx, task_def.get('id'), name)}</b>"))
    if locked:
        lock_icon = QLabel()
        lock_icon.setPixmap(_lock_pixmap())
        lock_icon.setFixedSize(14, 14)
        lock_icon.setToolTip("Locked — a downstream generate module has saved data")
        tl.addWidget(lock_icon)
        draft = QLabel("Draft (locked)")
        draft.setStyleSheet("color: #b58900; font-weight: bold;")
        tl.addWidget(draft)
    tl.addStretch()
    page._fig_progress = QLabel("")
    page._fig_progress.setStyleSheet("color: #6b7785;")
    tl.addWidget(page._fig_progress)
    page._fig_cancel_btn = QPushButton("Cancel")
    page._fig_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    page._fig_cancel_btn.setToolTip("Stop drawing the queued plots")
    page._fig_cancel_btn.setVisible(False)
    page._fig_cancel_btn.clicked.connect(
        lambda _=False: _figure_cancel_rendering(ctx, page)
    )
    tl.addWidget(page._fig_cancel_btn)
    save_btn = QPushButton("Save")
    save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    close_btn = QPushButton("Close")
    close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    close_btn.clicked.connect(lambda _=False: _figure_close(ctx, page))
    tl.addWidget(save_btn)
    tl.addWidget(close_btn)
    layout.addWidget(bar)

    content = QWidget()
    content.setStyleSheet("background: #f5f8fb;")
    cl = QHBoxLayout(content)
    cl.setContentsMargins(12, 12, 12, 12)
    cl.setSpacing(12)

    # Left: zoomable flow canvas (Word-like, auto-wrapping rows).
    fig_panel = _widgets_panels._build_panel_frame(ctx)
    page._fig_panel = fig_panel
    fl = QVBoxLayout(fig_panel)
    fl.setContentsMargins(10, 10, 10, 10)
    fl.setSpacing(6)
    header = QHBoxLayout()
    header.addWidget(QLabel("<b>Figures</b>"))
    header.addStretch()
    add_scatter = QPushButton("Add Scatter")
    add_overlay = QPushButton("Add Overlay")
    add_overlay.setToolTip(
        "Scatter colored by gates, painted layer over layer"
    )
    add_hist = QPushButton("Add Histogram")
    add_image = QPushButton("Add Image")
    add_nxn = QPushButton("Add N×N Plot")
    add_nxn.setToolTip(
        "Scatter matrix: one plot per variable pair below the diagonal"
    )
    page._fig_add_buttons = [
        add_scatter, add_overlay, add_hist, add_image, add_nxn,
    ]
    for button in page._fig_add_buttons:
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        header.addWidget(button)
    fl.addLayout(header)

    scene = QGraphicsScene()
    canvas_view = _ZoomableGraphicsView(scene)
    fl.addWidget(canvas_view, 1)

    # Right: settings panel.
    settings_panel = _widgets_panels._build_panel_frame(ctx)
    sl = QVBoxLayout(settings_panel)
    sl.setContentsMargins(10, 10, 10, 10)
    sl.setSpacing(6)
    settings_top = QWidget()
    top_lay = QVBoxLayout(settings_top)
    top_lay.setContentsMargins(0, 0, 0, 0)
    top_lay.setSpacing(6)
    top_lay.addWidget(QLabel("<b>Settings</b>"))
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    # Scoped selectors keep the transparent rule from reaching QToolTip,
    # whose palette would otherwise turn black.
    scroll.setObjectName("figureSettingsScroll")
    scroll.setStyleSheet(
        "QScrollArea#figureSettingsScroll { background: transparent; }"
    )
    host = QWidget()
    host.setObjectName("figureSettingsHost")
    host.setStyleSheet(
        "QWidget#figureSettingsHost { background: transparent; }"
    )
    settings_layout = QVBoxLayout(host)
    settings_layout.setContentsMargins(0, 0, 0, 0)
    settings_layout.setSpacing(6)
    scroll.setWidget(host)
    top_lay.addWidget(scroll, 1)
    # Plot settings (top) and the module log (bottom) share the right panel,
    # five to one by default.
    right_split = QSplitter(Qt.Orientation.Vertical)
    right_split.setChildrenCollapsible(False)
    right_split.addWidget(settings_top)
    right_split.addWidget(_figure_log_panel(ctx, page, task_def))
    right_split.setStretchFactor(0, 5)
    right_split.setStretchFactor(1, 1)
    right_split.setSizes([500, 100])
    sl.addWidget(right_split, 1)
    page._fig_settings_top = settings_top
    page._fig_right_split = right_split

    # Figures canvas (left) | settings (right), resizable; default 2:1.
    fig_splitter = QSplitter(Qt.Orientation.Horizontal)
    fig_splitter.setChildrenCollapsible(False)
    fig_splitter.addWidget(fig_panel)
    fig_splitter.addWidget(settings_panel)
    fig_splitter.setStretchFactor(0, 2)
    fig_splitter.setStretchFactor(1, 1)
    fig_splitter.setSizes([800, 400])
    cl.addWidget(fig_splitter, 1)
    page._fig_splitter = fig_splitter
    layout.addWidget(content, 1)
    # Per-page state (each Figure module instance has its own).
    page._fig_snapshot = copy.deepcopy(task_def.get("params", {}))
    page._fig_task_def = task_def
    page._fig_task_id = task_def.get("id")
    page._fig_column_transforms = {}  # upstream axes are applied by _column_data
    page._fig_plots = task_def.setdefault("params", {}).setdefault("plots", [])
    # Backfill last-used axis parameters for older projects.
    for pd_ in page._fig_plots:
        pd_.setdefault("last_x", pd_.get("x"))
        pd_.setdefault("last_y", pd_.get("y"))
        pd_.setdefault("last_color_param", pd_.get("color_param"))
    page._fig_cards = []
    page._fig_scene = scene
    page._fig_view = canvas_view
    page._fig_selected = []
    page._fig_settings_layout = settings_layout
    page._fig_locked = locked
    page._fig_focused = None
    page._fig_pan_scene = None
    page._fig_pan_range = None
    page._fig_save_btn = save_btn
    page._fig_dirty = False
    save_btn.clicked.connect(lambda _=False: _figure_save_now(ctx, page))
    _figure_update_save_btn(ctx, page)
    page._fig_filter_timer = QTimer(ctx.host)
    page._fig_filter_timer.setInterval(100)
    page._fig_filter_timer.timeout.connect(
        lambda: _figure_page_tick(ctx, page)
    )
    page._fig_filter_timer.start()
    # Channel histograms are sampled in the background: reading a full image
    # column synchronously when the user clicked a table cell made the colour
    # picker wait for it.
    worker = _ColumnSampleWorker()
    page._fig_hist_worker = worker
    # A page can go away without the Close button (project switch, window
    # close); stop its worker then too, so no thread outlives its page.
    page.destroyed.connect(lambda *_: worker.stop())
    page._fig_hist_cache = {}
    page._fig_hist_pending = {}
    page._fig_hist_view = None
    page._fig_hist_revision = int(getattr(ctx, "_stages_revision", 0))
    # Image rasters are read on a background thread: opening the module
    # draws the cards at once and the pictures arrive when their data is
    # ready (see _figure_raster_get below).
    rworker = _FigureRasterWorker()
    page._fig_raster_worker = rworker
    page._fig_raster_cache = {}
    page._fig_raster_lru = collections.OrderedDict()
    page._fig_raster_pending = {}
    page._fig_raster_users = {}
    page._fig_raster_waiting = []
    page._fig_raster_rerender_scheduled = False
    page.destroyed.connect(lambda *_: rworker.stop())
    canvas_view.enter_callback = lambda: _figure_toggle_break(ctx, page, page._fig_selected)
    canvas_view.delete_callback = lambda: _figure_delete_selected(ctx, page)
    canvas_view.unfocus_callback = lambda: _figure_unfocus(ctx, page)
    canvas_view.plot_wheel_cb = lambda item, d: _figure_plot_wheel(ctx, page, item, d)
    canvas_view.plot_pan_start_cb = lambda item, sp: _figure_plot_pan_start(ctx, page, item, sp)
    canvas_view.plot_pan_move_cb = lambda sp: _figure_plot_pan_move(ctx, page, sp)
    canvas_view.plot_pan_end_cb = lambda: _figure_plot_pan_end(ctx, page)
    canvas_view.rubber_select_cb = lambda rect, ctrl: _figure_box_select(ctx, page, rect, ctrl)
    canvas_view.rubber_clear_cb = lambda: _figure_clear_selection(ctx, page)
    canvas_view.select_all_cb = lambda: _figure_select_all(ctx, page)

    for plot_dict in page._fig_plots:
        # Image cards return at once (their layers are read in the
        # background); everything else draws as before.
        _figure_new_card(ctx, page, plot_dict)

    add_scatter.clicked.connect(lambda _=False: _figure_add_plot(ctx, page, "scatter"))
    add_overlay.clicked.connect(lambda _=False: _figure_add_plot(ctx, page, "overlay"))
    add_hist.clicked.connect(lambda _=False: _figure_add_plot(ctx, page, "histogram"))
    add_image.clicked.connect(lambda _=False: _figure_add_plot(ctx, page, "image"))
    add_nxn.clicked.connect(lambda _=False: _figure_add_nxn(ctx, page))

    if locked:
        add_scatter.setEnabled(False)
        add_overlay.setEnabled(False)
        add_hist.setEnabled(False)
        add_image.setEnabled(False)
        add_nxn.setEnabled(False)

    _figure_relayout(ctx, page)
    if page._fig_plots:
        _figure_select(ctx, page, 0)
    else:
        _figure_rebuild_settings(ctx, page)
    # A batch window outlives the page: when the module is reopened while it
    # is still open, the new page starts locked again. The page is not in the
    # registry yet, so lock its widgets directly.
    batch = (getattr(ctx, "_figure_batch_windows", {}) or {}).get(
        str(page._fig_task_id)
    )
    if batch is not None and not batch.is_closed():
        page._fig_batch_active = True
        fig_panel.setEnabled(False)
        settings_top.setEnabled(False)
        # It was hidden when the module closed; show it again with its page.
        batch.show()
        batch.raise_()
        batch.activateWindow()
    return page


def _figure_new_card(ctx, page, plot_dict, render: bool=True) -> int:
    """Create a plot card for one plot, wrap it in a proxy and render it.

    `render=False` leaves the card empty so callers can draw big batches
    of new plots over several event-loop turns.
    """
    plot_widget = _widgets_plot_renderer._figure_make_plot_widget(ctx, plot_dict)

    index = len(page._fig_cards)
    size = plot_dict.get("size")
    if size is None:
        size = _figure_default_size(plot_dict.get("type"))
        plot_dict["size"] = list(size)
    w, h = int(size[0]), int(size[1])

    side_widget = (
        _widgets_plot_renderer._figure_attach_legend(ctx, plot_widget)
        if plot_dict.get("type") == "image" else None
    )
    card = _FigureCard(
        plot_widget, index,
        select_callback=lambda i: _figure_select(ctx, page, i),
        side_widget=side_widget,
    )
    proxy = _CardProxy(
        on_select=lambda ctrl: _figure_card_clicked(ctx, page, card.index(), ctrl),
        on_drop=lambda pos: _figure_reorder(ctx, page, card.index(), pos),
        on_drag=lambda pos: _figure_drag_preview(ctx, page, card.index(), pos),
        on_drag_end=lambda: _figure_clear_drop_marker(ctx, page),
        on_focus=lambda: _figure_focus(ctx, page, card.index()),
        on_context=lambda pos: _figure_card_context_menu(ctx,
            page, card.index(), pos
        ),
    )
    proxy.setWidget(card)
    proxy.resize(w, h)
    page._fig_scene.addItem(proxy)
    card._proxy = proxy

    # Select / focus on clicks that reach the plot itself (the "A"/"F"
    # corner buttons and the legend); the card proxy handles the rest.
    click_filter = _ClickFilter(
        lambda ctrl: _figure_card_clicked(ctx, page, card.index(), ctrl)
    )
    card.installEventFilter(click_filter)
    plot_widget.viewport().installEventFilter(click_filter)
    # Right-click inside the plot (or its side legend) opens the card menu,
    # while the proxy handles right-clicks on the card margins.
    menu_filter = _ContextMenuFilter(
        lambda pos: _figure_card_context_menu(ctx, page, card.index(), pos)
    )
    plot_widget.viewport().installEventFilter(menu_filter)
    if side_widget is not None:
        side_widget.installEventFilter(menu_filter)
    page._fig_filters = getattr(page, "_fig_filters", [])
    page._fig_filters.append(click_filter)
    page._fig_filters.append(menu_filter)

    # Double-click focuses the plot (wheel/drag act on its data).
    dbl_click_filter = _DoubleClickFilter(lambda: _figure_focus(ctx, page, card.index()))
    card.installEventFilter(dbl_click_filter)
    plot_widget.viewport().installEventFilter(dbl_click_filter)
    page._fig_filters.append(dbl_click_filter)

    # Image plots re-sample (LOD) when the user zooms/pans their data.
    if plot_dict.get("type") == "image":
        vb = plot_widget.getPlotItem().getViewBox()
        rt = QTimer(plot_widget)
        rt.setSingleShot(True)
        rt.setInterval(30)
        rt.timeout.connect(
            lambda: _figure_image_refresh(ctx, page, plot_dict, plot_widget)
        )
        vb.sigRangeChanged.connect(lambda *_: rt.start())
        plot_widget._img_refresh_timer = rt

    page._fig_cards.append(card)
    if plot_dict.get("type") == "image":
        # Image layers are read in the background; the renderer asks this
        # getter for a crop and gets None while the worker is still reading.
        plot_widget._fig_raster_keys = []
        plot_widget._fig_raster_getter = (
            lambda key, job, _w=plot_widget: _figure_raster_get(
                ctx, page, _w, key, job
            )
        )
        plot_widget._fig_raster_begin = (
            lambda _w=plot_widget: _figure_raster_begin(ctx, page, _w)
        )
    if render:
        _widgets_plot_renderer._figure_render(ctx,
            plot_dict, plot_widget,
            column_transforms=page._fig_column_transforms,
            task_id=page._fig_task_id,
        )
    else:
        # Batch callers (an N×N matrix) draw these cards over later event
        # loop turns; until then they say so instead of showing an empty box.
        _widgets_plot_renderer._figure_status_title(
            plot_widget, "Loading…", color="#6b7785", size="10pt"
        )
    _figure_relayout(ctx, page)
    return index


def _figure_resize_card(ctx, page, index: int, w: int, h: int) -> None:
    if 0 <= index < len(page._fig_plots):
        page._fig_plots[index]["size"] = [int(w), int(h)]
        try:
            page._fig_cards[index].proxy().resize(int(w), int(h))
        except RuntimeError:
            return  # proxy already deleted (e.g. during teardown)
        _figure_relayout(ctx, page)


def _figure_mark_dirty(ctx, page) -> None:
    page._fig_dirty = True
    _figure_update_save_btn(ctx, page)
    ctx._module_set_state(page, MODULE_STATE_MODIFIED)


def _figure_save_now(ctx, page) -> None:
    if ctx.project is not None:
        ctx.project.save()
    page._fig_snapshot = copy.deepcopy(page._fig_task_def.get("params", {}))
    page._fig_dirty = False
    _figure_update_save_btn(ctx, page)
    ctx.statusBar().showMessage("Figure saved")
    ctx._module_saved(page)


def _figure_close(ctx, page) -> None:
    """Close the page, prompting first if there are unsaved changes."""
    if page._fig_dirty:
        reply = QMessageBox.question(
            ctx.host,
            "Close Figure",
            "There are unsaved changes.\nClose without saving? Unsaved changes will be lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        # The module log is appended independently of the plot settings (a
        # batch save may still be running); discarding the settings must not
        # throw those lines away.
        current_log = (page._fig_task_def.get("params") or {}).get("log")
        page._fig_task_def["params"] = page._fig_snapshot
        if current_log is not None:
            page._fig_task_def.setdefault("params", {})["log"] = current_log
    timer = getattr(page, "_fig_filter_timer", None)
    if timer is not None:
        timer.stop()
    worker = getattr(page, "_fig_hist_worker", None)
    if worker is not None:
        worker.stop()
    page._fig_hist_view = None
    # Background image reads stop with the page; nothing may redraw a card
    # after it is gone.
    raster_worker = getattr(page, "_fig_raster_worker", None)
    if raster_worker is not None:
        raster_worker.stop()
    page._fig_raster_waiting = []
    page._fig_raster_pending.clear()
    page._fig_raster_users.clear()
    page._fig_raster_cache.clear()
    page._fig_raster_lru.clear()
    # The batch window follows the module: hide it (keeping its state) and
    # show it again when the module is reopened.
    batch = (getattr(ctx, "_figure_batch_windows", {}) or {}).get(
        str(page._fig_task_id)
    )
    if batch is not None and not batch.is_closed():
        batch.hide_for_module()
    ctx._close_module_page(page)


# ---------------------------------------------------------------------------
# Batch image export (Save batch… on an image plot)
# ---------------------------------------------------------------------------

def _figure_page_for(ctx, task_id):
    """The open Figure page for `task_id`, or None."""
    registry = getattr(ctx, "_module_registry", None) or {}
    entry = registry.get(str(task_id))
    if not isinstance(entry, dict):
        return None
    page = entry.get("page")
    return page if page is not None else None


def _figure_batch_lock(ctx, task_id, locked) -> None:
    """Disable the figure widgets while its batch window is open.

    The module toolbar (Save / Close) and the log stay usable; the canvas,
    the add-plot buttons and the plot settings are disabled.
    """
    page = _figure_page_for(ctx, task_id)
    if page is None:
        return
    try:
        page._fig_batch_active = bool(locked)
        panel = getattr(page, "_fig_panel", None)
        if panel is not None:
            panel.setEnabled(not locked)
        top = getattr(page, "_fig_settings_top", None)
        if top is not None:
            top.setEnabled(not locked)
    except RuntimeError:
        pass  # the page is being deleted


def _figure_batch_log(ctx, task_id, text) -> None:
    """Append lines to a Figure module's persisted log.

    Works while the module is closed: the lines go straight to the task's
    params (and to the open page's widget when there is one).
    """
    ts = datetime.now().strftime("%H:%M:%S")
    task = ctx._find_task_by_id(str(task_id))
    params = task.setdefault("params", {}) if isinstance(task, dict) else {}
    lines = list(params.get("log") or [])
    added = []
    for line in str(text).splitlines():
        if line.strip():
            entry = f"[{ts}] {line}"
            lines.append(entry)
            added.append(entry)
    if len(lines) > _FIG_LOG_LIMIT:
        del lines[:-_FIG_LOG_LIMIT]
    if params:
        params["log"] = lines
    page = _figure_page_for(ctx, task_id)
    if page is None:
        return
    try:
        page._fig_log_lines = list(lines)
        box = getattr(page, "_fig_log_edit", None)
        if box is not None:
            for entry in added:
                box.appendPlainText(entry)
    except RuntimeError:
        pass


def _figure_batch_widget_discard(widget) -> None:
    """Free a hidden export plot and its composited image array."""
    if widget is None:
        return
    try:
        widget._img_data = None
        widget.setParent(None)
        widget.deleteLater()
    except RuntimeError:
        pass


def _figure_batch_safe_unlink(path) -> None:
    if not path:
        return
    try:
        Path(path).unlink()
    except OSError:
        pass


class _FigureBatchCancelled(Exception):
    """The batch was paused or closed while a file was being prepared."""


class _FigureBatchDialog(QDialog):
    """Non-modal PDF batch export of one image plot.

    One file is processed per event-loop turn (`filter` → `render` →
    `export`), so the window stays responsive and Pause can abandon the
    current file before it is written.
    """

    def __init__(self, ctx, task_id, plot_template, parent=None):
        super().__init__(parent)
        self._ctx = ctx
        self._task_id = str(task_id)
        self._plot = copy.deepcopy(plot_template)
        self._closed = False
        self._running = False
        self._paused = False
        self._queue = []
        self._records = {}
        self._selected = []
        self._index = 0
        self._timed_index = -1
        self._file_started = 0.0
        self._saved = []
        self._failed = []
        self._stage = "filter"
        self._filter_ok = False
        self._filter_logged = set()
        self._widget = None
        self._temp_path = None
        self.setWindowTitle("Save image batch")
        self.setModal(False)
        self.setMinimumWidth(520)
        self._build()
        self._load_files()
        # Size to the content: a roomy fixed height left the controls spread
        # out with dead space between them.
        self.adjustSize()
        self.resize(max(560, self.width()), self.height())

    def is_closed(self) -> bool:
        return self._closed

    def hide_for_module(self) -> None:
        """The Figure module is closing: hide without losing the batch.

        The window follows its module: reopening the module shows it again.
        A running batch pauses, so files are not saved while it is hidden.
        """
        if self._running and not self._paused:
            self._on_pause()
        self.hide()

    def force_close(self) -> None:
        """Close silently (the project is being switched or closed)."""
        self._closed = True
        self._running = False
        _figure_batch_safe_unlink(self._temp_path)
        self._temp_path = None
        if self._widget is not None:
            _figure_batch_widget_discard(self._widget)
            self._widget = None
        windows = getattr(self._ctx, "_figure_batch_windows", None)
        if windows is not None and windows.get(self._task_id) is self:
            windows.pop(self._task_id, None)
        _figure_batch_lock(self._ctx, self._task_id, False)
        self.hide()
        self.deleteLater()

    # -- construction ------------------------------------------------------
    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        lay.addWidget(QLabel("<b>Samples</b>"))
        pick = QHBoxLayout()
        self._pick_btn = QPushButton("Select samples…")
        self._pick_btn.clicked.connect(lambda _=False: self._choose_samples())
        pick.addWidget(self._pick_btn)
        self._pick_count = QLabel("0 samples selected")
        self._pick_count.setStyleSheet("color: #6b7785;")
        pick.addWidget(self._pick_count)
        pick.addStretch()
        lay.addLayout(pick)
        # The chosen samples, in a fixed-height scrollable list.
        self._sample_list = QListWidget()
        self._sample_list.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self._sample_list.setFixedHeight(110)
        lay.addWidget(self._sample_list)

        form = QGridLayout()
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)
        form.addWidget(QLabel("Resolution"), 0, 0)
        self._resolution_field = QDoubleSpinBox()
        self._resolution_field.setRange(0.01, 1.0)
        self._resolution_field.setDecimals(2)
        self._resolution_field.setSingleStep(0.05)
        self._resolution_field.setValue(1.0)
        self._resolution_field.setToolTip(
            "Output pixels = original image pixels × this factor"
        )
        form.addWidget(self._resolution_field, 0, 1)
        form.addWidget(QLabel("File suffix"), 1, 0)
        self._suffix_field = QLineEdit()
        self._suffix_field.setPlaceholderText("e.g. _unmixed")
        form.addWidget(self._suffix_field, 1, 1)
        form.addWidget(QLabel("Folder"), 2, 0)
        self._folder_field = QLineEdit()
        self._folder_field.setReadOnly(True)
        self._folder_field.setPlaceholderText("Choose an empty folder…")
        form.addWidget(self._folder_field, 2, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda _=False: self._choose_folder())
        form.addWidget(browse, 2, 2)
        lay.addLayout(form)

        buttons = QHBoxLayout()
        self._start_btn = QPushButton("Start")
        self._pause_btn = QPushButton("Pause")
        self._continue_btn = QPushButton("Continue")
        close_btn = QPushButton("Close")
        self._start_btn.clicked.connect(lambda _=False: self._on_start())
        self._pause_btn.clicked.connect(lambda _=False: self._on_pause())
        self._continue_btn.clicked.connect(lambda _=False: self._on_continue())
        close_btn.clicked.connect(self.close)
        for button in (self._start_btn, self._pause_btn,
                       self._continue_btn, close_btn):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            buttons.addWidget(button)
        buttons.addStretch()
        lay.addLayout(buttons)

        self._status = QLabel("")
        self._status.setStyleSheet("color: #6b7785;")
        lay.addWidget(self._status)
        self._set_buttons()

    def _load_files(self) -> None:
        records = _data_files._available_files(self._ctx, self._task_id)
        for rec in records:
            path = rec.get("parquet")
            if not path:
                continue
            name = str(rec.get("name") or Path(str(path)).name)
            self._records[str(path)] = name
        self._selected = list(self._records)
        self._refresh_samples()

    def _refresh_samples(self) -> None:
        self._sample_list.clear()
        for path in self._selected:
            self._sample_list.addItem(self._records.get(path, Path(path).name))
        count = len(self._selected)
        self._pick_count.setText(
            f"{count} sample{'s' if count != 1 else ''} selected"
        )

    def _choose_samples(self) -> None:
        by_name = {}
        for path, name in self._records.items():
            by_name.setdefault(name, path)
        names = list(by_name)
        current = [
            self._records.get(path, Path(path).name)
            for path in self._selected
        ]
        chosen = _widgets_picker._pick_items_dialog(
            self._ctx, "Select samples", names, current, "Filter samples…"
        )
        if chosen is None:
            return
        self._selected = [
            by_name[name] for name in chosen if name in by_name
        ]
        self._refresh_samples()

    def _checked_paths(self) -> list:
        return list(self._selected)

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose an empty folder for the PDFs"
        )
        if folder:
            self._folder_field.setText(folder)

    def _set_buttons(self) -> None:
        self._start_btn.setEnabled(not self._running)
        self._pause_btn.setEnabled(self._running and not self._paused)
        self._continue_btn.setEnabled(self._running and self._paused)

    # -- start / pause / continue -----------------------------------------
    def _on_start(self) -> None:
        if self._running:
            return
        selected = self._checked_paths()
        if not selected:
            QMessageBox.information(
                self, "Save batch", "Select at least one sample."
            )
            return
        folder = self._folder_field.text().strip()
        if not folder or not os.path.isdir(folder):
            QMessageBox.information(
                self, "Save batch", "Choose an existing empty folder."
            )
            return
        try:
            empty = not os.listdir(folder)
        except OSError as exc:
            QMessageBox.warning(self, "Save batch", str(exc))
            return
        if not empty:
            QMessageBox.information(
                self, "Save batch", "The chosen folder must be empty."
            )
            return
        self._queue = list(selected)
        self._index = 0
        self._timed_index = -1
        self._saved = []
        self._failed = []
        self._stage = "filter"
        self._widget = None
        self._temp_path = None
        self._filter_logged = set()
        self._running = True
        self._paused = False
        self._set_buttons()
        _figure_batch_log(
            self._ctx, self._task_id,
            f"Batch save started: {len(self._queue)} file(s) → {folder}",
        )
        self._status.setText(f"0 / {len(self._queue)} saved")
        QTimer.singleShot(0, self, self._step)

    def _on_pause(self) -> None:
        if not self._running or self._paused:
            return
        self._paused = True
        self._set_buttons()
        _figure_batch_log(self._ctx, self._task_id, "Paused")

    def _on_continue(self) -> None:
        if not self._running or not self._paused:
            return
        self._paused = False
        # The interrupted file starts over, so nothing is half-saved.
        self._stage = "filter"
        self._set_buttons()
        _figure_batch_log(self._ctx, self._task_id, "Continuing")
        QTimer.singleShot(0, self, self._step)

    # -- worker loop -------------------------------------------------------
    def _step(self) -> None:
        if self._closed or not self._running or self._paused:
            return
        if self._index >= len(self._queue):
            self._finish()
            return
        path = self._queue[self._index]
        name = self._records.get(path) or Path(path).name
        if self._timed_index != self._index:
            from time import perf_counter
            self._timed_index = self._index
            self._file_started = perf_counter()
            _figure_batch_log(
                self._ctx, self._task_id,
                f"Saving {self._index + 1}/{len(self._queue)}: {name}",
            )
        if self._stage == "filter":
            self._step_filter(path, name)
        elif self._stage == "render":
            self._step_render(path, name)
        else:
            self._step_export(path, name)

    def _poll_filter_worker(self) -> None:
        worker = getattr(self._ctx, "_image_filter_worker_obj", None)
        if worker is None:
            return
        cache = getattr(self._ctx, "_image_filter_cache", None)
        if cache is None:
            cache = {}
            self._ctx._image_filter_cache = cache
        pending = getattr(self._ctx, "_image_filter_pending", None)
        if pending is None:
            pending = {}
            self._ctx._image_filter_pending = pending
        for key, result in worker.poll():
            cache[key] = result
            pending.pop(key, None)

    def _step_filter(self, path, name) -> None:
        self._poll_filter_worker()
        self._filter_ok = False
        f = self._plot.get("filter")
        if not f:
            self._stage = "render"
            QTimer.singleShot(0, self, self._step)
            return
        try:
            error = _figure_image_filter_error(self._ctx, f, path)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        if error:
            self._log_filter_skip(name, error)
            self._stage = "render"
            QTimer.singleShot(0, self, self._step)
            return
        key = (path, (f.get("task_id"), f.get("gate_id")))
        cache = getattr(self._ctx, "_image_filter_cache", {}) or {}
        if key in cache:
            result = cache[key]
            if isinstance(result, str) or result is None:
                self._log_filter_skip(
                    name, result or "the selection could not be computed"
                )
            else:
                self._filter_ok = True
            self._stage = "render"
            QTimer.singleShot(0, self, self._step)
            return
        if path not in self._filter_logged:
            self._filter_logged.add(path)
            _figure_batch_log(
                self._ctx, self._task_id, f"{name}: applying filter…"
            )
        self._request_filter(path, f, key)
        QTimer.singleShot(100, self, self._step)

    def _log_filter_skip(self, name, reason) -> None:
        _figure_batch_log(
            self._ctx, self._task_id,
            f"{name}: filter not applied ({reason})",
        )

    def _request_filter(self, path, f, key) -> None:
        ctx = self._ctx
        pending = getattr(ctx, "_image_filter_pending", None)
        if pending is None:
            pending = {}
            ctx._image_filter_pending = pending
        if key in pending:
            return
        worker = ctx._image_filter_worker()
        gating_task = ctx._find_task_by_id(f.get("task_id"))
        gates = ctx._gating_gates_for(gating_task, path)
        stages = ctx._map_stages(f.get("task_id"), parquet_path=path)
        base_columns = set(
            ctx._column_index.get(ctx._rel_data_key(path), [])
        )
        entry = ctx._ensure_image_index(path) or {}
        manifest = entry.get("manifest") or {}
        height = int(round(
            float(manifest.get("ymax", 0)) - float(manifest.get("ymin", 0))
        )) + 1
        width = int(round(
            float(manifest.get("xmax", 0)) - float(manifest.get("xmin", 0))
        )) + 1
        blocks = [info["block"] for info in manifest.get("levels", [])]
        pending[key] = True
        worker.request(
            key, path, gates, f.get("gate_id"), stages, base_columns,
            height, width, blocks,
            origin=(manifest.get("xmin", 0), manifest.get("ymin", 0)),
        )

    def _step_render(self, path, name) -> None:
        try:
            widget = self._build_full_widget(path, name)
        except _FigureBatchCancelled:
            if self._closed:
                return
            _figure_batch_log(
                self._ctx, self._task_id, f"{name}: paused, not saved"
            )
            self._stage = "filter"
            return
        except Exception as exc:  # noqa: BLE001
            self._fail(name, exc)
            return
        if self._closed:
            _figure_batch_widget_discard(widget)
            return
        # A Pause clicked while the image was rasterised is delivered here;
        # the file is abandoned unsaved and restarted on Continue.
        QApplication.processEvents()
        if self._paused or self._closed:
            _figure_batch_widget_discard(widget)
            _figure_batch_log(
                self._ctx, self._task_id, f"{name}: paused, not saved"
            )
            self._stage = "filter"
            return
        self._widget = widget
        self._stage = "export"
        QTimer.singleShot(0, self, self._step)

    # Output rows composed per event-loop turn. Bands keep the window
    # responsive while a very large image is rasterised.
    _BAND_PIXELS = 320

    def _hidden_plot(self, plot):
        ctx = self._ctx
        widget = _widgets_plot_renderer._figure_make_plot_widget(ctx, plot)
        legend = _widgets_plot_renderer._figure_attach_legend(ctx, widget)
        widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        if legend is not None:
            # The legend is created without a parent; left top-level it would
            # be shown as its own small window for the hidden export plot.
            legend.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            legend.setParent(widget)
        widget.show()
        return widget

    def _build_full_widget(self, path, name):
        ctx = self._ctx
        plot = copy.deepcopy(self._plot)
        plot["file"] = path
        plot["file_name"] = name
        if not (self._filter_ok and plot.get("filter")):
            plot["filter"] = None
        entry = ctx._ensure_image_index(path) or {}
        manifest = entry.get("manifest") or {}
        if not manifest:
            raise RuntimeError("no image index; re-import this file")
        xmin = float(manifest["xmin"])
        ymin = float(manifest["ymin"])
        img_w = int(round(float(manifest["xmax"]) - xmin)) + 1
        img_h = int(round(float(manifest["ymax"]) - ymin)) + 1
        resolution = float(self._resolution_field.value())
        target_w = max(1, int(round(img_w * resolution)))
        target_h = max(1, int(round(img_h * resolution)))
        comp = self._hidden_plot(plot)
        try:
            extra_w, extra_h = self._measure_chrome(comp, plot)
            rgba, rendered = self._compose_bands(
                comp, plot, manifest, xmin, ymin,
                target_w, target_h, extra_w, extra_h,
            )
        finally:
            _figure_batch_widget_discard(comp)
        if rgba is None:
            raise _FigureBatchCancelled()
        widget = self._hidden_plot(plot)
        self._install_image(
            widget, plot, manifest, rgba, rendered,
            target_w, target_h, extra_w, extra_h,
        )
        self._log_missing_channels(name, plot, rendered)
        return widget

    def _measure_chrome(self, widget, plot):
        """Width/height of the axes, title and text around the ViewBox."""
        widget.resize(320, 240)
        widget.show()
        self._render_clone(self._ctx, plot, widget)
        rect = widget.getPlotItem().getViewBox().sceneBoundingRect()
        return (widget.width() - rect.width(),
                widget.height() - rect.height())

    def _compose_bands(self, widget, plot, manifest, xmin, ymin,
                       target_w, target_h, extra_w, extra_h):
        """Rasterise the whole image, one horizontal band per loop turn."""
        import math

        import numpy as np

        ctx = self._ctx
        img_w_data = float(manifest["xmax"]) - xmin + 1.0
        img_h_data = float(manifest["ymax"]) - ymin + 1.0
        resolution = float(self._resolution_field.value())
        full = np.zeros((target_h, target_w, 4), dtype=np.uint8)
        rendered = set()
        vb = widget.getPlotItem().getViewBox()
        vb.disableAutoRange()
        # The on-screen aspect lock only matters for display; without it each
        # band's view range is exactly the rows requested here.
        vb.setAspectLocked(False)
        bands = max(1, int(math.ceil(target_h / float(self._BAND_PIXELS))))
        for index in range(bands):
            if self._closed or self._paused:
                return None, rendered
            row0 = int(round(index * target_h / bands))
            row1 = int(round((index + 1) * target_h / bands))
            if row1 <= row0:
                continue
            y0 = ymin + row0 / resolution
            y1 = min(ymin + img_h_data, ymin + row1 / resolution)
            widget.resize(
                max(1, int(round(target_w + extra_w))),
                max(1, int(round((row1 - row0) + extra_h))),
            )
            vb.setRange(
                xRange=(xmin, xmin + img_w_data),
                yRange=(y0, y1), padding=0,
            )
            self._render_clone(ctx, plot, widget)
            data = getattr(widget, "_img_data", None)
            image = getattr(widget, "_img_item", None)
            if data is not None and image is not None:
                # The item transform carries the data rect set by setRect;
                # scene coordinates would already be scaled by the view.
                rect = image.transform().mapRect(image.boundingRect())
                block = self._resample_band(
                    data, rect, xmin, ymin, row0, row1,
                    target_w, resolution,
                )
                if block is not None:
                    full[row0:row1, :, :] = block
                probe = getattr(widget, "_image_probe", None) or {}
                for layer in probe.get("layers") or []:
                    rendered.add(str(layer.get("channel")))
            # Keep the window alive between bands.
            QApplication.processEvents()
        return full, rendered

    @staticmethod
    def _resample_band(data, rect, xmin, ymin, row0, row1,
                       target_w, resolution):
        """Average one band raster into the target pixel grid.

        The renderer's cells are not guaranteed to match the output pixels
        (its spacing comes from the widget size, and a pyramid level may be
        coarser), so copying them 1:1 would place the band at the wrong
        scale — at low resolutions that split the image apart. Each target
        pixel averages every source cell whose centre it covers.
        """
        import numpy as np

        if rect is None or rect.width() <= 0 or rect.height() <= 0:
            return None
        src_h, src_w = int(data.shape[0]), int(data.shape[1])
        if src_h <= 0 or src_w <= 0:
            return None
        y_edges = (
            (ymin + np.arange(row0, row1 + 1, dtype="float64") / resolution)
            - rect.top()
        ) / rect.height() * src_h
        x_edges = (
            (xmin + np.arange(target_w + 1, dtype="float64") / resolution)
            - rect.left()
        ) / rect.width() * src_w
        r0 = np.clip(np.floor(y_edges[:-1]).astype(np.int64), 0, src_h)
        r1 = np.clip(np.ceil(y_edges[1:]).astype(np.int64), 0, src_h)
        c0 = np.clip(np.floor(x_edges[:-1]).astype(np.int64), 0, src_w)
        c1 = np.clip(np.ceil(x_edges[1:]).astype(np.int64), 0, src_w)
        ok_rows = r1 > r0
        ok_cols = c1 > c0
        if not ok_rows.any() or not ok_cols.any():
            return None
        r1 = np.maximum(r1, r0)
        c1 = np.maximum(c1, c0)
        values = data.astype(np.float64, copy=False)
        cum = np.empty((src_h + 1, src_w + 1, data.shape[2]), dtype=np.float64)
        cum[0, :, :] = 0.0
        cum[:, 0, :] = 0.0
        cum[1:, 1:, :] = values.cumsum(axis=0).cumsum(axis=1)
        sums = (
            cum[np.ix_(r1, c1)] - cum[np.ix_(r0, c1)]
            - cum[np.ix_(r1, c0)] + cum[np.ix_(r0, c0)]
        )
        counts = (r1 - r0)[:, None] * (c1 - c0)[None, :]
        block = sums / np.maximum(counts, 1)[..., None]
        block[~ok_rows, :, :] = 0.0
        block[:, ~ok_cols, :] = 0.0
        return np.clip(block, 0.0, 255.0).astype(np.uint8)

    def _install_image(self, widget, plot, manifest, rgba, rendered,
                       target_w, target_h, extra_w, extra_h) -> None:
        import pyqtgraph as pg

        xmin = float(manifest["xmin"])
        ymin = float(manifest["ymin"])
        xmax = float(manifest["xmax"])
        ymax = float(manifest["ymax"])
        img = pg.ImageItem(axisOrder="row-major")
        widget.addItem(img)
        img.setImage(rgba, autoLevels=False)
        widget._img_data = rgba
        img.setRect(QRectF(xmin, ymin, xmax - xmin + 1, ymax - ymin + 1))
        widget._img_item = img
        widget._img_path = plot.get("file")
        widget._img_fitted = True
        widget._img_extent = (xmin, xmax, ymin, ymax)
        widget.resize(max(1, int(round(target_w + extra_w))),
                      max(1, int(round(target_h + extra_h))))
        widget.show()
        vb = widget.getPlotItem().getViewBox()
        vb.setAspectLocked(True)
        vb.disableAutoRange()
        vb.setRange(xRange=(xmin, xmax), yRange=(ymin, ymax), padding=0)
        _widgets_plot_renderer._figure_apply_display_options(
            self._ctx, plot, widget
        )
        layers = [
            {
                "parameter": layer.get("parameter"),
                "color": tuple(layer.get("color", (255, 255, 255))),
                "name": str(layer.get("name") or layer.get("parameter")),
            }
            for layer in plot.get("layers") or []
            if layer.get("visible", True)
            and str(layer.get("parameter")) in rendered
        ]
        _figure_update_image_legend(
            self._ctx, widget, layers,
            show=plot.get("show_legend", True),
        )
        legend = getattr(widget, "_legend_widget", None)
        if legend is not None:
            legend.adjustSize()
            legend.resize(legend.sizeHint())

    def _render_clone(self, ctx, plot, widget) -> None:
        with _defer_gc():
            _widgets_plot_renderer._figure_render_image(
                ctx, plot, widget,
                column_transforms={}, task_id=self._task_id,
            )

    def _log_missing_channels(self, name, plot, rendered) -> None:
        for layer in plot.get("layers") or []:
            if not layer.get("visible", True):
                continue
            channel = layer.get("parameter")
            if channel and str(channel) not in rendered:
                _figure_batch_log(
                    self._ctx, self._task_id,
                    f"{name}: channel '{channel}' not available; "
                    "saved with the remaining channels",
                )

    def _step_export(self, path, name) -> None:
        widget = self._widget
        if widget is None:
            self._stage = "render"
            QTimer.singleShot(0, self, self._step)
            return
        folder = Path(self._folder_field.text().strip())
        final_path = self._output_path(folder, name)
        temp_path = folder / f".{final_path.stem}.{uuid4().hex[:8]}.part.pdf"
        self._temp_path = temp_path
        try:
            ok = _widgets_plot_export._plot_export_pdf(
                widget, str(temp_path), raster_scale=1.0
            )
        except Exception as exc:  # noqa: BLE001
            ok = False
            error = str(exc)
        else:
            error = ""
        if self._closed:
            _figure_batch_safe_unlink(temp_path)
            self._temp_path = None
            return
        # Deliver a Pause/Close clicked while the PDF was being written; a
        # paused file is discarded and restarted on Continue.
        QApplication.processEvents()
        if self._paused or self._closed:
            _figure_batch_safe_unlink(temp_path)
            self._temp_path = None
            _figure_batch_widget_discard(widget)
            self._widget = None
            self._stage = "filter"
            _figure_batch_log(
                self._ctx, self._task_id, f"{name}: paused, not saved"
            )
            return
        if not ok:
            _figure_batch_safe_unlink(temp_path)
            self._temp_path = None
            _figure_batch_widget_discard(widget)
            self._widget = None
            self._fail(name, error or "could not write the PDF")
            return
        try:
            os.replace(temp_path, final_path)
        except OSError as exc:
            _figure_batch_safe_unlink(temp_path)
            self._temp_path = None
            _figure_batch_widget_discard(widget)
            self._widget = None
            self._fail(name, exc)
            return
        self._temp_path = None
        _figure_batch_widget_discard(widget)
        self._widget = None
        self._saved.append(str(final_path))
        from time import perf_counter
        elapsed = perf_counter() - (self._file_started or perf_counter())
        _figure_batch_log(
            self._ctx, self._task_id,
            f"Saved {self._index + 1}/{len(self._queue)}: "
            f"{final_path.name} ({elapsed:.1f} s)",
        )
        self._status.setText(
            f"{len(self._saved)} / {len(self._queue)} saved"
            + (f", {len(self._failed)} failed" if self._failed else "")
        )
        self._index += 1
        self._stage = "filter"
        QTimer.singleShot(0, self, self._step)

    def _output_path(self, folder: Path, name: str) -> Path:
        suffix = self._suffix_field.text().strip()
        base = _widgets_plot_export._plot_export_safe_name(f"{name}{suffix}")
        path = folder / f"{base}.pdf"
        index = 2
        while path.exists():
            path = folder / f"{base} ({index}).pdf"
            index += 1
        return path

    def _fail(self, name, exc) -> None:
        self._failed.append((name, str(exc)))
        _figure_batch_log(
            self._ctx, self._task_id, f"Failed: {name}: {exc}"
        )
        self._index += 1
        self._stage = "filter"
        QTimer.singleShot(0, self, self._step)

    def _finish(self) -> None:
        self._running = False
        self._paused = False
        self._stage = "filter"
        self._set_buttons()
        message = f"Batch finished: {len(self._saved)} file(s) saved"
        if self._failed:
            message += f", {len(self._failed)} failed"
        _figure_batch_log(self._ctx, self._task_id, message)
        self._status.setText(message)

    # -- close -------------------------------------------------------------
    def _confirm_close(self) -> bool:
        all_saved = (
            bool(self._queue)
            and self._index >= len(self._queue)
            and not self._failed
        )
        if all_saved:
            QMessageBox.information(
                self, "Save batch",
                "All files have been saved. The window can be closed.",
            )
            return True
        reply = QMessageBox.warning(
            self, "Save batch",
            "Not every file has been saved.\n"
            "PDFs that were already written are kept, but this window's "
            "settings and progress will be lost.\n\nClose anyway?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if not self._confirm_close():
            event.ignore()
            return
        self._closed = True
        self._running = False
        _figure_batch_safe_unlink(self._temp_path)
        self._temp_path = None
        if self._widget is not None:
            _figure_batch_widget_discard(self._widget)
            self._widget = None
        windows = getattr(self._ctx, "_figure_batch_windows", None)
        if windows is not None and windows.get(self._task_id) is self:
            windows.pop(self._task_id, None)
        _figure_batch_lock(self._ctx, self._task_id, False)
        event.accept()


def _figure_batch_open(ctx, page, index: int) -> None:
    """Open (or raise) the batch window for one image plot."""
    if not (0 <= index < len(page._fig_plots)):
        return
    plot = page._fig_plots[index]
    if plot.get("type") != "image":
        return
    task_id = str(page._fig_task_id)
    windows = getattr(ctx, "_figure_batch_windows", None)
    if windows is None:
        windows = {}
        ctx._figure_batch_windows = windows
    existing = windows.get(task_id)
    if existing is not None and not existing.is_closed():
        existing.show()
        existing.raise_()
        existing.activateWindow()
        return
    dialog = _FigureBatchDialog(ctx, task_id, plot, ctx.host)
    windows[task_id] = dialog
    _figure_batch_lock(ctx, task_id, True)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def _figure_update_save_btn(ctx, page) -> None:
    page._fig_save_btn.setEnabled(page._fig_dirty and not page._fig_locked)


def _figure_reorder(ctx, page, index: int, scene_pos) -> None:
    plots = page._fig_plots
    cards = page._fig_cards
    _figure_clear_drop_marker(ctx, page)
    if not (0 <= index < len(plots)):
        return
    new_index = _figure_drop_index(ctx, page, index, scene_pos)
    if new_index == index:
        _figure_relayout(ctx, page)
        return
    # A dragged card joins the row it is dropped into: a manual line break
    # it carried must not follow it, or it would stay on a row of its own.
    # Press Enter afterwards to start a new row at that card.
    plots[index]["break_before"] = False
    plots.insert(new_index, plots.pop(index))
    cards.insert(new_index, cards.pop(index))
    for i, card in enumerate(cards):
        card.set_index(i)
    page._fig_selected = [new_index]
    _figure_relayout(ctx, page)
    _figure_mark_dirty(ctx, page)


def _figure_drop_marker_pos(ctx, page, index: int, scene_pos):
    """Return (x, y, w, h) of the slot the dragged card would land in."""
    if not page._fig_cards:
        return None
    new_index = _figure_drop_index(ctx, page, index, scene_pos)
    # Simulate the drop (the dragged card loses its line break, exactly as
    # _figure_reorder does) and read back its final flow position.
    plots = [dict(p) for p in page._fig_plots]
    cards = list(page._fig_cards)
    if not (0 <= index < len(plots)) or not (0 <= index < len(cards)):
        return None
    dragged_plot = plots.pop(index)
    dragged_card = cards.pop(index)
    dragged_plot["break_before"] = False
    new_index = max(0, min(new_index, len(plots)))
    plots.insert(new_index, dragged_plot)
    cards.insert(new_index, dragged_card)
    positions = _figure_flow_positions(ctx, cards, plots)
    if not (0 <= new_index < len(positions)):
        return None
    return positions[new_index]


def _figure_drag_preview(ctx, page, index: int, scene_pos) -> None:
    """Show the insertion slot while a card is being dragged."""
    marker = getattr(page, "_fig_drop_marker", None)
    where = _figure_drop_marker_pos(ctx, page, index, scene_pos)
    if where is None:
        return
    x, y, w, h = where
    if marker is None:
        marker = QGraphicsRectItem()
        pen = QPen(QColor("#4285f4"), 2)
        pen.setStyle(Qt.PenStyle.DashLine)
        marker.setPen(pen)
        marker.setBrush(QColor(66, 133, 244, 40))
        marker.setZValue(2)
        page._fig_scene.addItem(marker)
        page._fig_drop_marker = marker
    marker.setRect(QRectF(x, y, w, h))
    marker.show()


def _figure_clear_drop_marker(ctx, page) -> None:
    marker = getattr(page, "_fig_drop_marker", None)
    if marker is not None:
        page._fig_scene.removeItem(marker)
        page._fig_drop_marker = None


def _figure_flow_positions(ctx, cards, plots) -> list:
    """Compute (x, y, w, h) flow positions, wrapping on explicit line breaks."""
    margin, gap = 16, 12
    positions = []
    x, y, row_h = margin, margin, 0
    first = True
    for i, card in enumerate(cards):
        proxy = card.proxy()
        w = int(proxy.size().width())
        h = int(proxy.size().height())
        if not first and plots[i].get("break_before", False):
            x = margin
            y += row_h + gap
            row_h = 0
        positions.append((x, y, w, h))
        x += w + gap
        row_h = max(row_h, h)
        first = False
    return positions


def _figure_drop_index(ctx, page, index: int, scene_pos) -> int:
    """Compute the insertion index for the dragged card at `scene_pos`."""
    others_cards = [c for i, c in enumerate(page._fig_cards) if i != index]
    others_plots = [p for i, p in enumerate(page._fig_plots) if i != index]
    if not others_cards:
        return 0
    pos = _figure_flow_positions(ctx, others_cards, others_plots)
    px, py = scene_pos.x(), scene_pos.y()
    idx = 0
    for i, (x0, y0, w, h) in enumerate(pos):
        cx, cy = x0 + w / 2.0, y0 + h / 2.0
        if cy + h / 2.0 < py:
            idx = i + 1
        elif cy - h / 2.0 <= py:
            if cx < px:
                idx = i + 1
            else:
                break
        else:
            break
    return idx


def _figure_toggle_break(ctx, page, indices) -> None:
    """Toggle a line break before each selected plot (like pressing Enter)."""
    changed = False
    for index in indices:
        if 0 <= index < len(page._fig_plots):
            p = page._fig_plots[index]
            p["break_before"] = not p.get("break_before", False)
            changed = True
    if changed:
        _figure_relayout(ctx, page)
        _figure_mark_dirty(ctx, page)


def _figure_card_context_menu(ctx, page, index, global_pos) -> None:
    """Right-click menu for a plot card (Duplicate / Delete / Permute)."""
    if not (0 <= index < len(page._fig_cards)):
        return
    if index not in page._fig_selected:
        _figure_set_selection(ctx, page, [index])
    selected = list(page._fig_selected)
    menu = QMenu(ctx.host)
    duplicate = menu.addAction("Duplicate")
    delete = menu.addAction("Delete")
    menu.addSeparator()
    permute = menu.addAction("Permute…")
    # Permute works on one template; with several selected it is ambiguous.
    permute.setEnabled(len(selected) == 1)
    permute.setToolTip(
        "Select a single plot to permute it across files, an axis or filters"
    )
    menu.addSeparator()
    save_as = menu.addAction("Save as…")
    save_as.setToolTip(
        "Save this plot as currently shown (zoom included): an editable PDF "
        "with vector axes and text, or a PNG/JPEG image"
    )
    save_batch = None
    clicked_plot = (
        page._fig_plots[index] if index < len(page._fig_plots) else {}
    )
    if len(selected) == 1 and clicked_plot.get("type") == "image":
        save_batch = menu.addAction("Save batch…")
        save_batch.setToolTip(
            "Save this image plot as one full-image PDF per data file"
        )
    _debug_log(f"card menu: index={index} selected={selected} plots={len(page._fig_plots)}")
    chosen = menu.exec(global_pos)
    _debug_log(f"card menu chose: {chosen.text() if chosen is not None else None}")
    if chosen is None:
        return
    if chosen is duplicate:
        _figure_duplicate_selected(ctx, page)
    elif chosen is delete:
        _figure_delete_selected(ctx, page)
    elif chosen is permute:
        _figure_permute(ctx, page, selected[0])
    elif chosen is save_as:
        _figure_save_plot_as(ctx, page, index)
    elif save_batch is not None and chosen is save_batch:
        _figure_batch_open(ctx, page, index)


def _figure_export_name(plot_dict: dict) -> str:
    """A readable default filename for one plot."""
    parts = []
    file_name = plot_dict.get("file_name")
    if file_name:
        parts.append(Path(str(file_name)).stem)
    if plot_dict.get("type") == "image":
        parts.append("image")
    else:
        x_name = plot_dict.get("x")
        y_name = plot_dict.get("y")
        if x_name:
            parts.append(str(x_name))
        if y_name:
            parts.append(f"vs {y_name}")
    return " ".join(parts) or "plot"


def _figure_save_plot_as(ctx, page, index: int) -> None:
    """Save one plot exactly as it is currently displayed."""
    if not (0 <= index < len(page._fig_cards)):
        return
    plot_dict = (
        page._fig_plots[index] if index < len(page._fig_plots) else {}
    )
    try:
        path = _widgets_plot_export._plot_export_save(
            page._fig_cards[index].plot_widget(),
            ctx.host,
            _figure_export_name(plot_dict),
        )
    except Exception as exc:  # noqa: BLE001 - report, never break the page
        _log_exception(exc)
        QMessageBox.critical(
            ctx.host, "Save Plot As", f"Could not save the plot:\n{exc}"
        )
        return
    if path:
        _debug_log(f"figure saved plot: {path}")


def _figure_scroll_to(ctx, page, index) -> None:
    """Make a card visible: new cards often land outside the viewport."""
    view = getattr(page, "_fig_view", None)
    if view is None or not (0 <= index < len(page._fig_cards)):
        return
    proxy = page._fig_cards[index].proxy()
    if proxy is None:
        return
    view.ensureVisible(proxy, 48, 48)


def _figure_insert_plot(ctx, page, plot_dict, target: int) -> int:
    """Create a card for `plot_dict` and place it at `target`."""
    page._fig_plots.append(plot_dict)
    index = _figure_new_card(ctx, page, plot_dict)
    target = max(0, min(int(target), len(page._fig_plots) - 1))
    if target != index:
        page._fig_plots.insert(target, page._fig_plots.pop(index))
        page._fig_cards.insert(target, page._fig_cards.pop(index))
        for i, card in enumerate(page._fig_cards):
            card.set_index(i)
        _figure_relayout(ctx, page)
    return target


def _figure_duplicate_selected(ctx, page) -> None:
    """Copy every selected plot, inserting the copies to their right."""
    indices = sorted(set(page._fig_selected))
    if not indices:
        return
    target = indices[-1] + 1
    for offset, index in enumerate(indices):
        if not (0 <= index < len(page._fig_plots)):
            continue
        clone = copy.deepcopy(page._fig_plots[index])
        clone["break_before"] = False
        _figure_insert_plot(ctx, page, clone, target + offset)
    _figure_mark_dirty(ctx, page)
    _figure_set_selection(ctx,
        page, list(range(target, target + len(indices)))
    )
    _figure_scroll_to(ctx, page, target)


def _figure_permute(ctx, page, index) -> None:
    """Generate copies of one plot across a file/axis/filter dimension."""
    if not (0 <= index < len(page._fig_plots)):
        return
    plot = page._fig_plots[index]
    records = _data_files._available_files(ctx, page._fig_task_id)
    files = [
        (rec.get("parquet"), rec.get("name"))
        for rec in records
        if rec.get("parquet")
    ]
    rec = _widgets_plot_renderer._figure_record(ctx, plot.get("file"))
    columns = (
        _data_columns._columns_for(ctx, rec.get("parquet"), page._fig_task_id) if rec else []
    )
    filters = _figure_filter_options(ctx, page._fig_task_id)
    _debug_log(
        f"permute open: type={plot.get('type')} files={len(files)} "
        f"columns={len(columns)} filters={len(filters)}"
    )
    dialog = ctx._figure_permute_dialog(
        plot.get("type"), files, columns, filters
    )
    result = dialog.exec()
    dimension = dialog.dimension()
    values = dialog.values()
    _debug_log(
        f"permute result={int(result)} dim={dimension!r} values={len(values)} "
        f"new_row={dialog.new_row()} accepted={result == QDialog.DialogCode.Accepted}"
    )
    if result != QDialog.DialogCode.Accepted:
        return
    if not dimension or not values:
        QMessageBox.information(
            ctx.host,
            "Permute",
            "No values were selected, so nothing was created.",
        )
        return
    new_row = dialog.new_row()
    target = index + 1
    try:
        for offset, value in enumerate(values):
            clone = copy.deepcopy(plot)
            if dimension == _FigurePermuteDialog.FILE:
                path, name = value
                clone["file"] = path
                clone["file_name"] = name
            elif dimension == _FigurePermuteDialog.X_AXIS:
                clone["x"] = value
                clone["last_x"] = value
            elif dimension == _FigurePermuteDialog.Y_AXIS:
                clone["y"] = value
                clone["last_y"] = value
            elif dimension == _FigurePermuteDialog.FILTER:
                clone["filter"] = dict(value)
            clone["break_before"] = bool(new_row)
            _figure_insert_plot(ctx, page, clone, target + offset)
    except Exception as exc:  # noqa: BLE001
        _log_exception(exc)
        QMessageBox.critical(
            ctx.host, "Permute", f"Could not create the plots:\n{exc}"
        )
        return
    _figure_mark_dirty(ctx, page)
    _figure_set_selection(ctx, page, list(range(target, target + len(values))))
    _figure_scroll_to(ctx, page, target)
    _debug_log(
        f"permute done: plots={len(page._fig_plots)} "
        f"cards={len(page._fig_cards)} selected={page._fig_selected}"
    )


def _figure_delete_selected(ctx, page) -> None:
    """Delete every currently selected plot."""
    indices = sorted(
        set(i for i in page._fig_selected if 0 <= i < len(page._fig_plots)),
        reverse=True,
    )
    if not indices:
        return
    for index in indices:
        page._fig_plots.pop(index)
        card = page._fig_cards.pop(index)
        proxy = card.proxy()
        page._fig_scene.removeItem(proxy)
        proxy.deleteLater()
    for i, c in enumerate(page._fig_cards):
        c.set_index(i)
    if page._fig_cards:
        page._fig_selected = [min(indices[-1], len(page._fig_cards) - 1)]
        _figure_relayout(ctx, page)
        _figure_set_selection(ctx, page, page._fig_selected)
    else:
        page._fig_selected = []
        _figure_relayout(ctx, page)
        _figure_rebuild_settings(ctx, page)
    _figure_mark_dirty(ctx, page)


def _figure_relayout(ctx, page) -> None:
    """Flow-layout the cards (Word-like): one row, wrapped by line breaks."""
    positions = _figure_flow_positions(ctx, page._fig_cards, page._fig_plots)
    for (x, y, w, h), card in zip(positions, page._fig_cards):
        card.proxy().setPos(x, y)
    _figure_update_scene_rect(ctx, page)


def _figure_update_scene_rect(ctx, page) -> None:
    if not page._fig_cards:
        page._fig_scene.setSceneRect(0, 0, 800, 600)
        return
    rect = page._fig_scene.itemsBoundingRect()
    page._fig_scene.setSceneRect(rect.adjusted(-16, -16, 16, 16))


def _figure_add_plot(ctx, page, ptype: str) -> None:
    """Append a new plot (scatter or histogram) and select it."""
    records = _data_files._available_files(ctx, page._fig_task_id)
    rec = records[0] if records else None
    columns = _data_columns._columns_for(ctx,
        rec.get("parquet"), page._fig_task_id
    ) if rec else []
    x = columns[0] if columns else None
    y = columns[1] if len(columns) > 1 else x
    if ptype == "image":
        # Image plots default to coloring by the first non-coordinate channel.
        color_mode = "parameter"
        color_param = next((c for c in columns if c not in ("x", "y")), None)
    elif ptype == "overlay":
        # Overlay scatter colors by layer; no parameter coloring.
        color_mode = "overlay"
        color_param = None
    else:
        color_mode = "density"
        color_param = x
    plot_dict = {
        "type": ptype,
        "file": rec.get("parquet") if rec else None,
        "file_name": rec.get("name") if rec else None,
        "x": x,
        "y": y if _is_scatter_plot(ptype) else None,
        "last_x": x,
        "last_y": y if _is_scatter_plot(ptype) else None,
        "color_mode": color_mode,
        "color_param": color_param,
        "last_color_param": color_param,
        "palette": _default_palette(),
        "layers": (
            [{"parameter": color_param, "color": (255, 255, 255),
              "name": str(color_param), "visible": True}]
            if ptype == "image" and color_param else []
        ),
        "xmin": None,
        "xmax": None,
        "ymin": None,
        "ymax": None,
        **(
            {"x_range_mode": "scale", "y_range_mode": "auto"}
            if ptype == "histogram"
            else (
                {"x_range_mode": "scale", "y_range_mode": "scale"}
                if ptype in ("scatter", "overlay")
                else {}
            )
        ),
        "break_before": False,
        "show_axes": True,
        "show_axis_names": True,
        "show_indices": True,
        "show_sample_name": True,
        "point_size": 4,
        "fixed_point_size": False,
        "bins": 20,
        "hist_mode": "histogram",
        "hist_color": (0, 0, 200),
        "curve_color": (200, 40, 40),
        "solid_color": (0, 0, 200),
        "filter": None,
        "size": _figure_default_size(ptype),
    }
    page._fig_plots.append(plot_dict)
    index = _figure_new_card(ctx, page, plot_dict)
    _figure_mark_dirty(ctx, page)
    _figure_select(ctx, page, index)
    _figure_scroll_to(ctx, page, index)


def _figure_add_nxn(ctx, page) -> None:
    """Add a lower-triangle scatter matrix for a set of variables."""
    records = [
        rec for rec in _data_files._available_files(ctx, page._fig_task_id)
        if rec.get("parquet")
    ]
    if not records:
        QMessageBox.information(
            ctx.host, "Add N×N Plot", "No data file is available."
        )
        return
    # Candidate variables: everything visible to this Figure module, i.e.
    # the union over every file (upstream generated columns included).
    file_columns = {}
    columns = []
    for rec in records:
        cols = _data_columns._columns_for(ctx, rec.get("parquet"), page._fig_task_id)
        file_columns[rec.get("parquet")] = cols
        for name in cols:
            if name not in columns:
                columns.append(name)
    if len(columns) < 2:
        QMessageBox.information(
            ctx.host, "Add N×N Plot",
            "This Figure module has fewer than two variables.",
        )
        return

    def summary(count: int) -> str:
        if count < 2:
            return "Select at least 2 variables"
        return f"{count} variables → {count * (count - 1) // 2} plots"

    chosen = _widgets_picker._pick_items_dialog(ctx,
        "Add N×N Plot", columns, [], "Filter variables…",
        reorder=True, summary=summary,
    )
    if chosen is None:
        return
    if len(chosen) < 2:
        QMessageBox.information(
            ctx.host, "Add N×N Plot", "Select at least two variables."
        )
        return
    # Use the file that actually has every chosen variable: the selected
    # plot's file when possible, otherwise the first one that fits.
    record = None
    if page._fig_selected:
        index = page._fig_selected[0]
        if 0 <= index < len(page._fig_plots):
            candidate = _widgets_plot_renderer._figure_record(ctx,
                page._fig_plots[index].get("file")
            )
            path = candidate.get("parquet") if candidate else None
            if path and all(c in file_columns.get(path, []) for c in chosen):
                record = candidate
    if record is None:
        record = next(
            (
                rec for rec in records
                if all(
                    c in file_columns.get(rec.get("parquet"), [])
                    for c in chosen
                )
            ),
            records[0],
        )
    total = len(chosen) * (len(chosen) - 1) // 2
    if total > 100:
        reply = QMessageBox.question(
            ctx.host,
            "Add N×N Plot",
            f"{len(chosen)} variables create {total} plots.\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

    limit = int(_setting("plot", "nxn_max_points", 5000) or 5000)
    plots = []
    for row in range(1, len(chosen)):
        for column in range(row):
            plots.append({
                "type": "scatter",
                "file": record.get("parquet"),
                "file_name": record.get("name"),
                "x": chosen[column],
                "last_x": chosen[column],
                "y": chosen[row],
                "last_y": chosen[row],
                "color_mode": "density",
                "color_param": chosen[column],
                "last_color_param": chosen[column],
                "palette": _default_palette(),
                "layers": [],
                "xmin": None,
                "xmax": None,
                "ymin": None,
                "ymax": None,
                "x_range_mode": "scale",
                "y_range_mode": "scale",
                # Each matrix row starts its own line of cards.
                "break_before": column == 0,
                "show_axes": True,
                "show_axis_names": True,
                # A matrix would be unreadable with every label on.
                "show_indices": False,
                "show_sample_name": False,
                "point_size": 4,
                "fixed_point_size": False,
                "bins": 20,
                "hist_mode": "histogram",
                "hist_color": (0, 0, 200),
                "curve_color": (200, 40, 40),
                "solid_color": (0, 0, 200),
                "filter": None,
                "size": _figure_default_size("scatter"),
                # Matrix plots are one of many: keep fewer points.
                "max_points": limit,
            })
    _figure_add_batch(ctx, page, plots)


def _figure_add_batch(ctx, page, plots) -> None:
    """Create many cards at once and draw them over several event turns."""
    if not plots:
        return
    first = len(page._fig_cards)
    for plot in plots:
        page._fig_plots.append(plot)
        _figure_new_card(ctx, page, plot, render=False)
    _figure_relayout(ctx, page)
    _figure_mark_dirty(ctx, page)
    _figure_set_selection(ctx,
        page, list(range(first, first + len(plots)))
    )
    _figure_scroll_to(ctx, page, first)
    _figure_render_queue(ctx,
        page, list(range(first, first + len(plots)))
    )
    _debug_log(f"nxn added: plots={len(page._fig_plots)} batch={len(plots)}")


def _figure_render_queue(ctx, page, indices) -> None:
    """Draw plot cards in small batches so the window stays responsive."""
    indices = [i for i in indices if 0 <= i < len(page._fig_cards)]
    if not indices:
        return
    existing = getattr(page, "_fig_batch_timer", None)
    if existing is not None:
        existing.stop()
        existing.deleteLater()
    state = {"queue": list(indices), "total": len(indices)}
    page._fig_batch_state = state

    def step() -> None:
        queue = state["queue"]
        batch = queue[:2]
        del queue[:2]
        for i in batch:
            if not (0 <= i < len(page._fig_plots) and i < len(page._fig_cards)):
                continue
            try:
                _widgets_plot_renderer._figure_render(ctx,
                    page._fig_plots[i],
                    page._fig_cards[i].plot_widget(),
                    column_transforms=page._fig_column_transforms,
                    task_id=page._fig_task_id,
                )
            except Exception as exc:  # noqa: BLE001
                _log_exception(exc)
        # Paint the visible cards now: letting Qt coalesce the paints
        # would repaint every new card in one long blocking pass.
        view = getattr(page, "_fig_view", None)
        if view is not None:
            view.viewport().repaint()
        done = state["total"] - len(queue)
        _figure_update_progress(ctx, page, done, state["total"])
        ctx.statusBar().showMessage(
            f"Building plots: {done} / {state['total']}"
        )
        if not queue:
            timer.stop()
            _figure_update_progress(ctx, page, 0, 0)
            ctx.statusBar().showMessage("Plots ready", 3000)

    timer = QTimer(page)
    timer.setInterval(0)
    timer.timeout.connect(step)
    page._fig_batch_timer = timer
    timer.start()


def _figure_update_progress(ctx, page, done, total) -> None:
    label = getattr(page, "_fig_progress", None)
    button = getattr(page, "_fig_cancel_btn", None)
    if label is not None:
        label.setText(f"Rendering {done} / {total}" if total else "")
    if button is not None:
        button.setVisible(bool(total))


def _figure_cancel_rendering(ctx, page) -> None:
    """Stop the queued plot batch (plots already drawn stay)."""
    timer = getattr(page, "_fig_batch_timer", None)
    if timer is not None:
        timer.stop()
    state = getattr(page, "_fig_batch_state", None)
    if state is not None:
        for index in state["queue"]:
            if 0 <= index < len(page._fig_cards):
                widget = page._fig_cards[index].plot_widget()
                widget._fig_cancelled = True
                widget.clear()
                widget.setTitle(
                    "Cancelled", color="#6b7785", size="10pt"
                )
        state["queue"].clear()
    _figure_update_progress(ctx, page, 0, 0)
    ctx.statusBar().showMessage("Plot rendering cancelled", 3000)


def _figure_bump_render_token(ctx, plot_widget) -> int:
    """Mark the plot's latest render request; older callbacks must not draw."""
    token = int(getattr(plot_widget, "_fig_render_token", 0)) + 1
    plot_widget._fig_render_token = token
    return token


def _figure_render_histogram_when_ready(ctx, plot_dict, plot_widget, transforms, mask, task_id, stages, token=None) -> None:
    if getattr(plot_widget, "_fig_cancelled", False):
        return
    if token is not None and getattr(
        plot_widget, "_fig_render_token", token
    ) != token:
        # The page switched plot type / file while the pool was loading.
        return
    _widgets_plot_renderer._figure_render_histogram(ctx,
        plot_dict, plot_widget, transforms, mask, task_id, stages
    )


def _figure_render_when_ready(ctx, plot_dict, plot_widget, transforms, mask, task_id, stages, token=None) -> None:
    if getattr(plot_widget, "_fig_cancelled", False):
        return
    if token is not None and getattr(
        plot_widget, "_fig_render_token", token
    ) != token:
        # The page switched plot type / file while the pool was loading.
        return
    _widgets_plot_renderer._figure_render_scatter(ctx,
        plot_dict, plot_widget, transforms, mask, task_id, stages
    )


def _figure_filter_options(ctx, figure_task_id):
    """Return [(display_name, {"task_id":..,"gate_id":..}), ...] for gates
    in gating modules strictly upstream of the figure module."""
    options = []
    for task in _data_files._task_chain(ctx, figure_task_id):
        if task.get("id") == figure_task_id:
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


def _figure_filter_mask(ctx, plot_dict, row_task_id=None):
    """Return (mask, error) for the plot's filter, or (None, None) when
    there is no filter (or it is trivially empty).

    `row_task_id` is the plotting module: the mask is reduced to the rows
    that module can see, so it lines up with its (possibly sampled) data.
    """
    import numpy as np

    f = plot_dict.get("filter")
    if not f:
        return None, None
    gating_task = ctx._find_task_by_id(f.get("task_id"))
    if gating_task is None:
        return None, "Filter module not found"
    rec = _widgets_plot_renderer._figure_record(ctx, plot_dict.get("file"))
    if rec is None:
        return None, "No data file"
    gates = _data_stores._gating_gates_for(ctx, gating_task, rec["parquet"])
    by_id = {g["id"]: g for g in gates}
    chain = []
    cur = by_id.get(f.get("gate_id"))
    while cur is not None:
        chain.append(cur)
        cur = by_id.get(cur.get("parent"))
    if not chain:
        return None, "Filter gate not found"
    needed = set()
    for g in chain:
        needed |= _gate_needed_columns(g, by_id)
    filter_task = f.get("task_id")
    values = _data_columns._column_data(ctx,
        filter_task, rec["parquet"], list(needed)
    )
    missing = needed - set(values)
    if missing:
        return None, "Filter parameter not in this file: " + ", ".join(
            sorted(str(m) for m in missing)
        )
    try:
        mask = _compute_gate_filter_mask(
            gates, f.get("gate_id"), rec["parquet"], {},
            existing=set(values), extra=values,
        )
    except Exception:
        return None, "Filter could not be applied"
    if mask is None:
        return None, "Filter could not be applied"
    if row_task_id:
        index = _data_sampling._subsample_row_index(ctx, row_task_id, rec["parquet"])
        if index is not None and len(mask) == _data_columns._data_row_count(ctx, rec["parquet"]):
            mask = np.asarray(mask)[index]
    return mask, None


def _figure_image_filter_error(ctx, f, parquet_path, check_columns=True):
    """Return an error string for an invalid filter, or None if it is valid.

    `check_columns=False` stops after the structural checks (module and gate
    exist) and skips reading the gate's data columns.  The asynchronous image
    renderer uses that: its filter worker reads the columns off the UI thread
    and reports any missing one, so opening a large filtered image never
    blocks on a full column read.
    """
    gating_task = ctx._find_task_by_id(f.get("task_id"))
    if gating_task is None:
        return "Filter module not found"
    gates = _data_stores._gating_gates_for(ctx, gating_task, parquet_path)
    by_id = {g["id"]: g for g in gates}
    chain = []
    cur = by_id.get(f.get("gate_id"))
    while cur is not None:
        chain.append(cur)
        cur = by_id.get(cur.get("parent"))
    if not chain:
        return "Filter gate not found"
    if len(chain) == 1 and chain[0].get("type") == "region":
        # A Region filter is purely spatial; the worker rasterises its rings
        # and no data column has to be read on the UI thread.
        return None
    if not check_columns:
        return None
    needed = set()
    for g in chain:
        needed |= _gate_needed_columns(g, by_id)
    values = _data_columns._column_data(ctx, f.get("task_id"), parquet_path, list(needed))
    missing = needed - set(values)
    if missing:
        return "Filter parameter not in this file: " + ", ".join(
            sorted(str(m) for m in missing)
        )
    return None


def _figure_update_image_legend(ctx, plot_widget, layers, show=True) -> None:
    """Update the colour legend shown beside an image plot."""
    widget = getattr(plot_widget, "_legend_widget", None)
    if widget is None:
        return
    if not show or not layers:
        widget.setVisible(False)
        return
    widget.set_layers(layers)
    widget.setVisible(True)


def _figure_image_refresh(ctx, page, plot_dict, plot_widget) -> None:
    _widgets_plot_renderer._figure_render_image(ctx,
        plot_dict, plot_widget,
        column_transforms=page._fig_column_transforms,
        task_id=page._fig_task_id,
    )


def _figure_image_filter_on_timer(ctx, page) -> None:
    """Poll the filter worker: cache finished masks and re-render matching plots."""
    worker = getattr(ctx, "_image_filter_worker_obj", None)
    if worker is None or not hasattr(page, "_fig_plots"):
        return
    completed = []
    for key, result in worker.poll():
        getattr(ctx, "_image_filter_cache", {})[key] = result
        getattr(ctx, "_image_filter_pending", {}).pop(key, None)
        completed.append(key)
    if not completed:
        return
    for i, p in enumerate(page._fig_plots):
        if p.get("type") != "image" or i >= len(page._fig_cards):
            continue
        rec = _widgets_plot_renderer._figure_record(ctx, p.get("file"))
        path = rec.get("parquet") if rec else None
        f = p.get("filter")
        if not f or not path:
            continue
        key = (path, (f.get("task_id"), f.get("gate_id")))
        if key in completed:
            _widgets_plot_renderer._figure_render_image(ctx,
                p, page._fig_cards[i].plot_widget(),
                column_transforms=page._fig_column_transforms,
                task_id=page._fig_task_id,
            )


# A channel histogram only needs its shape and percentiles, so a few hundred
# thousand sampled rows are enough — and reading them costs milliseconds even
# on a very large image, unlike the full column the old synchronous path read.
_FIG_HIST_ROWS = 400_000
_FIG_HIST_CACHE_LIMIT = 8

# Crops kept for instant redraws (colour changes, a filtered re-render, a
# return to the previous view).  This is a soft limit: crops that any plot's
# current view still needs are never evicted, so an image with more layers
# than this still gathers all of them (see _figure_raster_poll).
_FIG_RASTER_CACHE_LIMIT = 32


def _figure_raster_track_waiting(page, widget) -> None:
    """Remember that this plot is waiting for a background raster."""
    for ref in page._fig_raster_waiting:
        if ref() is widget:
            return
    try:
        page._fig_raster_waiting.append(weakref.ref(widget))
    except TypeError:
        pass


def _figure_raster_get(ctx, page, widget, key, job):
    """Raster for one image layer, or None while the worker reads it.

    The renderer calls this once per visible layer; a hit is drawn at once,
    a miss schedules the read and asks for a redraw when it arrives.
    """
    # Record every key of this view, hits included: the eviction policy must
    # protect everything the plot is showing, not only what it is loading.
    keys = getattr(widget, "_fig_raster_keys", None)
    if keys is not None and key not in keys:
        keys.append(key)
    value = page._fig_raster_cache.get(key)
    if value is not None:
        page._fig_raster_lru[key] = None
        page._fig_raster_lru.move_to_end(key)
        return value
    page._fig_raster_users.setdefault(key, set()).add(id(widget))
    _figure_raster_track_waiting(page, widget)
    if key not in page._fig_raster_pending:
        page._fig_raster_pending[key] = True
        page._fig_raster_worker.request(key, job)
    return None


def _figure_raster_begin(ctx, page, widget) -> None:
    """Forget this plot's queued requests from its previous view.

    Zooming or panning produces a new crop on every step; letting the old
    requests run would queue up expensive reads of views nobody sees.
    """
    previous = getattr(widget, "_fig_raster_keys", None) or []
    widget._fig_raster_keys = []
    if not previous:
        return
    users = page._fig_raster_users
    pending = page._fig_raster_pending
    for key in previous:
        group = users.get(key)
        if group is not None:
            group.discard(id(widget))
            if group:
                continue
            users.pop(key, None)
        if pending.pop(key, False):
            page._fig_raster_worker.drop_queued(key)


def _figure_raster_in_use(page) -> set:
    """Every crop key some plot currently needs for its view."""
    used = set()
    for card in page._fig_cards:
        try:
            widget = card.plot_widget()
        except RuntimeError:
            continue   # the card is being deleted
        used.update(getattr(widget, "_fig_raster_keys", None) or ())
    return used


def _figure_raster_poll(ctx, page) -> None:
    """Cache finished crops and redraw plots whose layers are all ready."""
    worker = getattr(page, "_fig_raster_worker", None)
    if worker is None:
        return
    completed = worker.poll()
    if not completed:
        return
    cache = page._fig_raster_cache
    lru = page._fig_raster_lru
    pending = page._fig_raster_pending
    users = page._fig_raster_users
    for key, result, error in completed:
        pending.pop(key, None)
        users.pop(key, None)
        if error is not None:
            _debug_log(f"figure raster: {error}")
            # Remember the failure: the plot shows the channel as unavailable
            # instead of asking again on every redraw.
            cache[key] = (None, None, None)
        else:
            cache[key] = result
        lru[key] = None
        lru.move_to_end(key)
    if len(cache) > _FIG_RASTER_CACHE_LIMIT:
        # Evict least-recently-used crops, but never one that a plot's
        # current view still needs: an image with more layers than the cache
        # would otherwise never gather all of them and redraw forever.  The
        # soft limit then only bounds the history kept for old views.
        in_use = _figure_raster_in_use(page)
        for old in list(lru.keys()):
            if len(cache) <= _FIG_RASTER_CACHE_LIMIT:
                break
            if old in pending or old in in_use:
                continue
            lru.pop(old, None)
            cache.pop(old, None)
    # Redraw a plot only once every layer of its view has arrived.  Redrawing
    # after each single layer would re-normalise and composite the whole
    # image once per channel, which is what made a many-channel plot block
    # the UI for seconds while it loaded.
    ready = []
    still = []
    for ref in page._fig_raster_waiting:
        widget = ref()
        if widget is None:
            continue
        keys = getattr(widget, "_fig_raster_keys", None) or ()
        if any(key in pending for key in keys):
            still.append(ref)
        else:
            ready.append(ref)
    page._fig_raster_waiting = still
    if ready and not page._fig_raster_rerender_scheduled:
        page._fig_raster_rerender_scheduled = True
        QTimer.singleShot(
            0, page,
            lambda: _figure_raster_rerender(ctx, page, list(ready)),
        )


def _figure_raster_rerender(ctx, page, queue) -> None:
    """Draw one waiting plot per event-loop turn (compositing is short)."""
    page._fig_raster_rerender_scheduled = False
    while queue:
        widget = queue.pop(0)()
        if widget is None:
            continue
        index = None
        for i, card in enumerate(page._fig_cards):
            if card.plot_widget() is widget:
                index = i
                break
        if index is None or index >= len(page._fig_plots):
            continue
        try:
            _widgets_plot_renderer._figure_render_image(
                ctx, page._fig_plots[index], widget,
                column_transforms=page._fig_column_transforms,
                task_id=page._fig_task_id,
            )
        except RuntimeError:
            continue   # the card was deleted while we waited
        break
    if queue:
        page._fig_raster_rerender_scheduled = True
        QTimer.singleShot(
            0, page,
            lambda: _figure_raster_rerender(ctx, page, queue),
        )


def _figure_page_tick(ctx, page) -> None:
    """One timer tick: poll the image-filter, raster and histogram workers."""
    _figure_image_filter_on_timer(ctx, page)
    _figure_raster_poll(ctx, page)
    _figure_hist_poll(ctx, page)


def _figure_hist_key(ctx, task_id, parquet_path, channel) -> tuple:
    """Cache key for one channel's sampled distribution."""
    return (
        str(parquet_path), str(channel), str(task_id),
        int(getattr(ctx, "_stages_revision", 0)),
    )


def _figure_hist_source_name(ctx, task_id, parquet_path, channel) -> str:
    """The stored column behind a downstream (possibly renamed) name."""
    name = channel
    for stage in reversed(_data_columns._column_rename_stages(ctx, task_id)):
        if not _rename_applies(stage, parquet_path):
            continue
        reverse = {v: k for k, v in (stage.get("map") or {}).items()}
        name = reverse.get(name, name)
    return name


def _figure_hist_generated_source(ctx, task_id, parquet_path, name):
    """(read path, column) of a generated channel stored in its own parquet.

    Unmix, Map, Gate2Col, Region (table), Dimension Reduction, Cluster and
    Data Clean columns are row-aligned columns of a companion parquet, so
    their distribution can be sampled there directly.
    """
    if not task_id:
        return None
    getters = (
        ctx._unmix_applied_columns,
        ctx._feature_up_applied_columns,
        ctx._gate2col_applied_columns,
        ctx._region_table_applied_columns,
        ctx._dimred_applied_columns,
        ctx._cluster_applied_columns,
        ctx._dc_applied_columns,
    )
    for getter in getters:
        try:
            records = getter(task_id, parquet_path) or {}
        except Exception:  # noqa: BLE001
            continue
        rec = records.get(name)
        if not isinstance(rec, dict):
            continue
        path = rec.get("parquet")
        if not path:
            continue
        return str(path), str(rec.get("channel") or name)
    return None


def _figure_hist_source(ctx, task_id, parquet_path, channel):
    """How to sample a channel's distribution, or None when it cannot be.

    Returns ``(read path, columns, stages, names, min_batch)``. Only channels
    whose whole pipeline can be read from one parquet are accepted; anything
    else (Segmentation / Region masks) has no histogram, rather than an
    exact read that would block the UI thread on a large image.
    """
    import pyarrow.parquet as pq

    if not parquet_path or not channel:
        return None
    stages = list(ctx._map_stages(task_id, parquet_path=parquet_path) or [])
    needed = _pipeline_dependencies(stages, [channel], parquet_path)
    needed.discard(None)
    if not needed:
        return None
    # A banded sample must span every image row, for the Illumination stage
    # in particular: the pattern is position-dependent.
    min_batch = 1
    try:
        entry = ctx._ensure_image_index(parquet_path)
        manifest = (entry or {}).get("manifest") or {}
        width = (
            float(manifest.get("xmax", 0.0))
            - float(manifest.get("xmin", 0.0)) + 1.0
        )
        if width > 0:
            min_batch = max(1, int(width))
    except Exception:  # noqa: BLE001
        min_batch = 1
    stored = _figure_hist_source_name(ctx, task_id, parquet_path, channel)
    generated = _figure_hist_generated_source(
        ctx, task_id, parquet_path, stored
    )
    if generated is not None:
        read_path, column = generated
        try:
            available = set(pq.ParquetFile(read_path).schema.names)
        except Exception:  # noqa: BLE001
            return None
        if column not in available or not needed <= available:
            return None
        return read_path, sorted(needed), stages, [channel], min_batch
    base = set(ctx._column_index.get(ctx._rel_data_key(parquet_path), []))
    if not base:
        try:
            base = set(pq.ParquetFile(parquet_path).schema.names)
        except Exception:  # noqa: BLE001
            return None
    if not needed <= base:
        return None
    return parquet_path, sorted(needed), stages, [channel], min_batch


def _figure_hist_update(ctx, page, view, task_id, parquet_path, channel) -> str:
    """Resolve one histogram view from the cache or the sampling worker.

    Returns ``"ready"`` (the view was drawn from the cache), ``"pending"``
    (the worker will fill it) or ``"unavailable"`` (the channel cannot be
    sampled from one parquet).  Nothing here reads data on the UI thread.
    """
    key = _figure_hist_key(ctx, task_id, parquet_path, channel)
    view["key"] = key
    view["task_id"] = task_id
    view["parquet"] = parquet_path
    view["channel"] = channel
    cache = page._fig_hist_cache
    if key in cache:
        _figure_hist_apply_view(view, cache[key])
        return "ready"
    if key in page._fig_hist_pending:
        return "pending"
    try:
        source = _figure_hist_source(ctx, task_id, parquet_path, channel)
    except Exception:  # noqa: BLE001 - a click must never fail on this
        source = None
    if source is None:
        # Segmentation / Region masks and other multi-parquet channels have
        # no single file to sample.  The old fallback read the whole channel
        # on the UI thread (seconds on a large image); the histogram is only
        # advisory, so it is not offered for these channels.
        return "unavailable"
    read_path, columns, stages, names, min_batch = source
    page._fig_hist_pending[key] = channel
    page._fig_hist_worker.request(
        key, read_path, columns, stages, names, parquet_path,
        max_rows=_FIG_HIST_ROWS, method="spread",
        max_groups=16, min_batch=min_batch,
    )
    return "pending"


def _figure_hist_apply_view(view, values) -> None:
    """Draw a finished distribution into the current settings panel."""
    apply = (view or {}).get("apply")
    if apply is None:
        return
    try:
        apply(values)
    except RuntimeError:
        # The settings panel was rebuilt; its widgets are gone.
        pass


def _figure_hist_poll(ctx, page) -> None:
    """Collect sampled distributions (all reads happen on the worker)."""
    import numpy as np

    worker = getattr(page, "_fig_hist_worker", None)
    if worker is None:
        return
    revision = int(getattr(ctx, "_stages_revision", 0))
    if getattr(page, "_fig_hist_revision", revision) != revision:
        # Upstream data changed: every cached distribution is outdated.
        page._fig_hist_revision = revision
        page._fig_hist_cache.clear()
        page._fig_hist_pending.clear()
        page._fig_hist_view = None
    cache = page._fig_hist_cache
    pending = page._fig_hist_pending
    view = page._fig_hist_view
    for key, values, _error in worker.poll():
        channel = pending.pop(key, None)
        if channel is None:
            continue  # a request that was dropped (panel changed or reset)
        if values is not None and channel in values:
            array = np.asarray(values[channel], dtype="float64")
        else:
            array = np.empty(0, dtype="float64")
        cache[key] = array
        while len(cache) > _FIG_HIST_CACHE_LIMIT:
            cache.pop(next(iter(cache)))
        if view is not None and view.get("key") == key:
            _figure_hist_apply_view(view, array)


def _figure_draw_colored_scatter(ctx, plot_widget, x, y, values, cmap, size: float=4, px_mode: bool=True, solid_color=None, point_colors=None) -> None:
    """Draw points colored by `values`, normalized through the colormap.

    When `point_colors` is given, each point uses its own RGB colour
    (overlay scatter). When `solid_color` is given, every point uses that
    single color instead.

    Building the item allocates one brush (and one pyqtgraph sprite) per
    colour.  The cyclic GC must not start in the middle of that: a crash log
    shows the process aborting in ``ScatterPlotItem.updateSpots`` while
    ``Garbage-collecting`` (see :mod:`smage.core.gc_guard`).
    """
    with _defer_gc():
        _figure_draw_colored_scatter_item(
            ctx, plot_widget, x, y, values, cmap, size=size,
            px_mode=px_mode, solid_color=solid_color,
            point_colors=point_colors,
        )


def _figure_draw_colored_scatter_item(ctx, plot_widget, x, y, values, cmap, size: float=4, px_mode: bool=True, solid_color=None, point_colors=None) -> None:
    """Draw the scatter item itself (see `_figure_draw_colored_scatter`)."""
    import numpy as np
    import pyqtgraph as pg

    if point_colors is not None:
        brushes = [
            _scatter_brush(int(c[0]), int(c[1]), int(c[2]))
            for c in point_colors
        ]
    elif solid_color is not None:
        brushes = _scatter_brush(
            int(solid_color[0]), int(solid_color[1]), int(solid_color[2])
        )
    else:
        lo = float(np.nanmin(values))
        hi = float(np.nanmax(values))
        if not np.isfinite(lo):
            lo = 0.0
        if not np.isfinite(hi) or hi <= lo:
            hi = lo + 1.0
        norm = np.clip((values - lo) / (hi - lo), 0.0, 1.0)
        # Quantise to 256 levels.  The colours then come from a colormap that
        # is only read at byte precision anyway, so the gradient looks the
        # same — but the number of distinct QBrush objects (and pyqtgraph
        # sprites) falls from one per point (up to 50k) to at most 256.
        norm = np.round(norm * 255.0) / 255.0
        rgba = cmap.map(norm, mode="byte")
        # Reuse QBrush objects: pyqtgraph caches a sprite per brush
        # *object*, so sharing them cuts the item build from hundreds of
        # milliseconds to tens for 10k–50k points.
        brushes = [
            _scatter_brush(int(r), int(g), int(b)) for r, g, b, _ in rgba
        ]

    scatter = _NoClickScatter(
        x=x, y=y, symbol="o", size=size, pen=None, brush=brushes,
        pxMode=px_mode,
    )
    # Scatter points must never swallow clicks: gating tools (quadrant,
    # split, range, polygon) start from a click on the plot, which would
    # otherwise be consumed by the point under the cursor.
    scatter.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
    scatter.setAcceptHoverEvents(False)
    plot_widget.addItem(scatter)
    if getattr(plot_widget, "_gate_cache_data", False):
        # Gating plot: cache the rendered points so moving a gate ROI does
        # not re-run the per-point paint.
        scatter.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)


def _figure_original_tick_state(ctx, plot_widget) -> dict:
    """Per-plot state for axes whose ticks show untransformed values."""
    state = getattr(plot_widget, "_orig_ticks", None)
    if state is not None:
        return state
    state = {"bottom": None, "left": None}
    plot_widget._orig_ticks = state
    timer = QTimer(plot_widget)
    timer.setSingleShot(True)
    timer.setInterval(40)
    timer.timeout.connect(
        lambda: _figure_refresh_original_ticks(ctx, plot_widget)
    )
    state["timer"] = timer
    # Zooming / panning re-picks the ticks for the visible range.
    plot_widget.getPlotItem().getViewBox().sigRangeChanged.connect(
        lambda *_: timer.start()
    )
    return state


def _figure_set_original_ticks(ctx, plot_widget, orientation, configs, values=None) -> None:
    """Label axis ticks with the *untransformed* values of a scaled column.

    The points stay in transformed space; the tick text shows original
    numbers (arcsinh / log10 axes, like FlowJo) and is recomputed for the
    visible range whenever the view is zoomed or panned.
    """
    state = _figure_original_tick_state(ctx, plot_widget)
    state[orientation] = list(configs) if configs else None
    _figure_update_original_axis(ctx, plot_widget, orientation)
    # The view range may still settle after this render: refresh shortly.
    timer = state.get("timer")
    if timer is not None:
        timer.start()


def _figure_refresh_original_ticks(ctx, plot_widget) -> None:
    state = getattr(plot_widget, "_orig_ticks", None)
    if not state:
        return
    _figure_update_original_axis(ctx, plot_widget, "bottom")
    _figure_update_original_axis(ctx, plot_widget, "left")


def _figure_update_original_axis(ctx, plot_widget, orientation) -> None:
    """Rebuild one axis' ticks from the currently visible range."""
    import numpy as np

    state = getattr(plot_widget, "_orig_ticks", None) or {}
    configs = state.get(orientation)
    axis = plot_widget.getPlotItem().getAxis(orientation)
    if not configs:
        axis.setTicks(None)
        return
    try:
        (x0, x1), (y0, y1) = plot_widget.getPlotItem().getViewBox().viewRange()
    except (TypeError, ValueError):
        axis.setTicks(None)
        return
    lo, hi = (x0, x1) if orientation == "bottom" else (y0, y1)
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        axis.setTicks(None)
        return
    original_lo = _inverse_scale_value(lo, configs)
    original_hi = _inverse_scale_value(hi, configs)
    if (
        not np.isfinite(original_lo)
        or not np.isfinite(original_hi)
        or original_hi <= original_lo
    ):
        axis.setTicks(None)
        return
    ticks = []
    # Place the ticks evenly along the *displayed* (transformed) axis, then
    # snap each to a round data value. A uniform step in the original
    # domain bunches up under log10 / arcsinh.
    candidates = []
    for value in _round_value_candidates(original_lo, original_hi):
        position = float(
            np.asarray(_apply_scale_transforms(
                np.asarray([value], dtype="float64"), configs
            ))[0]
        )
        if np.isfinite(position) and lo <= position <= hi:
            candidates.append((position, value))
    targets = [
        lo + (hi - lo) * i / 5.0 for i in range(6)
    ]
    used = set()
    majors = []  # (position, data value)
    for target in targets:
        best = None
        for position, value in candidates:
            if value in used:
                continue
            if best is None or abs(position - target) < abs(best[0] - target):
                best = (position, value)
        if best is not None:
            used.add(best[1])
            majors.append(best)
    if len(majors) < 3:
        # Too few round values in view: fall back to a uniform data step.
        majors = []
        for value in _nice_ticks(original_lo, original_hi, 6):
            position = float(
                np.asarray(_apply_scale_transforms(
                    np.asarray([value], dtype="float64"), configs
                ))[0]
            )
            if np.isfinite(position):
                majors.append((position, value))
    majors.sort(key=lambda item: item[0])
    if not majors:
        axis.setTicks(None)
        return
    # Minor ticks: five even steps *in the data domain* between adjacent
    # labels, mapped through the transform. They end up unevenly spaced on
    # screen, which shows the axis is nonlinear.
    minors = []
    for (p0, v0), (p1, v1) in zip(majors[:-1], majors[1:]):
        span = v1 - v0
        if span == 0:
            continue
        for step in range(1, 6):
            value = v0 + span * step / 6.0
            position = float(
                np.asarray(_apply_scale_transforms(
                    np.asarray([value], dtype="float64"), configs
                ))[0]
            )
            if np.isfinite(position) and min(p0, p1) < position < max(p0, p1):
                minors.append((position, ""))
    labels = [(position, _format_sci(value)) for position, value in majors]
    axis.setTicks([labels, minors] if minors else [labels])


def _figure_apply_change(ctx, page, index: int, plot_dict: dict) -> None:
    """Re-render a plot after a settings change (marks the page dirty)."""
    if 0 <= index < len(page._fig_cards):
        _widgets_plot_renderer._figure_render(ctx,
            plot_dict, page._fig_cards[index].plot_widget(),
            column_transforms=page._fig_column_transforms,
            task_id=page._fig_task_id,
        )
    _figure_mark_dirty(ctx, page)


def _figure_apply_display(ctx, page, index: int, plot_dict: dict) -> None:
    """Re-apply only the labels/ticks/title of one plot.

    Display changes (checkboxes, font sizes) never touch the data, so
    skipping the full render keeps them instant.
    """
    if 0 <= index < len(page._fig_cards):
        _widgets_plot_renderer._figure_apply_display_options(ctx,
            plot_dict, page._fig_cards[index].plot_widget()
        )
    _figure_mark_dirty(ctx, page)


def _figure_apply_display_all(ctx, page) -> None:
    """Re-apply only the labels/ticks/title of every selected plot."""
    for i in page._fig_selected:
        if 0 <= i < len(page._fig_cards):
            _widgets_plot_renderer._figure_apply_display_options(ctx,
                page._fig_plots[i], page._fig_cards[i].plot_widget()
            )
    _figure_mark_dirty(ctx, page)


def _figure_apply_change_multi(ctx, page) -> None:
    """Re-render every selected plot after a batch edit (marks the page dirty)."""
    for i in page._fig_selected:
        if 0 <= i < len(page._fig_cards):
            _widgets_plot_renderer._figure_render(ctx,
                page._fig_plots[i], page._fig_cards[i].plot_widget(),
                column_transforms=page._fig_column_transforms,
                task_id=page._fig_task_id,
            )
    _figure_mark_dirty(ctx, page)


def _figure_refresh_all(ctx, page) -> None:
    """Re-render every plot card (used when an upstream module saved)."""
    page._fig_column_transforms = {}  # upstream axes are applied by _column_data
    # Gate definitions may have changed upstream; drop cached image filters.
    ctx._image_filter_cache = {}
    ctx._image_filter_pending = {}
    # Channel distributions come from upstream data too.
    page._fig_hist_cache.clear()
    page._fig_hist_pending.clear()
    page._fig_hist_view = None
    for i, card in enumerate(page._fig_cards):
        if i < len(page._fig_plots):
            plot_widget = card.plot_widget()
            vb = plot_widget.getPlotItem().getViewBox()
            xr, yr = vb.viewRange()
            _widgets_plot_renderer._figure_render(ctx,
                page._fig_plots[i], plot_widget,
                column_transforms=page._fig_column_transforms,
                task_id=page._fig_task_id,
            )
            # Keep the view range; only the data (and gate) changed.
            vb.disableAutoRange()
            vb.setRange(xRange=(xr[0], xr[1]), yRange=(yr[0], yr[1]), padding=0)


def _figure_set_selection(ctx, page, indices) -> None:
    """Set the selected plot set (a list of indices) and refresh settings."""
    indices = sorted(set(i for i in indices if 0 <= i < len(page._fig_cards)))
    page._fig_selected = indices
    sel = set(indices)
    for i, card in enumerate(page._fig_cards):
        card.set_selected(i in sel)
    _figure_rebuild_settings(ctx, page)
    page._fig_view.setFocus()


def _figure_select(ctx, page, index: int) -> None:
    """Select a single plot (clicking a card with no modifier)."""
    _figure_set_selection(ctx, page, [index])
    if page._fig_focused != index:
        _figure_unfocus(ctx, page)


def _figure_card_clicked(ctx, page, index: int, ctrl: bool) -> None:
    """Handle a click on a card: Ctrl toggles it in the selection."""
    if ctrl:
        sel = list(page._fig_selected)
        if index in sel:
            sel.remove(index)
        else:
            sel.append(index)
        _figure_unfocus(ctx, page)
        _figure_set_selection(ctx, page, sel)
    else:
        _figure_select(ctx, page, index)


def _figure_box_select(ctx, page, scene_rect, ctrl: bool) -> None:
    """Select every plot whose card intersects the rubber-band rectangle."""
    hits = []
    for i, card in enumerate(page._fig_cards):
        if scene_rect.intersects(card.proxy().sceneBoundingRect()):
            hits.append(i)
    if ctrl:
        sel = set(page._fig_selected)
        sel.update(hits)
        hits = sorted(sel)
    _figure_unfocus(ctx, page)
    _figure_set_selection(ctx, page, hits)


def _figure_select_all(ctx, page) -> None:
    """Select every plot (Ctrl+A on the canvas)."""
    if not page._fig_cards:
        return
    _figure_unfocus(ctx, page)
    _figure_set_selection(ctx, page, list(range(len(page._fig_cards))))


def _figure_clear_selection(ctx, page) -> None:
    """Deselect every plot (a plain click on empty canvas)."""
    _figure_unfocus(ctx, page)
    _figure_set_selection(ctx, page, [])


def _figure_focus(ctx, page, index: int) -> None:
    """Focus a plot: wheel/drag act on its data instead of the canvas."""
    if not (0 <= index < len(page._fig_cards)):
        return
    page._fig_focused = index
    page._fig_selected = [index]
    for i, card in enumerate(page._fig_cards):
        card.set_selected(i == index)
        card.set_focused(i == index)
    _figure_rebuild_settings(ctx, page)
    _figure_update_plot_mouse(ctx, page)
    page._fig_view.setFocus()


def _figure_unfocus(ctx, page) -> None:
    """Leave focus mode (wheel/drag act on the canvas again)."""
    page._fig_focused = None
    for card in page._fig_cards:
        card.set_focused(False)
    _figure_update_plot_mouse(ctx, page)


def _figure_update_plot_mouse(ctx, page) -> None:
    for i, card in enumerate(page._fig_cards):
        enabled = (i == page._fig_focused)
        card.plot_widget().getPlotItem().getViewBox().setMouseEnabled(enabled, enabled)


def _figure_plot_wheel(ctx, page, item, delta_y) -> bool:
    focused = page._fig_focused
    if focused is None or not (0 <= focused < len(page._fig_cards)):
        return False
    card = page._fig_cards[focused]
    if item is not card.proxy():
        return False
    factor = 1.15 if delta_y > 0 else 1 / 1.15
    card.plot_widget().getPlotItem().getViewBox().scaleBy((1 / factor, 1 / factor))
    return True


def _figure_plot_pan_start(ctx, page, item, scene_pos) -> bool:
    focused = page._fig_focused
    if focused is None or not (0 <= focused < len(page._fig_cards)):
        return False
    card = page._fig_cards[focused]
    if item is not card.proxy():
        return False
    local = card.proxy().mapFromScene(scene_pos)
    # Corner buttons (bottom-left): "A" resets to settings range, "F" fits all.
    if local.y() >= card.height() - 40:
        if local.x() <= 21:
            _widgets_plot_renderer._figure_apply_ranges(ctx,
                page._fig_plots[focused], card.plot_widget(),
                page._fig_task_id, page._fig_column_transforms,
            )
            return True
        if local.x() <= 40:
            _widgets_plot_renderer._figure_fit_all(ctx, page._fig_plots[focused], card.plot_widget())
            return True
    page._fig_pan_scene = scene_pos
    page._fig_pan_range = card.plot_widget().getPlotItem().getViewBox().viewRange()
    return True


def _figure_plot_pan_move(ctx, page, scene_pos) -> bool:
    if page._fig_pan_scene is None:
        return False
    focused = page._fig_focused
    if focused is None or not (0 <= focused < len(page._fig_cards)):
        return False
    card = page._fig_cards[focused]
    vb = card.plot_widget().getPlotItem().getViewBox()
    rect = card.proxy().boundingRect()
    plot_h = max(1.0, rect.height())
    xr = page._fig_pan_range[0]
    yr = page._fig_pan_range[1]
    d = scene_pos - page._fig_pan_scene
    x_scale = (xr[1] - xr[0]) / rect.width() if rect.width() else 1.0
    y_scale = (yr[1] - yr[0]) / plot_h if plot_h else 1.0
    dx = -d.x() * x_scale
    dy = d.y() * y_scale
    vb.setRange(
        xRange=(xr[0] + dx, xr[1] + dx),
        yRange=(yr[0] + dy, yr[1] + dy),
        padding=0,
    )
    return True


def _figure_plot_pan_end(ctx, page) -> bool:
    was_panning = page._fig_pan_scene is not None
    page._fig_pan_scene = None
    page._fig_pan_range = None
    return was_panning


def _figure_rebuild_settings(ctx, page) -> None:
    """Rebuild the right-hand settings panel for the current selection."""
    # The panel that owns the current histogram view is about to be
    # destroyed: a late worker result must not touch its widgets.
    page._fig_hist_view = None
    if len(page._fig_selected) > 1:
        _figure_rebuild_settings_multi(ctx, page)
    else:
        _figure_rebuild_settings_single(ctx, page)


def _figure_rebuild_settings_single(ctx, page) -> None:
    """Rebuild the right-hand settings panel for a single selected plot."""
    layout = page._fig_settings_layout
    _widgets_panels._clear_settings_layout(ctx, layout)
    index = page._fig_selected[0] if page._fig_selected else -1
    if index < 0 or index >= len(page._fig_plots):
        hint = QLabel("Add a plot to see its settings.")
        hint.setStyleSheet("color: gray;")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        return

    plot_dict = page._fig_plots[index]
    locked = page._fig_locked
    enabled = not locked
    plot_widget = page._fig_cards[index].plot_widget()
    if locked:
        note = QLabel("Draft (locked) — settings are read-only.")
        note.setStyleSheet("color: #b58900;")
        note.setWordWrap(True)
        layout.addWidget(note)

    records = _data_files._available_files(ctx, page._fig_task_id)
    rec = _widgets_plot_renderer._figure_record(ctx, plot_dict.get("file"))
    columns = _data_columns._columns_for(ctx,
        rec.get("parquet"), page._fig_task_id
    ) if rec else []

    # File.
    layout.addWidget(QLabel("File"))
    file_combo = _NoWheelComboBox()
    for r in records:
        file_combo.addItem(r.get("name", ""), r.get("parquet", ""))
    if plot_dict.get("file") is not None:
        idx = file_combo.findData(plot_dict.get("file"))
        if idx >= 0:
            file_combo.setCurrentIndex(idx)
    file_combo.setEnabled(enabled)
    layout.addWidget(_widgets_panels._file_nav_row(ctx, file_combo, enabled))

    # X parameter (image plots have no x parameter: their axes are the
    # image's own spatial coordinates, fixed by the image itself).
    x_combo = None
    if plot_dict.get("type") != "image":
        layout.addWidget(QLabel("X parameter"))
        x_combo = _widgets_plot_renderer._figure_param_combo(ctx, columns, plot_dict.get("x"), enabled)
        layout.addWidget(x_combo)

    # Filter: apply an upstream gate (gate + ancestors) to the data.
    layout.addWidget(QLabel("Filter"))
    filter_combo = _NoWheelComboBox()
    filter_combo.addItem("None", None)
    filter_options = _figure_filter_options(ctx, page._fig_task_id)
    selected_idx = 0
    current_filter = plot_dict.get("filter")
    filter_found = False
    for i, (label, val) in enumerate(filter_options):
        filter_combo.addItem(label, val)
        if (
            current_filter
            and val.get("task_id") == current_filter.get("task_id")
            and val.get("gate_id") == current_filter.get("gate_id")
        ):
            selected_idx = i + 1
            filter_found = True
    if current_filter and not filter_found:
        # The selected gate was removed upstream; clear the stale filter.
        plot_dict["filter"] = None
    filter_combo.setCurrentIndex(selected_idx)
    filter_combo.setEnabled(enabled)
    layout.addWidget(filter_combo)

    y_combo = None
    bins_spin = None
    hist_mode_combo = None

    if _is_scatter_plot(plot_dict.get("type")):
        # Image plots have no x/y parameters to pick — their axes are the
        # image's own spatial coordinates; channel choice is the Channels
        # table built below.
        if plot_dict.get("type") != "image":
            layout.addWidget(QLabel("Y parameter"))
            y_combo = _widgets_plot_renderer._figure_param_combo(ctx, columns, plot_dict.get("y"), enabled)
            layout.addWidget(y_combo)

        if plot_dict.get("type") == "overlay":
            _figure_overlay_settings(ctx,
                layout, plot_dict, plot_widget, enabled,
                on_change=lambda: _figure_apply_change(ctx,
                    page, index, plot_dict
                ),
                page=page, index=index,
            )
        else:
            _widgets_plot_renderer._figure_scatter_color_settings(ctx,
                layout, plot_dict, plot_widget, columns, enabled,
                on_change=lambda: _figure_apply_change(ctx, page, index, plot_dict),
                on_rebuild=lambda: (
                    _figure_rebuild_settings(ctx, page),
                    _figure_apply_change(ctx, page, index, plot_dict),
                ),
                task_id=page._fig_task_id,
                hist_owner=page,
            )

    if plot_dict.get("type") == "histogram":
        # Number of bins for the histogram.
        layout.addWidget(QLabel("Bins"))
        bins_spin = _NoWheelSpinBox()
        bins_spin.setRange(2, 2000)
        bins_spin.setValue(int(plot_dict.get("bins", 20)))
        bins_spin.setKeyboardTracking(False)
        bins_spin.setEnabled(enabled)
        layout.addWidget(bins_spin)

        # Display mode: histogram bars, fitted curve, or both overlaid.
        layout.addWidget(QLabel("Display mode"))
        hist_mode_combo = _NoWheelComboBox()
        for text, val in FIGURE_HISTOGRAM_MODES:
            hist_mode_combo.addItem(text, val)
        idx = hist_mode_combo.findData(plot_dict.get("hist_mode", "histogram"))
        hist_mode_combo.setCurrentIndex(max(0, idx))
        hist_mode_combo.setEnabled(enabled)
        layout.addWidget(hist_mode_combo)

        # Colors: a swatch button opens a color picker.
        def make_color_button(key, default):
            cur = plot_dict.get(key, default)
            btn = QPushButton()
            btn.setFixedSize(36, 20)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setEnabled(enabled)
            btn.setStyleSheet(
                f"background-color: rgb({cur[0]},{cur[1]},{cur[2]}); "
                "border: 1px solid #555;"
            )

            def on_pick(_=False):
                current = plot_dict.get(key, default)
                chosen = QColorDialog.getColor(
                    QColor(current[0], current[1], current[2]), ctx.host, "Choose color"
                )
                if chosen.isValid():
                    plot_dict[key] = (chosen.red(), chosen.green(), chosen.blue())
                    btn.setStyleSheet(
                        f"background-color: rgb({chosen.red()},{chosen.green()},{chosen.blue()}); "
                        "border: 1px solid #555;"
                    )
                    _figure_apply_change(ctx, page, index, plot_dict)

            btn.clicked.connect(on_pick)
            return btn

        layout.addWidget(QLabel("Histogram color"))
        layout.addWidget(make_color_button("hist_color", (0, 0, 200)))
        layout.addWidget(QLabel("Curve color"))
        layout.addWidget(make_color_button("curve_color", (200, 40, 40)))

    # Range inputs are shown in original values: map through this
    # module's upstream Scale configs for each axis' column.
    ptype = plot_dict.get("type")
    file_path = plot_dict.get("file")
    x_configs = (
        _widgets_plot_renderer._figure_axis_scale_configs(ctx,
            page._fig_task_id, file_path, plot_dict.get("x"),
            page._fig_column_transforms,
        ) if ptype in ("scatter", "histogram", "overlay") else []
    )
    # Histograms show counts and images show pixel coordinates.
    y_configs = (
        _widgets_plot_renderer._figure_axis_scale_configs(ctx,
            page._fig_task_id, file_path, plot_dict.get("y"),
            page._fig_column_transforms,
        ) if ptype in ("scatter", "overlay") else []
    )

    # X range.
    layout.addWidget(QLabel("X range"))
    layout.addWidget(_widgets_plot_renderer._figure_range_row(ctx,
        plot_dict, "x", plot_widget, enabled,
        lambda: _figure_mark_dirty(ctx, page), configs=x_configs,
        task_id=page._fig_task_id,
        column_transforms=page._fig_column_transforms,
    ))

    # Y range (scatter/histogram/image: histograms show the Count axis).
    layout.addWidget(QLabel("Y range"))
    layout.addWidget(_widgets_plot_renderer._figure_range_row(ctx,
        plot_dict, "y", plot_widget, enabled,
        lambda: _figure_mark_dirty(ctx, page), configs=y_configs,
        task_id=page._fig_task_id,
        column_transforms=page._fig_column_transforms,
    ))

    # Size (width/height in canvas units).
    layout.addWidget(QLabel("Size (px)"))
    size_row = QWidget()
    sh = QHBoxLayout(size_row)
    sh.setContentsMargins(0, 0, 0, 0)
    sh.setSpacing(4)
    size = plot_dict.get("size") or [440, 340]
    width_field = _SizeField(size[0], lambda v: on_width_changed())
    height_field = _SizeField(size[1], lambda v: on_height_changed())
    width_field.set_enabled(enabled)
    height_field.set_enabled(enabled)
    sh.addWidget(QLabel("W"))
    sh.addWidget(width_field)
    sh.addWidget(QLabel("H"))
    sh.addWidget(height_field)
    sh.addStretch()
    layout.addWidget(size_row)

    # Resolution = W / 10; editing it rescales W (and H) keeping the ratio.
    layout.addWidget(QLabel("Resolution"))
    res_row = QWidget()
    rh = QHBoxLayout(res_row)
    rh.setContentsMargins(0, 0, 0, 0)
    rh.setSpacing(4)
    res_value = int(round(size[0] / 10.0)) if size[0] else 20
    resolution_field = _SizeField(
        res_value, lambda v: on_resolution_changed(), minimum=20, maximum=400
    )
    resolution_field.set_enabled(enabled)
    rh.addWidget(resolution_field)
    if plot_dict.get("type") == "image":
        origin_btn = QPushButton("Origin")
        origin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        origin_btn.setEnabled(enabled)
        origin_btn.setToolTip("Match the original image's aspect ratio")
        origin_btn.clicked.connect(lambda _=False: on_origin())
        rh.addWidget(origin_btn)
    square_btn = QPushButton("Square")
    square_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    square_btn.setEnabled(enabled)
    square_btn.setToolTip("Make width equal to height")
    square_btn.clicked.connect(lambda _=False: on_square())
    rh.addWidget(square_btn)
    rh.addStretch()
    layout.addWidget(res_row)

    # Display options: labels/ticks only, so no data re-read per keystroke.
    _widgets_plot_renderer._figure_display_toggles(ctx,
        layout, plot_dict, enabled,
        on_change=lambda: _figure_apply_display(ctx, page, index, plot_dict),
    )

    layout.addStretch()

    # Signal wiring (after initial values are set).
    def on_file_changed():
        plot_dict["file"] = file_combo.currentData()
        plot_dict["file_name"] = file_combo.currentText()
        new_rec = _widgets_plot_renderer._figure_record(ctx, plot_dict["file"])
        new_cols = _data_columns._columns_for(ctx,
            new_rec.get("parquet"), page._fig_task_id
        ) if new_rec else []
        # Keep the last-used x/y; blank them if this file lacks them.
        plot_dict["x"] = (
            plot_dict.get("last_x") if plot_dict.get("last_x") in new_cols else None
        )
        if _is_scatter_plot(plot_dict.get("type")):
            plot_dict["y"] = (
                plot_dict.get("last_y") if plot_dict.get("last_y") in new_cols else None
            )
            plot_dict["color_param"] = (
                plot_dict.get("last_color_param")
                if plot_dict.get("last_color_param") in new_cols
                else None
            )
        _figure_rebuild_settings(ctx, page)
        _figure_apply_change(ctx, page, index, plot_dict)

    file_combo.currentIndexChanged.connect(lambda _=0: on_file_changed())

    def on_filter_changed():
        plot_dict["filter"] = filter_combo.currentData()
        # Keep the current view range; only the data subset changes.
        vb = plot_widget.getPlotItem().getViewBox()
        xr, yr = vb.viewRange()
        _figure_apply_change(ctx, page, index, plot_dict)
        vb.disableAutoRange()
        vb.setRange(xRange=(xr[0], xr[1]), yRange=(yr[0], yr[1]), padding=0)

    filter_combo.currentIndexChanged.connect(lambda _=0: on_filter_changed())

    def on_axis_param(attr):
        def handler(value):
            value = value or None
            plot_dict[attr] = value
            # Remember this as the last-used parameter.
            plot_dict["last_" + attr] = value
            # Store the old channel's range and load the new channel's own
            # record before re-rendering.
            _widgets_plot_renderer._figure_sync_range_record(
                plot_dict, attr
            )
            _figure_apply_change(ctx, page, index, plot_dict)
            _figure_rebuild_settings(ctx, page)
        return handler

    if x_combo is not None:
        x_combo.currentTextChanged.connect(on_axis_param("x"))
    if y_combo is not None:
        y_combo.currentTextChanged.connect(on_axis_param("y"))

    if bins_spin is not None:
        def on_bins(v):
            plot_dict["bins"] = int(v)
            _figure_apply_change(ctx, page, index, plot_dict)
        bins_spin.valueChanged.connect(on_bins)

    if hist_mode_combo is not None:
        def on_hist_mode(_=0):
            plot_dict["hist_mode"] = hist_mode_combo.currentData()
            _figure_apply_change(ctx, page, index, plot_dict)
        hist_mode_combo.currentIndexChanged.connect(on_hist_mode)

    def on_width_changed():
        w = width_field.value()
        if w is None:
            return
        h = height_field.value()
        h = h if h is not None else w
        plot_dict["size"] = [int(w), int(h)]
        resolution_field.set_value(int(round(w / 10.0)))
        _figure_resize_card(ctx, page, index, w, h)
        _figure_mark_dirty(ctx, page)

    def on_height_changed():
        w = width_field.value()
        h = height_field.value()
        if w is None or h is None:
            return
        plot_dict["size"] = [int(w), int(h)]
        _figure_resize_card(ctx, page, index, w, h)
        _figure_mark_dirty(ctx, page)

    def on_resolution_changed():
        r = resolution_field.value()
        if r is None:
            return
        w_old = width_field.value()
        h_old = height_field.value()
        w_new = r * 10
        if w_old and w_old > 0:
            h_new = int(round(h_old * w_new / w_old)) if h_old else int(round(w_new * 0.77))
        else:
            h_new = int(round(w_new * 0.77))
        plot_dict["size"] = [int(w_new), int(h_new)]
        width_field.set_value(w_new)
        height_field.set_value(h_new)
        _figure_resize_card(ctx, page, index, w_new, h_new)
        _figure_mark_dirty(ctx, page)

    def _legend_extra():
        # Extra card width consumed by the side legend (and its spacing).
        lg = getattr(plot_widget, "_legend_widget", None)
        if lg is not None and lg.isVisible():
            return lg.width() + 4
        return 0

    def on_origin():
        # Match the original image's aspect ratio, keeping H unchanged.
        extent = getattr(plot_widget, "_img_extent", None)
        if not extent:
            return
        img_w = extent[1] - extent[0] + 1
        img_h = extent[3] - extent[2] + 1
        h = height_field.value()
        if not h or img_w <= 0 or img_h <= 0:
            return
        # Width follows the image's width/height ratio (H stays unchanged).
        w_new = int(round(h * img_w / img_h)) + _legend_extra()
        w_new = max(200, min(4000, w_new))
        plot_dict["size"] = [w_new, int(h)]
        width_field.set_value(w_new)
        resolution_field.set_value(int(round(w_new / 10.0)))
        _figure_resize_card(ctx, page, index, w_new, h)
        _figure_mark_dirty(ctx, page)

    def on_square():
        h = height_field.value()
        if h is None:
            return
        w_new = int(h) + _legend_extra()
        plot_dict["size"] = [w_new, int(h)]
        width_field.set_value(w_new)
        resolution_field.set_value(int(round(w_new / 10.0)))
        _figure_resize_card(ctx, page, index, w_new, h)
        _figure_mark_dirty(ctx, page)


def _figure_multi_image_settings(ctx, page, layout, image_plots, enabled,
                                 common, apply) -> None:
    """Channels / legend rows for a multi-selection of image plots.

    Rows are the union of the selected images' colour layers.  A value is
    shown when every image containing that channel agrees; edits apply to
    every image where the channel exists.  Images that do not contain a
    channel are skipped and the row tooltip reports how many are missing.
    """
    import numpy as np
    import pyqtgraph as pg

    from smage.core.formatting import _format_level, _round_level

    layer_colors = _widgets_plot_renderer.IMAGE_LAYER_COLORS

    def columns_for(plot):
        rec = _widgets_plot_renderer._figure_record(ctx, plot.get("file"))
        if not rec:
            return []
        return list(_data_columns._columns_for(
            ctx, rec.get("parquet"), page._fig_task_id
        ))

    infos = []
    channels = []
    all_columns = []
    for plot in image_plots:
        cols = columns_for(plot)
        layers = _widgets_plot_renderer._figure_image_layers(plot)
        plot["layers"] = layers
        infos.append({"plot": plot, "cols": cols, "layers": layers})
        for col in cols:
            if col not in all_columns:
                all_columns.append(col)
        for layer in layers:
            param = layer.get("parameter")
            if param and param not in channels:
                channels.append(param)

    def layer_for(info, channel):
        return next(
            (l for l in info["layers"] if l.get("parameter") == channel),
            None,
        )

    def present_infos(channel):
        return [
            info for info in infos
            if layer_for(info, channel) is not None
            or channel in info["cols"]
        ]

    def missing_count(channel):
        return sum(1 for info in infos if channel not in info["cols"])

    def configs_for(info, channel):
        return _widgets_plot_renderer._figure_axis_scale_configs(
            ctx, page._fig_task_id, info["plot"].get("file"), channel,
            page._fig_column_transforms,
        )

    def save_layers():
        for info in infos:
            info["plot"]["layers"] = info["layers"]

    def show_state(channel):
        states = []
        for info in present_infos(channel):
            layer = layer_for(info, channel)
            states.append(bool(layer.get("visible", True)) if layer else False)
        if not states:
            return Qt.CheckState.Unchecked
        if all(states):
            return Qt.CheckState.Checked
        if not any(states):
            return Qt.CheckState.Unchecked
        return Qt.CheckState.PartiallyChecked

    def common_value(channel, key):
        """(value, kind) for a layer key; kind is value/auto/mixed."""
        values = []
        for info in infos:
            layer = layer_for(info, channel)
            if layer is None:
                continue
            value = layer.get(key)
            if value is not None:
                configs = configs_for(info, channel)
                if configs:
                    value = _inverse_scale_value(value, configs)
            values.append(value)
        if not values or all(v is None for v in values):
            return None, "auto"
        first = values[0]
        if first is None or any(v != first for v in values):
            return None, "mixed"
        return first, "value"

    def common_color(channel):
        colors = []
        for info in infos:
            layer = layer_for(info, channel)
            if layer is not None:
                colors.append(tuple(layer.get("color", (255, 255, 255))))
        if not colors or any(c != colors[0] for c in colors):
            return None
        return colors[0]

    def common_name(channel):
        names = []
        for info in infos:
            layer = layer_for(info, channel)
            if layer is not None:
                names.append(str(layer.get("name") or channel))
        if not names or any(n != names[0] for n in names):
            return None
        return names[0]

    title = "Channels"
    if len(image_plots) != len(page._fig_selected):
        suffix = "image" if len(image_plots) == 1 else "images"
        title += f" ({len(image_plots)} {suffix})"
    layout.addWidget(QLabel(title))
    hint = QLabel(
        "Channels shown here are the union of the selected images. "
        "Operations skip images that do not contain a channel."
    )
    hint.setStyleSheet("color: gray;")
    hint.setWordWrap(True)
    layout.addWidget(hint)

    table = QTableWidget(0, 6)
    table.setHorizontalHeaderLabels(
        ["Show", "Parameter", "Color", "Min", "Max", "Name"]
    )
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
    header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
    header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
    header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
    table.setColumnWidth(0, 44)
    table.setColumnWidth(2, 48)
    table.setColumnWidth(3, 72)
    table.setColumnWidth(4, 72)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(30)
    table.setMinimumHeight(150)
    table.setMaximumHeight(330)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setStyleSheet(
        "QTableWidget { background: #ffffff; border: none; }"
        "QTableWidget::item:selected { background: #dbeafa; }"
    )
    layout.addWidget(table)

    row_channels = []
    row_edits = {}
    row_paints = {}

    def refresh_bounds(channel):
        edits = row_edits.get(channel)
        if edits is None:
            return
        for key, edit in zip(("min", "max"), edits):
            value, kind = common_value(channel, key)
            edit.setText("" if value is None else _format_level(value))
            edit.setPlaceholderText(
                "Auto" if kind == "auto" else "Mixed"
            )

    def on_show_changed(item):
        if item.column() != 0:
            return
        row = item.row()
        if not (0 <= row < len(row_channels)):
            return
        state = item.checkState()
        if state == Qt.CheckState.PartiallyChecked:
            return
        visible = state == Qt.CheckState.Checked
        channel = row_channels[row]
        for info in infos:
            layer = layer_for(info, channel)
            if layer is not None:
                layer["visible"] = visible
            elif visible and channel in info["cols"]:
                used = {
                    tuple(l.get("color", (255, 255, 255)))
                    for l in info["layers"]
                }
                color = next(
                    (c for c in layer_colors if tuple(c) not in used),
                    layer_colors[len(info["layers"]) % len(layer_colors)],
                )
                info["layers"].append({
                    "parameter": channel,
                    "color": tuple(color),
                    "name": str(channel),
                    "visible": True,
                })
        save_layers()
        refresh_bounds(channel)
        paint = row_paints.get(channel)
        if paint is not None:
            paint(common_color(channel))
        _figure_apply_change_multi(ctx, page)
        _figure_mark_dirty(ctx, page)

    def make_color_button(channel):
        btn = QPushButton()
        btn.setFixedSize(40, 20)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setEnabled(enabled)
        btn.setObjectName("figureColorButton")

        def paint(color):
            if color is None:
                btn.setStyleSheet(
                    "QPushButton#figureColorButton { "
                    "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,"
                    "stop:0 #cccccc, stop:1 #999999); "
                    "border: 1px solid #555; }"
                )
                btn.setToolTip("Colors differ")
            else:
                btn.setStyleSheet(
                    "QPushButton#figureColorButton { "
                    f"background-color: rgb({color[0]},{color[1]},"
                    f"{color[2]}); border: 1px solid #555; }}"
                )
                btn.setToolTip("")

        row_paints[channel] = paint
        paint(common_color(channel))

        def on_pick(_=False):
            current = common_color(channel) or (255, 255, 255)
            chosen = QColorDialog.getColor(
                QColor(*current), ctx.host, "Choose color"
            )
            if not chosen.isValid():
                return
            color = (chosen.red(), chosen.green(), chosen.blue())
            for info in infos:
                layer = layer_for(info, channel)
                if layer is not None:
                    layer["color"] = color
            save_layers()
            paint(color)
            _figure_apply_change_multi(ctx, page)
            _figure_mark_dirty(ctx, page)

        btn.clicked.connect(on_pick)
        return btn

    def make_bounds_edit(channel, key):
        edit = QLineEdit()
        edit.setPlaceholderText("Auto")
        edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        edit.setEnabled(enabled)
        edit.setStyleSheet(
            "QLineEdit { background: #ffffff; border: 1px solid #d0d7e2; "
            "border-radius: 3px; padding: 1px 4px; }"
        )

        def commit(_=False):
            text = edit.text().strip()
            for info in infos:
                layer = layer_for(info, channel)
                if layer is None:
                    continue
                if text == "":
                    layer.pop(key, None)
                    continue
                rounded = _round_level(text)
                if rounded is None:
                    return
                configs = configs_for(info, channel)
                layer[key] = (
                    _forward_scale_value(rounded, configs)
                    if configs else rounded
                )
            save_layers()
            _figure_apply_change_multi(ctx, page)
            _figure_mark_dirty(ctx, page)

        edit.editingFinished.connect(commit)
        return edit

    def make_name_edit(channel):
        edit = QLineEdit()
        edit.setPlaceholderText("Mixed")
        edit.setEnabled(enabled)
        edit.setStyleSheet(
            "QLineEdit { background: #ffffff; border: 1px solid #d0d7e2; "
            "border-radius: 3px; padding: 1px 4px; }"
        )

        def commit(_=False):
            text = edit.text().strip() or str(channel)
            for info in infos:
                layer = layer_for(info, channel)
                if layer is not None:
                    layer["name"] = text
            save_layers()
            _figure_apply_change_multi(ctx, page)
            _figure_mark_dirty(ctx, page)

        edit.editingFinished.connect(commit)
        return edit

    table.blockSignals(True)
    table.setRowCount(len(channels))
    for row, channel in enumerate(channels):
        row_channels.append(channel)
        show = QTableWidgetItem()
        show.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsUserCheckable
        )
        show.setCheckState(show_state(channel))
        table.setItem(row, 0, show)

        param = QTableWidgetItem(str(channel))
        param.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        )
        missing = missing_count(channel)
        if missing:
            param.setToolTip(
                f"Missing in {missing} of {len(infos)} selected images"
            )
        else:
            param.setToolTip("Available in every selected image")
        table.setItem(row, 1, param)

        table.setCellWidget(row, 2, make_color_button(channel))
        min_edit = make_bounds_edit(channel, "min")
        max_edit = make_bounds_edit(channel, "max")
        row_edits[channel] = (min_edit, max_edit)
        table.setCellWidget(row, 3, min_edit)
        table.setCellWidget(row, 4, max_edit)
        refresh_bounds(channel)

        name_edit = make_name_edit(channel)
        name = common_name(channel)
        if name is not None:
            name_edit.setText(name)
        table.setCellWidget(row, 5, name_edit)
    table.blockSignals(False)
    table.itemChanged.connect(on_show_changed)

    buttons = QHBoxLayout()
    add_btn = QPushButton("Add channels…")
    add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    add_btn.setEnabled(enabled)
    remove_btn = QPushButton("Remove")
    remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    remove_btn.setEnabled(enabled)
    buttons.addWidget(add_btn)
    buttons.addWidget(remove_btn)
    buttons.addStretch()
    layout.addLayout(buttons)

    def on_add(_=False):
        existing = {channel for channel in channels}
        available = [c for c in all_columns if c not in existing]
        picked = _widgets_picker._pick_items_dialog(
            ctx, "Add channels", available, [], "Filter parameters..."
        )
        if picked is None:
            return
        for channel in picked:
            for info in infos:
                if channel not in info["cols"]:
                    continue
                if layer_for(info, channel) is not None:
                    continue
                used = {
                    tuple(l.get("color", (255, 255, 255)))
                    for l in info["layers"]
                }
                color = next(
                    (c for c in layer_colors if tuple(c) not in used),
                    layer_colors[len(info["layers"]) % len(layer_colors)],
                )
                info["layers"].append({
                    "parameter": channel,
                    "color": tuple(color),
                    "name": str(channel),
                    "visible": True,
                })
        save_layers()
        _figure_apply_change_multi(ctx, page)
        _figure_mark_dirty(ctx, page)
        _figure_rebuild_settings_multi(ctx, page)

    def on_remove(_=False):
        row = table.currentRow()
        if not (0 <= row < len(row_channels)):
            return
        channel = row_channels[row]
        for info in infos:
            info["layers"] = [
                l for l in info["layers"]
                if l.get("parameter") != channel
            ]
        save_layers()
        _figure_apply_change_multi(ctx, page)
        _figure_mark_dirty(ctx, page)
        _figure_rebuild_settings_multi(ctx, page)

    add_btn.clicked.connect(on_add)
    remove_btn.clicked.connect(on_remove)

    # Channel histogram.  With several source files, a preview file picks
    # which image's values the curve shows; Auto/Reset still use each image's
    # own values.
    files = []
    for info in infos:
        path = info["plot"].get("file")
        if path and path not in [p for _n, p in files]:
            files.append((
                info["plot"].get("file_name") or Path(str(path)).name,
                path,
            ))
    preview_combo = None
    if len(files) > 1:
        layout.addWidget(QLabel("Preview file"))
        preview_combo = _NoWheelComboBox()
        for name, path in files:
            preview_combo.addItem(name, path)
        preview_combo.setEnabled(enabled)
        layout.addWidget(preview_combo)

    hist_plot = pg.PlotWidget()
    hist_plot.setBackground(_plot_background())
    hist_plot.showGrid(x=True, y=True, alpha=0.2)
    hist_plot.setMinimumHeight(110)
    hist_plot.setMaximumHeight(170)
    hist_plot.setMouseEnabled(False, False)
    hist_plot.setMenuEnabled(False)
    hist_plot.hideAxis("left")
    layout.addWidget(hist_plot)

    def preview_path():
        if preview_combo is not None:
            return preview_combo.currentData()
        return files[0][1] if files else None

    def current_channel():
        row = table.currentRow()
        if 0 <= row < len(row_channels):
            return row_channels[row]
        return None

    def update_histogram(*_args):
        channel = current_channel()
        path = preview_path()
        hist_plot.clear()
        if not channel or not path:
            return
        if channel not in columns_for(
            next((i["plot"] for i in infos
                  if i["plot"].get("file") == path), {})
        ):
            hist_plot.setTitle(
                f"{channel} is not in this file",
                color="#8a94a6", size="8pt",
            )
            return
        configs = _widgets_plot_renderer._figure_axis_scale_configs(
            ctx, page._fig_task_id, path, channel,
            page._fig_column_transforms,
        )
        values = ctx._figure_channel_values(
            page._fig_task_id, path, channel
        )
        if values is None or values.size == 0:
            return
        values = _apply_scale_transforms(values, configs)
        hist, edges = np.histogram(values, bins=200)
        hist_plot.plot(
            edges, hist, stepMode="center",
            fillLevel=0, brush=(90, 140, 220, 120),
            pen=pg.mkPen((50, 90, 160), width=1),
        )
        hist_plot.setTitle(str(channel), color="#5a6673", size="8pt")

    def user_percentiles(channel):
        for info in infos:
            layer = layer_for(info, channel)
            if layer is None:
                continue
            values = ctx._figure_channel_values(
                page._fig_task_id, info["plot"].get("file"), channel
            )
            if values is None or values.size == 0:
                continue
            configs = configs_for(info, channel)
            values = _apply_scale_transforms(values, configs)
            lo, hi = np.percentile(values, [0.5, 99.5])
            layer["min"] = _round_level(lo)
            layer["max"] = _round_level(hi)

    def reset_bounds(channel):
        for info in infos:
            layer = layer_for(info, channel)
            if layer is None:
                continue
            bounds = ctx._channel_full_range(
                page._fig_task_id, info["plot"].get("file"), channel
            )
            if bounds is None:
                layer.pop("min", None)
                layer.pop("max", None)
                continue
            configs = configs_for(info, channel)
            layer["min"] = _forward_scale_value(
                _round_level(bounds[0]), configs
            )
            layer["max"] = _forward_scale_value(
                _round_level(bounds[1]), configs
            )

    def on_auto_set(_=False):
        channel = current_channel()
        if not channel:
            return
        user_percentiles(channel)
        save_layers()
        refresh_bounds(channel)
        _figure_apply_change_multi(ctx, page)
        _figure_mark_dirty(ctx, page)

    def on_reset(_=False):
        channel = current_channel()
        if not channel:
            return
        reset_bounds(channel)
        save_layers()
        refresh_bounds(channel)
        _figure_apply_change_multi(ctx, page)
        _figure_mark_dirty(ctx, page)

    auto_btn = QPushButton("Auto set")
    auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    auto_btn.setEnabled(enabled)
    auto_btn.setToolTip(
        "Set Min/Max to each image's channel 0.5% and 99.5% percentiles"
    )
    reset_btn = QPushButton("Reset")
    reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    reset_btn.setEnabled(enabled)
    reset_btn.setToolTip("Set Min/Max to each image's full channel range")
    btn_row = QHBoxLayout()
    btn_row.addWidget(auto_btn)
    btn_row.addWidget(reset_btn)
    btn_row.addStretch()
    layout.addLayout(btn_row)

    show_legend = QCheckBox("Show legend")
    legend_val = common(image_plots, "show_legend", True)
    if legend_val is _MIXED:
        show_legend.setTristate(True)
        show_legend.setCheckState(Qt.CheckState.PartiallyChecked)
    else:
        show_legend.setChecked(bool(legend_val))
    show_legend.setEnabled(enabled)
    layout.addWidget(show_legend)

    def on_show_legend(_=0):
        state = show_legend.checkState()
        if state == Qt.CheckState.PartiallyChecked:
            return
        apply(
            image_plots, "show_legend",
            state == Qt.CheckState.Checked,
        )
        _figure_apply_change_multi(ctx, page)

    show_legend.stateChanged.connect(on_show_legend)
    auto_btn.clicked.connect(on_auto_set)
    reset_btn.clicked.connect(on_reset)
    if preview_combo is not None:
        preview_combo.currentIndexChanged.connect(update_histogram)
    table.currentCellChanged.connect(
        lambda *_args: update_histogram()
    )
    if channels:
        table.setCurrentCell(0, 0)
        update_histogram()


def _figure_rebuild_settings_multi(ctx, page) -> None:
    """Rebuild the settings panel for a multi-selection of plots.

    Each field shows the value when all selected plots agree, and blank
    when they differ; setting a field applies it to every selected plot.
    """
    layout = page._fig_settings_layout
    _widgets_panels._clear_settings_layout(ctx, layout)
    indices = page._fig_selected
    plots = [page._fig_plots[i] for i in indices if 0 <= i < len(page._fig_plots)]
    if not plots:
        _figure_rebuild_settings_single(ctx, page)
        return
    locked = page._fig_locked
    enabled = not locked

    layout.addWidget(QLabel(f"<b>{len(plots)} plots selected</b>"))
    hint = QLabel(
        "A value is shown only when all selected plots agree; otherwise it "
        "is blank. Setting a value applies it to all selected plots."
    )
    hint.setStyleSheet("color: gray;")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    if locked:
        note = QLabel("Draft (locked) — settings are read-only.")
        note.setStyleSheet("color: #b58900;")
        note.setWordWrap(True)
        layout.addWidget(note)

    scatter_plots = [p for p in plots if p.get("type") == "scatter"]
    hist_plots = [p for p in plots if p.get("type") == "histogram"]
    image_plots = [p for p in plots if p.get("type") == "image"]
    image_indices = [
        i for i in indices
        if 0 <= i < len(page._fig_plots)
        and page._fig_plots[i].get("type") == "image"
    ]

    def common(ps, key, default=None):
        vals = [p.get(key, default) for p in ps]
        if not vals:
            return default
        first = vals[0]
        for v in vals[1:]:
            if v != first:
                return _MIXED
        return first

    def apply(ps, key, value):
        for p in ps:
            p[key] = value

    def make_value_combo(items, current):
        combo = _NoWheelComboBox()
        combo.addItem("", _MIXED)
        for text, val in items:
            combo.addItem(text, val)
        if current is _MIXED:
            combo.setCurrentIndex(0)
        else:
            combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.setEnabled(enabled)
        return combo

    def make_color_button(ps, key, default):
        cur = common(ps, key, default)
        btn = QPushButton()
        btn.setFixedSize(36, 20)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setEnabled(enabled)
        # Scoped: a bare background rule also styles QToolTip and would
        # replace its white palette with the swatch colour.
        btn.setObjectName("figureColorButton")
        if cur is _MIXED:
            btn.setStyleSheet(
                "QPushButton#figureColorButton { "
                "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,"
                "stop:0 #cccccc, stop:1 #999999); border: 1px solid #555; }"
            )
            btn.setToolTip("Colors differ")
        else:
            btn.setStyleSheet(
                "QPushButton#figureColorButton { "
                f"background-color: rgb({cur[0]},{cur[1]},{cur[2]}); "
                "border: 1px solid #555; }"
            )

        def on_pick(_=False):
            chosen = QColorDialog.getColor(QColor(0, 0, 200), ctx.host, "Choose color")
            if chosen.isValid():
                rgb = (chosen.red(), chosen.green(), chosen.blue())
                apply(ps, key, rgb)
                btn.setStyleSheet(
                    "QPushButton#figureColorButton { "
                    f"background-color: rgb({rgb[0]},{rgb[1]},{rgb[2]}); "
                    "border: 1px solid #555; }"
                )
                _figure_apply_change_multi(ctx, page)

        btn.clicked.connect(on_pick)
        return btn

    def widget_for(plot):
        for i, candidate in enumerate(page._fig_plots):
            if candidate is plot and 0 <= i < len(page._fig_cards):
                return page._fig_cards[i].plot_widget()
        return None

    def make_range_row(ps, axis):
        min_key = f"{axis}min"
        max_key = f"{axis}max"
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        amin = common(ps, min_key)
        amax = common(ps, max_key)

        # Image plots keep the legacy Auto checkbox (no channel/Scale).
        if any(p.get("type") == "image" for p in ps):
            auto = QCheckBox("Auto")
            if amin is _MIXED or amax is _MIXED:
                auto.setTristate(True)
                auto.setCheckState(Qt.CheckState.PartiallyChecked)
            else:
                auto.setChecked(amin is None and amax is None)
            auto.setEnabled(enabled)

            min_spin = _LogStepSpinBox(
                None if amin is _MIXED else amin, lambda v: commit()
            )
            max_spin = _LogStepSpinBox(
                None if amax is _MIXED else amax, lambda v: commit()
            )

            def commit():
                st = auto.checkState()
                if st == Qt.CheckState.Checked:
                    apply(ps, min_key, None)
                    apply(ps, max_key, None)
                    min_spin.set_value(None)
                    max_spin.set_value(None)
                elif st == Qt.CheckState.Unchecked:
                    mn = min_spin.value()
                    mx = max_spin.value()
                    if mn is not None and mx is not None:
                        apply(ps, min_key, mn)
                        apply(ps, max_key, mx)
                editable = (
                    enabled and auto.checkState() != Qt.CheckState.Checked
                )
                min_spin.set_enabled(editable)
                max_spin.set_enabled(editable)
                _figure_apply_change_multi(ctx, page)

            auto.stateChanged.connect(lambda _=0: commit())
            editable = enabled and auto.checkState() != Qt.CheckState.Checked
            min_spin.set_enabled(editable)
            max_spin.set_enabled(editable)
            h.addWidget(auto)
            h.addWidget(QLabel("Min"))
            h.addWidget(min_spin)
            h.addWidget(QLabel("Max"))
            h.addWidget(max_spin)
            h.addStretch()
            return row

        # Three-mode row for scatter / overlay / histogram.
        modes = [
            _widgets_plot_renderer._figure_axis_mode(p, axis, p.get("type"))
            for p in ps
        ]
        mode = modes[0] if modes and all(m == modes[0] for m in modes) else None
        combo = _NoWheelComboBox()
        if mode is None:
            combo.addItem("Mixed", None)
        combo.addItem("Manual", "manual")
        combo.addItem("From scale", "scale")
        combo.addItem("Auto", "auto")
        if mode is not None:
            combo.setCurrentIndex(max(0, combo.findData(mode)))
        combo.setEnabled(enabled)
        combo.setMinimumWidth(104)
        combo.setStyleSheet(TOOLTIP_QSS)

        def axis_configs(p):
            return _widgets_plot_renderer._figure_axis_scale_configs(
                ctx, page._fig_task_id, p.get("file"), p.get(axis),
                page._fig_column_transforms,
            )

        def common_display(key):
            vals = [
                _widgets_plot_renderer._figure_display_range_value(
                    p.get(key), axis_configs(p)
                )
                for p in ps
            ]
            if not vals:
                return None
            first = vals[0]
            for value in vals[1:]:
                if value != first:
                    return _MIXED
            return first

        amin_disp = common_display(min_key)
        amax_disp = common_display(max_key)
        min_spin = _LogStepSpinBox(
            None if amin_disp is _MIXED else amin_disp,
            lambda v: commit_spin(),
        )
        max_spin = _LogStepSpinBox(
            None if amax_disp is _MIXED else amax_disp,
            lambda v: commit_spin(),
        )

        def commit_spin():
            if mode != "manual":
                return
            mn = min_spin.value()
            mx = max_spin.value()
            if mn is not None and mx is not None:
                for p in ps:
                    configs = axis_configs(p)
                    p[min_key] = _forward_scale_value(mn, configs)
                    p[max_key] = _forward_scale_value(mx, configs)
                    _widgets_plot_renderer._figure_save_range_record(
                        p, axis, "manual", False
                    )
                _figure_apply_change_multi(ctx, page)

        def on_mode():
            new_mode = combo.currentData()
            if new_mode is None:
                return
            for p in ps:
                if new_mode == "manual":
                    widget = widget_for(p)
                    if widget is not None:
                        lo, hi = _widgets_plot_renderer._figure_axis_range(
                            ctx, page._fig_task_id, p.get("file"), p, axis,
                            widget, page._fig_column_transforms,
                        )
                        if lo is not None and hi is not None:
                            p[min_key] = lo
                            p[max_key] = hi
                else:
                    p[min_key] = None
                    p[max_key] = None
                p[f"{axis}_range_mode"] = new_mode
                p.pop(f"{axis}_range_auto_fallback", None)
                _widgets_plot_renderer._figure_save_range_record(
                    p, axis, new_mode, False
                )
            _figure_apply_change_multi(ctx, page)
            _figure_rebuild_settings_multi(ctx, page)

        combo.currentIndexChanged.connect(lambda _=0: on_mode())
        editable = enabled and mode == "manual"
        min_spin.set_enabled(editable)
        max_spin.set_enabled(editable)

        h.addWidget(combo)
        h.addWidget(QLabel("Min"))
        h.addWidget(min_spin)
        h.addWidget(QLabel("Max"))
        h.addWidget(max_spin)
        h.addStretch()
        return row

    records = _data_files._available_files(ctx, page._fig_task_id)

    # Union of columns across every selected plot's file.
    col_set = []
    seen = set()
    for p in plots:
        rec = _widgets_plot_renderer._figure_record(ctx, p.get("file"))
        for c in (
            _data_columns._columns_for(ctx, rec.get("parquet"), page._fig_task_id)
            if rec else []
        ):
            if c not in seen:
                seen.add(c)
                col_set.append(c)

    # File.
    layout.addWidget(QLabel("File"))
    file_combo = make_value_combo(
        [(r.get("name", ""), r.get("parquet", "")) for r in records],
        common(plots, "file"),
    )
    layout.addWidget(file_combo)

    def on_file_changed(_=0):
        f = file_combo.currentData()
        if f is None or f is _MIXED:
            return
        for p in plots:
            p["file"] = f
            p["file_name"] = file_combo.currentText()
            rec = _widgets_plot_renderer._figure_record(ctx, f)
            cols = _data_columns._columns_for(ctx,
                rec.get("parquet"), page._fig_task_id
            ) if rec else []
            p["x"] = p.get("last_x") if p.get("last_x") in cols else None
            if _is_scatter_plot(p.get("type")):
                p["y"] = p.get("last_y") if p.get("last_y") in cols else None
                p["color_param"] = (
                    p.get("last_color_param")
                    if p.get("last_color_param") in cols
                    else None
                )
            if p.get("type") != "image":
                _widgets_plot_renderer._figure_sync_range_record(p, "x")
                _widgets_plot_renderer._figure_sync_range_record(p, "y")
        _figure_apply_change_multi(ctx, page)
        _figure_rebuild_settings_multi(ctx, page)

    file_combo.currentIndexChanged.connect(on_file_changed)

    # X parameter (omit when every selected plot is an image — image axes
    # are fixed to the image's own spatial coordinates).
    x_combo = None
    if any(p.get("type") != "image" for p in plots):
        layout.addWidget(QLabel("X parameter"))
        xv = common(plots, "x")
        x_combo = _widgets_plot_renderer._figure_param_combo(ctx, col_set, None if xv is _MIXED else xv, enabled)
        layout.addWidget(x_combo)

    def on_x(v):
        v = v or None
        for p in plots:
            p["x"] = v
            p["last_x"] = v
            _widgets_plot_renderer._figure_sync_range_record(p, "x")
        _figure_apply_change_multi(ctx, page)
        _figure_rebuild_settings_multi(ctx, page)

    if x_combo is not None:
        x_combo.currentTextChanged.connect(on_x)

    # Filter: apply an upstream gate (gate + ancestors) to the data.
    layout.addWidget(QLabel("Filter"))
    filter_combo = _NoWheelComboBox()
    filter_combo.addItem("", _MIXED)
    filter_combo.addItem("None", None)
    filter_options = _figure_filter_options(ctx, page._fig_task_id)
    for label, val in filter_options:
        filter_combo.addItem(label, val)
    fv = common(plots, "filter")
    if fv is _MIXED:
        filter_combo.setCurrentIndex(0)
    elif fv is None:
        filter_combo.setCurrentIndex(1)
    else:
        idx = 0
        for k, (label, val) in enumerate(filter_options):
            if (
                val.get("task_id") == fv.get("task_id")
                and val.get("gate_id") == fv.get("gate_id")
            ):
                idx = k + 2
                break
        filter_combo.setCurrentIndex(idx)
    filter_combo.setEnabled(enabled)
    layout.addWidget(filter_combo)

    def on_filter_changed(_=0):
        data = filter_combo.currentData()
        if data is _MIXED:
            return
        apply(plots, "filter", data)
        # Keep the current view range; only the data subset changes.
        for i in indices:
            if 0 <= i < len(page._fig_cards):
                vb = page._fig_cards[i].plot_widget().getPlotItem().getViewBox()
                xr, yr = vb.viewRange()
                _widgets_plot_renderer._figure_render(ctx,
                    page._fig_plots[i], page._fig_cards[i].plot_widget(),
                    column_transforms=page._fig_column_transforms,
                    task_id=page._fig_task_id,
                )
                vb.disableAutoRange()
                vb.setRange(xRange=(xr[0], xr[1]), yRange=(yr[0], yr[1]), padding=0)
        _figure_mark_dirty(ctx, page)

    filter_combo.currentIndexChanged.connect(on_filter_changed)

    if image_plots:
        _figure_multi_image_settings(
            ctx, page, layout, image_plots, enabled, common, apply
        )

    # Y parameter (scatter only).
    y_combo = None
    if scatter_plots:
        layout.addWidget(QLabel("Y parameter"))
        yv = common(scatter_plots, "y")
        y_combo = _widgets_plot_renderer._figure_param_combo(ctx, col_set, None if yv is _MIXED else yv, enabled)
        layout.addWidget(y_combo)

        def on_y(v):
            v = v or None
            for p in scatter_plots:
                p["y"] = v
                p["last_y"] = v
                _widgets_plot_renderer._figure_sync_range_record(p, "y")
            _figure_apply_change_multi(ctx, page)
            _figure_rebuild_settings_multi(ctx, page)

        y_combo.currentTextChanged.connect(on_y)

    # Color settings (scatter only).
    if scatter_plots:
        layout.addWidget(QLabel("Color mode"))
        mode_combo = make_value_combo(
            FIGURE_COLOR_MODES, common(scatter_plots, "color_mode", "density")
        )
        layout.addWidget(mode_combo)

        def on_mode_changed(_=0):
            data = mode_combo.currentData()
            if data is _MIXED:
                return
            apply(scatter_plots, "color_mode", data)
            _figure_apply_change_multi(ctx, page)
            _figure_rebuild_settings_multi(ctx, page)

        mode_combo.currentIndexChanged.connect(on_mode_changed)

        mode_val = common(scatter_plots, "color_mode", "density")
        if mode_val is not _MIXED:
            if mode_val == "parameter":
                layout.addWidget(QLabel("Color parameter"))
                cpv = common(scatter_plots, "color_param")
                cp_combo = _widgets_plot_renderer._figure_param_combo(ctx,
                    col_set, None if cpv is _MIXED else cpv, enabled
                )
                layout.addWidget(cp_combo)

                def on_cp(v):
                    apply(scatter_plots, "color_param", v or None)
                    apply(scatter_plots, "last_color_param", v or None)
                    _figure_apply_change_multi(ctx, page)

                cp_combo.currentTextChanged.connect(on_cp)
            elif mode_val == "solid":
                layout.addWidget(QLabel("Solid color"))
                layout.addWidget(make_color_button(
                    scatter_plots, "solid_color", (0, 0, 200)
                ))
            else:
                layout.addWidget(QLabel("Palette"))
                palette_combo = make_value_combo(
                    [(p, p) for p in _palette_names()],
                    common(scatter_plots, "palette", _default_palette()),
                )
                _widgets_colormap._add_more_colormaps(ctx, palette_combo)
                layout.addWidget(palette_combo)

                def on_palette(_=0):
                    data = palette_combo.currentData()
                    if data is _MIXED:
                        return
                    apply(scatter_plots, "palette", data)
                    _figure_apply_change_multi(ctx, page)

                palette_combo.currentIndexChanged.connect(on_palette)

        # Point size.
        layout.addWidget(QLabel("Point size"))
        ps_row = QWidget()
        ph = QHBoxLayout(ps_row)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(4)
        point_fixed = QCheckBox("Fixed")
        fixed_val = common(scatter_plots, "fixed_point_size", False)
        if fixed_val is _MIXED:
            point_fixed.setTristate(True)
            point_fixed.setCheckState(Qt.CheckState.PartiallyChecked)
        else:
            point_fixed.setChecked(bool(fixed_val))
        point_fixed.setEnabled(enabled)
        point_fixed.setToolTip(
            "Use the size below, in screen pixels. Points stay the same size "
            "when you zoom."
        )

        ps_val = common(scatter_plots, "point_size", 4)
        if ps_val is not _MIXED:
            ps_val = _widgets_plot_renderer._point_size_px(ps_val)

        def on_point_size(v):
            apply(
                scatter_plots, "point_size",
                _widgets_plot_renderer._point_size_px(v),
            )
            _figure_apply_change_multi(ctx, page)

        point_spin = _LogStepSpinBox(None if ps_val is _MIXED else ps_val, on_point_size)
        point_spin.set_enabled(enabled and point_fixed.isChecked())

        def on_point_fixed(_=0):
            st = point_fixed.checkState()
            if st == Qt.CheckState.PartiallyChecked:
                return
            apply(scatter_plots, "fixed_point_size", st == Qt.CheckState.Checked)
            point_spin.set_enabled(enabled and st == Qt.CheckState.Checked)
            _figure_apply_change_multi(ctx, page)

        point_fixed.stateChanged.connect(on_point_fixed)

        ph.addWidget(point_fixed)
        ph.addWidget(point_spin)
        ph.addStretch()
        layout.addWidget(ps_row)

    # Histogram settings.
    if hist_plots:
        layout.addWidget(QLabel("Bins"))
        bv = common(hist_plots, "bins", 20)

        def on_bins(v):
            apply(hist_plots, "bins", int(float(v)))
            _figure_apply_change_multi(ctx, page)

        bins_spin = _LogStepSpinBox(None if bv is _MIXED else bv, on_bins)
        bins_spin.set_enabled(enabled)
        layout.addWidget(bins_spin)

        layout.addWidget(QLabel("Display mode"))
        hist_mode_combo = make_value_combo(
            FIGURE_HISTOGRAM_MODES, common(hist_plots, "hist_mode", "histogram")
        )
        layout.addWidget(hist_mode_combo)

        def on_hist_mode(_=0):
            data = hist_mode_combo.currentData()
            if data is _MIXED:
                return
            apply(hist_plots, "hist_mode", data)
            _figure_apply_change_multi(ctx, page)

        hist_mode_combo.currentIndexChanged.connect(on_hist_mode)

        layout.addWidget(QLabel("Histogram color"))
        layout.addWidget(make_color_button(hist_plots, "hist_color", (0, 0, 200)))
        layout.addWidget(QLabel("Curve color"))
        layout.addWidget(make_color_button(hist_plots, "curve_color", (200, 40, 40)))

    # X range.
    layout.addWidget(QLabel("X range"))
    layout.addWidget(make_range_row(plots, "x"))

    if scatter_plots:
        layout.addWidget(QLabel("Y range"))
        layout.addWidget(make_range_row(scatter_plots, "y"))
    if image_plots:
        label = "Y range (images)" if scatter_plots or hist_plots else "Y range"
        layout.addWidget(QLabel(label))
        layout.addWidget(make_range_row(image_plots, "y"))

    # Size (width/height in canvas units).
    layout.addWidget(QLabel("Size (px)"))
    size_row = QWidget()
    sh = QHBoxLayout(size_row)
    sh.setContentsMargins(0, 0, 0, 0)
    sh.setSpacing(4)
    size_val = common(plots, "size", [440, 340])
    if size_val is _MIXED:
        w_val = h_val = _MIXED
    else:
        w_val, h_val = int(size_val[0]), int(size_val[1])

    def on_size_changed(v=None):
        w = width_field.value()
        h = height_field.value()
        if w is None or h is None:
            return
        for i in indices:
            _figure_resize_card(ctx, page, i, int(w), int(h))
        _figure_mark_dirty(ctx, page)

    width_field = _SizeField(None if w_val is _MIXED else w_val, on_size_changed)
    height_field = _SizeField(None if h_val is _MIXED else h_val, on_size_changed)
    width_field.set_enabled(enabled)
    height_field.set_enabled(enabled)
    sh.addWidget(QLabel("W"))
    sh.addWidget(width_field)
    sh.addWidget(QLabel("H"))
    sh.addWidget(height_field)
    sh.addStretch()
    layout.addWidget(size_row)

    if image_plots:
        def image_resolution(plot):
            size = plot.get("size") or [440, 340]
            return int(round(size[0] / 10.0)) if size[0] else None

        res_values = [image_resolution(p) for p in image_plots]
        res_common = (
            res_values[0]
            if res_values and all(v == res_values[0] for v in res_values)
            else None
        )

        def legend_extra(index):
            try:
                widget = page._fig_cards[index].plot_widget()
            except (IndexError, RuntimeError):
                return 0
            legend = getattr(widget, "_legend_widget", None)
            if legend is not None and legend.isVisible():
                return legend.width() + 4
            return 0

        def sync_size_fields():
            sizes = [tuple(p.get("size") or [440, 340]) for p in plots]
            if sizes and all(s == sizes[0] for s in sizes):
                width_field.set_value(sizes[0][0])
                height_field.set_value(sizes[0][1])
            else:
                width_field.set_value(None)
                height_field.set_value(None)
            values = [image_resolution(p) for p in image_plots]
            res_field.set_value(
                values[0]
                if values and all(v == values[0] for v in values)
                else None
            )

        def on_resolution_changed(_=None):
            resolution = res_field.value()
            if resolution is None:
                return
            for i in image_indices:
                plot = page._fig_plots[i]
                size = plot.get("size") or [440, 340]
                w_old, h_old = int(size[0]), int(size[1])
                w_new = int(resolution) * 10
                h_new = (
                    int(round(h_old * w_new / w_old))
                    if w_old > 0 and h_old
                    else int(round(w_new * 0.77))
                )
                _figure_resize_card(ctx, page, i, w_new, h_new)
            sync_size_fields()
            _figure_mark_dirty(ctx, page)

        def on_origin_multi(_=False):
            for i in image_indices:
                plot = page._fig_plots[i]
                widget = page._fig_cards[i].plot_widget()
                extent = getattr(widget, "_img_extent", None)
                if not extent:
                    continue
                size = plot.get("size") or [440, 340]
                img_w = extent[1] - extent[0] + 1
                img_h = extent[3] - extent[2] + 1
                height = int(size[1])
                if height <= 0 or img_w <= 0 or img_h <= 0:
                    continue
                width = int(round(height * img_w / img_h)) + legend_extra(i)
                width = max(200, min(4000, width))
                _figure_resize_card(ctx, page, i, width, height)
            sync_size_fields()
            _figure_mark_dirty(ctx, page)

        def on_square_multi(_=False):
            for i in image_indices:
                plot = page._fig_plots[i]
                size = plot.get("size") or [440, 340]
                height = int(size[1])
                if height <= 0:
                    continue
                width = max(200, min(4000, height + legend_extra(i)))
                _figure_resize_card(ctx, page, i, width, height)
            sync_size_fields()
            _figure_mark_dirty(ctx, page)

        layout.addWidget(QLabel("Resolution"))
        res_row = QWidget()
        rh = QHBoxLayout(res_row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(4)
        res_field = _SizeField(
            res_common, lambda v: on_resolution_changed(),
            minimum=20, maximum=400,
        )
        res_field.set_enabled(enabled)
        rh.addWidget(res_field)
        origin_btn = QPushButton("Origin")
        origin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        origin_btn.setEnabled(enabled)
        origin_btn.setToolTip("Match each image's original aspect ratio")
        origin_btn.clicked.connect(on_origin_multi)
        rh.addWidget(origin_btn)
        square_btn = QPushButton("Square")
        square_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        square_btn.setEnabled(enabled)
        square_btn.setToolTip("Make each image card square")
        square_btn.clicked.connect(on_square_multi)
        rh.addWidget(square_btn)
        rh.addStretch()
        layout.addWidget(res_row)

    # Display options.
    layout.addWidget(QLabel("Display"))
    for label, key in (
        ("Show axes", "show_axes"),
        ("Show axis names", "show_axis_names"),
        ("Show indices", "show_indices"),
        ("Show sample name", "show_sample_name"),
    ):
        cb = QCheckBox(label)
        v = common(plots, key, True)
        if v is _MIXED:
            cb.setTristate(True)
            cb.setCheckState(Qt.CheckState.PartiallyChecked)
        else:
            cb.setChecked(bool(v))
        cb.setEnabled(enabled)

        def make_toggle(k, c):
            def h(_=0):
                st = c.checkState()
                if st == Qt.CheckState.PartiallyChecked:
                    return
                apply(plots, k, st == Qt.CheckState.Checked)
                _figure_apply_display_all(ctx, page)

            return h

        cb.stateChanged.connect(make_toggle(key, cb))
        layout.addWidget(cb)

    layout.addWidget(QLabel("Font sizes"))
    for label, key, default in (
        ("Axis names", "axis_name_font_size", 11),
        ("Indices", "index_font_size", 10),
        ("Sample name", "sample_name_font_size", 9),
    ):
        row = QWidget()
        rh = QHBoxLayout(row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(6)
        rh.addWidget(QLabel(label))
        value = common(plots, key, default)
        spin = _NoWheelSpinBox()
        spin.setRange(6, 32)
        spin.setSuffix(" pt")
        spin.setValue(int(default if value is _MIXED else value))
        spin.setEnabled(enabled)
        rh.addWidget(spin)
        rh.addStretch()
        layout.addWidget(row)

        def on_font_size(v, k=key):
            apply(plots, k, int(v))
            _figure_apply_display_all(ctx, page)

        spin.valueChanged.connect(on_font_size)

    layout.addStretch()


def _figure_point_size_settings(ctx, layout, plot_dict, plot_widget, enabled, on_change) -> None:
    """Point-size row shared by scatter and overlay-scatter settings."""
    def on_point_size(v):
        plot_dict["point_size"] = _widgets_plot_renderer._point_size_px(v)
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
    point_px = _widgets_plot_renderer._point_size_px(
        plot_dict.get("point_size")
    )
    if plot_dict.get("fixed_point_size"):
        # Migrate a data-unit size saved by an older project.
        plot_dict["point_size"] = point_px
    point_spin = _LogStepSpinBox(point_px, on_point_size)
    point_spin.set_enabled(enabled and point_fixed.isChecked())
    ph.addWidget(point_fixed)
    ph.addWidget(point_spin)
    ph.addStretch()
    layout.addWidget(ps_row)

    def on_point_fixed(toggled):
        plot_dict["fixed_point_size"] = toggled
        point_spin.set_enabled(enabled and toggled)
        if toggled:
            point_px = _widgets_plot_renderer._point_size_px(
                plot_dict.get("point_size")
            )
            point_spin.set_value(point_px)
            plot_dict["point_size"] = point_px
        on_change()

    point_fixed.toggled.connect(on_point_fixed)


def _figure_overlay_gate_options(ctx, page, plot_dict) -> list:
    """Gates of the plot's file, one entry per upstream gate."""
    path = plot_dict.get("file")
    if not path:
        return []
    options = []
    for task in _data_files._task_chain(ctx, page._fig_task_id):
        if task.get("id") == page._fig_task_id:
            continue
        if task.get("type") != "gating":
            continue
        for gate in _data_stores._gating_gates_for(ctx, task, path):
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


def _figure_overlay_pick(ctx, page, index, plot_dict, on_change) -> None:
    """Choose the layers of an overlay scatter (gates, in order)."""
    options = _figure_overlay_gate_options(ctx, page, plot_dict)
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
    if page is not None:
        _figure_rebuild_settings(ctx, page)
    on_change()


def _figure_overlay_settings(ctx, layout, plot_dict, plot_widget, enabled, on_change, page=None, index=None) -> None:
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
        lambda _=False: _figure_overlay_pick(ctx,
            page, index, plot_dict, on_change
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
    if page is not None:
        for opt in _figure_overlay_gate_options(ctx, page, plot_dict):
            names[(opt["task_id"], opt["gate_id"])] = opt["name"]

    syncing = {"value": False}

    def on_check(item):
        if syncing["value"] or page is None:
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
        if page is not None:
            QTimer.singleShot(
                0, lambda: _figure_rebuild_settings(ctx, page)
            )
        on_change()

    table.rowMoved.connect(on_move)

    if not layers:
        empty = QLabel("No layers yet — use Select gates… to add some.")
        empty.setStyleSheet("color: #8a94a6;")
        layout.addWidget(empty)

    _figure_point_size_settings(ctx,
        layout, plot_dict, plot_widget, enabled, on_change
    )


def _figure_overlay_masks(ctx, plot_dict, task_id, parquet_path) -> dict:
    """{'task|gate': full-row bool mask} for every visible layer."""
    import numpy as np

    layers = [
        layer for layer in plot_dict.get("layers") or []
        if layer.get("visible", True) and layer.get("task_id")
        and layer.get("gate_id")
    ]
    masks = {}
    if not layers or not parquet_path:
        return masks
    groups = {}
    for layer in layers:
        groups.setdefault(layer["task_id"], []).append(layer)
    full_rows = int(_data_columns._data_row_count(ctx, parquet_path) or 0)
    for gate_task_id, group in groups.items():
        gating_task = ctx._find_task_by_id(gate_task_id)
        if gating_task is None:
            continue
        gates = _data_stores._gating_gates_for(ctx, gating_task, parquet_path)
        if not gates:
            continue
        by_id = {g["id"]: g for g in gates}
        needed = set()
        gate_ids = []
        for layer in group:
            gate_id = layer.get("gate_id")
            if gate_id not in by_id:
                continue
            for gate in _gate_chain(gates, gate_id):
                needed |= _gate_needed_columns(gate, by_id)
            gate_ids.append(gate_id)
        if not needed:
            continue
        try:
            values = _data_columns._column_data(ctx,
                gate_task_id, parquet_path, list(needed)
            )
        except Exception:  # noqa: BLE001
            continue
        if not values:
            continue
        index = _data_sampling._subsample_row_index(ctx, task_id, parquet_path)
        for gate_id in gate_ids:
            try:
                mask = _compute_gate_filter_mask(
                    gates, gate_id, parquet_path, {},
                    existing=set(values), extra=values,
                )
            except Exception:  # noqa: BLE001
                mask = None
            if mask is None:
                continue
            mask = np.asarray(mask, dtype=bool)
            if index is not None and len(mask) == full_rows:
                mask = mask[index]
            masks[(gate_task_id, gate_id)] = mask
    return masks


def _figure_overlay_point_colors(ctx, plot_dict, task_id, parquet_path, n_points, keep, indices, pooled, picked, max_points):
    """Per-point RGB colours; later (lower) layers are painted first."""
    import numpy as np

    colors = np.empty((n_points, 3), dtype=np.uint8)
    colors[:, :] = OVERLAY_OTHER_COLOR
    masks = _figure_overlay_masks(ctx, plot_dict, task_id, parquet_path)
    keep = np.asarray(keep, dtype=bool)
    layers = [
        layer for layer in plot_dict.get("layers") or []
        if layer.get("visible", True)
    ]
    # Bottom row first so the topmost layer's colour overwrites it.
    for layer in reversed(layers):
        mask = masks.get((layer.get("task_id"), layer.get("gate_id")))
        if mask is None:
            continue
        if pooled:
            if indices is None or indices.size == 0:
                continue
            if int(indices.max()) >= mask.size:
                continue
            mask = mask[indices]
            if mask.size != keep.size:
                continue
            mask = mask[keep]
            if mask.size > max_points:
                mask = mask[:max_points]
        else:
            if mask.size != keep.size:
                continue
            mask = mask[keep]
            if picked is not None:
                mask = mask[picked]
        if mask.size != n_points:
            continue
        color = layer.get("color") or (0, 0, 200)
        colors[mask] = (
            int(color[0]), int(color[1]), int(color[2])
        )
    return colors


def _figure_channel_values(ctx, task_id, parquet_path, channel, max_points: int | None=200000, extra_stages=None):
    """Finite values of one image channel (sampled unless max_points=None)."""
    import numpy as np

    values = _data_columns._column_data(ctx,
        task_id, parquet_path, [channel], extra_stages=extra_stages
    ).get(channel)
    if values is None:
        return None
    values = np.asarray(values, dtype="float64")
    values = values[np.isfinite(values)]
    if max_points is not None and values.size > max_points:
        rng = np.random.default_rng(42)
        values = values[rng.choice(values.size, max_points, replace=False)]
    return values


_MIXED = object()

