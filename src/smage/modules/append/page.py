"""Append module: add columns from external CSV files to internal tables.

The internal files keep their data; the appended columns are written to one
companion parquet per file inside this module's folder and are exposed to
downstream modules through :mod:`smage.data.outputs`.  Matching happens on a
key column present in both the internal file and the external CSV.
"""
from __future__ import annotations

import copy
import os
import queue
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStyle,
    QStyleOptionButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from smage.core.constants import MODULE_STATE_MODIFIED, _FEATURE_LOG_LIMIT
from smage.data import columns as _data_columns
from smage.data import external_csv as _external_csv
from smage.data import files as _data_files
from smage.data import naming as _data_naming
from smage.data import outputs as _data_outputs
from smage.data import sampling as _data_sampling
from smage.widgets import panels as _widgets_panels
from smage.widgets import picker as _widgets_picker
from smage.widgets.controls import _NoWheelComboBox
from smage.widgets.resources import _lock_pixmap


_MATCH_CHECK_COL = 0
_MATCH_INTERNAL_COL = 1
_MATCH_EXTERNAL_COL = 2
_MATCH_STAT_COLS = (3, 4, 5, 6)
_MATCH_STATUS_COL = 7

_GREY = "#6b7785"
_BLUE = "#1a73e8"
_GREEN = "#1e8e3e"
_RED = "#c0392b"


# ---------------------------------------------------------------------------
# Small widgets
# ---------------------------------------------------------------------------

class _AppCheckHeader(QHeaderView):
    """Horizontal header whose first section is a tri-state check box."""

    toggle_requested = Signal()

    def __init__(self, orientation, parent=None) -> None:
        super().__init__(orientation, parent)
        self._check_state = Qt.CheckState.Unchecked
        self.setSectionsClickable(True)

    def check_state(self):
        return self._check_state

    def set_check_state(self, state) -> None:
        if state != self._check_state:
            self._check_state = state
            self.viewport().update()

    def paintSection(self, painter, rect, logical_index) -> None:  # noqa: N802
        super().paintSection(painter, rect, logical_index)
        if logical_index != _MATCH_CHECK_COL:
            return
        option = QStyleOptionButton()
        option.state |= QStyle.StateFlag.State_Enabled
        size = 14
        option.rect = QRect(
            rect.center().x() - size // 2,
            rect.center().y() - size // 2,
            size, size,
        )
        state = self._check_state
        if state == Qt.CheckState.Checked:
            option.state |= QStyle.StateFlag.State_On
        elif state == Qt.CheckState.PartiallyChecked:
            option.state |= QStyle.StateFlag.State_NoChange
        else:
            option.state |= QStyle.StateFlag.State_Off
        QApplication.style().drawControl(
            QStyle.ControlElement.CE_CheckBox, option, painter
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if self.logicalIndexAt(event.position().toPoint().x()) == (
            _MATCH_CHECK_COL
        ):
            self.toggle_requested.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class _AppMatchTable(QTableWidget):
    """Match table whose first column holds the row check box."""

    def __init__(self, on_toggle=None, parent=None) -> None:
        super().__init__(parent)
        self._on_toggle = on_toggle
        self._last_row = None

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        index = self.indexAt(event.position().toPoint())
        if (
            index.isValid()
            and index.column() == _MATCH_CHECK_COL
            and event.button() == Qt.MouseButton.LeftButton
            and self._on_toggle is not None
        ):
            row = index.row()
            item = self.item(row, _MATCH_CHECK_COL)
            if item is not None:
                checked = item.checkState() == Qt.CheckState.Checked
                state = (
                    Qt.CheckState.Unchecked if checked
                    else Qt.CheckState.Checked
                )
                if (
                    event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                    and self._last_row is not None
                ):
                    rows = list(range(
                        min(self._last_row, row),
                        max(self._last_row, row) + 1,
                    ))
                else:
                    rows = [row]
                self._last_row = row
                self._on_toggle(rows, state)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and index.column() == _MATCH_CHECK_COL:
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _AppLazyCombo(_NoWheelComboBox):
    """External-file picker that fills its list the first time it is opened."""

    def __init__(self, options, current=None, parent=None) -> None:
        super().__init__(parent)
        self._options = list(options)  # [(label, path)]
        self._populated = False
        self._current = current
        self._apply_current()

    def _label_for(self, value) -> str:
        for label, data in self._options:
            if data == value:
                return label
        return ""

    def _apply_current(self) -> None:
        self.blockSignals(True)
        self.clear()
        if self._current is not None:
            self.addItem(
                self._label_for(self._current) or str(self._current),
                self._current,
            )
            self.setCurrentIndex(0)
        else:
            self.addItem("", None)
            self.setCurrentIndex(0)
        self.blockSignals(False)

    def set_value(self, value) -> None:
        """Show `value` without a signal."""
        self._current = value
        if self._populated:
            self.blockSignals(True)
            idx = self.findData(value)
            self.setCurrentIndex(max(0, idx))
            self.blockSignals(False)
        else:
            self._apply_current()

    def showPopup(self) -> None:  # noqa: N802 - Qt naming
        if not self._populated:
            self.blockSignals(True)
            self.clear()
            self.addItem("", None)
            for label, data in self._options:
                self.addItem(label, data)
            idx = self.findData(self._current)
            self.setCurrentIndex(max(0, idx))
            self._populated = True
            self.blockSignals(False)
        super().showPopup()


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

def _build_append_page(ctx, name: str, task_def: dict, locked: bool) -> QWidget:
    """Build the Append page: files/keys (1) | match (2) | columns+log (2)."""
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
        f"<b>{_data_files._module_display_title(ctx, task_def.get('id'), name)}"
        "</b>"
    ))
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
    save_btn = QPushButton("Save")
    save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    save_btn.setEnabled(not locked)
    close_btn = QPushButton("Close")
    close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    close_btn.clicked.connect(lambda _=False: _app_close(ctx, page))
    tl.addWidget(save_btn)
    tl.addWidget(close_btn)
    layout.addWidget(bar)

    params = task_def.setdefault("params", {})
    params.setdefault("internal_files", [])
    params.setdefault("external_files", [])
    params.setdefault("key_internal", None)
    params.setdefault("key_external", None)
    params.setdefault("matches", {})
    params.setdefault("unchecked", [])
    params.setdefault("match_stats", {})
    params.setdefault("columns", [])
    params.setdefault("external_columns", [])
    params.setdefault("outputs", {})
    params.setdefault("run_status", {})
    params.setdefault("log", [])
    page._app_task_def = task_def
    page._app_task_id = task_def.get("id")
    page._app_params = params
    page._app_locked = locked
    page._app_save_btn = save_btn
    page._app_dirty = False
    page._app_snapshot = copy.deepcopy(params)
    page._app_log_lines = list(params.get("log") or [])
    page._app_running = False
    page._app_cancel = False
    page._app_pending_outputs = {}
    page._app_queue = None
    page._app_calc_timer = None
    page._app_match_running = False
    page._app_match_cancel = False
    page._app_match_token = 0
    page._app_match_queue = None
    page._app_match_timer = None
    page._app_header_running = False
    page._app_header_token = 0
    page._app_header_queue = None
    page._app_header_timer = None
    page._app_status_token = 0
    page._app_status_pending = 0
    page._app_status_queue = None
    page._app_status_timer = None
    page._app_existing_cache = None
    page._app_col_warns = []
    save_btn.clicked.connect(lambda _=False: _app_save_now(ctx, page))

    content = QWidget()
    content.setStyleSheet("background: #f5f8fb;")
    row = QVBoxLayout(content)
    row.setContentsMargins(12, 12, 12, 12)
    row.setSpacing(10)

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)

    left = QSplitter(Qt.Orientation.Vertical)
    left.setChildrenCollapsible(False)
    left.addWidget(_app_internal_panel(ctx, page))
    left.addWidget(_app_external_panel(ctx, page))
    left.addWidget(_app_key_panel(ctx, page))
    left.setStretchFactor(0, 3)
    left.setStretchFactor(1, 3)
    left.setStretchFactor(2, 1)
    left.setSizes([160, 160, 100])
    splitter.addWidget(left)

    splitter.addWidget(_app_match_panel(ctx, page))

    right = QSplitter(Qt.Orientation.Vertical)
    right.setChildrenCollapsible(False)
    right.addWidget(_app_columns_panel(ctx, page))
    right.addWidget(_app_log_panel(ctx, page))
    right.setStretchFactor(0, 3)
    right.setStretchFactor(1, 1)
    right.setSizes([420, 130])
    splitter.addWidget(right)

    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 2)
    splitter.setStretchFactor(2, 2)
    splitter.setSizes([230, 600, 480])
    row.addWidget(splitter, 1)
    layout.addWidget(content, 1)

    _app_refresh_files(ctx, page)
    _app_mark_clean(ctx, page)
    return page


def _app_internal_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Internal Data Files</b>"))
    hint = QLabel(
        "Table files only — image files are not listed. The appended columns "
        "become visible below this module."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet(f"color: {_GREY};")
    lay.addWidget(hint)
    btn = QPushButton("Select internal files…")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setEnabled(not page._app_locked)
    lay.addWidget(btn)
    box = QListWidget()
    box.setFixedHeight(80)
    box.setStyleSheet(
        "QListWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
    )
    lay.addWidget(box)
    lay.addStretch()
    page._app_internal_btn = btn
    page._app_internal_box = box
    btn.clicked.connect(lambda _=False: _app_select_internal(ctx, page))
    return panel


def _app_external_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>External CSV Files</b>"))
    hint = QLabel(
        "Comma-separated CSV with a header row. External files are read from "
        "their own location, so keep them in place."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet(f"color: {_GREY};")
    lay.addWidget(hint)
    buttons = QHBoxLayout()
    add_btn = QPushButton("Add…")
    add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    add_btn.setEnabled(not page._app_locked)
    remove_btn = QPushButton("Remove")
    remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    remove_btn.setEnabled(not page._app_locked)
    buttons.addWidget(add_btn)
    buttons.addWidget(remove_btn)
    buttons.addStretch()
    lay.addLayout(buttons)
    box = QListWidget()
    box.setSelectionMode(
        QAbstractItemView.SelectionMode.ExtendedSelection
    )
    box.setStyleSheet(
        "QListWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
    )
    lay.addWidget(box, 1)
    page._app_external_add_btn = add_btn
    page._app_external_remove_btn = remove_btn
    page._app_external_box = box
    add_btn.clicked.connect(lambda _=False: _app_add_external(ctx, page))
    remove_btn.clicked.connect(lambda _=False: _app_remove_external(ctx, page))
    return panel


def _app_key_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Key channels</b>"))

    lay.addWidget(QLabel("Key in internal files"))
    key_internal = _NoWheelComboBox()
    key_internal.setEnabled(not page._app_locked)
    lay.addWidget(key_internal)

    lay.addWidget(QLabel("Key in external file"))
    key_row = QHBoxLayout()
    key_external = _NoWheelComboBox()
    key_external.setEnabled(not page._app_locked)
    update_btn = QPushButton("Update")
    update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    update_btn.setEnabled(not page._app_locked)
    update_btn.setToolTip(
        "Read the header of the first external file and fill the external key "
        "and column lists. Runs in the background."
    )
    key_row.addWidget(key_external, 1)
    key_row.addWidget(update_btn)
    lay.addLayout(key_row)

    hint = QLabel(
        "Update reads only the first external file's header. The header is "
        "also the source of the columns offered on the right."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet(f"color: {_GREY};")
    lay.addWidget(hint)

    match_btn = QPushButton("Match")
    match_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    match_btn.setEnabled(not page._app_locked)
    match_btn.setToolTip(
        "Pair every ticked internal file with an external CSV by file name. "
        "Nothing is read, so this is fast; Check Overlay fills the key counts."
    )
    lay.addWidget(match_btn)

    overlay_btn = QPushButton("Check Overlay")
    overlay_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    overlay_btn.setEnabled(not page._app_locked)
    overlay_btn.setToolTip(
        "Read both key columns of every matched pair and fill Internal keys / "
        "External keys / Internal only / External only. Only the rows whose "
        "key exists on both sides are appended."
    )
    lay.addWidget(overlay_btn)

    cancel_btn = QPushButton("Cancel")
    cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    cancel_btn.setEnabled(False)
    cancel_btn.setToolTip(
        "Stop matching, the overlay check or Start Append after the file "
        "being processed now; finished rows are kept."
    )
    lay.addWidget(cancel_btn)
    lay.addStretch()

    page._app_key_internal = key_internal
    page._app_key_external = key_external
    page._app_update_btn = update_btn
    page._app_match_btn = match_btn
    page._app_overlay_btn = overlay_btn
    page._app_cancel_match_btn = cancel_btn

    key_internal.currentIndexChanged.connect(
        lambda _=0: _app_on_key(ctx, page, "internal")
    )
    key_external.currentIndexChanged.connect(
        lambda _=0: _app_on_key(ctx, page, "external")
    )
    update_btn.clicked.connect(lambda _=False: _app_update_external(ctx, page))
    match_btn.clicked.connect(lambda _=False: _app_match(ctx, page))
    overlay_btn.clicked.connect(lambda _=False: _app_check_overlay(ctx, page))
    cancel_btn.clicked.connect(lambda _=False: _app_cancel_work(ctx, page))
    return panel


def _app_match_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Match</b>"))
    table = _AppMatchTable(
        on_toggle=lambda rows, state: _app_set_rows_checked(
            ctx, page, rows, state
        )
    )
    table.setColumnCount(8)
    table.setHorizontalHeaderLabels([
        "", "Internal File", "External File", "Int keys",
        "Ext keys", "Int only", "Ext only", "Status",
    ])
    header = _AppCheckHeader(Qt.Orientation.Horizontal, table)
    table.setHorizontalHeader(header)
    header.setSectionResizeMode(
        _MATCH_CHECK_COL, QHeaderView.ResizeMode.Fixed
    )
    header.resizeSection(_MATCH_CHECK_COL, 28)
    header.setSectionResizeMode(
        _MATCH_INTERNAL_COL, QHeaderView.ResizeMode.Stretch
    )
    header.setSectionResizeMode(
        _MATCH_EXTERNAL_COL, QHeaderView.ResizeMode.Stretch
    )
    for column in _MATCH_STAT_COLS:
        header.setSectionResizeMode(
            column, QHeaderView.ResizeMode.ResizeToContents
        )
    header.setSectionResizeMode(
        _MATCH_STATUS_COL, QHeaderView.ResizeMode.ResizeToContents
    )
    header.toggle_requested.connect(
        lambda: _app_toggle_all_checked(ctx, page)
    )
    page._app_match_header = header
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setStyleSheet("QTableWidget { background: #ffffff; border: none; }")
    lay.addWidget(table, 1)
    page._app_match_table = table
    hint = QLabel(
        "Tick a row to include it in Start Append (Shift-click selects a "
        "range; the header box selects all). Each internal file uses one "
        "external CSV, and one CSV cannot be used by two files. Int keys / "
        "Ext keys = distinct key values; Int only / Ext only = values "
        "missing on the other side. Unticked files keep the columns from an "
        "earlier run."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet(f"color: {_GREY};")
    lay.addWidget(hint)
    return panel


def _app_columns_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Columns to append</b>"))
    hint = QLabel(
        "The external column list comes from the first external file "
        "(click Update on the left after changing it)."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet(f"color: {_GREY};")
    lay.addWidget(hint)

    table = QTableWidget()
    table.setColumnCount(2)
    table.setHorizontalHeaderLabels(["External Column", "New Column Name"])
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setStyleSheet("QTableWidget { background: #ffffff; border: none; }")
    lay.addWidget(table, 1)
    page._app_columns_table = table

    buttons = QHBoxLayout()
    add_btn = QPushButton("Add")
    add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    add_btn.setEnabled(not page._app_locked)
    remove_btn = QPushButton("Remove")
    remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    remove_btn.setEnabled(not page._app_locked)
    buttons.addWidget(add_btn)
    buttons.addWidget(remove_btn)
    buttons.addStretch()
    lay.addLayout(buttons)

    duplicate_hint = QLabel("")
    duplicate_hint.setWordWrap(True)
    duplicate_hint.setStyleSheet(f"color: {_GREY};")
    lay.addWidget(duplicate_hint)
    page._app_columns_hint = duplicate_hint

    start_btn = QPushButton("Start Append")
    start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    start_btn.setEnabled(not page._app_locked)
    lay.addWidget(start_btn)
    status = QLabel("")
    status.setStyleSheet(f"color: {_GREY};")
    status.setWordWrap(True)
    lay.addWidget(status)
    page._app_start_btn = start_btn
    page._app_calc_status = status

    add_btn.clicked.connect(lambda _=False: _app_add_column(ctx, page))
    remove_btn.clicked.connect(lambda _=False: _app_remove_column(ctx, page))
    start_btn.clicked.connect(lambda _=False: _app_start(ctx, page))
    return panel


def _app_log_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Log</b>"))
    log = QPlainTextEdit()
    log.setReadOnly(True)
    log.setPlaceholderText("Matching and appending appear here…")
    log.setStyleSheet(
        "background: #1e1e1e; color: #d4d4d4; "
        "font-family: Consolas, monospace; font-size: 9pt;"
    )
    for line in getattr(page, "_app_log_lines", []):
        log.appendPlainText(line)
    lay.addWidget(log, 1)
    page._app_log = log
    return panel


# ---------------------------------------------------------------------------
# Log / dirty state
# ---------------------------------------------------------------------------

def _app_log(ctx, page, text) -> None:
    stamp = datetime.now().strftime("%H:%M:%S")
    lines = getattr(page, "_app_log_lines", None)
    if lines is None:
        lines = []
        page._app_log_lines = lines
    for line in str(text).splitlines():
        if line.strip():
            lines.append(f"[{stamp}] {line}")
    if len(lines) > _FEATURE_LOG_LIMIT:
        del lines[:-_FEATURE_LOG_LIMIT]
    if getattr(page, "_app_params", None) is not None:
        page._app_params["log"] = list(lines)
    box = getattr(page, "_app_log", None)
    if box is not None:
        for line in str(text).splitlines():
            if line.strip():
                box.appendPlainText(f"[{stamp}] {line}")


def _app_mark_dirty(ctx, page) -> None:
    page._app_dirty = True
    _app_update_save_btn(ctx, page)
    ctx._module_set_state(page, MODULE_STATE_MODIFIED)


def _app_mark_clean(ctx, page) -> None:
    page._app_dirty = False
    _app_update_save_btn(ctx, page)


def _app_update_save_btn(ctx, page) -> None:
    button = getattr(page, "_app_save_btn", None)
    if button is not None:
        button.setEnabled(
            bool(getattr(page, "_app_dirty", False))
            and not getattr(page, "_app_locked", False)
        )


def _app_save_now(ctx, page) -> None:
    params = page._app_params
    page._app_task_def["params"] = params
    page._app_task_def["output"] = {
        "saved": bool(params.get("outputs"))
    }
    if ctx.project is not None:
        ctx.project.save()
    page._app_snapshot = copy.deepcopy(params)
    _app_mark_clean(ctx, page)
    _app_log(ctx, page, "Settings saved")
    ctx.statusBar().showMessage("Append settings saved")
    ctx._module_saved(page)


# ---------------------------------------------------------------------------
# Selection lists
# ---------------------------------------------------------------------------

def _app_unchecked_paths(params) -> set:
    return {str(path) for path in params.get("unchecked") or []}


def _app_checked_files(params) -> list:
    unchecked = _app_unchecked_paths(params)
    return [
        path for path in (params.get("internal_files") or [])
        if str(path) not in unchecked
    ]


def _app_select_internal(ctx, page) -> None:
    if page._app_locked:
        return
    records = [
        rec for rec in _data_files._available_files(ctx, page._app_task_id)
        if not _data_outputs._seg_is_image_file(ctx, rec)
    ]
    names = [rec.get("name", "") for rec in records]
    by_name = {}
    for rec in records:
        path = rec.get("parquet")
        if path:
            by_name.setdefault(rec.get("name", ""), path)
    current = [
        _data_naming._comp_file_name(ctx, path, page._app_task_id)
        for path in page._app_params.get("internal_files") or []
    ]
    chosen = _widgets_picker._pick_items_dialog(
        ctx, "Select internal files", names, current, "Filter files..."
    )
    if chosen is None:
        return
    params = page._app_params
    params["internal_files"] = [
        by_name[name] for name in chosen if name in by_name
    ]
    keep = {str(path) for path in params["internal_files"]}
    for key in ("matches", "match_stats", "outputs", "run_status"):
        params[key] = {
            path: value
            for path, value in (params.get(key) or {}).items()
            if str(path) in keep
        }
    params["unchecked"] = [
        str(path) for path in params["internal_files"]
        if str(path) in _app_unchecked_paths(params)
    ]
    page._app_existing_cache = None
    _app_refresh_files(ctx, page)
    _app_mark_dirty(ctx, page)


def _app_add_external(ctx, page) -> None:
    if page._app_locked:
        return
    paths, _filter = QFileDialog.getOpenFileNames(
        ctx.host, "Add external CSV files", "",
        "CSV files (*.csv);;All files (*)",
    )
    _app_add_external_paths(ctx, page, paths)


def _app_add_external_paths(ctx, page, paths) -> None:
    """Add external CSV paths (also the entry point used by tests)."""
    if page._app_locked:
        return
    params = page._app_params
    current = list(params.get("external_files") or [])
    known = {os.path.normcase(os.path.abspath(path)) for path in current}
    added = []
    for raw in paths or ():
        path = os.path.abspath(str(raw))
        key = os.path.normcase(path)
        if key in known:
            continue
        if not Path(path).is_file():
            continue
        known.add(key)
        added.append(path)
    if not added:
        return
    params["external_files"] = current + added
    _app_refresh_external_list(ctx, page)
    _app_rebuild_match_table(ctx, page)
    _app_mark_dirty(ctx, page)
    _app_log(
        ctx, page,
        f"Added {len(added)} external file(s): "
        + ", ".join(Path(path).name for path in added),
    )
    if params.get("external_columns"):
        return
    # The lists are only filled by Update: a file added by mistake must not
    # replace the columns the user has configured.
    _app_log(
        ctx, page,
        "Click Update to read the first external file's header.",
    )


def _app_remove_external(ctx, page) -> None:
    if page._app_locked:
        return
    box = page._app_external_box
    params = page._app_params
    files = list(params.get("external_files") or [])
    rows = sorted({box.row(item) for item in box.selectedItems()})
    if not rows:
        return
    removed = {files[row] for row in rows if 0 <= row < len(files)}
    params["external_files"] = [
        path for path in files if path not in removed
    ]
    dropped = []
    for internal_path, external_path in list(
        (params.get("matches") or {}).items()
    ):
        if external_path in removed:
            params["matches"].pop(internal_path, None)
            (params.get("match_stats") or {}).pop(internal_path, None)
            dropped.append(internal_path)
    _app_refresh_external_list(ctx, page)
    _app_rebuild_match_table(ctx, page)
    _app_mark_dirty(ctx, page)
    _app_log(
        ctx, page,
        f"Removed {len(removed)} external file(s)"
        + (f"; unlinked {len(dropped)} internal file(s)" if dropped else ""),
    )


def _app_refresh_files(ctx, page) -> None:
    """Rebuild every list/table from the current parameters."""
    _app_refresh_internal_list(ctx, page)
    _app_refresh_external_list(ctx, page)
    _app_refresh_key_combos(ctx, page)
    _app_rebuild_match_table(ctx, page)
    _app_rebuild_columns_table(ctx, page)


def _app_refresh_internal_list(ctx, page) -> None:
    box = getattr(page, "_app_internal_box", None)
    if box is None:
        return
    box.blockSignals(True)
    box.clear()
    for path in page._app_params.get("internal_files") or []:
        box.addItem(_data_naming._comp_file_name(
            ctx, path, page._app_task_id
        ))
    box.blockSignals(False)


def _app_refresh_external_list(ctx, page) -> None:
    box = getattr(page, "_app_external_box", None)
    if box is None:
        return
    box.blockSignals(True)
    box.clear()
    for path in page._app_params.get("external_files") or []:
        label = Path(path).name
        if not Path(str(path)).is_file():
            label += "  (missing)"
        box.addItem(label)
        box.item(box.count() - 1).setToolTip(str(path))
    box.blockSignals(False)


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def _app_common_internal_columns(ctx, page) -> list:
    paths = list(page._app_params.get("internal_files") or [])
    if not paths:
        return []
    common = set(_data_columns._columns_for(
        ctx, paths[0], page._app_task_id
    ))
    for path in paths[1:]:
        common &= set(_data_columns._columns_for(
            ctx, path, page._app_task_id
        ))
    return sorted(common)


def _app_refresh_key_combos(ctx, page) -> None:
    params = page._app_params
    combo = getattr(page, "_app_key_internal", None)
    if combo is not None:
        columns = _app_common_internal_columns(ctx, page)
        current = params.get("key_internal")
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("", None)
        for name in columns:
            combo.addItem(name, name)
        idx = combo.findData(current)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)

    combo = getattr(page, "_app_key_external", None)
    if combo is not None:
        columns = list(params.get("external_columns") or [])
        current = params.get("key_external")
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("", None)
        for name in columns:
            combo.addItem(name, name)
        idx = combo.findData(current)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)


def _app_on_key(ctx, page, which) -> None:
    params = page._app_params
    combo = getattr(page, f"_app_key_{which}", None)
    if combo is None:
        return
    value = combo.currentData()
    if value != params.get(f"key_{which}"):
        # The saved counts describe the previous key columns.
        params["match_stats"] = {}
    params[f"key_{which}"] = value
    _app_mark_dirty(ctx, page)
    _app_rebuild_match_table(ctx, page)


# ---------------------------------------------------------------------------
# External header (Update)
# ---------------------------------------------------------------------------

def _app_update_external(ctx, page) -> None:
    """Read the first external file's header in the background."""
    if page._app_locked or page._app_header_running:
        return
    params = page._app_params
    files = list(params.get("external_files") or [])
    if not files:
        QMessageBox.warning(
            ctx.host, "Update", "Add at least one external CSV file first."
        )
        return
    first = str(files[0])
    if not Path(first).is_file():
        QMessageBox.warning(
            ctx.host, "Update",
            f"The first external file is not on disk:\n{first}\n\n"
            "Remove it or add it again from its current location.",
        )
        return

    old_timer = getattr(page, "_app_header_timer", None)
    if old_timer is not None:
        old_timer.stop()
        page._app_header_timer = None
    page._app_header_token += 1
    token = page._app_header_token
    page._app_header_running = True
    _app_update_buttons(page)
    q = queue.Queue()
    page._app_header_queue = q
    threading.Thread(
        target=_app_header_bg,
        args=(page, q, token, first),
        daemon=True,
    ).start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _app_poll_header(ctx, page))
    timer.start()
    page._app_header_timer = timer
    ctx.statusBar().showMessage(
        f"Reading {Path(first).name}…", 0
    )


def _app_header_bg(page, q, token, path) -> None:
    try:
        names, encoding = _external_csv._header(path)
    except Exception as exc:  # noqa: BLE001 - the row must see the reason
        q.put(("error", token, str(exc)))
        return
    q.put(("done", token, names, encoding))


def _app_poll_header(ctx, page) -> None:
    from shiboken6 import isValid

    q = getattr(page, "_app_header_queue", None)
    if q is None:
        return
    finished = False
    result = None
    error = None
    while True:
        try:
            message = q.get_nowait()
        except queue.Empty:
            break
        if message[0] == "done" and message[1] == page._app_header_token:
            result = message
            finished = True
        elif message[0] == "error" and message[1] == page._app_header_token:
            error = message[2]
            finished = True
    if not finished:
        return
    timer = getattr(page, "_app_header_timer", None)
    if timer is not None:
        timer.stop()
        page._app_header_timer = None
    page._app_header_queue = None
    page._app_header_running = False
    if not isValid(page):
        return
    _app_update_buttons(page)
    if error:
        _app_log(ctx, page, f"✗ {error}")
        ctx.statusBar().showMessage("Could not read the CSV header", 8000)
        QMessageBox.warning(ctx.host, "Update", error)
        return
    _names, encoding = result[2], result[3]
    params = page._app_params
    params["external_columns"] = list(_names)
    _app_refresh_key_combos(ctx, page)
    _app_rebuild_columns_table(ctx, page)
    _app_mark_dirty(ctx, page)
    _app_log(
        ctx, page,
        f"Read {len(_names)} column(s) from {Path(params['external_files'][0]).name} "
        f"({encoding})",
    )
    ctx.statusBar().showMessage("External columns updated", 5000)


# ---------------------------------------------------------------------------
# Columns on the right
# ---------------------------------------------------------------------------

def _app_existing_columns(ctx, page) -> set:
    """Columns already visible on the selected internal files."""
    paths = tuple(str(path) for path in page._app_params.get("internal_files") or [])
    revision = int(getattr(ctx, "_stages_revision", 0) or 0)
    cached = getattr(page, "_app_existing_cache", None)
    if cached is not None and cached[0] == (paths, revision):
        return set(cached[1])
    columns = set()
    for path in paths:
        columns |= set(_data_columns._columns_for(
            ctx, path, page._app_task_id
        ))
    page._app_existing_cache = ((paths, revision), frozenset(columns))
    return columns


def _app_duplicate_names(ctx, page) -> set:
    existing = _app_existing_columns(ctx, page)
    duplicate = set()
    seen = set()
    for entry in page._app_params.get("columns") or []:
        name = (entry.get("name") or "").strip()
        if not name:
            continue
        if name in existing or name in seen:
            duplicate.add(name)
        seen.add(name)
    return duplicate


def _app_add_column(ctx, page) -> None:
    if page._app_locked:
        return
    params = page._app_params
    options = list(params.get("external_columns") or [])
    if not options:
        QMessageBox.warning(
            ctx.host, "Add column",
            "Click Update to read the external file's columns first.",
        )
        return
    params.setdefault("columns", []).append(
        {"source": options[0], "name": options[0]}
    )
    _app_rebuild_columns_table(ctx, page)
    _app_mark_dirty(ctx, page)


def _app_remove_column(ctx, page) -> None:
    if page._app_locked:
        return
    table = page._app_columns_table
    row = table.currentRow()
    columns = page._app_params.get("columns") or []
    if 0 <= row < len(columns):
        del columns[row]
        _app_rebuild_columns_table(ctx, page)
        _app_mark_dirty(ctx, page)


def _app_rebuild_columns_table(ctx, page) -> None:
    table = getattr(page, "_app_columns_table", None)
    if table is None:
        return
    params = page._app_params
    entries = params.get("columns") or []
    options = list(params.get("external_columns") or [])
    enabled = not page._app_locked
    table.blockSignals(True)
    table.setRowCount(0)
    table.setRowCount(len(entries))
    page._app_col_warns = []
    for index, entry in enumerate(entries):
        combo = _NoWheelComboBox()
        combo.blockSignals(True)
        for name in options:
            combo.addItem(name, name)
        source = entry.get("source")
        if source and source not in options:
            combo.addItem(f"{source}  (not in first CSV)", source)
        idx = combo.findData(source)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)
        combo.setEnabled(enabled)
        combo.currentIndexChanged.connect(
            lambda _=0, c=combo, e=entry: _app_on_column_source(ctx, page, e, c)
        )
        table.setCellWidget(index, 0, combo)

        name_box = QWidget()
        name_layout = QHBoxLayout(name_box)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_layout.setSpacing(4)
        edit = QLineEdit(str(entry.get("name") or ""))
        edit.setEnabled(enabled)
        warn = QLabel("⚠")
        warn.setStyleSheet("color: #b58900; font-weight: bold;")
        warn.setToolTip("This name is already used")
        name_layout.addWidget(edit, 1)
        name_layout.addWidget(warn)
        table.setCellWidget(index, 1, name_box)
        page._app_col_warns.append(warn)

        def on_name(text, e=entry):
            e["name"] = text.strip()
            _app_refresh_duplicate_hint(ctx, page)
            _app_mark_dirty(ctx, page)

        edit.textEdited.connect(lambda text, cb=on_name: cb(text))
    table.blockSignals(False)
    _app_refresh_duplicate_hint(ctx, page)


def _app_on_column_source(ctx, page, entry, combo) -> None:
    source = combo.currentData()
    if not source or source == entry.get("source"):
        return
    entry["source"] = source
    # The new name follows the chosen external column, so a picker change
    # never leaves a name that points at the previous column. The user can
    # still edit the name afterwards (and a later pick replaces it again).
    entry["name"] = source
    table = getattr(page, "_app_columns_table", None)
    entries = page._app_params.get("columns") or []
    if table is not None and entry in entries:
        row = entries.index(entry)
        box = table.cellWidget(row, 1)
        edit = box.findChild(QLineEdit) if box is not None else None
        if edit is not None:
            edit.setText(source)
    _app_refresh_duplicate_hint(ctx, page)
    _app_mark_dirty(ctx, page)


def _app_refresh_duplicate_hint(ctx, page) -> None:
    duplicate = _app_duplicate_names(ctx, page)
    entries = page._app_params.get("columns") or []
    for index, entry in enumerate(entries):
        name = (entry.get("name") or "").strip()
        warns = getattr(page, "_app_col_warns", [])
        if index < len(warns):
            warns[index].setVisible(bool(name) and name in duplicate)
    label = getattr(page, "_app_columns_hint", None)
    if label is None:
        return
    if duplicate:
        label.setText(
            "These names are already used, choose another: "
            + ", ".join(sorted(duplicate))
        )
        label.setStyleSheet(f"color: {_RED};")
    else:
        label.setText(
            "New names must not collide with existing columns."
        )
        label.setStyleSheet(f"color: {_GREY};")


# ---------------------------------------------------------------------------
# Match table
# ---------------------------------------------------------------------------

def _app_set_rows_checked(ctx, page, rows, state) -> None:
    if page._app_locked:
        return
    params = page._app_params
    files = params.get("internal_files") or []
    table = getattr(page, "_app_match_table", None)
    if table is None:
        return
    unchecked = _app_unchecked_paths(params)
    checked = state == Qt.CheckState.Checked
    table.blockSignals(True)
    for row in rows:
        if not 0 <= row < min(len(files), table.rowCount()):
            continue
        item = table.item(row, _MATCH_CHECK_COL)
        if item is None:
            continue
        item.setCheckState(state)
        path = str(files[row])
        if checked:
            unchecked.discard(path)
        else:
            unchecked.add(path)
    table.blockSignals(False)
    params["unchecked"] = [
        str(path) for path in files if str(path) in unchecked
    ]
    _app_update_check_header(page)
    _app_mark_dirty(ctx, page)


def _app_toggle_all_checked(ctx, page) -> None:
    header = getattr(page, "_app_match_header", None)
    table = getattr(page, "_app_match_table", None)
    if header is None or table is None:
        return
    state = (
        Qt.CheckState.Unchecked
        if header.check_state() == Qt.CheckState.Checked
        else Qt.CheckState.Checked
    )
    _app_set_rows_checked(ctx, page, range(table.rowCount()), state)


def _app_update_check_header(page) -> None:
    header = getattr(page, "_app_match_header", None)
    table = getattr(page, "_app_match_table", None)
    if header is None or table is None:
        return
    total = table.rowCount()
    checked = 0
    for row in range(total):
        item = table.item(row, _MATCH_CHECK_COL)
        if item is not None and item.checkState() == Qt.CheckState.Checked:
            checked += 1
    if total and checked == total:
        state = Qt.CheckState.Checked
    elif checked == 0:
        state = Qt.CheckState.Unchecked
    else:
        state = Qt.CheckState.PartiallyChecked
    header.set_check_state(state)


def _app_rebuild_match_table(ctx, page) -> None:
    table = getattr(page, "_app_match_table", None)
    if table is None:
        return
    params = page._app_params
    internal_files = params.get("internal_files") or []
    external_files = list(params.get("external_files") or [])
    unchecked = _app_unchecked_paths(params)
    enabled = not page._app_locked
    options = []
    for path in external_files:
        label = Path(str(path)).name
        if not Path(str(path)).is_file():
            label += "  (missing)"
        options.append((label, path))

    table.blockSignals(True)
    table.setRowCount(0)
    table.setRowCount(len(internal_files))
    for index, internal_path in enumerate(internal_files):
        check = QTableWidgetItem()
        check.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsUserCheckable
            | Qt.ItemFlag.ItemIsSelectable
        )
        check.setCheckState(
            Qt.CheckState.Unchecked
            if str(internal_path) in unchecked
            else Qt.CheckState.Checked
        )
        check.setToolTip("Process this internal file when Start Append runs.")
        table.setItem(index, _MATCH_CHECK_COL, check)

        missing = not Path(str(internal_path)).is_file()
        text = _data_naming._comp_file_name(
            ctx, internal_path, page._app_task_id
        )
        if missing:
            text += "  (missing)"
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        if missing:
            item.setForeground(QColor(_RED))
            item.setToolTip("This file is no longer on disk.")
        table.setItem(index, _MATCH_INTERNAL_COL, item)

        current = (params.get("matches") or {}).get(internal_path)
        combo = _AppLazyCombo(options, current)
        combo.setEnabled(enabled)
        combo.currentIndexChanged.connect(
            lambda _=0, c=combo, path=internal_path: _app_on_external(
                ctx, page, path, c.currentData()
            )
        )
        table.setCellWidget(index, _MATCH_EXTERNAL_COL, combo)
        _app_fill_stats(ctx, page, index, internal_path, current)
        _app_fill_status_placeholder(page, index)
    table.blockSignals(False)
    _app_update_check_header(page)
    # The status column is computed in the background, so hundreds of files
    # open instantly and fill in row by row.
    _app_schedule_status_refresh(ctx, page, delay_ms=0)


def _app_on_external(ctx, page, internal_path, external_path) -> None:
    params = page._app_params
    matches = params.setdefault("matches", {})
    stats = params.setdefault("match_stats", {})
    if external_path:
        for other, value in list(matches.items()):
            if other != internal_path and value == external_path:
                # One external file can feed only one internal file.
                matches.pop(other, None)
                stats.pop(other, None)
                table = getattr(page, "_app_match_table", None)
                files = params.get("internal_files") or []
                if table is not None and other in files:
                    row = files.index(other)
                    widget = table.cellWidget(row, _MATCH_EXTERNAL_COL)
                    if widget is not None and hasattr(widget, "set_value"):
                        widget.set_value(None)
                    _app_fill_stats(ctx, page, row, other, None)
                    _app_fill_status_placeholder(page, row)
                _app_log(
                    ctx, page,
                    f"{_data_naming._comp_file_name(ctx, other, page._app_task_id)}: "
                    f"unlinked ({Path(str(external_path)).name} is now used by "
                    f"{_data_naming._comp_file_name(ctx, internal_path, page._app_task_id)})",
                )
        matches[internal_path] = external_path
        stats.pop(internal_path, None)
    else:
        matches.pop(internal_path, None)
        stats.pop(internal_path, None)
    files = params.get("internal_files") or []
    if internal_path in files:
        row = files.index(internal_path)
        _app_fill_stats(ctx, page, row, internal_path, external_path)
        if (
            external_path
            and not page._app_locked
            and not page._app_match_running
            and not page._app_running
        ):
            # Reading a large key column must not freeze the UI.
            _app_start_overlay(
                ctx, page, single=(internal_path, external_path)
            )
    _app_schedule_status_refresh(ctx, page)
    _app_mark_dirty(ctx, page)


def _app_stat_item(text, bad=False, tooltip=None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    if bad:
        item.setForeground(QColor(_RED))
    if tooltip:
        item.setToolTip(tooltip)
    return item


def _app_saved_stats(params, internal_path, external_path):
    """The saved key statistics of one pairing, or None when out of date."""
    if not internal_path or not external_path:
        return None
    entry = (params.get("match_stats") or {}).get(str(internal_path))
    if not isinstance(entry, dict):
        return None
    if str(entry.get("external")) != str(external_path):
        return None
    if entry.get("key_internal") != params.get("key_internal"):
        return None
    if entry.get("key_external") != params.get("key_external"):
        return None
    return entry


def _app_fill_stats(ctx, page, row, internal_path, external_path) -> None:
    table = getattr(page, "_app_match_table", None)
    if table is None:
        return
    if not internal_path or not external_path:
        for column in _MATCH_STAT_COLS:
            table.setItem(row, column, _app_stat_item(""))
        return
    entry = _app_saved_stats(
        page._app_params, internal_path, external_path
    )
    if entry is None or entry.get("error") or entry.get("internal_keys") is None:
        reason = (entry or {}).get("error") or (
            "Click Check Overlay to read both key columns and fill these "
            "counts."
        )
        for column in _MATCH_STAT_COLS:
            table.setItem(row, column, _app_stat_item("—", tooltip=reason))
        return
    values = (
        (_MATCH_STAT_COLS[0], entry.get("internal_keys"), False),
        (_MATCH_STAT_COLS[1], entry.get("external_keys"), False),
        (_MATCH_STAT_COLS[2], entry.get("internal_only"),
         int(entry.get("internal_only") or 0) > 0),
        (_MATCH_STAT_COLS[3], entry.get("external_only"),
         int(entry.get("external_only") or 0) > 0),
    )
    for column, value, bad in values:
        table.setItem(
            row, column,
            _app_stat_item("—" if value is None else str(value), bad=bad),
        )


def _app_fill_status_placeholder(page, row) -> None:
    table = getattr(page, "_app_match_table", None)
    if table is None:
        return
    item = table.item(row, _MATCH_STATUS_COL)
    if item is None:
        item = QTableWidgetItem()
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        table.setItem(row, _MATCH_STATUS_COL, item)
    item.setText("…")
    item.setForeground(QColor(_GREY))
    item.setToolTip("Checking the saved output…")


# ---------------------------------------------------------------------------
# Background: name matching
# ---------------------------------------------------------------------------

def _app_pair_for(ctx, task_id, internal_path, external_files, used):
    """The best unused external CSV for one internal file (longest name)."""
    internal_core = _data_naming._display_core(ctx, internal_path, task_id)
    best = None
    best_key = None
    for external_path in external_files:
        if external_path in used:
            continue
        external_core = Path(str(external_path)).stem
        score = _data_naming._name_match_score(
            internal_core, external_core
        )
        if not score:
            continue
        key = (-score, len(external_core), external_core)
        if best_key is None or key < best_key:
            best, best_key = external_path, key
    return best


def _app_match(ctx, page) -> None:
    if page._app_locked or page._app_match_running or page._app_running:
        return
    params = page._app_params
    checked = _app_checked_files(params)
    if not checked:
        QMessageBox.information(
            ctx.host, "Match",
            "Select at least one internal file and tick it in the table.",
        )
        return
    if not params.get("external_files"):
        QMessageBox.warning(
            ctx.host, "Match", "Add at least one external CSV file."
        )
        return
    if params.get("matches"):
        reply = QMessageBox.question(
            ctx.host, "Match",
            "Matching again overwrites the current pairing and clears its "
            "key counts.\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
    _app_start_match(ctx, page)


def _app_start_match(ctx, page, single=None) -> None:
    """Run the pairing worker (all checked rows, or one manual row)."""
    params = page._app_params
    old_timer = getattr(page, "_app_match_timer", None)
    if old_timer is not None:
        old_timer.stop()
        page._app_match_timer = None
    page._app_match_token += 1
    token = page._app_match_token
    page._app_match_cancel = False
    page._app_match_running = True
    _app_update_buttons(page)
    q = queue.Queue()
    page._app_match_queue = q
    targets = (
        [single[0]] if single is not None
        else _app_checked_files(params)
    )
    threading.Thread(
        target=_app_match_bg,
        args=(
            ctx, page, q, token, targets,
            list(params.get("external_files") or []),
            single, dict(params.get("matches") or {}),
        ),
        daemon=True,
    ).start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _app_poll_match(ctx, page))
    timer.start()
    page._app_match_timer = timer
    if single is None:
        total = len(targets)
        _app_log(ctx, page, f"Pairing {total} file(s) by name…")
        ctx.statusBar().showMessage(f"Pairing {total} file(s)…", 0)


def _app_match_bg(ctx, page, q, token, targets, external_files, single,
                  matches) -> None:
    used = set()
    if single is not None:
        used = {value for value in matches.values() if value}
        used.discard(single[1])
    matched = 0
    failed = 0
    try:
        for index, internal_path in enumerate(targets):
            if getattr(page, "_app_match_cancel", False):
                q.put(("log", f"Matching stopped after {index} of {len(targets)} file(s)."))
                break
            if single is not None:
                external_path = single[1]
            else:
                external_path = _app_pair_for(
                    ctx, page._app_task_id, internal_path, external_files,
                    used,
                )
            if not external_path:
                q.put(("nopair", token, internal_path))
                failed += 1
                continue
            used.add(external_path)
            q.put(("pair", token, internal_path, external_path))
            matched += 1
    except Exception as exc:  # noqa: BLE001 - the UI must hear about it
        q.put(("log", f"Matching failed: {exc}"))
    q.put(("done", token, matched, failed, len(targets), single is not None))


def _app_poll_match(ctx, page) -> None:
    from shiboken6 import isValid

    q = getattr(page, "_app_match_queue", None)
    if q is None:
        return
    if not isValid(page):
        timer = getattr(page, "_app_match_timer", None)
        if timer is not None:
            timer.stop()
            page._app_match_timer = None
        page._app_match_queue = None
        return
    finished = False
    while True:
        try:
            message = q.get_nowait()
        except queue.Empty:
            break
        kind = message[0]
        if kind == "log":
            _app_log(ctx, page, message[1])
            continue
        if message[1] != page._app_match_token:
            continue
        if kind == "pair":
            _, _token, internal_path, external_path = message
            _app_apply_pair(
                ctx, page, internal_path, external_path
            )
        elif kind == "nopair":
            _, _token, internal_path = message
            name = _data_naming._comp_file_name(
                ctx, internal_path, page._app_task_id
            )
            _app_log(ctx, page, f"{name}: no external CSV name matches")
        elif kind == "done":
            _, _token, matched, failed, total, one = message
            finished = True
            if one:
                continue
            summary = f"Paired {matched} of {total} file(s) by name."
            if failed:
                summary += " Some rows had no name match — see the log."
            _app_log(ctx, page, summary)
            ctx.statusBar().showMessage(summary, 8000)
            if matched == 0 and total:
                QMessageBox.information(
                    ctx.host, "Match",
                    "No internal file name matches an external CSV name.\n\n"
                    "Names pair when one is the other plus a suffix at a "
                    "separator (for example cells and cells_mask), in either "
                    "direction. Choose the external file for each row by "
                    "hand instead.",
                )
    if finished:
        timer = getattr(page, "_app_match_timer", None)
        if timer is not None:
            timer.stop()
            page._app_match_timer = None
        page._app_match_queue = None
        page._app_match_running = False
        _app_update_buttons(page)
        _app_mark_dirty(ctx, page)
        _app_schedule_status_refresh(ctx, page, delay_ms=0)


def _app_apply_pair(ctx, page, internal_path, external_path) -> None:
    params = page._app_params
    matches = params.setdefault("matches", {})
    stats = params.setdefault("match_stats", {})
    for other, value in list(matches.items()):
        if other != internal_path and value == external_path:
            matches.pop(other, None)
            stats.pop(other, None)
    matches[internal_path] = external_path
    stats.pop(internal_path, None)
    files = params.get("internal_files") or []
    if internal_path in files:
        row = files.index(internal_path)
        table = getattr(page, "_app_match_table", None)
        if table is not None:
            combo = table.cellWidget(row, _MATCH_EXTERNAL_COL)
            if combo is not None and hasattr(combo, "set_value"):
                combo.set_value(external_path)
        _app_fill_stats(ctx, page, row, internal_path, external_path)
    _app_log(
        ctx, page,
        f"Paired {_data_naming._comp_file_name(ctx, internal_path, page._app_task_id)} "
        f"→ {Path(external_path).name}",
    )


# ---------------------------------------------------------------------------
# Background: Check Overlay
# ---------------------------------------------------------------------------

def _app_overlay_stats(ctx, task_id, internal_path, external_path,
                       key_internal, key_external):
    """Key counts and alignment of one internal/external pair."""
    import pandas as pd

    for side, path in (
        ("internal", internal_path), ("external", external_path)
    ):
        if not Path(str(path)).is_file():
            raise ValueError(
                f"The {side} file is not on disk: {path}"
            )
    internal_values = _data_columns._column_data(
        ctx, task_id, internal_path, [key_internal], numeric=False
    ).get(key_internal)
    if internal_values is None:
        raise ValueError(
            f"Column '{key_internal}' could not be read from the internal file"
        )
    external_values = _external_csv._external_key_text(
        external_path, key_external
    )
    internal_keys, external_keys, numeric = _external_csv._normalize_keys(
        internal_values, external_values
    )
    internal_set = set(internal_keys.dropna().tolist())
    external_set = set(external_keys.dropna().tolist())
    duplicate_keys = int(
        len(external_keys.dropna()) - external_keys.nunique(dropna=True)
    )
    return {
        "external": external_path,
        "key_internal": key_internal,
        "key_external": key_external,
        "internal_keys": int(len(internal_set)),
        "external_keys": int(len(external_set)),
        "internal_only": int(len(internal_set - external_set)),
        "external_only": int(len(external_set - internal_set)),
        "duplicate_keys": duplicate_keys,
        "unmatched_rows": int(
            internal_keys.dropna().isin(external_set).eq(False).sum()
        ),
        "numeric": bool(numeric),
    }


def _app_check_overlay(ctx, page) -> None:
    if page._app_locked or page._app_match_running or page._app_running:
        return
    params = page._app_params
    if not _app_checked_files(params):
        QMessageBox.information(
            ctx.host, "Check Overlay",
            "Tick at least one internal file in the table first.",
        )
        return
    if not params.get("key_internal") or not params.get("key_external"):
        QMessageBox.warning(
            ctx.host, "Check Overlay",
            "Choose a key column for the internal files and the external file.",
        )
        return
    if not any(
        (params.get("matches") or {}).get(path)
        for path in _app_checked_files(params)
    ):
        QMessageBox.information(
            ctx.host, "Check Overlay",
            "No ticked internal file has an external CSV yet.\n\n"
            "Click Match, or pick an external file for a row, first.",
        )
        return
    _app_start_overlay(ctx, page)


def _app_start_overlay(ctx, page, single=None) -> None:
    params = page._app_params
    old_timer = getattr(page, "_app_match_timer", None)
    if old_timer is not None:
        old_timer.stop()
        page._app_match_timer = None
    page._app_match_token += 1
    token = page._app_match_token
    page._app_match_cancel = False
    page._app_match_running = True
    _app_update_buttons(page)
    q = queue.Queue()
    page._app_match_queue = q
    threading.Thread(
        target=_app_overlay_bg,
        args=(
            ctx, page, q, token,
            dict(params.get("matches") or {}),
            _app_checked_files(params),
            params.get("key_internal"),
            params.get("key_external"),
            single,
        ),
        daemon=True,
    ).start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _app_poll_overlay(ctx, page))
    timer.start()
    page._app_match_timer = timer
    if single is None:
        total = len(_app_checked_files(params))
        _app_log(ctx, page, f"Checking key overlap for {total} file(s)…")
        ctx.statusBar().showMessage(
            f"Checking key overlap for {total} file(s)…", 0
        )


def _app_overlay_bg(ctx, page, q, token, matches, checked, key_internal,
                    key_external, single) -> None:
    targets = [single[0]] if single is not None else checked
    total = len(targets)
    done = 0
    failed = 0
    skipped = 0
    try:
        for index, internal_path in enumerate(targets):
            if getattr(page, "_app_match_cancel", False):
                q.put(("log", f"Overlay check stopped after {index} of {total} file(s)."))
                break
            external_path = (
                single[1] if single is not None
                else matches.get(internal_path)
            )
            if not external_path:
                q.put(("skip", token, internal_path))
                skipped += 1
                continue
            try:
                stats = _app_overlay_stats(
                    ctx, page._app_task_id, internal_path, external_path,
                    key_internal, key_external,
                )
            except Exception as exc:  # noqa: BLE001 - shown on the row/log
                q.put(("row", token, internal_path, None, str(exc)))
                failed += 1
                continue
            q.put(("row", token, internal_path, stats, ""))
            done += 1
    except Exception as exc:  # noqa: BLE001 - the UI must hear about it
        q.put(("log", f"Overlay check failed: {exc}"))
    q.put(("done", token, done, failed, skipped, total, single is not None))


def _app_poll_overlay(ctx, page) -> None:
    from shiboken6 import isValid

    q = getattr(page, "_app_match_queue", None)
    if q is None:
        return
    if not isValid(page):
        timer = getattr(page, "_app_match_timer", None)
        if timer is not None:
            timer.stop()
            page._app_match_timer = None
        page._app_match_queue = None
        return
    finished = False
    while True:
        try:
            message = q.get_nowait()
        except queue.Empty:
            break
        kind = message[0]
        if kind == "log":
            _app_log(ctx, page, message[1])
            continue
        if message[1] != page._app_match_token:
            continue
        if kind == "row":
            _, _token, internal_path, stats, error = message
            _app_apply_overlay_row(
                ctx, page, internal_path, stats, error
            )
        elif kind == "skip":
            _, _token, internal_path = message
            row = _app_row_of(page, internal_path)
            if row >= 0:
                _app_fill_stats(ctx, page, row, internal_path, None)
            _app_log(
                ctx, page,
                f"{_data_naming._comp_file_name(ctx, internal_path, page._app_task_id)}: "
                "no external CSV matched, skipped",
            )
        elif kind == "done":
            _, _token, done, failed, skipped, total, one = message
            finished = True
            if one:
                continue
            summary = f"Checked key overlap for {done} of {total} file(s)."
            if skipped:
                summary += f" {skipped} file(s) have no external CSV."
            if failed:
                summary += f" {failed} row(s) need attention — see the log."
            _app_log(ctx, page, summary)
            ctx.statusBar().showMessage(summary, 8000)
    if finished:
        timer = getattr(page, "_app_match_timer", None)
        if timer is not None:
            timer.stop()
            page._app_match_timer = None
        page._app_match_queue = None
        page._app_match_running = False
        _app_update_buttons(page)
        _app_mark_dirty(ctx, page)
        _app_schedule_status_refresh(ctx, page, delay_ms=0)


def _app_row_of(page, internal_path) -> int:
    files = page._app_params.get("internal_files") or []
    try:
        return files.index(internal_path)
    except ValueError:
        return -1


def _app_apply_overlay_row(ctx, page, internal_path, stats, error) -> None:
    params = page._app_params
    stats_map = params.setdefault("match_stats", {})
    matches = params.get("matches") or {}
    external_path = matches.get(internal_path)
    if stats is not None:
        stats_map[internal_path] = stats
    else:
        stats_map[internal_path] = {
            "external": external_path,
            "key_internal": params.get("key_internal"),
            "key_external": params.get("key_external"),
            "error": str(error or "the key columns could not be read"),
        }
    row = _app_row_of(page, internal_path)
    if row >= 0:
        _app_fill_stats(ctx, page, row, internal_path, external_path)
    name = _data_naming._comp_file_name(
        ctx, internal_path, page._app_task_id
    )
    if stats is None:
        _app_log(ctx, page, f"{name}: {error}")
        return
    _app_log(
        ctx, page,
        f"{name}: {stats['internal_keys']} internal key(s), "
        f"{stats['external_keys']} external key(s), "
        f"{stats['internal_only']} internal-only, "
        f"{stats['external_only']} external-only"
        + (" (numeric keys)" if stats.get("numeric") else ""),
    )
    if stats.get("unmatched_rows"):
        _app_log(
            ctx, page,
            f"{name}: {stats['unmatched_rows']} row(s) have no matching "
            "external row — those values stay empty",
        )
    if stats.get("duplicate_keys"):
        _app_log(
            ctx, page,
            f"{name}: {stats['duplicate_keys']} duplicate external key "
            "value(s) — the first row is used",
        )


def _app_cancel_work(ctx, page) -> None:
    if page._app_match_running:
        page._app_match_cancel = True
        _app_log(ctx, page, "Stopping after the current file…")
    if page._app_running:
        page._app_cancel = True
        _app_log(ctx, page, "Stopping after the current file…")
    _app_update_buttons(page)


# ---------------------------------------------------------------------------
# Background: Start Append
# ---------------------------------------------------------------------------

def _app_validate(ctx, page):
    params = page._app_params
    if not params.get("internal_files"):
        return False, "Select at least one internal file."
    if not params.get("external_files"):
        return False, "Add at least one external CSV file."
    if not params.get("key_internal") or not params.get("key_external"):
        return False, "Choose a key column for the internal and external files."
    if not params.get("external_columns"):
        return False, (
            "Click Update to read the external file's columns first."
        )
    if params["key_external"] not in params["external_columns"]:
        return False, (
            f"Key '{params['key_external']}' is not in the external header. "
            "Click Update to refresh it."
        )
    common = set(_app_common_internal_columns(ctx, page))
    if params["key_internal"] not in common:
        return False, (
            f"Key '{params['key_internal']}' is not in every selected "
            "internal file."
        )
    columns = params.get("columns") or []
    if not columns:
        return False, "Add at least one column to append."
    names = [(entry.get("name") or "").strip() for entry in columns]
    if any(not name for name in names):
        return False, "Give every appended column a name."
    if len(names) != len(set(names)):
        return False, "New column names must be unique."
    duplicate = _app_duplicate_names(ctx, page)
    if duplicate:
        return False, (
            "These names are already used: " + ", ".join(sorted(duplicate))
        )
    return True, ""


def _app_start(ctx, page) -> None:
    if page._app_locked or page._app_running or page._app_match_running:
        return
    ok, message = _app_validate(ctx, page)
    if not ok:
        QMessageBox.warning(ctx.host, "Start Append", message)
        return
    params = page._app_params
    checked = _app_checked_files(params)
    if not checked:
        QMessageBox.information(
            ctx.host, "Start Append",
            "No internal file is ticked.\n\nTick the files to process in the "
            "match table first.",
        )
        return
    matches = params.get("matches") or {}
    unmatched = [path for path in checked if not matches.get(path)]
    if unmatched:
        names = ", ".join(
            _data_naming._comp_file_name(ctx, path, page._app_task_id)
            for path in unmatched
        )
        reply = QMessageBox.question(
            ctx.host, "Start Append",
            f"{len(unmatched)} ticked file(s) have no external CSV and will "
            f"not be processed:\n{names}\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        checked = [path for path in checked if matches.get(path)]
    if not checked:
        QMessageBox.information(
            ctx.host, "Start Append",
            "None of the ticked files has an external CSV.",
        )
        return
    outputs = params.get("outputs") or {}
    existing = [
        path for path in checked if isinstance(outputs.get(path), dict)
    ]
    text = (
        f"Start appending the new columns to {len(checked)} file(s)?\n\n"
        "Each ticked file is matched by its key column."
    )
    if existing:
        text += (
            f"\n\nThis module already appended columns to {len(existing)} of "
            "these file(s). Those columns will be removed and generated "
            "again.\nFiles left unticked keep their current columns."
        )
    reply = QMessageBox.question(
        ctx.host, "Start Append", text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
    )
    if reply != QMessageBox.StandardButton.Yes:
        return

    status = getattr(page, "_app_calc_status", None)
    if status is not None:
        status.setText("Appending…")
    page._app_running = True
    page._app_cancel = False
    page._app_pending_outputs = {}
    page._app_checked_count = len(checked)
    _app_update_buttons(page)

    snapshot = copy.deepcopy(params)
    page._app_run_settings = {
        key: copy.deepcopy(value)
        for key, value in snapshot.items()
        if key not in ("outputs", "log", "run_status")
    }
    names = {
        path: _data_naming._comp_file_name(
            ctx, path, page._app_task_id
        )
        for path in checked
    }
    q = queue.Queue()
    page._app_queue = q
    threading.Thread(
        target=_app_run_bg,
        args=(ctx, page, q, snapshot, checked, names),
        daemon=True,
    ).start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _app_poll_run(ctx, page))
    timer.start()
    page._app_calc_timer = timer
    _app_log(ctx, page, f"Appending to {len(checked)} file(s)…")


def _app_run_bg(ctx, page, q, params, checked, names) -> None:
    done = 0
    failed = 0
    try:
        for index, internal_path in enumerate(checked):
            if getattr(page, "_app_cancel", False):
                q.put(("log", "Appending stopped after the current file."))
                break
            name = names.get(internal_path, str(internal_path))
            q.put((
                "status",
                f"Appending {index + 1}/{len(checked)} — {name}",
            ))
            try:
                rel, columns, warnings = _app_compute_file(
                    ctx, page, internal_path, params
                )
            except Exception as exc:  # noqa: BLE001 - shown on the row/log
                signature = _data_outputs._append_signature(
                    ctx, params, internal_path, page._app_task_id
                )
                failed += 1
                q.put(("row", internal_path, None, str(exc), signature))
                q.put(("log", f"✗ {name}: {exc}"))
                continue
            signature = _data_outputs._append_signature(
                ctx, params, internal_path, page._app_task_id
            )
            q.put(("row", internal_path, {
                "path": rel,
                "columns": columns,
                "signature": signature,
            }, "", signature))
            for warning in warnings:
                q.put(("log", warning))
            done += 1
            q.put((
                "log",
                f"✓ {name} → {Path(name).stem}_appended.parquet "
                f"({len(columns)} column(s))",
            ))
    except Exception as exc:  # noqa: BLE001 - the UI must hear about it
        q.put(("log", f"Appending failed: {exc}"))
    q.put(("done", done, failed))


def _app_poll_run(ctx, page) -> None:
    q = getattr(page, "_app_queue", None)
    if q is None:
        return
    status = getattr(page, "_app_calc_status", None)
    done = None
    failed = None
    while True:
        try:
            message = q.get_nowait()
        except queue.Empty:
            break
        kind = message[0]
        if kind == "log":
            _app_log(ctx, page, message[1])
        elif kind == "status" and status is not None:
            status.setText(message[1])
        elif kind == "row":
            _, internal_path, record, error, signature = message
            params = page._app_params
            params.setdefault("run_status", {})[internal_path] = {
                "signature": signature,
                "error": str(error or ""),
            }
            if record is not None:
                page._app_pending_outputs[internal_path] = record
            _app_show_run_status(page, internal_path, error)
        elif kind == "done":
            done, failed = message[1], message[2]

    if done is None:
        return

    timer = getattr(page, "_app_calc_timer", None)
    if timer is not None:
        timer.stop()
        page._app_calc_timer = None
    page._app_queue = None
    page._app_running = False

    params = page._app_params
    outputs = params.get("outputs") or {}
    outputs.update(page._app_pending_outputs or {})
    page._app_pending_outputs = {}
    params["outputs"] = outputs
    page._app_task_def["output"] = {"saved": bool(outputs)}
    page._app_task_def["params"] = params
    if ctx.project is not None:
        ctx.project.save()

    current_settings = {
        key: copy.deepcopy(value)
        for key, value in params.items()
        if key not in ("outputs", "log", "run_status")
    }
    changed = current_settings != getattr(page, "_app_run_settings", None)
    page._app_snapshot = copy.deepcopy(params)
    page._app_dirty = bool(changed)
    _app_update_save_btn(ctx, page)
    _app_rebuild_match_table(ctx, page)
    _app_update_buttons(page)

    summary = f"Appended to {done} file(s)."
    skipped = max(
        0, int(getattr(page, "_app_checked_count", 0)) - done - failed
    )
    if skipped:
        summary += f" {skipped} skipped."
    if failed:
        summary += f" {failed} failed — see the log."
    if changed:
        summary += " Settings changed during the run; Save to keep them."
    if status is not None:
        status.setText(summary)
    _app_log(ctx, page, summary)
    ctx.statusBar().showMessage(summary)
    ctx._module_saved(page)


def _app_show_run_status(page, internal_path, error) -> None:
    """Mark one row's status as soon as its file finishes (during the run)."""
    row = _app_row_of(page, internal_path)
    table = getattr(page, "_app_match_table", None)
    if row < 0 or table is None or row >= table.rowCount():
        return
    item = table.item(row, _MATCH_STATUS_COL)
    if item is None:
        item = QTableWidgetItem()
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        table.setItem(row, _MATCH_STATUS_COL, item)
    if error:
        item.setText("Failed")
        item.setForeground(QColor(_RED))
        item.setToolTip(str(error))
    else:
        item.setText("Success")
        item.setForeground(QColor(_GREEN))
        item.setToolTip("Appended in the last run.")
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)


def _app_compute_file(ctx, page, internal_path, params=None):
    """Append the selected external columns to one internal file.

    Returns ``(rel, column_names, warnings)``.
    """
    import numpy as np
    import pandas as pd

    params = params or page._app_params
    external_path = _data_outputs._append_external_for(
        params, internal_path
    )
    if not external_path:
        raise ValueError("no external CSV is matched to this file")
    if not Path(external_path).is_file():
        raise ValueError(f"the external CSV is missing: {external_path}")
    key_internal = params.get("key_internal")
    key_external = params.get("key_external")
    columns = list(params.get("columns") or [])
    if not columns:
        raise ValueError("no column is selected to append")
    sources = []
    names = []
    for entry in columns:
        source = entry.get("source")
        name = (entry.get("name") or source or "").strip()
        if not source:
            raise ValueError("a column has no external source")
        if not name:
            raise ValueError("every appended column needs a name")
        sources.append(source)
        names.append(name)
    if len(set(names)) != len(names):
        raise ValueError("duplicate column name(s) in this module")
    unique_sources = list(dict.fromkeys(sources))
    text = _external_csv._text_columns(
        external_path, [key_external] + unique_sources
    )
    numbers = {}
    bad = {}
    for source in unique_sources:
        values, count = _external_csv._numeric_values(text[source])
        numbers[source] = values
        bad[source] = count
    if any(bad.values()):
        detail = ", ".join(
            f"{source} ({bad[source]} value(s))"
            for source in unique_sources if bad[source]
        )
        raise ValueError(
            "the external column(s) contain non-numeric values: " + detail
        )

    internal_values = _data_columns._column_data(
        ctx, page._app_task_id, internal_path, [key_internal], numeric=False
    ).get(key_internal)
    if internal_values is None:
        raise ValueError(
            f"key column '{key_internal}' could not be read from the "
            "internal file"
        )
    internal_keys, external_keys, _numeric = _external_csv._normalize_keys(
        internal_values, text[key_external]
    )
    lookup = pd.DataFrame({"__key": external_keys})
    for index, source in enumerate(unique_sources):
        lookup[f"__v{index}"] = numbers[source]
    lookup = lookup[lookup["__key"].notna()]
    duplicate_keys = int(
        len(lookup) - lookup.drop_duplicates("__key", keep="first").shape[0]
    )
    lookup = lookup.drop_duplicates("__key", keep="first")
    external_set = set(external_keys.dropna().tolist())
    unmatched_rows = int(
        internal_keys.dropna().isin(external_set).eq(False).sum()
    )
    merged = pd.DataFrame({"__key": internal_keys}).merge(
        lookup, on="__key", how="left"
    )
    row_values = {}
    for entry in columns:
        source = entry.get("source")
        name = (entry.get("name") or source).strip()
        row_values[name] = merged[
            f"__v{unique_sources.index(source)}"
        ].to_numpy(dtype="float64")

    # An upstream Subsample may hide rows; the appended file stays row
    # aligned to the whole file (downstream readers expect that), so the
    # sampled rows are scattered back and the rest stays empty.
    total = _data_columns._data_row_count(ctx, internal_path)
    index = _data_sampling._subsample_row_index(
        ctx, page._app_task_id, internal_path
    )
    if index is not None and row_values:
        for name in list(row_values):
            values = row_values[name]
            if len(values) == len(index):
                full = np.full(total, np.nan, dtype="float64")
                full[index] = values[: len(index)]
                row_values[name] = full

    stem = Path(str(internal_path)).stem
    rel = _data_files._module_rel(
        ctx, page._app_task_id, f"{stem}_appended.parquet"
    )
    path = ctx.project.path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(row_values).to_parquet(path, index=False)

    display = _data_naming._comp_file_name(
        ctx, internal_path, page._app_task_id
    )
    warnings = []
    if duplicate_keys:
        warnings.append(
            f"{display}: {duplicate_keys} duplicate external key value(s) — "
            "kept the first row"
        )
    if unmatched_rows:
        warnings.append(
            f"{display}: {unmatched_rows} row(s) have no matching external "
            "row — left empty"
        )
    return rel, names, warnings


# ---------------------------------------------------------------------------
# Status column
# ---------------------------------------------------------------------------

def _app_status_for(ctx, task_id, params, outputs, internal_path):
    """(text, colour, tooltip) describing one row's appended columns."""
    if not internal_path:
        return ("No file", _GREY, "")
    if not Path(str(internal_path)).is_file():
        return (
            "Internal file missing", _RED,
            "The internal file is not on disk any more.",
        )
    external_path = _data_outputs._append_external_for(
        params, internal_path
    )
    if not external_path:
        return (
            "No external CSV", _GREY,
            "Match this row to an external CSV.",
        )
    if not Path(str(external_path)).is_file():
        return (
            "External CSV missing", _RED,
            f"The external CSV is not on disk: {external_path}",
        )
    try:
        signature = _data_outputs._append_signature(
            ctx, params, internal_path, task_id
        )
    except Exception:  # noqa: BLE001 - a status must never break the table
        signature = None
    run = (params.get("run_status") or {}).get(internal_path) or {}
    if signature and run.get("signature") == signature:
        if run.get("error"):
            return ("Failed", _RED, str(run["error"]))
        return ("Success", _GREEN, "Appended in the last run.")
    record = _data_outputs._path_keyed_record(outputs, internal_path)
    if not isinstance(record, dict) or not record.get("path"):
        return (
            "Not appended", _GREY,
            "Run Start Append to add the columns.",
        )
    path = ctx.project.path / record["path"] if ctx.project else None
    if path is None or not path.is_file():
        return (
            "Output missing", _RED,
            "The appended file was not found; run Start Append again.",
        )
    if signature and record.get("signature") != signature:
        return (
            "Appended (out of date)", _RED,
            "The sources, keys or columns changed after this output was "
            "written. Run Start Append again.",
        )
    return (
        "Appended", _BLUE,
        "The columns from the previous run are used downstream.",
    )


def _app_status_bg(ctx, page, q, token, paths, params, outputs):
    for row, path in enumerate(paths):
        try:
            text, colour, tip = _app_status_for(
                ctx, page._app_task_id, params, outputs, path
            )
        except Exception:  # noqa: BLE001 - a status must never break the table
            text, colour, tip = ("Status unknown", _GREY, "")
        q.put(("row", token, row, text, colour, tip))
    q.put(("done", token))


def _app_poll_status(page) -> None:
    from shiboken6 import isValid

    q = getattr(page, "_app_status_queue", None)
    if q is None:
        return
    if not isValid(page):
        timer = getattr(page, "_app_status_timer", None)
        if timer is not None:
            timer.stop()
            page._app_status_timer = None
        page._app_status_queue = None
        return
    table = getattr(page, "_app_match_table", None)
    finished = False
    while True:
        try:
            message = q.get_nowait()
        except queue.Empty:
            break
        kind = message[0]
        if kind == "row":
            _, row_token, row, text, colour, tip = message
            if row_token != page._app_status_token or table is None:
                continue
            if row >= table.rowCount():
                continue
            item = table.item(row, _MATCH_STATUS_COL)
            if item is None:
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                table.setItem(row, _MATCH_STATUS_COL, item)
            if item.text() != text:
                item.setText(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setForeground(QColor(colour))
            item.setToolTip(tip)
        elif kind == "done":
            if message[1] != page._app_status_token:
                continue
            finished = True
    if finished:
        timer = getattr(page, "_app_status_timer", None)
        if timer is not None:
            timer.stop()
            page._app_status_timer = None
        page._app_status_queue = None


def _app_start_status_refresh(ctx, page) -> None:
    old_timer = getattr(page, "_app_status_timer", None)
    if old_timer is not None:
        old_timer.stop()
        page._app_status_timer = None
    page._app_status_token += 1
    token = page._app_status_token
    q = queue.Queue()
    page._app_status_queue = q
    params = page._app_params
    snapshot = {
        key: copy.deepcopy(params.get(key))
        for key in (
            "matches", "key_internal", "key_external", "columns",
            "run_status",
        )
    }
    outputs = dict(params.get("outputs") or {})
    threading.Thread(
        target=_app_status_bg,
        args=(
            ctx, page, q, token,
            list(params.get("internal_files") or []),
            snapshot, outputs,
        ),
        daemon=True,
    ).start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _app_poll_status(page))
    timer.start()
    page._app_status_timer = timer


def _app_schedule_status_refresh(ctx, page, delay_ms: int = 300) -> None:
    page._app_status_pending = getattr(page, "_app_status_pending", 0) + 1
    pending = page._app_status_pending

    def run() -> None:
        if getattr(page, "_app_status_pending", 0) != pending:
            return
        from shiboken6 import isValid

        if not isValid(page):
            return
        _app_start_status_refresh(ctx, page)

    QTimer.singleShot(int(delay_ms), run)


# ---------------------------------------------------------------------------
# Buttons / close / cleanup
# ---------------------------------------------------------------------------

def _app_update_buttons(page) -> None:
    locked = bool(getattr(page, "_app_locked", False))
    busy = (
        getattr(page, "_app_running", False)
        or getattr(page, "_app_match_running", False)
        or getattr(page, "_app_header_running", False)
    )
    for attr in (
        "_app_internal_btn", "_app_external_add_btn",
        "_app_external_remove_btn", "_app_update_btn", "_app_match_btn",
        "_app_overlay_btn", "_app_start_btn",
    ):
        button = getattr(page, attr, None)
        if button is not None:
            button.setEnabled(not locked and not busy)
    cancel = getattr(page, "_app_cancel_match_btn", None)
    if cancel is not None:
        cancel.setEnabled(
            (getattr(page, "_app_match_running", False)
             or getattr(page, "_app_running", False))
            and not locked
        )


def _app_cleanup(ctx, page) -> None:
    """Stop every worker/timer this page owns (idempotent)."""
    for name in (
        "_app_calc_timer", "_app_match_timer", "_app_header_timer",
        "_app_status_timer",
    ):
        timer = getattr(page, name, None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:  # noqa: BLE001 - teardown must not raise
                pass
            setattr(page, name, None)
    page._app_cancel = True
    page._app_match_cancel = True
    page._app_queue = None
    page._app_match_queue = None
    page._app_header_queue = None
    page._app_status_queue = None


def _app_close(ctx, page) -> None:
    if getattr(page, "_app_running", False):
        reply = QMessageBox.question(
            ctx.host, "Close Append",
            "An append run is still running.\nStop it and close the module?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        page._app_cancel = True
        _app_log(ctx, page, "Stopping after the current file…")
        return
    if getattr(page, "_app_match_running", False):
        reply = QMessageBox.question(
            ctx.host, "Close Append",
            "A matching or overlay check is still running.\n"
            "Stop it and close the module?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        page._app_match_cancel = True
        _app_log(ctx, page, "Stopping after the current file…")
        return
    if getattr(page, "_app_dirty", False):
        reply = QMessageBox.question(
            ctx.host, "Close Append",
            "There are unsaved changes.\nClose without saving? "
            "Unsaved changes will be lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        log_lines = list(getattr(page, "_app_log_lines", []) or [])
        page._app_task_def["params"] = page._app_snapshot
        page._app_task_def["params"]["log"] = log_lines
    _app_cleanup(ctx, page)
    ctx._close_module_page(page)
