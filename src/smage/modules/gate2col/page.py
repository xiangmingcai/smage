"""Gate2Col module: turn gates into 0/1 columns."""
from __future__ import annotations

from PySide6.QtCore import (
    QTimer,
    Qt,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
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
from smage.core.gates import (
    _compute_gate_filter_mask,
    _gate_chain,
    _gate_needed_columns,
)
from smage.data.image_index import _build_image_index_files
from smage.widgets.controls import _NoWheelComboBox
from smage.widgets.resources import _lock_pixmap
import copy
import queue
import threading
from smage.data import columns as _data_columns
from smage.data import feature_outputs as _data_feature_outputs
from smage.data import files as _data_files
from smage.data import gate_refs as _data_gate_refs
from smage.data import image_index as _data_image_index
from smage.data import naming as _data_naming
from smage.data import sampling as _data_sampling
from smage.data import stores as _data_stores
from smage.widgets import panels as _widgets_panels
from smage.widgets import picker as _widgets_picker


def _build_gate2col_page(ctx, name: str, task_def: dict, locked: bool) -> QWidget:
    """Build the Gate2Col page: files (1) | gates table (2) | log."""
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
    close_btn.clicked.connect(lambda _=False: _g2c_close(ctx, page))
    tl.addWidget(save_btn)
    tl.addWidget(close_btn)
    layout.addWidget(bar)

    params = task_def.setdefault("params", {})
    params.setdefault("files", [])
    params.setdefault("rules", [])
    params.setdefault("outputs", {})
    params.setdefault("log", [])
    page._g2c_task_def = task_def
    page._g2c_task_id = task_def.get("id")
    page._g2c_params = params
    page._g2c_locked = locked
    page._g2c_save_btn = save_btn
    page._g2c_dirty = False
    page._g2c_snapshot = copy.deepcopy(params)
    page._g2c_log_lines = list(params.get("log") or [])
    page._g2c_running = False
    page._g2c_cancel = False
    save_btn.clicked.connect(lambda _=False: _g2c_save_now(ctx, page))

    content = QWidget()
    content.setStyleSheet("background: #f5f8fb;")
    row = QVBoxLayout(content)
    row.setContentsMargins(12, 12, 12, 12)
    row.setSpacing(10)

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.addWidget(_g2c_files_panel(ctx, page))
    splitter.addWidget(_g2c_rules_panel(ctx, page))
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 2)
    splitter.setSizes([300, 620])
    row.addWidget(splitter, 1)

    row.addWidget(_g2c_log_panel(ctx, page))
    layout.addWidget(content, 1)

    _g2c_refresh_files(ctx, page)
    healed = _g2c_heal_rules(ctx, page)
    if healed:
        page._g2c_dirty = True
        _g2c_log(
            ctx, page,
            f"Re-attached {healed} gate rule(s) to the current Gating module.",
        )
    _g2c_update_save_btn(ctx, page)
    return page


def _g2c_log_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Log</b>"))
    log = QPlainTextEdit()
    log.setReadOnly(True)
    log.setPlaceholderText("Conversion output appears here…")
    log.setStyleSheet(
        "background: #1e1e1e; color: #d4d4d4; "
        "font-family: Consolas, monospace; font-size: 9pt;"
    )
    log.setFixedHeight(120)
    for line in getattr(page, "_g2c_log_lines", []):
        log.appendPlainText(line)
    lay.addWidget(log)
    page._g2c_log = log
    return panel


def _g2c_log(ctx, page, text) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    lines = getattr(page, "_g2c_log_lines", None)
    if lines is None:
        lines = []
        page._g2c_log_lines = lines
    for line in str(text).splitlines():
        if line.strip():
            lines.append(f"[{ts}] {line}")
    if len(lines) > _FEATURE_LOG_LIMIT:
        del lines[:-_FEATURE_LOG_LIMIT]
    if getattr(page, "_g2c_params", None) is not None:
        page._g2c_params["log"] = list(lines)
    box = getattr(page, "_g2c_log", None)
    if box is not None:
        for line in str(text).splitlines():
            if line.strip():
                box.appendPlainText(f"[{ts}] {line}")


def _g2c_gate_options(ctx, page):
    """Enumerate every gate of every upstream Gating module."""
    opts = []
    gating_tasks = [
        t for t in _data_files._task_chain(ctx, page._g2c_task_id)
        if t.get("id") != page._g2c_task_id
        and t.get("type") in ("gating", "region")
    ]
    multi = len(gating_tasks) > 1
    for task in gating_tasks:
        gates = _data_stores._gating_gates_for(ctx, task)
        by_id = {g["id"]: g for g in gates}
        for gate in gates:
            chain = _gate_chain(gates, gate["id"])
            needed = set()
            for g in chain:
                needed |= _gate_needed_columns(g, by_id)
            # Show at most three levels: grandparent -> parent -> this gate.
            label = " -> ".join(g.get("name", g["id"]) for g in chain[-3:])
            if multi:
                label += f" ({task.get('name', '')})"
            opts.append({
                "gate_task": task["id"],
                "task_name": task.get("name", ""),
                "gate_id": gate["id"],
                "gates": gates,
                "name": gate.get("name", gate["id"]),
                "label": label,
                "needed": needed,
            })
    return opts


def _g2c_gate_mask(ctx, gate_task_id, gates, gate_id, parquet_path):
    """Row-aligned int8 0/1 mask of a gate and its ancestors, or None."""
    import numpy as np

    by_id = {g["id"]: g for g in gates}
    needed = set()
    for g in _gate_chain(gates, gate_id):
        needed |= _gate_needed_columns(g, by_id)
    if not needed:
        return None
    values = _data_columns._column_data(ctx, gate_task_id, parquet_path, list(needed))
    if not values:
        return None
    try:
        mask = _compute_gate_filter_mask(
            gates, gate_id, parquet_path, {},
            existing=set(values), extra=values,
        )
    except Exception:  # noqa: BLE001
        return None
    if mask is None:
        return None
    return mask.astype("int8")


def _g2c_files_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Data files</b>"))
    select_btn = QPushButton("Select files…")
    select_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    select_btn.setEnabled(not page._g2c_locked)
    lay.addWidget(select_btn)

    count = QLabel("")
    count.setStyleSheet("color: #6b7785;")
    lay.addWidget(count)

    table = QTableWidget()
    table.setColumnCount(2)
    table.setHorizontalHeaderLabels(["File", "Status"])
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(26)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    table.setStyleSheet("QTableWidget { background: #ffffff; border: none; }")
    lay.addWidget(table, 1)
    page._g2c_files_table = table
    page._g2c_count_label = count
    select_btn.clicked.connect(lambda _=False: _g2c_select_files(ctx, page))
    return panel


def _g2c_select_files(ctx, page) -> None:
    records = _data_files._available_files(ctx, page._g2c_task_id)
    names = [rec.get("name", "") for rec in records]
    by_name = {rec.get("name", ""): rec.get("parquet") for rec in records}
    current = [_data_naming._comp_file_name(ctx, p, page._g2c_task_id) for p in page._g2c_params.get("files") or []]
    chosen = _widgets_picker._pick_items_dialog(ctx,
        "Select data files", names, current, "Filter files..."
    )
    if chosen is None:
        return
    # Reject a file that lacks the columns needed by an already-selected gate.
    rules = page._g2c_params.get("rules") or []
    selected_opts = [
        o for o in _g2c_gate_options(ctx, page)
        if any(r.get("gate_task") == o["gate_task"] and r.get("gate_id") == o["gate_id"]
               for r in rules)
    ]
    rejected = []
    accepted = []
    for name in chosen:
        path = by_name.get(name)
        if path is None:
            continue
        cols = set(_data_columns._columns_for(ctx, path, page._g2c_task_id))
        missing = [
            o["label"] for o in selected_opts if not (o["needed"] <= cols)
        ]
        if missing:
            rejected.append(f"{name} (missing {', '.join(missing)})")
        else:
            accepted.append(path)
    if rejected:
        QMessageBox.warning(
            ctx.host, "Select files",
            "These files were not added because they lack the channels "
            "needed by the selected gates:\n" + "\n".join(rejected),
        )
    page._g2c_params["files"] = accepted
    _g2c_refresh_files(ctx, page)
    _g2c_mark_dirty(ctx, page)


def _g2c_file_status(ctx, page, parquet_path) -> str:
    params = page._g2c_params
    rec = (params.get("outputs") or {}).get(parquet_path)
    if not isinstance(rec, dict) or not rec.get("path"):
        return "Not converted"
    if ctx.project is None:
        return "Not converted"
    if not (ctx.project.path / rec["path"]).is_file():
        return "Not converted"
    if rec.get("signature") != _data_feature_outputs._gate2col_signature(ctx,
        params, parquet_path, page._g2c_task_id
    ):
        return "Not converted"
    return "Converted"


def _g2c_refresh_files(ctx, page) -> None:
    table = getattr(page, "_g2c_files_table", None)
    files = list(page._g2c_params.get("files") or [])
    if table is not None:
        table.blockSignals(True)
        table.setRowCount(len(files))
        for i, path in enumerate(files):
            missing = not Path(str(path)).is_file()
            label = _data_naming._comp_file_name(ctx, path, page._g2c_task_id)
            if missing:
                label += "  (missing)"
            item = QTableWidgetItem(label)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            if missing:
                item.setForeground(QColor("#c0392b"))
                item.setToolTip(
                    "This file is no longer on disk — re-run the module that "
                    "created it, or select files again."
                )
            table.setItem(i, 0, item)
            status = "File missing" if missing else _g2c_file_status(ctx, page, path)
            sitem = QTableWidgetItem(status)
            sitem.setFlags(Qt.ItemFlag.ItemIsEnabled)
            if missing:
                sitem.setForeground(QColor("#c0392b"))
            else:
                sitem.setForeground(
                    QColor("#1a7f37") if status == "Converted" else QColor("#9aa0a6")
                )
            table.setItem(i, 1, sitem)
        table.blockSignals(False)
    count = getattr(page, "_g2c_count_label", None)
    if count is not None:
        count.setText(f"{len(files)} file(s) selected")
    _g2c_rebuild_rules(ctx, page)


def _g2c_rules_panel(ctx, page) -> QWidget:
    panel = _widgets_panels._build_panel_frame(ctx)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(6)
    lay.addWidget(QLabel("<b>Convert table</b>"))

    table = QTableWidget()
    table.setColumnCount(2)
    table.setHorizontalHeaderLabels(["From gate", "New channel name"])
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.setStyleSheet("QTableWidget { background: #ffffff; border: none; }")
    lay.addWidget(table, 1)
    page._g2c_rules_table = table

    btns = QHBoxLayout()
    add_btn = QPushButton("Add")
    add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    add_btn.setEnabled(not page._g2c_locked)
    del_btn = QPushButton("Delete")
    del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    del_btn.setEnabled(not page._g2c_locked)
    btns.addWidget(add_btn)
    btns.addWidget(del_btn)
    btns.addStretch()
    lay.addLayout(btns)

    calc_btn = QPushButton("Convert")
    calc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    calc_btn.setEnabled(not page._g2c_locked)
    lay.addWidget(calc_btn)
    status = QLabel("")
    status.setStyleSheet("color: #6b7785;")
    status.setWordWrap(True)
    lay.addWidget(status)
    page._g2c_calc_btn = calc_btn
    page._g2c_calc_status = status

    add_btn.clicked.connect(lambda _=False: _g2c_add_rule(ctx, page))
    del_btn.clicked.connect(lambda _=False: _g2c_delete_rule(ctx, page))
    calc_btn.clicked.connect(lambda _=False: _g2c_calculate(ctx, page))
    return panel


def _g2c_add_rule(ctx, page) -> None:
    page._g2c_params["rules"].append({"gate_task": None, "gate_id": None, "name": ""})
    _g2c_refresh_rules(ctx, page)
    _g2c_mark_dirty(ctx, page)


def _g2c_delete_rule(ctx, page) -> None:
    table = page._g2c_rules_table
    row = table.currentRow()
    rules = page._g2c_params["rules"]
    if 0 <= row < len(rules):
        del rules[row]
        _g2c_refresh_rules(ctx, page)
        _g2c_mark_dirty(ctx, page)


def _g2c_existing_columns(ctx, page) -> set:
    cols = set()
    for path in page._g2c_params.get("files") or []:
        cols |= set(_data_columns._columns_for(ctx, path, page._g2c_task_id))
    return cols


def _g2c_duplicate_names(ctx, page) -> set:
    """Set of new-column names that are duplicated or clash with a file column."""
    existing = _g2c_existing_columns(ctx, page)
    dup = set()
    seen = set()
    for rule in page._g2c_params.get("rules") or []:
        name = (rule.get("name") or "").strip()
        if not name:
            continue
        if name in existing or name in seen:
            dup.add(name)
        seen.add(name)
    return dup


def _g2c_rebuild_rules(ctx, page) -> None:
    table = getattr(page, "_g2c_rules_table", None)
    if table is None:
        return
    params = page._g2c_params
    rules = params.get("rules") or []
    opts = _g2c_gate_options(ctx, page)
    enabled = not page._g2c_locked
    dup_names = _g2c_duplicate_names(ctx, page)

    table.blockSignals(True)
    table.setRowCount(0)
    table.setRowCount(len(rules))

    def mark():
        _g2c_mark_dirty(ctx, page)
        _g2c_refresh_statuses(ctx, page)

    def rebuild_soon():
        QTimer.singleShot(0, lambda: _g2c_rebuild_rules(ctx, page))

    for i, rule in enumerate(rules):
        combo = _NoWheelComboBox()
        combo.addItem("", None)
        for o in opts:
            combo.addItem(o["label"], f"{o['gate_task']}|{o['gate_id']}")
        cur = f"{rule.get('gate_task')}|{rule.get('gate_id')}"
        idx = combo.findData(cur)
        combo.setCurrentIndex(max(0, idx))
        combo.setEnabled(enabled)

        def on_gate(value, r=rule):
            if value:
                task, _, gid = str(value).partition("|")
                r["gate_task"], r["gate_id"] = task, gid
                opt = next((o for o in opts
                            if o["gate_task"] == task and o["gate_id"] == gid),
                           None)
                if opt is not None:
                    old = (r.get("name") or "").strip()
                    if not old or old == r.get("_default"):
                        r["name"] = opt["name"]
                    r["_default"] = opt["name"]
            else:
                r["gate_task"], r["gate_id"] = None, None
            rebuild_soon()
            mark()

        combo.currentIndexChanged.connect(
            lambda _=0, c=combo, cb=on_gate: cb(c.currentData())
        )
        table.setCellWidget(i, 0, combo)

        name_box = QWidget()
        nh = QHBoxLayout(name_box)
        nh.setContentsMargins(0, 0, 0, 0)
        nh.setSpacing(4)
        name_edit = QLineEdit(str(rule.get("name") or ""))
        name_edit.setEnabled(enabled)
        warn = QLabel("⚠")
        warn.setToolTip("Duplicate channel name")
        warn.setStyleSheet("color: #b58900; font-weight: bold;")

        def on_name(text, r=rule, warn_label=warn):
            r["name"] = text.strip()
            mark()
            warn_label.setVisible(
                (r.get("name") or "").strip() in _g2c_duplicate_names(ctx, page)
            )

        name_edit.textEdited.connect(lambda t, cb=on_name: cb(t))
        nh.addWidget(name_edit, 1)
        nh.addWidget(warn)
        table.setCellWidget(i, 1, name_box)
        warn.setVisible((rule.get("name") or "").strip() in dup_names)

    table.blockSignals(False)


def _g2c_heal_rules(ctx, page) -> int:
    """Re-attach rules to the module's own Gating chain.

    A copied rule can reference the source Gating task, and a rebuilt gate
    tree can replace gate ids.  Matching by gate name/id inside the current
    chain keeps the conversion on the module's own gates instead of silently
    reading another branch (or showing a missing rule).  Returns the number
    of rules that changed.
    """
    changed = 0
    for rule in page._g2c_params.get("rules") or []:
        old_task = rule.get("gate_task")
        old_gate = rule.get("gate_id")
        if not old_task or not old_gate:
            continue
        ref = {
            "task_id": old_task,
            "gate_id": old_gate,
            "name": str(rule.get("_default") or ""),
        }
        healed = _data_gate_refs.heal_gate_ref(
            ctx, page._g2c_task_id, ref
        )
        if healed is None:
            rule["gate_task"] = None
            rule["gate_id"] = None
            changed += 1
            continue
        if (
            healed["task_id"] != old_task
            or healed["gate_id"] != old_gate
        ):
            rule["gate_task"] = healed["task_id"]
            rule["gate_id"] = healed["gate_id"]
            changed += 1
    return changed


def _g2c_refresh_rules(ctx, page) -> None:
    _g2c_rebuild_rules(ctx, page)


def _g2c_refresh_statuses(ctx, page) -> None:
    table = getattr(page, "_g2c_files_table", None)
    if table is None:
        return
    files = list(page._g2c_params.get("files") or [])
    for i, path in enumerate(files):
        if i >= table.rowCount():
            break
        status = _g2c_file_status(ctx, page, path)
        item = table.item(i, 1)
        if item is None:
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            table.setItem(i, 1, item)
        item.setText(status)
        item.setForeground(
            QColor("#1a7f37") if status == "Converted" else QColor("#9aa0a6")
        )


def _g2c_mark_dirty(ctx, page) -> None:
    page._g2c_dirty = True
    _g2c_update_save_btn(ctx, page)
    ctx._module_set_state(page, MODULE_STATE_MODIFIED)


def _g2c_update_save_btn(ctx, page) -> None:
    btn = getattr(page, "_g2c_save_btn", None)
    if btn is not None:
        btn.setEnabled(page._g2c_dirty and not page._g2c_locked)


def _g2c_save_now(ctx, page) -> None:
    params = page._g2c_params
    page._g2c_task_def["params"] = params
    if ctx.project is not None:
        ctx.project.save()
    page._g2c_snapshot = copy.deepcopy(params)
    page._g2c_dirty = False
    _g2c_update_save_btn(ctx, page)
    _g2c_log(ctx, page, "Settings saved")
    ctx.statusBar().showMessage("Gate2Col settings saved")
    ctx._module_saved(page)


def _g2c_validate(ctx, page):
    params = page._g2c_params
    if not params.get("files"):
        return False, "Select at least one data file."
    rules = params.get("rules") or []
    if not rules:
        return False, "Add at least one gate to convert."
    existing = _g2c_existing_columns(ctx, page)
    names = []
    for i, rule in enumerate(rules):
        if not rule.get("gate_task") or not rule.get("gate_id"):
            return False, f"Row {i + 1}: choose a gate."
        name = (rule.get("name") or "").strip()
        if not name:
            return False, f"Row {i + 1}: give the new channel a name."
        names.append(name)
    if len(names) != len(set(names)):
        return False, "New channel names must be unique."
    if any(name in existing for name in names):
        return False, "A new channel name collides with an existing channel."
    return True, ""


def _g2c_calculate(ctx, page) -> None:
    ok, message = _g2c_validate(ctx, page)
    if not ok:
        QMessageBox.warning(ctx.host, "Convert", message)
        return
    params = page._g2c_params
    outputs = params.get("outputs") or {}
    selected = params.get("files") or []
    existing = [p for p in selected if isinstance(outputs.get(p), dict)]
    if existing:
        reply = QMessageBox.question(
            ctx.host, "Convert",
            f"{len(existing)} file(s) already have results.\n"
            "Recompute and overwrite them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

    status = getattr(page, "_g2c_calc_status", None)
    if status is not None:
        status.setText("Converting…")
    page._g2c_running = True
    page._g2c_cancel = False
    button = getattr(page, "_g2c_calc_btn", None)
    if button is not None:
        button.setEnabled(False)

    # Snapshot: edits made while the worker runs apply to the next Convert.
    snapshot = copy.deepcopy(params)
    selected = list(snapshot.get("files") or [])
    names = {
        path: _data_naming._comp_file_name(
            ctx, path, page._g2c_task_id
        )
        for path in selected
    }
    page._g2c_pending_outputs = {}
    page._g2c_pending_drops = set()
    page._g2c_run_settings = {
        key: copy.deepcopy(value)
        for key, value in snapshot.items()
        if key not in ("outputs", "log")
    }
    q = queue.Queue()
    page._g2c_queue = q
    page._g2c_thread = threading.Thread(
        target=_g2c_run_bg,
        args=(ctx, page, q, snapshot, selected, names),
        daemon=True,
    )
    page._g2c_thread.start()
    timer = QTimer(ctx.host)
    timer.setInterval(100)
    timer.timeout.connect(lambda: _g2c_poll(ctx, page))
    timer.start()
    page._g2c_calc_timer = timer
    _g2c_log(ctx, page, f"Converting {len(selected)} file(s)…")


def _g2c_run_bg(ctx, page, q, params, selected, names) -> None:
    """Convert the selected files off the UI thread."""
    done = 0
    failed = []
    try:
        for index, path in enumerate(selected):
            if getattr(page, "_g2c_cancel", False):
                q.put(("log", "Conversion cancelled."))
                break
            name = names.get(path, str(path))
            q.put((
                "status",
                f"Converting {index + 1}/{len(selected)} — {name}",
            ))
            if not Path(str(path)).is_file():
                q.put(("drop", path))
                failed.append(f"{name}: file not found")
                q.put(("log", f"✗ {name}: file not found — skipped"))
                continue
            try:
                rel, columns, kind = _g2c_compute_file(
                    ctx, page, path, params
                )
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{name}: {exc}")
                q.put(("log", f"✗ {name}: {exc}"))
                continue
            q.put(("file", path, {
                "path": rel,
                "columns": columns,
                "kind": kind,
                "signature": _data_feature_outputs._gate2col_signature(
                    ctx, params, path, page._g2c_task_id
                ),
            }))
            done += 1
            q.put((
                "log",
                f"✓ {name} → {Path(rel).name} ({len(columns)} column(s))",
            ))
    except Exception as exc:  # noqa: BLE001
        q.put(("error", str(exc)))
        return
    q.put(("done", done, failed))


def _g2c_poll(ctx, page) -> None:
    """Apply background conversion results on the UI thread."""
    q = getattr(page, "_g2c_queue", None)
    if q is None:
        return
    status = getattr(page, "_g2c_calc_status", None)
    done = None
    failed = None
    error = None
    while True:
        try:
            msg = q.get_nowait()
        except queue.Empty:
            break
        kind = msg[0]
        if kind == "log":
            _g2c_log(ctx, page, msg[1])
        elif kind == "status" and status is not None:
            status.setText(msg[1])
        elif kind == "file":
            page._g2c_pending_outputs[msg[1]] = msg[2]
        elif kind == "drop":
            page._g2c_pending_outputs.pop(msg[1], None)
            page._g2c_pending_drops.add(msg[1])
        elif kind == "done":
            done, failed = msg[1], msg[2]
        elif kind == "error":
            error = msg[1]

    if done is None and error is None:
        return

    timer = getattr(page, "_g2c_calc_timer", None)
    if timer is not None:
        timer.stop()
        page._g2c_calc_timer = None
    page._g2c_queue = None
    page._g2c_running = False
    button = getattr(page, "_g2c_calc_btn", None)
    if button is not None:
        button.setEnabled(True)

    if error is not None:
        if status is not None:
            status.setText("Conversion failed")
        _g2c_log(ctx, page, f"✗ {error}")
        ctx.statusBar().showMessage("Gate2Col conversion failed")
        return

    params = page._g2c_params
    outputs = params.get("outputs") or {}
    for path in getattr(page, "_g2c_pending_drops", ()):
        outputs.pop(path, None)
    for path, record in (page._g2c_pending_outputs or {}).items():
        outputs[path] = record
    page._g2c_pending_outputs = {}
    page._g2c_pending_drops = set()
    selected_now = set(params.get("files") or [])
    for path in list(outputs.keys()):
        if path not in selected_now:
            outputs.pop(path, None)
    params["outputs"] = outputs
    page._g2c_task_def["output"] = {"saved": bool(outputs)}
    page._g2c_task_def["params"] = params
    if ctx.project is not None:
        ctx.project.save()

    current_settings = {
        key: copy.deepcopy(value)
        for key, value in params.items()
        if key not in ("outputs", "log")
    }
    changed = current_settings != getattr(page, "_g2c_run_settings", None)
    page._g2c_snapshot = copy.deepcopy(params)
    page._g2c_dirty = bool(changed)
    _g2c_update_save_btn(ctx, page)
    _g2c_refresh_files(ctx, page)

    summary = f"Converted {done} file(s)."
    if failed:
        summary += f" {len(failed)} failed — see the log."
    if changed:
        summary += " Settings changed during the run; Save to keep them."
    if status is not None:
        status.setText(summary)
    _g2c_log(ctx, page, summary)
    ctx.statusBar().showMessage(summary)
    ctx._module_saved(page)


def _g2c_row_count(ctx, parquet_path) -> int:
    return _data_columns._data_row_count(ctx, parquet_path)


def _g2c_compute_file(ctx, page, parquet_path, params=None):
    """Convert every rule into a 0/1 column and save them; return (rel, columns, kind)."""
    import numpy as np
    import pandas as pd

    params = params or page._g2c_params
    rules = params.get("rules") or []
    opts = _g2c_gate_options(ctx, page)
    by_key = {(o["gate_task"], o["gate_id"]): o for o in opts}

    # A gate is evaluated row by row, so restricting the work to the rows a
    # Subsample module keeps gives the same values. The output file stays
    # row-aligned to the whole source; rows hidden by sampling hold 0 and
    # are never read below the Subsample module.
    n_full = _data_columns._data_row_count(ctx, parquet_path)
    index = _data_sampling._subsample_row_index(ctx, page._g2c_task_id, parquet_path)
    cols = []
    for rule in rules:
        opt = by_key.get((rule.get("gate_task"), rule.get("gate_id")))
        if opt is None:
            raise ValueError(f"gate not found for '{rule.get('name')}'")
        gating_task = ctx._find_task_by_id(opt["gate_task"])
        gates = (
            _data_stores._gating_gates_for(ctx, gating_task, parquet_path)
            if gating_task is not None else opt["gates"]
        )
        mask = _g2c_gate_mask(ctx,
            opt["gate_task"], gates, opt["gate_id"], parquet_path
        )
        if mask is None:
            mask = np.zeros(n_full, dtype="int8")
        if index is not None:
            full = np.zeros(n_full, dtype="int8")
            if len(mask) == n_full:
                full[index] = mask[index]
            elif len(mask) == len(index):
                full[index] = mask
            mask = full
        cols.append((rule["name"], mask))

    ent = _data_image_index._ensure_image_index(ctx, parquet_path)
    is_image = ent is not None and ent.get("manifest") is not None
    stem = Path(str(parquet_path)).stem
    rel = _data_files._module_rel(ctx, page._g2c_task_id, f"{stem}_gates.parquet")
    path = ctx.project.path / rel
    path.parent.mkdir(parents=True, exist_ok=True)

    if is_image:
        man = ent["manifest"]
        xmin = int(round(float(man["xmin"])))
        ymin = int(round(float(man["ymin"])))
        width = int(round(float(man["xmax"]) - float(man["xmin"]))) + 1
        height = int(round(float(man["ymax"]) - float(man["ymin"]))) + 1
        src = pd.read_parquet(parquet_path, columns=["x", "y"])
        xi = np.rint(src["x"].to_numpy(dtype="float64") - xmin).astype(np.int64)
        yi = np.rint(src["y"].to_numpy(dtype="float64") - ymin).astype(np.int64)
        ok = (xi >= 0) & (xi < width) & (yi >= 0) & (yi < height)
        flat = yi[ok] * width + xi[ok]
        xx = np.tile(np.arange(width, dtype=np.int32), height) + xmin
        yy = np.repeat(np.arange(height, dtype=np.int32), width) + ymin
        data = {"x": xx, "y": yy}
        for name, mask in cols:
            grid = np.zeros(height * width, dtype=np.int8)
            grid[flat] = mask[ok]
            data[name] = grid
        pd.DataFrame(data).to_parquet(path, index=False)
        _build_image_index_files(str(path))
        kind = "image"
    else:
        pd.DataFrame(
            {name: np.asarray(mask, dtype=np.int8) for name, mask in cols}
        ).to_parquet(path, index=False)
        kind = "table"
    return rel, [name for name, _ in cols], kind


def _g2c_close(ctx, page) -> None:
    if getattr(page, "_g2c_running", False):
        reply = QMessageBox.question(
            ctx.host, "Close Gate2Col",
            "A conversion is still running.\nStop it and close the module?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        page._g2c_cancel = True
        _g2c_log(ctx, page, "Stopping after the current file…")
        return
    if getattr(page, "_g2c_dirty", False):
        reply = QMessageBox.question(
            ctx.host, "Close Gate2Col",
            "There are unsaved changes.\nClose without saving? "
            "Unsaved changes will be lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        log_lines = list(getattr(page, "_g2c_log_lines", []) or [])
        page._g2c_task_def["params"] = page._g2c_snapshot
        page._g2c_task_def["params"]["log"] = log_lines
    ctx._close_module_page(page)
