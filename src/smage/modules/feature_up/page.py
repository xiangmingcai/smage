"""Map module: map aggregated per-class features onto cells."""
from __future__ import annotations

from PySide6.QtCore import QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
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
from datetime import datetime
from pathlib import Path
from smage.core.constants import (
    MODULE_STATE_MODIFIED,
    _FEATURE_LOG_LIMIT,
)
from smage.core.settings import _debug_log
from smage.data.image_index import _build_image_index_files
from smage.widgets.controls import _NoWheelComboBox
from smage.widgets.resources import _lock_pixmap
import copy
import queue
import threading
from smage.data import columns as _data_columns
from smage.data import feature_outputs as _data_feature_outputs
from smage.data import files as _data_files
from smage.data import image_index as _data_image_index
from smage.data import naming as _data_naming
from smage.data import sampling as _data_sampling
from smage.widgets import panels as _widgets_panels
from smage.widgets import picker as _widgets_picker


_MATCH_CHECK_COL = 0
_MATCH_FROM_COL = 1
_MATCH_TO_COL = 2
_MATCH_STAT_COLS = (3, 4, 5, 6)
_MATCH_STATUS_COL = 7


def _fup_matched_from(ctx, params, to_path):
    """The From file currently matched to a To file, or None."""
    matches = params.get("matches") or {}
    for from_path, to in matches.items():
        if to == to_path:
            return from_path
    return None


def _build_feature_up_page(ctx, name: str, task_def: dict, locked: bool) -> QWidget:
    """Build the Map page: files/keys (1) | match (2) | features (2) | log."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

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
    save_btn = QPushButton("Save")
    save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    save_btn.setEnabled(not locked)
    close_btn = QPushButton("Close")
    close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    close_btn.clicked.connect(lambda _=False: _fup_close(ctx, page))
    tl.addWidget(save_btn)
    tl.addWidget(close_btn)
    layout.addWidget(bar)

    params = task_def.setdefault("params", {})
    params.setdefault("from_files", [])
    params.setdefault("to_files", [])
    params.setdefault("key_from", None)
    params.setdefault("key_to", None)
    params.setdefault("matches", {})
    params.setdefault("match_stats", {})
    params.setdefault("unchecked", [])
    params.setdefault("features", [])
    params.setdefault("outputs", {})
    params.setdefault("log", [])
    page._fup_task_def = task_def
    page._fup_task_id = task_def.get("id")
    page._fup_params = params
    page._fup_locked = locked
    page._fup_save_btn = save_btn
    page._fup_dirty = False
    page._fup_snapshot = copy.deepcopy(params)
    page._fup_log_lines = list(params.get("log") or [])
    page._fup_running = False
    page._fup_cancel = False
    # Background matching: pairs the files and reads the two key columns off
    # the UI thread, one file at a time.
    page._fup_match_running = False
    page._fup_match_cancel = False
    page._fup_match_token = 0
    page._fup_match_queue = None
    page._fup_match_thread = None
    page._fup_match_timer = None
    # Status column: computed in the background, one row at a time.
    page._fup_match_header = None
    page._fup_status_token = 0
    page._fup_status_pending = 0
    page._fup_status_queue = None
    page._fup_status_timer = None
    save_btn.clicked.connect(lambda _=False: ctx._fup_save_now(page))

    content = QWidget()
    content.setStyleSheet("background: #f5f8fb;")
    row = QVBoxLayout(content)
    row.setContentsMargins(12, 12, 12, 12)
    row.setSpacing(10)

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.addWidget(_fup_files_panel(ctx, page))
    splitter.addWidget(_fup_match_panel(ctx, page))
    splitter.addWidget(_fup_features_panel(ctx, page))
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 2)
    splitter.setStretchFactor(2, 2)
    splitter.setSizes([240, 480, 480])
    row.addWidget(splitter, 1)

    row.addWidget(_fup_log_panel(ctx, page))
    layout.addWidget(content, 1)

    _fup_refresh_files(ctx, page)
    _fup_update_save_btn(ctx, page)
    return page


def _fup_log_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Log</b>"))
    log = QPlainTextEdit()
    log.setReadOnly(True)
    log.setPlaceholderText("Mapping output appears here…")
    log.setStyleSheet(
        "background: #1e1e1e; color: #d4d4d4; "
        "font-family: Consolas, monospace; font-size: 9pt;"
    )
    log.setFixedHeight(120)
    for line in getattr(page, "_fup_log_lines", []):
        log.appendPlainText(line)
    lay.addWidget(log)
    page._fup_log = log
    return panel


def _fup_log(ctx, page, text) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    lines = getattr(page, "_fup_log_lines", None)
    if lines is None:
        lines = []
        page._fup_log_lines = lines
    for line in str(text).splitlines():
        if line.strip():
            lines.append(f"[{ts}] {line}")
    if len(lines) > _FEATURE_LOG_LIMIT:
        del lines[:-_FEATURE_LOG_LIMIT]
    if getattr(page, "_fup_params", None) is not None:
        page._fup_params["log"] = list(lines)
    box = getattr(page, "_fup_log", None)
    if box is not None:
        for line in str(text).splitlines():
            if line.strip():
                box.appendPlainText(f"[{ts}] {line}")


def _fup_files_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)

    lay.addWidget(QLabel("<b>From Files</b>"))
    hint_from = QLabel("The files whose channels are mapped across.")
    hint_from.setWordWrap(True)
    hint_from.setStyleSheet("color: #6b7785;")
    lay.addWidget(hint_from)
    from_btn = QPushButton("Select From files…")
    from_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    from_btn.setEnabled(not page._fup_locked)
    lay.addWidget(from_btn)
    from_box = QListWidget()
    from_box.setFixedHeight(80)
    from_box.setStyleSheet(
        "QListWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
    )
    lay.addWidget(from_box)
    page._fup_from_box = from_box

    lay.addWidget(QLabel("<b>To Files</b>"))
    hint_to = QLabel("The files that receive the mapped channels.")
    hint_to.setWordWrap(True)
    hint_to.setStyleSheet("color: #6b7785;")
    lay.addWidget(hint_to)
    to_btn = QPushButton("Select To files…")
    to_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    to_btn.setEnabled(not page._fup_locked)
    lay.addWidget(to_btn)
    to_box = QListWidget()
    to_box.setFixedHeight(80)
    to_box.setStyleSheet(
        "QListWidget { background: #ffffff; border: 1px solid #d0d7e2; }"
    )
    lay.addWidget(to_box)
    page._fup_to_box = to_box

    lay.addWidget(QLabel("<b>Key in From Files</b>"))
    key_from = _NoWheelComboBox()
    key_from.setEnabled(not page._fup_locked)
    lay.addWidget(key_from)
    page._fup_key_from = key_from

    lay.addWidget(QLabel("<b>Key in To Files</b>"))
    key_to = _NoWheelComboBox()
    key_to.setEnabled(not page._fup_locked)
    lay.addWidget(key_to)
    page._fup_key_to = key_to

    hint_key = QLabel(
        "The two key columns identify matching rows (usually the same name)."
    )
    hint_key.setWordWrap(True)
    hint_key.setStyleSheet("color: #6b7785;")
    lay.addWidget(hint_key)

    match_btn = QPushButton("Match")
    match_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    match_btn.setEnabled(not page._fup_locked)
    match_btn.setToolTip(
        "Pair every From file with a To file by their names. Nothing is read "
        "from the files, so this is fast even for hundreds of them; run "
        "Check key overlap to fill the key counts."
    )
    lay.addWidget(match_btn)
    page._fup_match_btn = match_btn

    overlap_btn = QPushButton("Check key overlap")
    overlap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    overlap_btn.setEnabled(not page._fup_locked)
    overlap_btn.setToolTip(
        "Read both key columns of every matched pair and fill From keys / "
        "To keys / From only / To only. Does not change the pairing."
    )
    lay.addWidget(overlap_btn)
    page._fup_check_btn = overlap_btn

    cancel_btn = QPushButton("Cancel")
    cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    cancel_btn.setEnabled(False)
    cancel_btn.setToolTip(
        "Stop matching or the overlap check after the file being processed "
        "now; the rows finished so far are kept."
    )
    lay.addWidget(cancel_btn)
    page._fup_match_cancel_btn = cancel_btn

    lay.addStretch()

    from_btn.clicked.connect(lambda _=False: _fup_select_files(ctx, page, "from"))
    to_btn.clicked.connect(lambda _=False: _fup_select_files(ctx, page, "to"))
    match_btn.clicked.connect(lambda _=False: _fup_match(ctx, page))
    overlap_btn.clicked.connect(
        lambda _=False: _fup_check_overlap(ctx, page)
    )
    cancel_btn.clicked.connect(lambda _=False: _fup_cancel_match(ctx, page))
    key_from.currentIndexChanged.connect(lambda _=0: _fup_on_key(ctx, page, "from"))
    key_to.currentIndexChanged.connect(lambda _=0: _fup_on_key(ctx, page, "to"))
    return panel


class _CheckHeader(QHeaderView):
    """Horizontal header whose first section is a tri-state check box."""

    toggle_requested = Signal()

    def __init__(self, orientation, parent=None):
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


class _MatchTable(QTableWidget):
    """Match table whose first column holds the row check box.

    Shift-clicking a check box applies the new state to the range since the
    previous click, like a file manager.
    """

    def __init__(self, on_toggle=None, parent=None):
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


def _fup_unchecked_paths(params) -> set:
    """From paths explicitly unchecked (absent means checked)."""
    return {str(path) for path in params.get("unchecked") or []}


def _fup_set_rows_checked(ctx, page, rows, state) -> None:
    """Check/uncheck table rows and store the choice in the parameters."""
    if getattr(page, "_fup_locked", False):
        return
    params = page._fup_params
    from_files = params.get("from_files") or []
    table = getattr(page, "_fup_match_table", None)
    if table is None:
        return
    unchecked = _fup_unchecked_paths(params)
    checked = state == Qt.CheckState.Checked
    table.blockSignals(True)
    for row in rows:
        if not 0 <= row < min(len(from_files), table.rowCount()):
            continue
        item = table.item(row, _MATCH_CHECK_COL)
        if item is None:
            continue
        item.setCheckState(state)
        path = str(from_files[row])
        if checked:
            unchecked.discard(path)
        else:
            unchecked.add(path)
    table.blockSignals(False)
    params["unchecked"] = [
        str(path) for path in from_files if str(path) in unchecked
    ]
    _fup_update_check_header(ctx, page)
    _fup_mark_dirty(ctx, page)


def _fup_toggle_all_checked(ctx, page) -> None:
    """Header click: check every row, or clear every row."""
    header = getattr(page, "_fup_match_header", None)
    table = getattr(page, "_fup_match_table", None)
    if header is None or table is None:
        return
    state = (
        Qt.CheckState.Unchecked
        if header.check_state() == Qt.CheckState.Checked
        else Qt.CheckState.Checked
    )
    _fup_set_rows_checked(ctx, page, range(table.rowCount()), state)


def _fup_update_check_header(ctx, page) -> None:
    header = getattr(page, "_fup_match_header", None)
    table = getattr(page, "_fup_match_table", None)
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


def _fup_status_for(ctx, task_id, params, outputs, to_path):
    """(text, colour, tooltip) describing one row's output state."""
    if not to_path:
        return ("No To file", "#6b7785", "Match this row to a To file.")
    if not Path(str(to_path)).is_file():
        return ("To file missing", "#c0392b",
                "The To file is not on disk any more.")
    record = (outputs or {}).get(str(to_path))
    if not isinstance(record, dict) or not record.get("path"):
        return ("Not calculated", "#6b7785",
                "Run Calculate to create the mapped columns for this row.")
    try:
        expected = _data_feature_outputs._feature_up_signature(
            ctx, params, str(to_path), task_id
        )
    except Exception:  # noqa: BLE001 - a status must never break the table
        expected = None
    if expected and record.get("signature") == expected:
        return ("Up to date", "#1e8e3e",
                "The mapped columns match the current channels and keys.")
    return ("Outdated - regenerate", "#c0392b",
            "The channels, names, keys or files changed after this output "
            "was generated. Run Calculate again.")


def _fup_status_bg(ctx, page, q, token, from_files, matches, outputs, params):
    """Compute the status column off the UI thread, one row at a time."""
    task_id = page._fup_task_id
    for row, from_path in enumerate(from_files):
        text, colour, tip = _fup_status_for(
            ctx, task_id, params, outputs, matches.get(from_path)
        )
        q.put(("row", token, row, text, colour, tip))
    q.put(("done", token))


def _fup_poll_status(page) -> None:
    """Apply finished status rows on the UI thread."""
    from shiboken6 import isValid

    q = getattr(page, "_fup_status_queue", None)
    if q is None:
        return
    if not isValid(page):
        timer = getattr(page, "_fup_status_timer", None)
        if timer is not None:
            timer.stop()
            page._fup_status_timer = None
        page._fup_status_queue = None
        return
    token = getattr(page, "_fup_status_token", 0)
    table = getattr(page, "_fup_match_table", None)
    finished = False
    while True:
        try:
            message = q.get_nowait()
        except queue.Empty:
            break
        kind = message[0]
        if kind == "row":
            _, row_token, row, text, colour, tip = message
            if row_token != page._fup_status_token or table is None:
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
                item.setForeground(QColor(colour))
                item.setToolTip(tip)
        elif kind == "done":
            if message[1] != page._fup_status_token:
                continue
            finished = True
    if finished:
        timer = getattr(page, "_fup_status_timer", None)
        if timer is not None:
            timer.stop()
            page._fup_status_timer = None
        page._fup_status_queue = None


def _fup_start_status_refresh(ctx, page) -> None:
    """Compute the status column in the background (no file data is read)."""
    params = page._fup_params
    old_timer = getattr(page, "_fup_status_timer", None)
    if old_timer is not None:
        old_timer.stop()
        page._fup_status_timer = None
    page._fup_status_token = getattr(page, "_fup_status_token", 0) + 1
    token = page._fup_status_token
    q = queue.Queue()
    page._fup_status_queue = q
    matches = dict(params.get("matches") or {})
    signature_params = {
        key: copy.deepcopy(params.get(key))
        for key in ("key_from", "key_to", "features", "matches")
    }
    threading.Thread(
        target=_fup_status_bg,
        args=(
            ctx, page, q, token,
            list(params.get("from_files") or []),
            matches,
            dict(params.get("outputs") or {}),
            signature_params,
        ),
        daemon=True,
    ).start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _fup_poll_status(page))
    timer.start()
    page._fup_status_timer = timer


def _fup_schedule_status_refresh(ctx, page, delay_ms: int = 300) -> None:
    """Coalesce rapid edits into one background status refresh."""
    page._fup_status_pending = getattr(page, "_fup_status_pending", 0) + 1
    pending = page._fup_status_pending

    def run() -> None:
        if getattr(page, "_fup_status_pending", 0) != pending:
            return
        from shiboken6 import isValid

        if not isValid(page):
            return
        _fup_start_status_refresh(ctx, page)

    QTimer.singleShot(int(delay_ms), run)


def _fup_match_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Match</b>"))
    table = _MatchTable(
        on_toggle=lambda rows, state: _fup_set_rows_checked(
            ctx, page, rows, state
        )
    )
    table.setColumnCount(8)
    table.setHorizontalHeaderLabels([
        "", "From File", "To File", "From keys", "To keys", "From only",
        "To only", "Status",
    ])
    header = _CheckHeader(Qt.Orientation.Horizontal, table)
    table.setHorizontalHeader(header)
    header.setSectionResizeMode(
        _MATCH_CHECK_COL, QHeaderView.ResizeMode.Fixed
    )
    header.resizeSection(_MATCH_CHECK_COL, 28)
    header.setSectionResizeMode(
        _MATCH_FROM_COL, QHeaderView.ResizeMode.Stretch
    )
    header.setSectionResizeMode(
        _MATCH_TO_COL, QHeaderView.ResizeMode.Stretch
    )
    for c in _MATCH_STAT_COLS:
        header.setSectionResizeMode(
            c, QHeaderView.ResizeMode.ResizeToContents
        )
    header.setSectionResizeMode(
        _MATCH_STATUS_COL, QHeaderView.ResizeMode.ResizeToContents
    )
    header.toggle_requested.connect(
        lambda: _fup_toggle_all_checked(ctx, page)
    )
    page._fup_match_header = header
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setStyleSheet("QTableWidget { background: #ffffff; border: none; }")
    lay.addWidget(table, 1)
    page._fup_match_table = table
    hint = QLabel(
        "Tick a row to include it in Calculate (Shift-click selects a "
        "range; the header box selects all). From/To keys = distinct key "
        "values in each file. From only / To only = values present in one "
        "file but missing in the other (ideally both 0). Match fills these "
        "counts in the background, one file at a time, and they are saved "
        "with the module. Status shows whether the row's output is up to date."
    )
    hint.setWordWrap(True)
    hint.setStyleSheet("color: #6b7785;")
    lay.addWidget(hint)
    return panel


def _fup_features_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Channels to map</b>"))
    select_btn = QPushButton("Select channels…")
    select_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    select_btn.setEnabled(not page._fup_locked)
    lay.addWidget(select_btn)

    table = _ReorderTable(
        on_move=lambda source, target: _fup_move_feature(
            ctx, page, source, target
        ),
    )
    table.setColumnCount(2)
    table.setHorizontalHeaderLabels(
        ["Channel in From File", "New name in To Files"]
    )
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    if page._fup_locked:
        table.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
    else:
        # DragDrop, not InternalMove: Qt's internal-move bookkeeping removes
        # the dragged row after the drop, which deleted a row of the rebuilt
        # table (the channel name vanished). The reorder is applied by the
        # drop handler itself.
        table.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        table.setDefaultDropAction(Qt.DropAction.MoveAction)
        table.setDragEnabled(True)
        table.setAcceptDrops(True)
        table.setDropIndicatorShown(True)
        table.setToolTip(
            "Drag a row to change the order of the new columns in the To "
            "files."
        )
    table.setStyleSheet("QTableWidget { background: #ffffff; border: none; }")
    lay.addWidget(table, 1)
    page._fup_features_table = table

    btns = QHBoxLayout()
    del_btn = QPushButton("Delete")
    del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    del_btn.setEnabled(not page._fup_locked)
    btns.addWidget(del_btn)
    btns.addStretch()
    lay.addLayout(btns)

    calc_btn = QPushButton("Calculate")
    calc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    calc_btn.setEnabled(not page._fup_locked)
    lay.addWidget(calc_btn)
    status = QLabel("")
    status.setStyleSheet("color: #6b7785;")
    status.setWordWrap(True)
    lay.addWidget(status)
    page._fup_calc_btn = calc_btn
    page._fup_calc_status = status

    select_btn.clicked.connect(lambda _=False: _fup_select_features(ctx, page))
    del_btn.clicked.connect(lambda _=False: _fup_delete_feature(ctx, page))
    calc_btn.clicked.connect(lambda _=False: _fup_calculate(ctx, page))
    return panel


def _fup_refresh_files(ctx, page) -> None:
    from_box = getattr(page, "_fup_from_box", None)
    to_box = getattr(page, "_fup_to_box", None)
    params = page._fup_params
    if from_box is not None:
        from_box.blockSignals(True)
        from_box.clear()
        for p in params.get("from_files") or []:
            from_box.addItem(_data_naming._comp_file_name(ctx, p, page._fup_task_id))
        from_box.blockSignals(False)
    if to_box is not None:
        to_box.blockSignals(True)
        to_box.clear()
        for p in params.get("to_files") or []:
            to_box.addItem(_data_naming._comp_file_name(ctx, p, page._fup_task_id))
        to_box.blockSignals(False)
    _fup_refresh_key_combos(ctx, page)
    _fup_rebuild_matches(ctx, page)
    _fup_rebuild_features(ctx, page)


def _fup_common_columns(ctx, page, files_key) -> list:
    """Columns shared by every file selected under `files_key`."""
    paths = list(page._fup_params.get(files_key) or [])
    if not paths:
        return []
    common = set(_data_columns._columns_for(ctx, paths[0], page._fup_task_id))
    for p in paths[1:]:
        common &= set(_data_columns._columns_for(ctx, p, page._fup_task_id))
    return sorted(common)


def _fup_refresh_key_combos(ctx, page) -> None:
    params = page._fup_params
    for which, combo_attr, key_attr, files_key in (
        ("from", "_fup_key_from", "key_from", "from_files"),
        ("to", "_fup_key_to", "key_to", "to_files"),
    ):
        combo = getattr(page, combo_attr, None)
        if combo is None:
            continue
        cols = _fup_common_columns(ctx, page, files_key)
        cur = params.get(key_attr)
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("", None)
        for c in cols:
            combo.addItem(c, c)
        idx = combo.findData(cur)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)


def _fup_on_key(ctx, page, which) -> None:
    params = page._fup_params
    combo = getattr(page, f"_fup_key_{which}", None)
    if combo is None:
        return
    new_key = combo.currentData()
    if new_key != params.get(f"key_{which}"):
        # Counts saved for the previous key column no longer describe the
        # pairing; they are recomputed by the next Match (or row change).
        params["match_stats"] = {}
    params[f"key_{which}"] = new_key
    _fup_mark_dirty(ctx, page)
    _fup_rebuild_matches(ctx, page)


def _fup_select_files(ctx, page, which) -> None:
    records = _data_files._available_files(ctx, page._fup_task_id)
    names = [rec.get("name", "") for rec in records]
    by_name = {rec.get("name", ""): rec.get("parquet") for rec in records}
    key = "from_files" if which == "from" else "to_files"
    current = [_data_naming._comp_file_name(ctx, p, page._fup_task_id) for p in page._fup_params.get(key) or []]
    title = "Select From files" if which == "from" else "Select To files"
    chosen = _widgets_picker._pick_items_dialog(ctx, title, names, current, "Filter files...")
    if chosen is None:
        return
    page._fup_params[key] = [by_name[n] for n in chosen if n in by_name]
    if key == "from_files":
        # Pairings and their statistics only exist for a selected From file.
        keep = set(page._fup_params[key])
        for name in ("matches", "match_stats"):
            page._fup_params[name] = {
                path: value
                for path, value in (page._fup_params.get(name) or {}).items()
                if path in keep
            }
        unchecked = _fup_unchecked_paths(page._fup_params)
        page._fup_params["unchecked"] = [
            str(path) for path in page._fup_params[key]
            if str(path) in unchecked
        ]
    else:
        # A pairing whose To file was deselected must not stay behind: its
        # row would show an internal path and Calculate would keep writing
        # to a file that is no longer part of the module.
        keep_to = {str(path) for path in page._fup_params[key]}
        matches = dict(page._fup_params.get("matches") or {})
        stats = dict(page._fup_params.get("match_stats") or {})
        dropped = [
            from_path for from_path, to_path in matches.items()
            if str(to_path) not in keep_to
        ]
        if dropped:
            for from_path in dropped:
                matches.pop(from_path, None)
                stats.pop(from_path, None)
            page._fup_params["matches"] = matches
            page._fup_params["match_stats"] = stats
            names_text = ", ".join(
                _data_naming._comp_file_name(ctx, from_path, page._fup_task_id)
                for from_path in dropped[:5]
            )
            if len(dropped) > 5:
                names_text += f", … ({len(dropped)} total)"
            _fup_log(
                ctx, page,
                f"Cleared {len(dropped)} pairing(s) whose To file is no "
                f"longer selected: {names_text}",
            )
    _fup_refresh_files(ctx, page)
    _fup_mark_dirty(ctx, page)


def _fup_select_features(ctx, page) -> None:
    from_cols = _fup_common_columns(ctx, page, "from_files")
    if not from_cols:
        QMessageBox.information(ctx.host, "Channels", "Select From files first.")
        return
    key_from = page._fup_params.get("key_from")
    options = [c for c in from_cols if c != key_from]
    existing = [f.get("source") for f in page._fup_params.get("features") or []]
    chosen = _widgets_picker._pick_items_dialog(ctx,
        "Select channels", options, existing, "Filter channels..."
    )
    if chosen is None:
        return
    kept = {
        f.get("source"): f for f in page._fup_params.get("features") or []
        if f.get("source") in chosen
    }
    features = []
    for source in chosen:
        if source in kept:
            features.append(kept[source])
        else:
            features.append({"source": source, "name": source})
    page._fup_params["features"] = features
    _fup_rebuild_features(ctx, page)
    _fup_schedule_status_refresh(ctx, page)
    _fup_mark_dirty(ctx, page)


def _fup_delete_feature(ctx, page) -> None:
    table = page._fup_features_table
    row = table.currentRow()
    features = page._fup_params.get("features") or []
    if 0 <= row < len(features):
        del features[row]
        _fup_rebuild_features(ctx, page)
        _fup_schedule_status_refresh(ctx, page)
        _fup_mark_dirty(ctx, page)


def _fup_rebuild_features(ctx, page) -> None:
    table = getattr(page, "_fup_features_table", None)
    if table is None:
        return
    features = page._fup_params.get("features") or []
    enabled = not page._fup_locked
    dup = _fup_duplicate_names(ctx, page)
    table.blockSignals(True)
    table.setRowCount(0)
    table.setRowCount(len(features))
    for i, feat in enumerate(features):
        src_item = QTableWidgetItem(feat.get("source") or "")
        src_item.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsDragEnabled
        )
        table.setItem(i, 0, src_item)

        name_box = QWidget()
        nh = QHBoxLayout(name_box)
        nh.setContentsMargins(0, 0, 0, 0)
        nh.setSpacing(4)
        name_edit = QLineEdit(str(feat.get("name") or ""))
        name_edit.setEnabled(enabled)
        warn = QLabel("⚠")
        warn.setToolTip("Duplicate channel name")
        warn.setStyleSheet("color: #b58900; font-weight: bold;")

        def on_name(text, f=feat, warn_label=warn):
            f["name"] = text.strip()
            warn_label.setVisible(
                (f.get("name") or "").strip() in _fup_duplicate_names(ctx, page)
            )
            _fup_schedule_status_refresh(ctx, page)
            _fup_mark_dirty(ctx, page)

        name_edit.textEdited.connect(lambda t, cb=on_name: cb(t))
        nh.addWidget(name_edit, 1)
        nh.addWidget(warn)
        table.setCellWidget(i, 1, name_box)
        warn.setVisible((feat.get("name") or "").strip() in dup)
    table.blockSignals(False)


def _fup_move_feature(ctx, page, source, target) -> None:
    """Move one channel to a new position (a drag in the channels table)."""
    features = list(page._fup_params.get("features") or [])
    try:
        source = int(source)
        target = int(target)
    except (TypeError, ValueError):
        return
    if not 0 <= source < len(features):
        return
    # `target` is the insertion index from the drop indicator: dropping
    # below a row means "after it", so removing the dragged row shifts it.
    if target > source:
        target -= 1
    target = max(0, min(target, len(features) - 1))
    if target == source:
        return
    item = features.pop(source)
    features.insert(target, item)
    page._fup_params["features"] = features
    _fup_schedule_status_refresh(ctx, page)
    _fup_mark_dirty(ctx, page)
    # Rebuild after the drag finishes: Qt's internal-move cleanup removes the
    # dragged row from the table once the drop handler returns, and rebuilding
    # inside the handler let it delete a row of the new table (the channel
    # name disappeared).  A zero-delay timer runs after that cleanup.
    QTimer.singleShot(
        0, lambda: _fup_after_feature_move(ctx, page, target)
    )


def _fup_after_feature_move(ctx, page, target) -> None:
    """Rebuild the channels table once the drop has fully finished."""
    from shiboken6 import isValid

    if not isValid(page):
        return
    _fup_rebuild_features(ctx, page)
    table = getattr(page, "_fup_features_table", None)
    if table is not None and 0 <= target < table.rowCount():
        table.selectRow(target)


def _fup_existing_columns(ctx, page) -> set:
    """Columns already present on the To files (cached per selection)."""
    paths = tuple(str(p) for p in page._fup_params.get("to_files") or [])
    revision = int(getattr(ctx, "_stages_revision", 0) or 0)
    cached = getattr(page, "_fup_existing_cache", None)
    if cached is not None and cached[0] == (paths, revision):
        return set(cached[1])
    cols = set()
    for path in paths:
        cols |= set(_data_columns._columns_for(ctx, path, page._fup_task_id))
    page._fup_existing_cache = ((paths, revision), frozenset(cols))
    return cols


def _fup_duplicate_names(ctx, page) -> set:
    existing = _fup_existing_columns(ctx, page)
    dup = set()
    seen = set()
    for feat in page._fup_params.get("features") or []:
        name = (feat.get("name") or "").strip()
        if not name:
            continue
        if name in existing or name in seen:
            dup.add(name)
        seen.add(name)
    return dup


def _fup_display_core(ctx, path, task_id) -> str:
    """Display name without a real file extension (``.tif``, ``.fcs``).

    ``Path.stem`` is not usable here: ``raw.ome_Mask`` would lose
    ``.ome_Mask`` (it looks like a suffix but is part of the sample name).
    Only strip a short alphanumeric extension.
    """
    name = _data_naming._comp_file_name(ctx, path, task_id)
    suffix = Path(name).suffix
    if suffix and 1 < len(suffix) <= 6 and suffix[1:].isalnum():
        return name[: -len(suffix)]
    return name


def _fup_name_match(from_core: str, to_core: str) -> int:
    """Length of the shared name when one extends the other, else 0.

    The names pair at a separator boundary: ``cells`` pairs with
    ``cells_Mask`` (a feature table built from the image) and with
    ``cells.ome.tiff`` once its extension is dropped, but ``cells`` does not
    pair with an unrelated ``cells2``.
    """
    if not from_core or not to_core:
        return 0
    short, long = (
        (from_core, to_core) if len(from_core) <= len(to_core)
        else (to_core, from_core)
    )
    if not long.startswith(short):
        return 0
    if len(short) == len(long):
        return len(short)
    return len(short) if long[len(short)] in "_-. " else 0


def _fup_pair_for(ctx, task_id, from_path, to_files):
    """The To file sharing the longest name prefix with `from_path`.

    Imported files are stored as ``data/<hash>.parquet``, so the stored file
    stem says nothing about the sample. Match on the user-visible names
    instead, in either direction: ``cells_Mask`` (a feature table) pairs with
    the image ``cells.tif`` whether the table is the From side (mapping
    values back to events) or the To side (mapping an event file's values
    into a feature table). The closest name wins, so ``raw_sample`` prefers
    ``raw_sample_Mask`` over a shorter, unrelated prefix.
    """
    from_core = _fup_display_core(ctx, from_path, task_id)
    best = None
    best_key = None
    for to_path in to_files:
        if str(to_path) == str(from_path):
            continue
        to_core = _fup_display_core(ctx, to_path, task_id)
        score = _fup_name_match(from_core, to_core)
        if not score:
            continue
        # Longest shared name first, then the closest name (the shortest
        # extension), then the name itself for a stable choice.
        key = (-score, len(to_core), to_core)
        if best_key is None or key < best_key:
            best, best_key = to_path, key
    return best


def _fup_default_to(ctx, page, from_path):
    """Pair one From file with its To file (see `_fup_pair_for`)."""
    return _fup_pair_for(
        ctx, page._fup_task_id, from_path,
        page._fup_params.get("to_files") or [],
    )


def _fup_match_stats(ctx, task_id, from_path, to_path, key_from, key_to):
    """Key statistics of one From/To pair, or raise ValueError.

    Reading the two key columns is the slow part of matching, so this runs
    in the background worker (see `_fup_match_bg`).
    """
    import pandas as pd

    for side, path in (("From", from_path), ("To", to_path)):
        if not Path(str(path)).is_file():
            raise ValueError(
                f"The {side} file is not on disk: {path}. Re-run the module "
                "that produced it, or select another file."
            )
    fv = _fup_key_values(ctx, task_id, from_path, key_from)
    if fv is None:
        raise ValueError(f"Column '{key_from}' could not be read from the From file")
    tv = _fup_key_values(ctx, task_id, to_path, key_to)
    if tv is None:
        raise ValueError(f"Column '{key_to}' could not be read from the To file")
    fv = pd.Series(fv).dropna()
    tv = pd.Series(tv).dropna()
    fset = set(fv.unique().tolist())
    tset = set(tv.unique().tolist())
    return {
        "to": to_path,
        "key_from": key_from,
        "key_to": key_to,
        "from_keys": int(len(fset)),
        "to_keys": int(len(tset)),
        "from_only": int(len(fset - tset)),
        "to_only": int(len(tset - fset)),
    }


def _fup_match(ctx, page) -> None:
    """Pair every From file with a To file by name (nothing is read)."""
    if getattr(page, "_fup_match_running", False):
        return
    params = page._fup_params
    if not params.get("from_files"):
        QMessageBox.warning(ctx.host, "Match", "Select at least one From file.")
        return
    if not params.get("to_files"):
        QMessageBox.warning(ctx.host, "Match", "Select at least one To file.")
        return
    if params.get("matches"):
        reply = QMessageBox.question(
            ctx.host, "Match",
            "Re-matching will overwrite the current file pairing and clear "
            "its key counts.\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
    _fup_start_match(ctx, page, mode="pair")


def _fup_check_overlap(ctx, page) -> None:
    """Read the key columns of every matched pair and fill the counts."""
    if getattr(page, "_fup_match_running", False):
        return
    params = page._fup_params
    if not params.get("from_files"):
        QMessageBox.warning(ctx.host, "Match", "Select at least one From file.")
        return
    if not params.get("to_files"):
        QMessageBox.warning(ctx.host, "Match", "Select at least one To file.")
        return
    if not params.get("key_from") or not params.get("key_to"):
        QMessageBox.warning(
            ctx.host, "Check key overlap",
            "Choose a key column for both From and To files.",
        )
        return
    matches = params.get("matches") or {}
    if not any(matches.get(path) for path in params.get("from_files") or []):
        QMessageBox.information(
            ctx.host, "Check key overlap",
            "No From file has a matched To file yet.\n\nClick Match first, "
            "then check the key overlap.",
        )
        return
    _fup_start_match(ctx, page, mode="check")


def _fup_set_match_buttons(page, running: bool) -> None:
    """Enable/disable the Match / Check key overlap and Cancel buttons."""
    locked = bool(getattr(page, "_fup_locked", False))
    for attr in ("_fup_match_btn", "_fup_check_btn"):
        button = getattr(page, attr, None)
        if button is not None:
            button.setEnabled(not locked and not running)
    cancel = getattr(page, "_fup_match_cancel_btn", None)
    if cancel is not None:
        cancel.setEnabled(running and not locked)


def _fup_start_match(ctx, page, single=None, mode="check") -> None:
    """Run the matching worker off the UI thread.

    ``mode="pair"`` pairs every From file by name without reading anything;
    ``mode="check"`` reads the two key columns of every matched pair to fill
    the counts; ``mode="row"`` does the same for one manually chosen row
    (``single=(from_path, to_path)``).
    """
    params = page._fup_params
    old_timer = getattr(page, "_fup_match_timer", None)
    if old_timer is not None:
        old_timer.stop()
        page._fup_match_timer = None
    page._fup_match_token += 1
    token = page._fup_match_token
    page._fup_match_cancel = False
    page._fup_match_running = True
    _fup_set_match_buttons(page, True)
    q = queue.Queue()
    page._fup_match_queue = q
    page._fup_match_thread = threading.Thread(
        target=_fup_match_bg,
        args=(
            ctx, page, q, token,
            list(params.get("from_files") or []),
            list(params.get("to_files") or []),
            params.get("key_from"), params.get("key_to"),
            dict(params.get("matches") or {}), single, mode,
        ),
        daemon=True,
    )
    page._fup_match_thread.start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _fup_poll_match(ctx, page))
    timer.start()
    page._fup_match_timer = timer
    if mode != "row":
        total = len(params.get("from_files") or [])
        verb = ("Pairing" if mode == "pair"
                else "Checking key overlap for")
        _fup_log(ctx, page, f"{verb} {total} file(s)…")
        ctx.statusBar().showMessage(f"{verb} {total} file(s)…", 0)


def _fup_cancel_match(ctx, page) -> None:
    """Stop a running match after the file being processed now."""
    if not getattr(page, "_fup_match_running", False):
        return
    page._fup_match_cancel = True
    cancel = getattr(page, "_fup_match_cancel_btn", None)
    if cancel is not None:
        cancel.setEnabled(False)
    _fup_log(ctx, page, "Stopping after the current file…")


def _fup_match_bg(ctx, page, q, token, from_files, to_files, key_from,
                  key_to, matches, single=None, mode="check") -> None:
    """Pair files or read their key columns off the UI thread, file by file."""
    if mode == "row":
        from_path, to_path = single
        _fup_match_one(ctx, page, q, token, -1, 0, from_path, to_path,
                       key_from, key_to)
        q.put(("done", token, 0, 0, 0, 1, "row"))
        return
    total = len(from_files)
    matched = 0
    failed = 0
    skipped = 0
    try:
        for index, from_path in enumerate(from_files):
            if getattr(page, "_fup_match_cancel", False):
                q.put(("log",
                       f"Matching stopped after {index} of {total} file(s)."))
                break
            if mode == "pair":
                to_path = _fup_pair_for(
                    ctx, page._fup_task_id, from_path, to_files
                )
                if not to_path:
                    q.put(("row", token, index, total, from_path, None,
                           None, "no To file name matches", False))
                    failed += 1
                    continue
                # Pairing only: no key column is read.
                q.put(("row", token, index, total, from_path, to_path,
                       None, "", False))
                matched += 1
                continue
            # Overlap check: only pairs that already have a To file.
            to_path = matches.get(from_path)
            if not to_path:
                q.put(("skip", token, index, total, from_path))
                skipped += 1
                continue
            if _fup_match_one(ctx, page, q, token, index, total, from_path,
                              to_path, key_from, key_to):
                matched += 1
            else:
                failed += 1
    except Exception as exc:  # noqa: BLE001 - the UI must hear about it
        q.put(("log", f"Matching failed: {exc}"))
        failed += 1
    q.put(("done", token, matched, failed, skipped, total, mode))


def _fup_match_one(ctx, page, q, token, index, total, from_path, to_path,
                   key_from, key_to) -> bool:
    """Compute one pairing's statistics and queue the row result."""
    try:
        stats = _fup_match_stats(
            ctx, page._fup_task_id, from_path, to_path, key_from, key_to
        )
    except Exception as exc:  # noqa: BLE001 - show it on the row and in the log
        q.put(("row", token, index, total, from_path, to_path, None,
               str(exc), True))
        return False
    q.put(("row", token, index, total, from_path, to_path, stats, "", True))
    return True


def _fup_poll_match(ctx, page) -> None:
    """Apply finished match rows to the table and the log."""
    from shiboken6 import isValid

    q = getattr(page, "_fup_match_queue", None)
    if q is None:
        return
    if not isValid(page):
        # The module was closed while the worker was still running.
        timer = getattr(page, "_fup_match_timer", None)
        if timer is not None:
            timer.stop()
            page._fup_match_timer = None
        page._fup_match_queue = None
        return
    token = getattr(page, "_fup_match_token", 0)
    finished = False
    while True:
        try:
            message = q.get_nowait()
        except queue.Empty:
            break
        kind = message[0]
        if kind == "log":
            if token == page._fup_match_token:
                _fup_log(ctx, page, message[1])
        elif kind == "row":
            (_, row_token, index, total, from_path, to_path, stats,
             error, checked) = message
            if row_token != page._fup_match_token:
                continue  # a newer match run superseded this one
            _fup_apply_match_row(
                ctx, page, index, total, from_path, to_path, stats, error,
                checked,
            )
        elif kind == "skip":
            _, row_token, index, total, from_path = message
            if row_token != page._fup_match_token:
                continue
            from_name = _data_naming._comp_file_name(
                ctx, from_path, page._fup_task_id
            )
            _fup_log(
                ctx, page,
                f"{index + 1}/{total} — {from_name}: no matched To file, "
                "skipped",
            )
        elif kind == "done":
            (_, row_token, matched, failed, skipped, total, mode) = message
            if row_token != page._fup_match_token:
                continue
            _fup_finish_match(
                ctx, page, matched, failed, skipped, total, mode
            )
            finished = True
    if finished:
        timer = getattr(page, "_fup_match_timer", None)
        if timer is not None:
            timer.stop()
            page._fup_match_timer = None
        page._fup_match_queue = None


def _fup_apply_match_row(ctx, page, index, total, from_path, to_path,
                         stats, error, checked=True) -> None:
    """Store one pairing (and statistics) and update its row and the log."""
    params = page._fup_params
    matches = params.setdefault("matches", {})
    stats_map = params.setdefault("match_stats", {})
    if to_path:
        matches[from_path] = to_path
        if not checked:
            # Names-only matching: nothing was read, so no counts are saved.
            stats_map.pop(from_path, None)
        else:
            stats_map[from_path] = stats if stats else {
                "to": to_path,
                "key_from": params.get("key_from"),
                "key_to": params.get("key_to"),
                "error": str(error or "the key columns could not be read"),
            }
    else:
        matches.pop(from_path, None)
        stats_map.pop(from_path, None)
    row = None
    if index >= 0:
        row = index
    else:
        from_files = params.get("from_files") or []
        if from_path in from_files:
            row = from_files.index(from_path)
    if row is not None:
        table = getattr(page, "_fup_match_table", None)
        combo = (
            table.cellWidget(row, _MATCH_TO_COL)
            if table is not None else None
        )
        if combo is not None and hasattr(combo, "set_value"):
            combo.set_value(to_path)
        _fup_fill_match_stats(ctx, page, row, from_path, to_path)
        _fup_fill_status(ctx, page, row, from_path, to_path)

    prefix = f"{index + 1}/{total} — " if index >= 0 else ""
    if index >= 0:
        verb = "Checking" if checked else "Pairing"
        ctx.statusBar().showMessage(f"{verb} {index + 1}/{total}…", 0)
    from_name = _data_naming._comp_file_name(ctx, from_path, page._fup_task_id)
    if not to_path:
        _fup_log(ctx, page, f"{prefix}{from_name}: no To file name matches")
    elif not checked:
        to_name = _data_naming._comp_file_name(ctx, to_path, page._fup_task_id)
        _fup_log(ctx, page, f"{prefix}Paired {from_name} → {to_name}")
    elif error:
        to_name = _data_naming._comp_file_name(ctx, to_path, page._fup_task_id)
        _fup_log(ctx, page, f"{prefix}{from_name} → {to_name}: {error}")
    else:
        to_name = _data_naming._comp_file_name(ctx, to_path, page._fup_task_id)
        shared = int(stats.get("from_keys") or 0) - int(
            stats.get("from_only") or 0
        )
        _fup_log(
            ctx, page,
            f"{prefix}Checked {from_name} → {to_name} "
            f"({stats.get('from_keys', 0)} keys, {shared} shared)",
        )


def _fup_finish_match(ctx, page, matched, failed, skipped, total, mode) -> None:
    """Leave the running state and summarise a bulk match."""
    stopped = bool(getattr(page, "_fup_match_cancel", False))
    page._fup_match_running = False
    page._fup_match_cancel = False
    _fup_set_match_buttons(page, False)
    _fup_mark_dirty(ctx, page)
    _fup_schedule_status_refresh(ctx, page, delay_ms=0)
    if mode == "row":
        return
    if mode == "pair":
        summary = f"Paired {matched} of {total} file(s) by name."
        if failed:
            summary += (
                f" {failed} file(s) had no To file name match — see the log."
            )
    else:
        summary = f"Checked key overlap for {matched} of {total} file(s)."
        if skipped:
            summary += f" {skipped} file(s) have no matched To file."
        if failed:
            summary += f" {failed} row(s) need attention — see the log."
    _fup_log(ctx, page, summary)
    ctx.statusBar().showMessage(summary, 8000)
    if matched == 0 and total and not stopped:
        if mode == "pair":
            message = (
                "No From file name matches a To file name.\n\n"
                "Names pair when one is the other plus a suffix at a "
                "separator (for example cells and cells_Mask), in either "
                "direction. Choose the To file for each row in the Match "
                "table, or rename the files so the matching names share a "
                "prefix."
            )
            _fup_log(ctx, page, "No automatic match found.")
            QMessageBox.information(ctx.host, "Match", message)
        else:
            QMessageBox.information(
                ctx.host, "Check key overlap",
                "No matched pair could be checked. Run Match first, then "
                "check the key overlap.",
            )


def _fup_key_values(ctx, task_id, parquet_path, key):
    """Identifier column values for matching, in their stored dtype.

    Prefers the pipeline view (renames, virtual columns), then falls back
    to the stored parquet column when the pipeline cannot expose it.
    """
    if not parquet_path or not key:
        return None
    try:
        values = _data_columns._column_data(ctx, task_id, parquet_path, [key], numeric=False)
        if values.get(key) is not None:
            return values[key]
    except Exception as exc:  # noqa: BLE001
        _debug_log(
            f"feature up: column_data failed for {key!r} in {parquet_path}: {exc!r}"
        )
    try:
        import pandas as pd

        frame = pd.read_parquet(parquet_path, columns=[key])
        return frame[key].to_numpy()
    except Exception as exc:  # noqa: BLE001
        _debug_log(
            f"feature up: key {key!r} unreadable in {parquet_path}: {exc!r}"
        )
    return None


def _fup_saved_match_stats(params, from_path, to_path):
    """The saved key statistics of one pairing, or None when out of date."""
    if not from_path or not to_path:
        return None
    entry = (params.get("match_stats") or {}).get(str(from_path))
    if not isinstance(entry, dict):
        return None
    if str(entry.get("to")) != str(to_path):
        return None
    if entry.get("key_from") != params.get("key_from"):
        return None
    if entry.get("key_to") != params.get("key_to"):
        return None
    return entry


def _fup_stat_item(text, bad=False, tooltip=None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    if bad:
        item.setForeground(QColor("#c0392b"))
    if tooltip:
        item.setToolTip(tooltip)
    return item


def _fup_fill_match_stats(ctx, page, row, from_path, to_path) -> None:
    """Show one row's saved statistics — no file is read here.

    The counts are computed by the background matcher and stored in the
    module parameters, so reopening a project shows the same table without
    touching the source files.
    """
    table = getattr(page, "_fup_match_table", None)
    if table is None:
        return
    if not from_path or not to_path:
        for col in _MATCH_STAT_COLS:
            table.setItem(row, col, _fup_stat_item(""))
        return
    entry = _fup_saved_match_stats(page._fup_params, from_path, to_path)
    if entry is None or entry.get("error") or entry.get("from_keys") is None:
        reason = (entry or {}).get("error") or (
            "Click Match, or pick the To file again, to read the key columns "
            "and fill these counts."
        )
        for col in _MATCH_STAT_COLS:
            table.setItem(row, col, _fup_stat_item("—", tooltip=reason))
        return
    values = (
        (3, entry.get("from_keys"), False),
        (4, entry.get("to_keys"), False),
        (5, entry.get("from_only"), int(entry.get("from_only") or 0) > 0),
        (6, entry.get("to_only"), int(entry.get("to_only") or 0) > 0),
    )
    for col, value, bad in values:
        table.setItem(
            row, col,
            _fup_stat_item("—" if value is None else str(value), bad=bad),
        )


def _fup_fill_status(ctx, page, row, from_path, to_path) -> None:
    """Put a placeholder in the status cell; the footer fills the value."""
    table = getattr(page, "_fup_match_table", None)
    if table is None:
        return
    item = table.item(row, _MATCH_STATUS_COL)
    if item is None:
        item = QTableWidgetItem()
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        table.setItem(row, _MATCH_STATUS_COL, item)
    item.setText("…")
    item.setForeground(QColor("#6b7785"))
    item.setToolTip("Checking the saved output…")


def _fup_rebuild_match_row(ctx, page, row) -> None:
    table = getattr(page, "_fup_match_table", None)
    if table is None:
        return
    from_files = page._fup_params.get("from_files") or []
    from_path = from_files[row] if row < len(from_files) else None
    combo = table.cellWidget(row, 1)
    to_path = combo.currentData() if combo is not None else None
    _fup_fill_match_stats(ctx, page, row, from_path, to_path)


class _ReorderTable(QTableWidget):
    """A table whose rows can be dragged into a new order.

    Qt's internal move only reorders model items; the editable name widgets
    live in ``setCellWidget`` and would not follow.  The drop is therefore
    turned into a callback that moves the underlying list and rebuilds the
    table.
    """

    def __init__(self, on_move=None, parent=None):
        super().__init__(parent)
        self._on_move = on_move

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt naming
        source = self.currentRow()
        target = self.rowAt(event.position().toPoint().y())
        if target < 0:
            target = self.rowCount() - 1
        position = self.dropIndicatorPosition()
        if position == (
            QAbstractItemView.DropIndicatorPosition.BelowItem
        ) or (
            # Dropping onto a row while dragging downwards means "after it";
            # otherwise "onto" is treated as "before the row".
            position == QAbstractItemView.DropIndicatorPosition.OnItem
            and 0 <= source < target
        ):
            target += 1
        event.accept()
        if source >= 0 and self._on_move is not None:
            self._on_move(source, target)


class _LazyMatchCombo(_NoWheelComboBox):
    """To-file picker that fills its list the first time it is opened.

    A match over hundreds of files builds a row per From file; filling every
    row's combo with the whole To list (hundreds of items each) was a large
    part of the freeze.  Only the current pairing is stored up front.
    """

    def __init__(self, options, current=None, parent=None):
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
            self.addItem(self._label_for(self._current) or str(self._current),
                         self._current)
            self.setCurrentIndex(0)
        else:
            self.addItem("", None)
            self.setCurrentIndex(0)
        self.blockSignals(False)

    def set_value(self, value) -> None:
        """Show `value` without a signal (the matcher sets rows itself)."""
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


def _fup_rebuild_matches(ctx, page) -> None:
    table = getattr(page, "_fup_match_table", None)
    if table is None:
        return
    params = page._fup_params
    from_files = params.get("from_files") or []
    to_files = params.get("to_files") or []
    unchecked = _fup_unchecked_paths(params)
    enabled = not page._fup_locked
    to_options = []
    for to_path in to_files:
        label = _data_naming._comp_file_name(ctx, to_path, page._fup_task_id)
        if not Path(str(to_path)).is_file():
            label += "  (missing)"
        to_options.append((label, to_path))
    table.blockSignals(True)
    table.setRowCount(0)
    table.setRowCount(len(from_files))
    for i, from_path in enumerate(from_files):
        check = QTableWidgetItem()
        check.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsUserCheckable
            | Qt.ItemFlag.ItemIsSelectable
        )
        check.setCheckState(
            Qt.CheckState.Unchecked if str(from_path) in unchecked
            else Qt.CheckState.Checked
        )
        check.setToolTip("Process this From file when Calculate runs.")
        table.setItem(i, _MATCH_CHECK_COL, check)

        from_missing = not Path(str(from_path)).is_file()
        text = _data_naming._comp_file_name(ctx, from_path, page._fup_task_id)
        if from_missing:
            text += "  (missing)"
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        if from_missing:
            item.setForeground(QColor("#c0392b"))
            item.setToolTip(
                "This file is no longer on disk — re-run the module that "
                "created it, or pick another From file."
            )
        table.setItem(i, _MATCH_FROM_COL, item)

        cur = (params.get("matches") or {}).get(from_path)
        combo = _LazyMatchCombo(to_options, cur)
        combo.setEnabled(enabled)

        def on_to(value, f=from_path, ri=i):
            matches = params.setdefault("matches", {})
            stats = params.setdefault("match_stats", {})
            if value:
                matches[f] = value
                # The old counts belong to the previous To file.
                stats.pop(f, None)
            else:
                matches.pop(f, None)
                stats.pop(f, None)
            _fup_fill_match_stats(ctx, page, ri, f, value)
            if value and not page._fup_locked:
                # Reading a large file's key column must not freeze the UI.
                _fup_start_match(ctx, page, single=(f, value), mode="row")
            _fup_schedule_status_refresh(ctx, page)
            _fup_mark_dirty(ctx, page)

        combo.currentIndexChanged.connect(
            lambda _=0, c=combo, cb=on_to: cb(c.currentData())
        )
        table.setCellWidget(i, _MATCH_TO_COL, combo)
        _fup_fill_match_stats(ctx, page, i, from_path, cur)
        _fup_fill_status(ctx, page, i, from_path, cur)
    table.blockSignals(False)
    _fup_update_check_header(ctx, page)
    # The status column is computed in the background, so hundreds of large
    # files open instantly and fill in row by row.
    _fup_schedule_status_refresh(ctx, page, delay_ms=0)


def _fup_validate(ctx, page):
    params = page._fup_params
    if not params.get("from_files"):
        return False, "Select at least one From file."
    if not params.get("to_files"):
        return False, "Select at least one To file."
    if not params.get("key_from") or not params.get("key_to"):
        return False, "Choose a key column for both From and To files."
    features = params.get("features") or []
    if not features:
        return False, "Select at least one channel to map."
    from_common = set(_fup_common_columns(ctx, page, "from_files"))
    to_common = set(_fup_common_columns(ctx, page, "to_files"))
    if params.get("key_from") not in from_common:
        return False, f"Key '{params['key_from']}' is not in every From file."
    if params.get("key_to") not in to_common:
        return False, f"Key '{params['key_to']}' is not in every To file."
    for feat in features:
        if feat.get("source") not in from_common:
            return False, f"Channel '{feat.get('source')}' is not in every From file."
    names = [(feat.get("name") or "").strip() for feat in features]
    if any(not n for n in names):
        return False, "Give every mapped channel a new column name."
    if len(names) != len(set(names)):
        return False, "New column names must be unique."
    existing = _fup_existing_columns(ctx, page)
    if any(n in existing for n in names):
        return False, "A new column name collides with an existing To-file column."
    return True, ""


def _fup_calculate(ctx, page) -> None:
    ok, message = _fup_validate(ctx, page)
    if not ok:
        QMessageBox.warning(ctx.host, "Calculate", message)
        return
    params = page._fup_params
    matches = params.get("matches") or {}
    from_files = params.get("from_files") or []
    unchecked = _fup_unchecked_paths(params)
    selected = [f for f in from_files if str(f) not in unchecked]
    if not selected:
        QMessageBox.information(
            ctx.host, "Calculate",
            "No From file is checked.\n\nTick the files to process in the "
            "Match table first.",
        )
        return
    unmatched = [f for f in selected if not matches.get(f)]
    if unmatched:
        names = ", ".join(_data_naming._comp_file_name(ctx, f, page._fup_task_id) for f in unmatched)
        reply = QMessageBox.question(
            ctx.host, "Calculate",
            f"{len(unmatched)} From file(s) have no matched To file and "
            f"will not be processed:\n{names}\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
    outputs = params.get("outputs") or {}
    to_targets = list(dict.fromkeys(
        matches[f] for f in selected if matches.get(f)
    ))
    if not to_targets:
        QMessageBox.information(
            ctx.host, "Calculate",
            "None of the checked From files has a matched To file.\n\n"
            "Run Match or pick a To file for the rows you want to process.",
        )
        return
    existing = [t for t in to_targets if isinstance(outputs.get(t), dict)]
    if existing:
        reply = QMessageBox.question(
            ctx.host, "Calculate",
            f"{len(existing)} file(s) already have results.\n"
            "Recalculate and overwrite them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

    status = getattr(page, "_fup_calc_status", None)
    if status is not None:
        status.setText("Calculating…")
    page._fup_running = True
    page._fup_cancel = False
    button = getattr(page, "_fup_calc_btn", None)
    if button is not None:
        button.setEnabled(False)

    # Snapshot: edits made while the worker runs apply to the next Calculate.
    snapshot = copy.deepcopy(params)
    targets = list(to_targets)
    names = {
        to_path: _data_naming._comp_file_name(
            ctx, to_path, page._fup_task_id
        )
        for to_path in targets
    }
    page._fup_pending_outputs = {}
    page._fup_run_settings = {
        key: copy.deepcopy(value)
        for key, value in snapshot.items()
        if key not in ("outputs", "log")
    }
    q = queue.Queue()
    page._fup_queue = q
    page._fup_thread = threading.Thread(
        target=_fup_run_bg,
        args=(ctx, page, q, snapshot, targets, names, len(unmatched)),
        daemon=True,
    )
    page._fup_thread.start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _fup_poll(ctx, page))
    timer.start()
    page._fup_calc_timer = timer
    _fup_log(ctx, page, f"Calculating {len(targets)} file(s)…")


def _fup_run_bg(ctx, page, q, params, targets, names, skipped) -> None:
    """Map the matched files off the UI thread."""
    done = 0
    failed = []
    try:
        for index, to_path in enumerate(targets):
            if getattr(page, "_fup_cancel", False):
                q.put(("log", "Calculation cancelled."))
                break
            name = names.get(to_path, str(to_path))
            q.put((
                "status",
                f"Calculating {index + 1}/{len(targets)} — {name}",
            ))
            try:
                rel, columns, kind, warnings = _fup_compute_file(
                    ctx, page, to_path, params
                )
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{name}: {exc}")
                q.put(("log", f"✗ {name}: {exc}"))
                continue
            for warning in warnings:
                q.put(("log", warning))
            q.put(("file", to_path, {
                "path": rel,
                "columns": columns,
                "kind": kind,
                "signature": _data_feature_outputs._feature_up_signature(
                    ctx, params, to_path, page._fup_task_id
                ),
            }))
            done += 1
            # The stored output name starts with the To file's hash; show the
            # name the user knows instead.
            out_name = f"{Path(name).stem}_mapped.parquet"
            q.put((
                "log",
                f"✓ {name} → {out_name} ({len(columns)} channel(s))",
            ))
    except Exception as exc:  # noqa: BLE001
        q.put(("error", str(exc)))
        return
    q.put(("done", done, failed, skipped))


def _fup_poll(ctx, page) -> None:
    """Apply background mapping results on the UI thread."""
    q = getattr(page, "_fup_queue", None)
    if q is None:
        return
    status = getattr(page, "_fup_calc_status", None)
    done = None
    failed = None
    skipped = 0
    error = None
    while True:
        try:
            msg = q.get_nowait()
        except queue.Empty:
            break
        kind = msg[0]
        if kind == "log":
            _fup_log(ctx, page, msg[1])
        elif kind == "status" and status is not None:
            status.setText(msg[1])
        elif kind == "file":
            page._fup_pending_outputs[msg[1]] = msg[2]
        elif kind == "done":
            done, failed, skipped = msg[1], msg[2], msg[3]
        elif kind == "error":
            error = msg[1]

    if done is None and error is None:
        return

    timer = getattr(page, "_fup_calc_timer", None)
    if timer is not None:
        timer.stop()
        page._fup_calc_timer = None
    page._fup_queue = None
    page._fup_running = False
    button = getattr(page, "_fup_calc_btn", None)
    if button is not None:
        button.setEnabled(True)

    if error is not None:
        if status is not None:
            status.setText("Calculation failed")
        _fup_log(ctx, page, f"✗ {error}")
        ctx.statusBar().showMessage("Map calculation failed")
        return

    params = page._fup_params
    outputs = params.get("outputs") or {}
    outputs.update(page._fup_pending_outputs or {})
    page._fup_pending_outputs = {}
    live_targets = set((params.get("matches") or {}).values())
    for to_path in list(outputs.keys()):
        if to_path not in live_targets:
            outputs.pop(to_path, None)
    params["outputs"] = outputs
    page._fup_task_def["output"] = {"saved": bool(outputs)}
    page._fup_task_def["params"] = params
    if ctx.project is not None:
        ctx.project.save()

    current_settings = {
        key: copy.deepcopy(value)
        for key, value in params.items()
        if key not in ("outputs", "log")
    }
    changed = current_settings != getattr(page, "_fup_run_settings", None)
    page._fup_snapshot = copy.deepcopy(params)
    page._fup_dirty = bool(changed)
    _fup_update_save_btn(ctx, page)
    _fup_rebuild_matches(ctx, page)

    summary = f"Calculated {done} file(s)."
    if skipped:
        summary += f" {skipped} skipped (no match)."
    if failed:
        summary += f" {len(failed)} failed — see the log."
    if changed:
        summary += " Settings changed during the run; Save to keep them."
    if status is not None:
        status.setText(summary)
    _fup_log(ctx, page, summary)
    ctx.statusBar().showMessage(summary)
    ctx._module_saved(page)


def _fup_compute_file(ctx, page, to_path, params=None):
    """Map features from the matched From file onto `to_path`.

    Returns ``(rel, columns, kind, warnings)``.
    """
    import numpy as np
    import pandas as pd

    params = params or page._fup_params
    from_path = _fup_matched_from(ctx, params, to_path)
    if not from_path:
        raise ValueError("no matched From file")
    key_from = params["key_from"]
    key_to = params["key_to"]
    features = params.get("features") or []
    sources = [f["source"] for f in features]
    names = [(f.get("name") or f["source"]).strip() for f in features]

    # Build the From lookup table (key -> feature values); the first row
    # wins when a key value repeats. Keys are read as stored (text keys
    # must not be coerced to NaN); feature values are numeric.
    from_keys = _fup_key_values(ctx, page._fup_task_id, from_path, key_from)
    if from_keys is None:
        raise ValueError(f"'{key_from}' is missing from the From file")
    fv = _data_columns._column_data(ctx, page._fup_task_id, from_path, sources)
    from_keys = pd.Series(from_keys).astype("object")
    tmp = [f"__fup_src_{j}" for j in range(len(sources))]
    lf = pd.DataFrame({
        "__fup_key": from_keys,
        **{tmp[j]: fv[s] for j, s in enumerate(sources)},
    })
    lf = lf[lf["__fup_key"].notna()]
    dup = int(len(lf) - lf.drop_duplicates(subset="__fup_key", keep="first").shape[0])
    warnings = []
    if dup:
        warnings.append(
            f"{_data_naming._comp_file_name(ctx, from_path, page._fup_task_id)}: "
            f"{dup} duplicate key value(s) — kept the first row."
        )
    lf = lf.drop_duplicates(subset="__fup_key", keep="first")

    tv = _fup_key_values(ctx, page._fup_task_id, to_path, key_to)
    if tv is None:
        raise ValueError(f"'{key_to}' is missing from the To file")
    merged = pd.DataFrame({"__fup_key": pd.Series(tv).astype("object")}).merge(
        lf, on="__fup_key", how="left"
    )
    row_vals = {}
    for j, name in enumerate(names):
        row_vals[name] = pd.to_numeric(
            merged[tmp[j]], errors="coerce"
        ).to_numpy(dtype="float64")

    # The To file may be sampled upstream. The mapped file stays row-aligned
    # to the whole file (downstream readers expect that), so the sampled
    # rows are scattered back and the rest stays empty — those rows are
    # never read below the Subsample module.
    n_full = _data_columns._data_row_count(ctx, to_path)
    index = _data_sampling._subsample_row_index(ctx, page._fup_task_id, to_path)
    if index is not None and row_vals:
        for name in list(row_vals):
            values = row_vals[name]
            if len(values) == len(index):
                full = np.full(n_full, np.nan, dtype="float64")
                full[index] = values[: len(index)]
                row_vals[name] = full

    ent = _data_image_index._ensure_image_index(ctx, to_path)
    is_image = ent is not None and ent.get("manifest") is not None
    stem = Path(str(to_path)).stem
    rel = _data_files._module_rel(ctx, page._fup_task_id, f"{stem}_mapped.parquet")
    path = ctx.project.path / rel
    path.parent.mkdir(parents=True, exist_ok=True)

    if is_image:
        man = ent["manifest"]
        xmin = int(round(float(man["xmin"])))
        ymin = int(round(float(man["ymin"])))
        width = int(round(float(man["xmax"]) - float(man["xmin"]))) + 1
        height = int(round(float(man["ymax"]) - float(man["ymin"]))) + 1
        src = pd.read_parquet(to_path, columns=["x", "y"])
        xi = np.rint(src["x"].to_numpy(dtype="float64") - xmin).astype(np.int64)
        yi = np.rint(src["y"].to_numpy(dtype="float64") - ymin).astype(np.int64)
        ok = (xi >= 0) & (xi < width) & (yi >= 0) & (yi < height)
        flat = yi[ok] * width + xi[ok]
        xx = np.tile(np.arange(width, dtype=np.int32), height) + xmin
        yy = np.repeat(np.arange(height, dtype=np.int32), width) + ymin
        data = {"x": xx, "y": yy}
        for name in names:
            grid = np.full(height * width, np.nan, dtype="float64")
            grid[flat] = row_vals[name][ok]
            data[name] = grid
        pd.DataFrame(data).to_parquet(path, index=False)
        _build_image_index_files(str(path))
        kind = "image"
    else:
        pd.DataFrame(row_vals).to_parquet(path, index=False)
        kind = "table"
    return rel, names, kind, warnings


def _fup_mark_dirty(ctx, page) -> None:
    page._fup_dirty = True
    _fup_update_save_btn(ctx, page)
    ctx._module_set_state(page, MODULE_STATE_MODIFIED)


def _fup_update_save_btn(ctx, page) -> None:
    btn = getattr(page, "_fup_save_btn", None)
    if btn is not None:
        btn.setEnabled(page._fup_dirty and not page._fup_locked)


def _fup_save_now(ctx, page) -> None:
    params = page._fup_params
    page._fup_task_def["params"] = params
    if ctx.project is not None:
        ctx.project.save()
    page._fup_snapshot = copy.deepcopy(params)
    page._fup_dirty = False
    _fup_update_save_btn(ctx, page)
    _fup_log(ctx, page, "Settings saved")
    ctx.statusBar().showMessage("Map settings saved")
    ctx._module_saved(page)


def _fup_close(ctx, page) -> None:
    if getattr(page, "_fup_running", False):
        reply = QMessageBox.question(
            ctx.host, "Close Map",
            "A calculation is still running.\nStop it and close the module?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        page._fup_cancel = True
        _fup_log(ctx, page, "Stopping after the current file…")
        return
    if getattr(page, "_fup_match_running", False):
        reply = QMessageBox.question(
            ctx.host, "Close Map",
            "File matching is still running.\nStop it and close the module?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        page._fup_match_cancel = True
        _fup_log(ctx, page, "Stopping after the current file…")
        return
    if getattr(page, "_fup_dirty", False):
        reply = QMessageBox.question(
            ctx.host, "Close Map",
            "There are unsaved changes.\nClose without saving? "
            "Unsaved changes will be lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        log_lines = list(getattr(page, "_fup_log_lines", []) or [])
        page._fup_task_def["params"] = page._fup_snapshot
        page._fup_task_def["params"]["log"] = log_lines
    ctx._close_module_page(page)
