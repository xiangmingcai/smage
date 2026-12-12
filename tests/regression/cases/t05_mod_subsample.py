"""L4: Subsample — allocation, stable row selection and persisted settings."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from smage.data import sampling as _data_sampling
from smage.modules.subsample import page as _subsample_page


def _open(case_id: str):
    task = harness.task_def(
        "subsample", task_id="sub-1", name="Subsample",
        children=[harness.task_def("gating", task_id="g-1", name="Gating")],
    )
    project = harness.new_project(case_id, rows=100, tasks=[task])
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("sub-1", "subsample", "Subsample")
    harness.pump(320)
    return window, project, window.tabs.currentWidget(), str(project.data_dir / "case.parquet")


def _close(window) -> None:
    harness.close_window(window)


def _configure(page, parquet: str, **values) -> None:
    params = page._subs_params
    params["files"] = [parquet]
    params["basis"] = values.get("basis", "per_file")
    params["unit"] = values.get("unit", "points")
    params["count"] = values.get("count", 10)
    params["percent"] = values.get("percent", None)
    params["allocation"] = values.get("allocation", "uniform")
    params["overrides"] = values.get("overrides", {})


@harness.case("mod.subsample.count", "L4", "subsample", tags=("fast",))
def count_sampling() -> None:
    window, _project, page, parquet = _open("subsample_count")
    try:
        ctx = window._ctx
        _configure(page, parquet, count=10)
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)

        index = _data_sampling._subsample_row_index(ctx, "g-1", parquet)
        harness.check(index is not None, "downstream sees a row filter")
        harness.eq(len(index), 10)
        harness.eq(_data_sampling._subsample_visible_count(ctx, "g-1", parquet), 10)
        harness.check(len(set(index.tolist())) == 10, "indices are unique")
        harness.check(all(0 <= int(i) < 100 for i in index))

        again = _data_sampling._subsample_row_index(ctx, "g-1", parquet)
        harness.check(
            (index == again).all(), "the selection is stable between calls"
        )
    finally:
        _close(window)


@harness.case("mod.subsample.growth", "L4", "subsample", tags=("fast",))
def stable_growth() -> None:
    window, _project, page, parquet = _open("subsample_growth")
    try:
        ctx = window._ctx
        _configure(page, parquet, count=10)
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)
        small = _data_sampling._subsample_row_index(ctx, "g-1", parquet)

        _configure(page, parquet, count=25)
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)
        large = _data_sampling._subsample_row_index(ctx, "g-1", parquet)

        harness.eq(len(small), 10)
        harness.eq(len(large), 25)
        harness.check(
            set(small.tolist()).issubset(set(large.tolist())),
            "a larger target keeps every previously sampled row",
        )
    finally:
        _close(window)


@harness.case("mod.subsample.override", "L4", "subsample", tags=("fast",))
def override_and_percent() -> None:
    window, _project, page, parquet = _open("subsample_override")
    try:
        ctx = window._ctx
        _configure(page, parquet, count=20, overrides={parquet: 4})
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)
        harness.eq(len(_data_sampling._subsample_row_index(ctx, "g-1", parquet)), 4,
                   "a manual override wins")

        _configure(page, parquet, basis="per_file", unit="percent",
                   count=None, percent=10)
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)
        harness.eq(len(_data_sampling._subsample_row_index(ctx, "g-1", parquet)), 10,
                   "10% of 100 rows")
    finally:
        _close(window)


@harness.case("mod.subsample.save", "L4", "subsample", tags=("fast",))
def save_params() -> None:
    window, _project, page, parquet = _open("subsample_save")
    try:
        ctx = window._ctx
        _configure(page, parquet, count=7)
        _subsample_page._subs_save_now(ctx, page)

        from smage.project import Project

        saved = Project.load(window.project.path)
        task = saved.workflow["tasks"][0]["children"][0]
        params = task["params"]
        harness.eq(params["files"], [parquet])
        harness.eq(params["basis"], "per_file")
        harness.eq(params["count"], 7)
    finally:
        _close(window)


def _open_gated(case_id: str):
    """Open a Subsample whose upstream Gating task owns two range gates."""
    downstream = harness.task_def("gating", task_id="g-2", name="Gating 2")
    sub = harness.task_def(
        "subsample", task_id="sub-1", name="Subsample",
        children=[downstream],
    )
    gating = harness.task_def(
        "gating", task_id="g-1", name="Gating", children=[sub],
    )
    project = harness.new_project(case_id, rows=200, tasks=[gating])
    parquet = str(project.data_dir / "case.parquet")
    gates = [
        {"id": "low", "name": "Low", "type": "range", "x": "FL1-A",
         "y": None, "x1": 0.0, "x2": 100.0, "parent": None},
        {"id": "high", "name": "High", "type": "range", "x": "FL1-A",
         "y": None, "x1": 300.0, "x2": 2000.0, "parent": None},
    ]
    folder = project.path / "Module" / "g-1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "gates.json").write_text(
        json.dumps({"files": [parquet], "gates": gates, "per_file": {}}),
        encoding="utf-8",
    )
    project.save()
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("sub-1", "subsample", "Subsample")
    harness.pump(320)
    return window, project, window.tabs.currentWidget(), parquet


def _gate_value(parquet: str):
    return pd.read_parquet(parquet, columns=["FL1-A"])["FL1-A"].to_numpy(
        dtype="float64"
    )


@harness.case("mod.subsample.gate", "L4", "subsample", tags=("fast",))
def gate_filtered_sample() -> None:
    window, _project, page, parquet = _open_gated("subsample_gate")
    try:
        ctx = window._ctx
        params = page._subs_params
        params["files"] = [parquet]
        params["basis"] = "per_file"
        params["unit"] = "points"
        params["count"] = 10
        params["percent"] = None
        params["overrides"] = {}
        params["gate_filters"] = [{"task_id": "g-1", "gate_id": "low"}]
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)

        index = _data_sampling._subsample_row_index(ctx, "g-2", parquet)
        harness.check(index is not None, "a gate filter restricts the rows")
        harness.eq(len(index), 10)
        values = _gate_value(parquet)
        harness.check(
            (values[index] <= 100.0).all(),
            "every sampled row is inside the selected gate",
        )
        eligible = _data_sampling._subsample_eligible_count(
            ctx, page._subs_task_def, parquet
        )
        harness.eq(eligible, int((values <= 100.0).sum()))

        params["unit"] = "percent"
        params["percent"] = 10.0
        params["count"] = None
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)
        percent_index = _data_sampling._subsample_row_index(
            ctx, "g-2", parquet
        )
        harness.eq(len(percent_index), int(eligible * 0.1),
                   "percentage is based on the in-gate count")
    finally:
        _close(window)


@harness.case("mod.subsample.gate_union", "L4", "subsample", tags=("fast",))
def gate_union() -> None:
    window, _project, page, parquet = _open_gated("subsample_gate_union")
    try:
        ctx = window._ctx
        params = page._subs_params
        params["files"] = [parquet]
        params["basis"] = "per_file"
        params["unit"] = "points"
        params["count"] = 10
        params["percent"] = None
        params["overrides"] = {}
        params["gate_filters"] = [
            {"task_id": "g-1", "gate_id": "low"},
            {"task_id": "g-1", "gate_id": "high"},
        ]
        ctx._subsample_cache = {}
        _subsample_page._subs_save_now(ctx, page)

        index = _data_sampling._subsample_row_index(ctx, "g-2", parquet)
        harness.check(index is not None, "two gates still restrict the rows")
        harness.eq(len(index), 10)
        values = _gate_value(parquet)
        harness.check(
            ((values[index] <= 100.0) | (values[index] >= 300.0)).all(),
            "multiple gates are combined with OR",
        )
        eligible = _data_sampling._subsample_eligible_count(
            ctx, page._subs_task_def, parquet
        )
        harness.eq(
            eligible,
            int(((values <= 100.0) | (values >= 300.0)).sum()),
        )
    finally:
        _close(window)


@harness.case(
    "mod.subsample.gate_refs_heal", "L4", "subsample", tags=("fast",)
)
def stale_gate_filters_are_healed() -> None:
    """A copied Subsample gate filter follows the current Gating module."""
    gating = harness.task_def(
        "gating", task_id="g-1", name="Gating",
        children=[harness.task_def(
            "subsample", task_id="sub-1", name="Subsample",
            params={
                "files": [],
                "gate_filters": [{
                    "task_id": "g-old", "gate_id": "old-cd8",
                    "name": "CD8 T cells",
                }],
            },
        )],
    )
    project = harness.new_project(
        "subsample_refs_heal", rows=100, tasks=[gating]
    )
    parquet = str(project.data_dir / "case.parquet")
    folder = project.path / "Module" / "g-1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "gates.json").write_text(
        json.dumps({
            "files": [parquet],
            "gates": [{
                "id": "cd8", "name": "CD8 T cells", "type": "rect",
                "pos": [1.0, 1.0], "size": [5.0, 5.0], "parent": None,
            }],
            "per_file": {},
        }),
        encoding="utf-8",
    )
    sub = gating["children"][0]
    sub["params"]["files"] = [parquet]
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    try:
        window._open_module("sub-1", "subsample", "Subsample")
        harness.pump(450)
        page = window.tabs.currentWidget()
        harness.eq(
            page._subs_params["gate_filters"],
            [{
                "task_id": "g-1", "gate_id": "cd8",
                "name": "CD8 T cells",
            }],
            "the stale gate filter follows the current Gating module",
        )
        harness.check(
            page._subs_dirty,
            "a re-attached sampling gate is marked as unsaved",
        )
    finally:
        _close(window)


def _add_file(project, name: str, rows: int = 100, seed: int = 7) -> str:
    """Add a second parquet file to a project that is already open."""
    frame = harness.base_frame(rows, seed)
    path = project.data_dir / f"{name}.parquet"
    frame.to_parquet(path, index=False)
    column_index = project.load_columns()
    column_index[path.name] = list(frame.columns)
    project.save_columns(column_index)
    project.workflow["tasks"][0]["params"]["processed"].append({
        "name": f"{name}.fcs",
        "source": f"C:/data/{name}.fcs",
        "parquet": str(path),
        "rows": int(len(frame)),
    })
    project.save()
    return str(path)


def _cell(table, row: int, column: int) -> str:
    item = table.item(row, column)
    return "" if item is None else item.text()


@harness.case("mod.subsample.estimate", "L4", "subsample", tags=("fast",))
def estimate_is_explicit() -> None:
    window, _project, page, parquet = _open("subsample_estimate")
    try:
        ctx = window._ctx
        _configure(page, parquet, count=10)
        _subsample_page._subs_refresh(ctx, page)

        table = page._subs_table
        harness.eq(table.columnCount(), 5)
        harness.eq(table.rowCount(), 1)
        harness.eq(
            table.horizontalHeaderItem(1).text(), "File"
        )
        # Nothing is read on open or on a settings change.
        harness.check(not page._subs_estimate_timer.isActive())
        harness.eq(page._subs_estimate, {})
        harness.eq(_cell(table, 0, 2), "—", "original points before Estimate")
        harness.eq(_cell(table, 0, 3), "—", "in-gates before Estimate")
        harness.eq(_cell(table, 0, 4), "—", "sampled before Estimate")
        harness.check(
            table.item(0, 0).checkState() == Qt.CheckState.Checked,
            "files start checked for estimation",
        )
        harness.check(
            page._subs_check_all.checkState() == Qt.CheckState.Checked
        )

        _subsample_page._subs_estimate_start(ctx, page)
        harness.check(page._subs_estimate_running)
        harness.wait_for(
            lambda: not page._subs_estimate_running,
            timeout=30,
            message="the estimate pass",
        )
        harness.eq(_cell(table, 0, 2), "100")
        harness.eq(_cell(table, 0, 3), "—", "no gate filter is selected")
        harness.eq(_cell(table, 0, 4), "10")
        harness.contains(page._subs_estimate_status.text(), "Estimated 1")
        # The sampled count is editable once the size is known.
        harness.check(
            table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable
        )
    finally:
        _close(window)


@harness.case(
    "mod.subsample.estimate_checked", "L4", "subsample", tags=("fast",)
)
def estimate_only_checked_files() -> None:
    window, project, page, parquet = _open("subsample_checked")
    try:
        ctx = window._ctx
        second = _add_file(project, "second", rows=50)
        _configure(page, parquet, count=10)
        page._subs_params["files"] = [parquet, second]
        _subsample_page._subs_refresh(ctx, page)
        table = page._subs_table
        harness.eq(table.rowCount(), 2)

        # Clearing a row excludes it from Estimate but not from sampling.
        table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
        harness.check(second not in page._subs_checked)
        harness.check(
            page._subs_check_all.checkState()
            == Qt.CheckState.PartiallyChecked
        )
        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()
        _subsample_page._subs_estimate_tick(ctx, page)
        harness.check(
            not page._subs_estimate_running,
            "only the checked file had to be evaluated",
        )
        harness.eq(_cell(table, 0, 2), "100")
        harness.eq(_cell(table, 1, 2), "—", "the unchecked file was read")

        # The header checkbox checks every row again; Estimate then reads only
        # the file that is still missing.
        _subsample_page._subs_check_all(ctx, page, True)
        harness.eq(page._subs_checked, {parquet, second})
        harness.check(
            page._subs_check_all.checkState() == Qt.CheckState.Checked
        )
        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()
        harness.eq(page._subs_estimate_queue, [second])
        _subsample_page._subs_estimate_tick(ctx, page)
        harness.check(not page._subs_estimate_running)
        harness.eq(_cell(table, 1, 2), "50")
    finally:
        _close(window)


@harness.case(
    "mod.subsample.estimate_pause", "L4", "subsample", tags=("fast",)
)
def pause_continue_and_cancel() -> None:
    window, project, page, parquet = _open("subsample_pause")
    try:
        ctx = window._ctx
        second = _add_file(project, "second", rows=50)
        _configure(page, parquet, count=10)
        page._subs_params["files"] = [parquet, second]
        _subsample_page._subs_refresh(ctx, page)

        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()  # drive the ticks by hand
        harness.check(page._subs_estimate_btn.isEnabled() is False)
        harness.check(page._subs_pause_btn.isEnabled())
        _subsample_page._subs_estimate_tick(ctx, page)
        _subsample_page._subs_estimate_pause(ctx, page)
        harness.check(page._subs_estimate_paused)
        harness.check(not page._subs_estimate_timer.isActive())
        harness.check(page._subs_continue_btn.isEnabled())
        harness.check(not page._subs_pause_btn.isEnabled())
        harness.contains(page._subs_estimate_status.text(), "Paused at 1/2")
        harness.eq(len(page._subs_estimate_queue), 1)

        _subsample_page._subs_estimate_continue(ctx, page)
        harness.check(not page._subs_estimate_paused)
        harness.check(page._subs_estimate_timer.isActive())
        page._subs_estimate_timer.stop()
        _subsample_page._subs_estimate_tick(ctx, page)
        harness.check(not page._subs_estimate_running)
        harness.contains(page._subs_estimate_status.text(), "Estimated 2")
        harness.check(not page._subs_cancel_btn.isEnabled())

        # Cancel keeps the evaluated values and clears the queue.
        page._subs_estimate = {}
        _subsample_page._subs_refresh(ctx, page)
        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()
        _subsample_page._subs_estimate_tick(ctx, page)
        _subsample_page._subs_estimate_cancel(ctx, page)
        harness.check(not page._subs_estimate_running)
        harness.check(not page._subs_cancel_btn.isEnabled())
        harness.contains(page._subs_estimate_status.text(), "Canceled at 1/2")
        harness.eq(len(page._subs_estimate), 1)
        harness.eq(_cell(page._subs_table, 1, 2), "—")
        harness.check(page._subs_estimate_btn.isEnabled())

        # Estimate after a cancel only computes the missing file.
        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()
        harness.eq(len(page._subs_estimate_queue), 1)
        _subsample_page._subs_estimate_tick(ctx, page)
        harness.eq(len(page._subs_estimate), 2)
    finally:
        _close(window)


@harness.case(
    "mod.subsample.gate_invalidates", "L4", "subsample", tags=("fast",)
)
def changing_gates_keeps_original_counts() -> None:
    window, _project, page, parquet = _open_gated("subsample_invalidate")
    try:
        ctx = window._ctx
        params = page._subs_params
        params["files"] = [parquet]
        params["basis"] = "per_file"
        params["unit"] = "points"
        params["count"] = 10
        params["gate_filters"] = [{"task_id": "g-1", "gate_id": "low"}]
        _subsample_page._subs_refresh(ctx, page)

        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()
        _subsample_page._subs_estimate_tick(ctx, page)
        table = page._subs_table
        harness.eq(_cell(table, 0, 2), "200")
        eligible = int(_cell(table, 0, 3))
        harness.eq(
            eligible,
            int(_data_sampling._subsample_eligible_count(
                ctx, page._subs_task_def, parquet, params=params
            )),
        )

        # Removing the filter drops only the in-gate value.
        params["gate_filters"] = []
        _subsample_page._subs_refresh(ctx, page)
        harness.eq(_cell(table, 0, 2), "200", "the original count was lost")
        harness.eq(_cell(table, 0, 3), "—")
        harness.eq(_cell(table, 0, 4), "10", "sampling does not need gates")
    finally:
        _close(window)


@harness.case(
    "mod.subsample.estimate_persist", "L4", "subsample", tags=("fast",)
)
def estimates_survive_reopen() -> None:
    window, project, page, parquet = _open("subsample_persist")
    try:
        ctx = window._ctx
        _configure(page, parquet, count=10)
        _subsample_page._subs_refresh(ctx, page)
        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()
        _subsample_page._subs_estimate_tick(ctx, page)
        harness.eq(_cell(page._subs_table, 0, 2), "100")
        path = _data_sampling._subsample_estimates_path(
            ctx, page._subs_task_id
        )
        harness.check(
            path is not None and path.is_file(),
            "the evaluated counts were not written next to the module",
        )
        page._subs_task_def["params"] = page._subs_params
        ctx.project.save()
    finally:
        _close(window)

    window = harness.new_window()
    try:
        harness.open_project(window, project)
        window._open_module("sub-1", "subsample", "Subsample")
        harness.pump(320)
        page = window.tabs.currentWidget()
        harness.eq(
            _cell(page._subs_table, 0, 2), "100",
            "the saved original count was not reused",
        )
        harness.eq(_cell(page._subs_table, 0, 4), "10")
        harness.check(
            not page._subs_estimate_timer.isActive(),
            "reopening must not start reading the files",
        )
    finally:
        _close(window)


@harness.case(
    "mod.subsample.estimate_persist_gate", "L4", "subsample", tags=("fast",)
)
def gated_estimates_survive_and_invalidate() -> None:
    window, project, page, parquet = _open_gated("subsample_persist_gate")
    try:
        ctx = window._ctx
        params = page._subs_params
        params["files"] = [parquet]
        params["basis"] = "per_file"
        params["unit"] = "points"
        params["count"] = 10
        params["gate_filters"] = [{"task_id": "g-1", "gate_id": "low"}]
        _subsample_page._subs_refresh(ctx, page)
        _subsample_page._subs_estimate_start(ctx, page)
        page._subs_estimate_timer.stop()
        _subsample_page._subs_estimate_tick(ctx, page)
        eligible = int(_cell(page._subs_table, 0, 3))
        page._subs_task_def["params"] = params
        ctx.project.save()
    finally:
        _close(window)

    window = harness.new_window()
    try:
        harness.open_project(window, project)
        window._open_module("sub-1", "subsample", "Subsample")
        harness.pump(320)
        page = window.tabs.currentWidget()
        harness.eq(_cell(page._subs_table, 0, 2), "200")
        harness.eq(_cell(page._subs_table, 0, 3), str(eligible))
        harness.eq(_cell(page._subs_table, 0, 4), str(min(eligible, 10)))
    finally:
        _close(window)

    # Moving the gate invalidates only the saved in-gate count.
    gates_path = project.path / "Module" / "g-1" / "gates.json"
    data = json.loads(gates_path.read_text(encoding="utf-8"))
    for gate in data["gates"]:
        if gate["id"] == "low":
            gate["x2"] = 150.0
    gates_path.write_text(json.dumps(data), encoding="utf-8")

    window = harness.new_window()
    try:
        harness.open_project(window, project)
        window._open_module("sub-1", "subsample", "Subsample")
        harness.pump(320)
        page = window.tabs.currentWidget()
        harness.eq(
            _cell(page._subs_table, 0, 2), "200",
            "a gate edit dropped the original count too",
        )
        harness.eq(_cell(page._subs_table, 0, 3), "—")
        harness.eq(_cell(page._subs_table, 0, 4), "—")
    finally:
        _close(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
