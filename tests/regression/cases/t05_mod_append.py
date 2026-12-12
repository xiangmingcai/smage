"""L4: Append — add columns from an external CSV to internal table files."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PySide6.QtWidgets import QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402

from smage.data import columns as data_columns  # noqa: E402
from smage.data import external_csv  # noqa: E402
from smage.modules.append import page as append_page  # noqa: E402


def _csv(header, rows) -> str:
    lines = [",".join(header)]
    lines.extend(",".join(str(value) for value in row) for row in rows)
    return "\n".join(lines) + "\n"


def _frame() -> pd.DataFrame:
    return pd.DataFrame({
        "mask": np.arange(1, 9, dtype="int64"),
        "FL1-A": np.arange(1, 9, dtype="float32"),
    })


def _case(case_id, internal_frames, csv_texts, columns,
          key_internal="mask", key_external="mask", auto_match=True):
    project = harness.new_project(case_id, rows=8)
    processed = project.workflow["tasks"][0]["params"]["processed"]
    column_index = project.load_columns()
    internal_paths = {}
    for name, frame in internal_frames.items():
        path = project.data_dir / f"{name}.parquet"
        frame.to_parquet(path, index=False)
        column_index[path.name] = list(frame.columns)
        processed.append({
            "name": f"{name}.fcs",
            "source": f"C:/data/{name}.fcs",
            "parquet": str(path),
            "rows": int(len(frame)),
        })
        internal_paths[name] = str(path)
    project.save_columns(column_index)

    external_paths = {}
    external_dir = project.path.parent / f"{case_id}_external"
    external_dir.mkdir(parents=True, exist_ok=True)
    for name, text in csv_texts.items():
        path = external_dir / f"{name}.csv"
        path.write_text(text, encoding="utf-8")
        external_paths[name] = str(path.resolve())

    matches = {}
    if auto_match:
        for name, path in internal_paths.items():
            if name in external_paths:
                matches[path] = external_paths[name]
    first_header = external_csv._header(
        next(iter(external_paths.values()))
    )[0]

    params = {
        "internal_files": list(internal_paths.values()),
        "external_files": list(external_paths.values()),
        "key_internal": key_internal,
        "key_external": key_external,
        "matches": matches,
        "columns": columns,
        "external_columns": first_header,
    }
    task = harness.task_def(
        "append", task_id="app-1", name="Append", params=params,
        children=[harness.task_def("subset", task_id="after-1", name="Subset")],
    )
    project.workflow["tasks"][0]["children"].append(task)
    project.save()

    window = harness.new_window()
    project = harness.open_project(window, project)
    window._open_module("app-1", "append", "Append")
    harness.pump(350)
    return window, project, window.tabs.currentWidget(), internal_paths, external_paths


def _close(window) -> None:
    harness.close_window(window)


def _wait_run(page) -> None:
    harness.wait_for(
        lambda: not getattr(page, "_app_running", False),
        timeout=60,
        message="Append to finish",
    )


def _wait_match(page) -> None:
    harness.wait_for(
        lambda: not getattr(page, "_app_match_running", False),
        timeout=60,
        message="Append matching to finish",
    )


def _start(window, page) -> None:
    with harness.patch_dialogs(
        append_page, question=QMessageBox.StandardButton.Yes
    ):
        append_page._app_start(window._ctx, page)


@harness.case("mod.append.build", "L4", "append", tags=("fast",))
def page_shows_saved_state() -> None:
    window, _project, page, internal, external = _case(
        "append_build",
        {"cells": _frame()},
        {"cells": _csv(["mask", "area"], [(i, i * 10) for i in range(1, 9)])},
        [{"source": "area", "name": "area"}],
    )
    try:
        harness.eq(page._app_internal_box.count(), 1)
        harness.eq(page._app_external_box.count(), 1)
        harness.check(page._app_key_internal.findData("mask") >= 0,
                      "internal key combo misses 'mask'")
        harness.check(page._app_key_external.findData("mask") >= 0,
                      "external key combo misses 'mask'")
        harness.eq(page._app_columns_table.rowCount(), 1)
        combo = page._app_columns_table.cellWidget(0, 0)
        harness.check(combo is not None and combo.findData("area") >= 0)

        # A name that already exists on the internal file is flagged.
        page._app_params["columns"].append(
            {"source": "area", "name": "FL1-A"}
        )
        duplicate = append_page._app_duplicate_names(window._ctx, page)
        harness.check("FL1-A" in duplicate, f"duplicates: {duplicate}")
    finally:
        _close(window)


@harness.case("mod.append.update_header", "L4", "append", tags=("fast",))
def update_reads_the_first_header() -> None:
    window, _project, page, _internal, external = _case(
        "append_header",
        {"cells": _frame()},
        {
            "cells": _csv(
                ["mask", "area", "ratio"],
                [(i, i * 10, i) for i in range(1, 9)],
            )
        },
        [{"source": "area", "name": "area"}],
    )
    try:
        ctx = window._ctx
        page._app_params["external_columns"] = []
        append_page._app_refresh_key_combos(ctx, page)
        # Adding a file must not read anything: a file picked by mistake
        # would otherwise replace the configured columns.
        extra = Path(external["cells"]).parent / "extra.csv"
        extra.write_text(_csv(["other"], [(1,)]), encoding="utf-8")
        append_page._app_add_external_paths(ctx, page, [str(extra)])
        harness.pump(250)
        harness.eq(page._app_params["external_columns"], [])
        harness.check(not page._app_header_running)
        append_page._app_update_external(ctx, page)
        harness.wait_for(
            lambda: not page._app_header_running,
            timeout=30,
            message="the external header read",
        )
        harness.eq(
            page._app_params["external_columns"],
            ["mask", "area", "ratio"],
        )
        harness.check(page._app_key_external.findData("mask") >= 0)
        harness.eq(
            page._app_columns_table.cellWidget(0, 0).currentData(), "area"
        )
    finally:
        _close(window)


@harness.case("mod.append.run", "L4", "append", tags=("fast",))
def run_appends_columns() -> None:
    window, project, page, internal, external = _case(
        "append_run",
        {"cells": _frame()},
        {
            "cells": _csv(
                ["mask", "area", "ratio"],
                [(i, i * 10, i / 2) for i in range(1, 9)]
                + [(1, 999, 9.9)],  # duplicate key: the first row wins
            )
        },
        [{"source": "area", "name": "area"},
         {"source": "ratio", "name": "ratio"}],
    )
    try:
        ctx = window._ctx
        path = internal["cells"]
        _start(window, page)
        _wait_run(page)
        outputs = page._app_params.get("outputs") or {}
        harness.check(path in outputs, f"outputs: {outputs}")
        record = outputs[path]
        harness.eq(record["columns"], ["area", "ratio"])
        output = project.path / record["path"]
        harness.check(output.is_file())
        frame = pd.read_parquet(output)
        harness.eq(
            frame["area"].tolist(), [float(i * 10) for i in range(1, 9)]
        )
        harness.eq(len(frame), 8)
        harness.eq(
            page._app_task_def["output"], {"saved": True}
        )

        columns = data_columns._columns_for(ctx, path, "after-1")
        harness.check("area" in columns, f"downstream columns: {columns}")
        values = data_columns._column_data(
            ctx, "after-1", path, ["area", "ratio"]
        )
        harness.eq(
            values["area"].tolist(), [float(i * 10) for i in range(1, 9)]
        )
        harness.eq(
            values["ratio"].tolist(), [i / 2 for i in range(1, 9)]
        )
    finally:
        _close(window)


@harness.case("mod.append.match_overlay", "L4", "append", tags=("fast",))
def match_and_overlay() -> None:
    window, _project, page, internal, external = _case(
        "append_match",
        {"cells": _frame()},
        {
            "cells": _csv(
                ["mask", "area"],
                [(i, i * 10) for i in range(1, 9)] + [(1, 999), (9, 90)],
            ),
            "extra": _csv(["mask", "area"], [(1, 1)]),
        },
        [{"source": "area", "name": "area"}],
        auto_match=False,
    )
    try:
        ctx = window._ctx
        with harness.patch_dialogs(
            append_page,
            question=QMessageBox.StandardButton.Yes,
            information=QMessageBox.StandardButton.Ok,
        ):
            append_page._app_match(ctx, page)
            _wait_match(page)
        matches = page._app_params.get("matches") or {}
        harness.eq(matches.get(internal["cells"]), external["cells"])

        append_page._app_check_overlay(ctx, page)
        _wait_match(page)
        stats = (page._app_params.get("match_stats") or {}).get(
            internal["cells"]
        )
        harness.check(stats is not None, "overlay statistics were not stored")
        harness.eq(stats["internal_keys"], 8)
        harness.eq(stats["external_keys"], 9)
        harness.eq(stats["internal_only"], 0)
        harness.eq(stats["external_only"], 1)
        harness.eq(stats["duplicate_keys"], 1)
    finally:
        _close(window)


@harness.case("mod.append.rerun_keeps_unchecked", "L4", "append", tags=("fast",))
def rerun_keeps_unchecked_results() -> None:
    window, project, page, internal, external = _case(
        "append_rerun",
        {
            "cells": _frame(),
            "cells2": _frame(),
        },
        {
            "cells": _csv(["mask", "area"], [(i, i * 10) for i in range(1, 9)]),
            "cells2": _csv(["mask", "area"], [(i, i * 100) for i in range(1, 9)]),
        },
        [{"source": "area", "name": "area"}],
    )
    try:
        ctx = window._ctx
        _start(window, page)
        _wait_run(page)
        outputs = page._app_params.get("outputs") or {}
        old_second = dict(outputs[internal["cells2"]])

        # Change the first CSV and re-run with the second file unticked.
        Path(external["cells"]).write_text(
            _csv(["mask", "area"], [(i, i * 11) for i in range(1, 9)]),
            encoding="utf-8",
        )
        page._app_params["unchecked"] = [str(internal["cells2"])]
        _start(window, page)
        _wait_run(page)
        outputs = page._app_params.get("outputs") or {}
        first = pd.read_parquet(project.path / outputs[internal["cells"]]["path"])
        harness.eq(
            first["area"].tolist(), [float(i * 11) for i in range(1, 9)]
        )
        harness.eq(
            outputs[internal["cells2"]], old_second,
            "the unticked file's output was replaced",
        )
        # The untouched file's columns stay visible downstream.
        applied = ctx._append_applied_columns("after-1", internal["cells2"])
        harness.check("area" in applied, f"applied columns: {applied}")
    finally:
        _close(window)


@harness.case("mod.append.missing_column", "L4", "append", tags=("fast",))
def missing_column_fails_one_row() -> None:
    window, _project, page, internal, external = _case(
        "append_missing",
        {
            "cells": _frame(),
            "cells2": _frame(),
        },
        {
            "cells": _csv(["mask", "area"], [(i, i * 10) for i in range(1, 9)]),
            "cells2": _csv(["mask", "other"], [(i, i) for i in range(1, 9)]),
        },
        [{"source": "area", "name": "area"}],
    )
    try:
        _start(window, page)
        _wait_run(page)
        run_status = page._app_params.get("run_status") or {}
        harness.eq(run_status[internal["cells"]].get("error"), "")
        error = run_status[internal["cells2"]].get("error") or ""
        harness.contains(error, "no column")
        outputs = page._app_params.get("outputs") or {}
        harness.check(internal["cells"] in outputs)
        harness.check(internal["cells2"] not in outputs)
    finally:
        _close(window)


@harness.case("mod.append.non_numeric", "L4", "append", tags=("fast",))
def non_numeric_column_fails() -> None:
    window, _project, page, internal, external = _case(
        "append_text",
        {"cells": _frame()},
        {
            "cells": _csv(
                ["mask", "area"],
                [(i, i * 10) for i in range(1, 8)] + [(8, "abc")],
            )
        },
        [{"source": "area", "name": "area"}],
    )
    try:
        _start(window, page)
        _wait_run(page)
        status = (page._app_params.get("run_status") or {}).get(
            internal["cells"]
        ) or {}
        harness.contains(status.get("error") or "", "non-numeric")
        harness.check(
            internal["cells"] not in (page._app_params.get("outputs") or {})
        )
    finally:
        _close(window)


@harness.case("mod.append.reopen", "L4", "append", tags=("fast",))
def outputs_persist_after_reopen() -> None:
    window, project, page, internal, external = _case(
        "append_reopen",
        {"cells": _frame()},
        {"cells": _csv(["mask", "area"], [(i, i * 10) for i in range(1, 9)])},
        [{"source": "area", "name": "area"}],
    )
    try:
        _start(window, page)
        _wait_run(page)
    finally:
        _close(window)

    window = harness.new_window()
    try:
        _project = harness.open_project(window, project)
        ctx = window._ctx
        window._open_module("app-1", "append", "Append")
        harness.pump(350)
        page = window.tabs.currentWidget()
        path = internal["cells"]
        harness.check(
            path in (page._app_params.get("outputs") or {}),
            "the saved output was lost on reopen",
        )
        text, _colour, _tip = append_page._app_status_for(
            ctx, "app-1", page._app_params,
            page._app_params.get("outputs") or {}, path,
        )
        harness.eq(text, "Success")
        applied = ctx._append_applied_columns("after-1", path)
        harness.check("area" in applied, f"applied columns: {applied}")
    finally:
        _close(window)


@harness.case("mod.append.paste_reset", "L4", "append", tags=("fast",))
def paste_clears_outputs_and_run_status() -> None:
    window, _project, page, internal, _external = _case(
        "append_paste",
        {"cells": _frame()},
        {"cells": _csv(["mask", "area"], [(i, i * 10) for i in range(1, 9)])},
        [{"source": "area", "name": "area"}],
    )
    try:
        _start(window, page)
        _wait_run(page)
        task = page._app_task_def
        harness.check(task["params"].get("run_status"))
        harness.check(task["params"].get("outputs"))
        window._reset_pasted_outputs(task)
        harness.eq(task["output"], {"saved": False})
        harness.eq(task["params"].get("outputs"), {})
        harness.eq(task["params"].get("run_status"), {})
    finally:
        _close(window)


@harness.case("mod.append.add_module", "L4", "append", tags=("fast",))
def add_module_from_the_tree() -> None:
    project = harness.new_project("append_add", rows=8)
    window = harness.new_window()
    try:
        harness.open_project(window, project)
        import_task = window.project.workflow["tasks"][0]
        window._add_module(import_task, "append")
        harness.pump(150)
        task = import_task["children"][-1]
        harness.eq(task["type"], "append")
        harness.check(task["id"].startswith("append-"), task["id"])
        harness.eq(task["output"], {"saved": False})
        window._open_module(task["id"], "append", task["name"])
        harness.pump(350)
        page = window.tabs.currentWidget()
        harness.eq(page.property("task_id"), task["id"])
        harness.eq(page._app_internal_box.count(), 0)
    finally:
        _close(window)


@harness.case("mod.append.source_renames", "L4", "append", tags=("fast",))
def switching_source_renames_the_column() -> None:
    window, _project, page, _internal, _external = _case(
        "append_rename",
        {"cells": _frame()},
        {"cells": _csv(["mask", "area", "ratio"],
                       [(i, i * 10, i / 2) for i in range(1, 9)])},
        [{"source": "area", "name": "area"}],
    )
    try:
        from PySide6.QtWidgets import QLineEdit

        table = page._app_columns_table
        combo = table.cellWidget(0, 0)
        edit = table.cellWidget(0, 1).findChild(QLineEdit)
        harness.eq(edit.text(), "area")

        combo.setCurrentIndex(combo.findData("ratio"))
        harness.eq(page._app_params["columns"][0]["name"], "ratio")
        harness.eq(edit.text(), "ratio", "the name field did not follow")

        # A manual name is replaced again by the next source change.
        edit.setText("custom")
        edit.textEdited.emit("custom")
        harness.eq(page._app_params["columns"][0]["name"], "custom")
        combo.setCurrentIndex(combo.findData("area"))
        harness.eq(page._app_params["columns"][0]["name"], "area")
        harness.eq(edit.text(), "area")
        harness.check(page._app_dirty)
    finally:
        _close(window)


@harness.case("mod.append.encoding", "L4", "append", tags=("fast",))
def gbk_header_is_detected() -> None:
    project = harness.new_project("append_encoding", rows=8)
    path = project.path.parent / "append_encoding_cells.csv"
    path.write_bytes(
        "mask,面积\n1,10\n2,20\n".encode("gbk")
    )
    names, encoding = external_csv._header(path)
    harness.eq(names, ["mask", "面积"])
    harness.eq(encoding, "gbk")
    values, bad = external_csv._external_numeric_columns(path, ["面积"])
    harness.eq(values["面积"].tolist(), [10.0, 20.0])
    harness.eq(bad["面积"], 0)


if __name__ == "__main__":
    raise SystemExit(harness.main())
