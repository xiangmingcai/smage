"""L4: Subset — visible files/columns persisted for downstream modules."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402

from smage.data.files import _subset_visible_columns  # noqa: E402
from smage.data import columns as _data_columns
from smage.data import files as _data_files
from smage.modules.subset import page as _subset_page


def _open(case_id: str):
    task = harness.task_def(
        "subset", task_id="sub-1", name="Subset",
        children=[harness.task_def("gating", task_id="g-1", name="Gating")],
    )
    project = harness.new_project(case_id, rows=40, tasks=[task])
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("sub-1", "subset", "Subset")
    harness.pump(300)
    return window, project, window.tabs.currentWidget()


def _close(window) -> None:
    harness.close_window(window)


@harness.case("mod.subset.save", "L4", "subset", tags=("fast",))
def save_filters() -> None:
    window, project, page = _open("subset_save")
    try:
        ctx = window._ctx
        parquet = str(project.data_dir / "case.parquet")
        page._subset_draft_files = [parquet]
        page._subset_draft_columns = ["x", "FL1-A"]
        _subset_page._subset_save_now(ctx, page)

        harness.eq(_data_files._subset_visible_files(ctx, "g-1"), {parquet})
        harness.eq(_subset_visible_columns(ctx, "g-1"), {"x", "FL1-A"})
        harness.eq(_data_columns._columns_for(ctx, parquet, "g-1"), ["x", "FL1-A"])

        from smage.project import Project

        saved = Project.load(project.path)
        task = saved.workflow["tasks"][0]["children"][0]
        harness.eq(task["params"]["files"], [parquet])
        harness.eq(task["params"]["columns"], ["x", "FL1-A"])
    finally:
        _close(window)


@harness.case("mod.subset.clear", "L4", "subset", tags=("fast",))
def clear_filters() -> None:
    window, _project, page = _open("subset_clear")
    try:
        ctx = window._ctx
        page._subset_draft_files = []
        page._subset_draft_columns = []
        _subset_page._subset_save_now(ctx, page)
        harness.eq(_data_files._subset_visible_files(ctx, "g-1"), None)
        harness.eq(_subset_visible_columns(ctx, "g-1"), None)
        harness.eq(_data_files._subset_filters(ctx, "g-1"), [(None, None)],
                   "an empty saved selection is recorded but filters nothing")
    finally:
        _close(window)


@harness.case("mod.subset.column_order", "L4", "subset", tags=("fast",))
def column_order_downstream() -> None:
    """The order dragged in the Subset list is what downstream modules use."""
    window, project, page = _open("subset_order")
    try:
        ctx = window._ctx
        parquet = str(project.data_dir / "case.parquet")
        page._subset_draft_files = [parquet]
        page._subset_draft_columns = ["FL2-A", "x"]
        _subset_page._subset_refresh(ctx, page)
        box = page._subset_columns_box
        harness.eq(
            [box.item(i).text() for i in range(box.count())],
            ["FL2-A", "x"],
            "the list shows the saved order",
        )
        # Drag "x" above "FL2-A": take the second row and drop it first.
        item = box.takeItem(1)
        box.insertItem(0, item)
        _subset_page._subset_columns_reordered(ctx, page)
        harness.eq(page._subset_draft_columns, ["x", "FL2-A"])
        harness.check(
            page._subset_dirty, "the reorder marks the module unsaved"
        )

        _subset_page._subset_save_now(ctx, page)
        harness.eq(
            _data_columns._columns_for(ctx, parquet, "g-1"),
            ["x", "FL2-A"],
            "a downstream module lists the columns in the dragged order",
        )
    finally:
        _close(window)


@harness.case("mod.subset.summary", "L4", "subset", tags=("fast",))
def summary_text() -> None:
    window, project, page = _open("subset_summary")
    try:
        ctx = window._ctx
        parquet = str(project.data_dir / "case.parquet")
        page._subset_draft_files = [parquet]
        page._subset_draft_columns = ["x"]
        _subset_page._subset_refresh(ctx, page)
        text = page._subset_summary.text()
        harness.check("1 file(s) selected" in text, text)
        harness.check("1 column(s) selected" in text, text)

        page._subset_draft_files = []
        page._subset_draft_columns = []
        _subset_page._subset_refresh(ctx, page)
        text = page._subset_summary.text()
        harness.check("All files visible" in text, text)
        harness.check("All columns visible" in text, text)
    finally:
        _close(window)


@harness.case("mod.subset.region_table_column", "L4", "subset",
              tags=("fast",))
def region_table_column_survives_subset() -> None:
    """A column generated below a Subset is not hidden by its column list.

    The Subset's picker can only offer columns that exist where it sits.  A
    Region (table) below it creates its 0/1 column later, so the saved list
    must not drop it — otherwise the converted Region disappeared from every
    downstream Figure/Gating while Region Size still listed it.
    """
    import numpy as np
    import pandas as pd

    from smage.data import regions as _regions

    task = harness.task_def(
        "subset", task_id="sub-1", name="Subset",
        params={"columns": ["x", "FL1-A"]},
        children=[harness.task_def(
            "region_table", task_id="rt-1", name="Region (table)",
            params={"files": []},
            children=[
                harness.task_def("gating", task_id="g-1", name="Gating"),
                harness.task_def(
                    "subset", task_id="sub-2", name="Subset",
                    params={"columns": ["x", "FL1-A"]},
                    children=[harness.task_def(
                        "gating", task_id="g-2", name="Gating"
                    )],
                ),
            ],
        )],
    )
    project = harness.new_project(
        "subset_region_column", rows=40, tasks=[task]
    )
    window = harness.new_window()
    try:
        harness.open_project(window, project)
        ctx = window._ctx
        parquet = str(project.data_dir / "case.parquet")
        live = ctx._find_task_by_id("rt-1")
        params = live.setdefault("params", {})
        params["files"] = [parquet]
        store = {
            "version": 1, "files": [parquet], "gates": [],
            "regions": [{
                "id": "r1", "name": "R", "visible": True,
                "samples": {parquet: {"visible": True, "sub_regions": [{
                    "id": "s1", "name": "1", "visible": True,
                    "kind": "region",
                    "in": [[[0, 0], [39, 0], [39, 39], [0, 39]]],
                    "out": [],
                }]}},
            }],
        }
        _regions._region_store_save(ctx, live, store)
        rel = _data_files._module_rel(ctx, "rt-1", "case_regions.parquet")
        abs_path = ctx.project.path / rel
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"R": np.ones(40, dtype="int8")}).to_parquet(
            abs_path, index=False
        )
        channels = {"r1": {
            "downstream_visible": True,
            "files": {parquet: {"rel": rel, "column": "R"}},
        }}
        params["channels"] = channels
        params["outputs"] = {parquet: {
            "rel": rel, "columns": ["R"],
            "signature": _regions._region_table_signature(
                store, channels, parquet
            ),
        }}
        ctx.project.save()

        columns = _data_columns._columns_for(ctx, parquet, "g-1")
        harness.check(
            "R" in columns,
            f"the Region column passes the Subset above it: {columns}",
        )
        harness.check(
            "FL1-A" in columns and "y" not in columns,
            "the Subset still hides the base columns it excluded",
        )
        harness.eq(
            columns, ["x", "FL1-A", "R"],
            "listed columns keep the Subset order; a column generated below "
            "it follows them",
        )
        harness.eq(
            _subset_visible_columns(ctx, "g-1"), {"x", "FL1-A"},
            "the saved Subset list itself is unchanged",
        )
        below = _data_columns._columns_for(ctx, parquet, "g-2")
        harness.check(
            "R" not in below,
            f"a Subset below the Region can still hide its column: {below}",
        )
        harness.eq(below, ["x", "FL1-A"])
    finally:
        _close(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
