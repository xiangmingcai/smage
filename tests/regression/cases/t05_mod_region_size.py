"""L4: Region Size — NA/0/union semantics, table and upstream locking."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402
import _e2e_helpers as e2e  # noqa: E402

from smage.data import regions as _regions  # noqa: E402
from smage.modules.region import page as _region_page  # noqa: E402
from smage.modules.region_size import page as _rs_page  # noqa: E402


def _two_file_project(case_id: str):
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    region = harness.task_def(
        "region", task_id="reg-1", name="Region", params={"files": []},
        children=[figure],
    )
    rsize = harness.task_def(
        "region_size", task_id="rs-1", name="Region Size",
        params={},
    )
    project, first = e2e.image_project(case_id, tasks=[region])
    region_task = project.workflow["tasks"][0]["children"][0]
    region_task.setdefault("children", []).append(rsize)
    source = project.path.parent / "nuclei.tif"
    second, _result = e2e.import_into_project(
        project, "second", source,
        params=[{"name": "Channel 1", "extract": True, "rename": "Channel 1"}],
    )
    region_task["params"]["files"] = [first, second]
    rsize["params"]["files"] = [first, second]
    project.save()
    return project, region_task, rsize, first, second


def _write_channels(ctx, task, store):
    """Write the converted masks that downstream Region Size now reads.

    The project is reloaded when the test window opens, so the task object
    captured before that is stale; always mutate the live task.
    """
    from smage.core.region_detection import _region_parts_raster

    from smage.data.image_index import _build_image_index_files

    live = ctx._find_task_by_id(task.get("id")) or task
    params = live.setdefault("params", {})
    for region in store.get("regions") or []:
        entry = _regions._region_channel_entry(
            params, region.get("id"), create=True
        )
        entry["downstream_visible"] = True
        for path, sample in (region.get("samples") or {}).items():
            man = ctx._image_load_manifest(path)
            if man is None:
                _build_image_index_files(path)
                man = ctx._image_load_manifest(path)
            if man is None:
                continue
            xmin = int(round(float(man["xmin"])))
            ymin = int(round(float(man["ymin"])))
            width = int(round(float(man["xmax"]) - float(man["xmin"]))) + 1
            height = int(round(float(man["ymax"]) - float(man["ymin"]))) + 1
            parts = [
                {"in": sub.get("in") or [], "out": sub.get("out") or []}
                for sub in sample.get("sub_regions") or []
            ]
            mask = _region_parts_raster(parts, width, height, xmin, ymin)
            rel, pixels, signature = _regions._region_write_channel(
                ctx, task.get("id"), path, mask, region.get("id")
            )
            entry["files"][str(path)] = {
                "path": rel,
                "signature": signature,
                "region_signature": _regions._region_geometry_signature(
                    region, path
                ),
                "pixels": int(pixels),
            }
    ctx.project.save()
    return live


def _write_store(ctx, task, first, second):
    store = {
        "version": 1,
        "files": [first, second],
        "gates": [],
        "regions": [
            {
                "id": "r1", "name": "A", "visible": True,
                "style": _region_page._region_default_style(0),
                "samples": {
                    first: {
                        "visible": True,
                        "sub_regions": [
                            {"id": "a1", "name": "1", "visible": True,
                             "kind": "region",
                             "in": [[[0, 0], [6, 0], [6, 6], [0, 6]]],
                             "out": []},
                            {"id": "a2", "name": "2", "visible": True,
                             "kind": "region",
                             "in": [[[3, 3], [9, 3], [9, 9], [3, 9]]],
                             "out": []},
                        ],
                    },
                    second: {"visible": True, "sub_regions": []},
                },
            },
            {
                "id": "r2", "name": "B", "visible": True,
                "style": _region_page._region_default_style(1),
                "samples": {
                    first: {"visible": True, "sub_regions": [
                        {"id": "b1", "name": "1", "visible": True,
                         "kind": "region",
                         "in": [[[20, 20], [25, 20], [25, 25], [20, 25]]],
                         "out": []},
                    ]},
                },
            },
        ],
    }
    _regions._region_store_save(ctx, task, store)
    return _write_channels(ctx, task, store)


@harness.case("mod.region_size.visibility", "L4", "region_size",
              tags=("fast",))
def visibility_only() -> None:
    """Region Size lists only converted channels marked downstream-visible."""
    project, region_task, _rs_task, first, second = _two_file_project(
        "region_size_visibility"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        region_task = _write_store(ctx, region_task, first, second)
        channels = region_task["params"]["channels"]
        channels["r2"]["downstream_visible"] = False
        project.save()
        e2e.open_page(window, "rs-1", "region_size", "Region Size")
        options = _rs_page._rs_region_options(ctx, "rs-1")
        harness.eq([item["label"] for item in options], ["A"],
                   "a Region with Downstream visible off is not listed")
        channels["r2"]["downstream_visible"] = True
        project.save()
        options = _rs_page._rs_region_options(ctx, "rs-1")
        harness.eq(
            sorted(item["label"] for item in options), ["A", "B"]
        )
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.calculate", "L4", "region_size",
              tags=("fast",))
def calculate_table() -> None:
    project, region_task, _rs_task, first, second = _two_file_project(
        "region_size_calc"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        region_task = _write_store(ctx, region_task, first, second)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_options = _rs_page._rs_region_options(ctx, "rs-1")
        page._rs_selected = [item["key"] for item in page._rs_options]
        _rs_page._rs_rebuild_panels(ctx, page)
        harness.check(
            not page._rs_area_events.isEnabled(),
            "table Area choices stay off for image-only selections",
        )
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="Region Size calculation",
        )
        harness.pump(300)
        outputs = page._rs_pending
        harness.check(outputs is not None, "the result is pending save")
        harness.eq(page._rs_params.get("outputs"), {},
                   "Calculate no longer writes the result")
        rows = outputs["rows"]
        harness.eq(len(rows), 4, "one row per Region × Sample")
        by = {(row["region_label"], row["sample"]): row for row in rows}
        channels = region_task["params"]["channels"]
        a_first = int(channels["r1"]["files"][first]["pixels"])
        b_first = int(channels["r2"]["files"][first]["pixels"])
        harness.check(a_first > 0 and b_first > 0)
        harness.eq(by[("A", first)]["value"], a_first,
                   "area comes from the converted mask")
        harness.eq(by[("B", first)]["value"], b_first)
        harness.eq(by[("A", second)]["value"], 0, "empty Sample is 0")
        harness.check(
            by[("B", second)]["value"] is None, "missing Sample is NA"
        )
        harness.eq(by[("A", first)]["kind"], "pixels")
        harness.eq(by[("A", first)]["x"], "x")
        harness.eq(by[("A", first)]["y"], "y")
        live_region = window._find_task_by_id("reg-1")
        harness.check(
            not window._task_locked(live_region),
            "Calculate does not lock upstream modules before Save",
        )
        # The table mirrors the same values in the long row layout.
        table = page._rs_table
        harness.eq(
            [table.horizontalHeaderItem(column).text()
             for column in range(1, 6)],
            ["Region", "Sample", "X", "Y", "Area size"],
        )
        a_first_row = next(
            index for index, row in enumerate(rows)
            if row["region_label"] == "A" and row["sample"] == first
        )
        b_second_row = next(
            index for index, row in enumerate(rows)
            if row["region_label"] == "B" and row["sample"] == second
        )
        harness.eq(table.item(a_first_row, 5).text(), str(a_first))
        harness.eq(table.item(a_first_row, 3).text(), "x")
        harness.eq(table.item(b_second_row, 5).text(), "NA")
        _rs_page._rs_copy(ctx, page)
        tsv = QApplication.clipboard().text()
        harness.check(tsv.startswith("Region\tSample\tX\tY\tArea size"))
        harness.check("NA" in tsv and str(a_first) in tsv)

        # Save stores the pending result and locks upstream modules.
        harness.check(page._rs_save_btn.isEnabled(), "Save is enabled")
        _rs_page._rs_save(ctx, page)
        harness.eq(page._rs_pending, None)
        harness.eq(page._rs_params["outputs"], outputs)
        harness.check(window._task_locked(
            window._find_task_by_id("reg-1")
        ), "Save locks upstream modules")
        harness.check(not page._rs_save_btn.isEnabled(),
                      "Save is disabled after saving")
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.reorder", "L4", "region_size",
              tags=("fast",))
def reorder_table() -> None:
    project, region_task, _rs_task, first, second = _two_file_project(
        "region_size_order"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        region_task = _write_store(ctx, region_task, first, second)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_options = _rs_page._rs_region_options(ctx, "rs-1")
        page._rs_selected = [item["key"] for item in page._rs_options]
        _rs_page._rs_rebuild_panels(ctx, page)
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="Region Size calculation",
        )
        harness.pump(300)
        outputs = page._rs_pending
        harness.check(outputs is not None)
        original = [
            (row["region_label"], row["sample"])
            for row in outputs["rows"]
        ]
        _rs_page._rs_reorder_rows(ctx, page, 0, len(original))
        harness.eq(
            [
                (row["region_label"], row["sample"])
                for row in page._rs_pending["rows"]
            ],
            original[1:] + original[:1],
            "the moved row goes to the end of the pending result",
        )
        _rs_page._rs_save(ctx, page)
        harness.eq(
            [
                (row["region_label"], row["sample"])
                for row in page._rs_params["outputs"]["rows"]
            ],
            original[1:] + original[:1],
            "Save stores the reordered rows",
        )
    finally:
        e2e.close_window(window)


def _two_region_project(case_id: str):
    """Region 1 → Region 2 → Region Size, both with a Region named A."""
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    rsize = harness.task_def(
        "region_size", task_id="rs-1", name="Region Size", params={},
    )
    second_region = harness.task_def(
        "region", task_id="reg-2", name="Region 2", params={"files": []},
        children=[figure, rsize],
    )
    first_region = harness.task_def(
        "region", task_id="reg-1", name="Region 1", params={"files": []},
        children=[second_region],
    )
    project, first = e2e.image_project(case_id, tasks=[first_region])
    region1 = project.workflow["tasks"][0]["children"][0]
    region2 = region1["children"][0]
    rsize = region2["children"][1]
    source = project.path.parent / "nuclei.tif"
    second, _result = e2e.import_into_project(
        project, "second", source,
        params=[{"name": "Channel 1", "extract": True, "rename": "Channel 1"}],
    )
    for task in (region1, region2, rsize):
        task["params"]["files"] = [first, second]
    project.save()
    return project, region1, region2, rsize, first, second


def _write_named_store(ctx, task, first, second, region_id, name, points):
    store = {
        "version": 1,
        "files": [first, second],
        "gates": [],
        "per_file": {},
        "regions": [{
            "id": region_id, "name": name, "visible": True,
            "style": _region_page._region_default_style(0),
            "samples": {
                first: {"visible": True, "sub_regions": [{
                    "id": f"{region_id}-1", "name": "1",
                    "visible": True, "kind": "region",
                    "in": [points], "out": [],
                }]},
            },
        }],
    }
    live = ctx._find_task_by_id(task.get("id")) or task
    _regions._region_store_save(ctx, live, store)
    return _write_channels(ctx, live, store)


@harness.case("mod.region_size.multi_module", "L4", "region_size",
              tags=("fast",))
def multi_module() -> None:
    """Regions from two upstream modules are merged, labelled and reordered."""
    import json

    project, region1, region2, _rsize, first, second = _two_region_project(
        "region_size_multi"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        region1 = _write_named_store(
            ctx, region1, first, second, "a1", "A",
            [[0, 0], [6, 0], [6, 6], [0, 6]],
        )
        region2 = _write_named_store(
            ctx, region2, first, second, "a2", "A",
            [[10, 10], [16, 10], [16, 16], [10, 16]],
        )
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        options = _rs_page._rs_region_options(ctx, "rs-1")
        labels = sorted(item["label"] for item in options)
        harness.eq(labels, ["Region 1/A", "Region 2/A"])
        page._rs_options = options
        page._rs_selected = [item["key"] for item in options]
        _rs_page._rs_rebuild_panels(ctx, page)
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="multi-module Region Size",
        )
        harness.pump(300)
        outputs = page._rs_pending
        harness.check(outputs is not None)
        rows = outputs["rows"]
        harness.eq(len(rows), 4, "two Regions × two Samples")
        by = {(row["region_label"], row["sample"]): row for row in rows}
        expected = {
            int(region1["params"]["channels"]["a1"]["files"][first][
                "pixels"
            ]),
            int(region2["params"]["channels"]["a2"]["files"][first][
                "pixels"
            ]),
        }
        harness.eq(
            {by[("Region 1/A", first)]["value"],
             by[("Region 2/A", first)]["value"]},
            expected,
        )
        harness.check(
            by[("Region 1/A", second)]["value"] is None
            and by[("Region 2/A", second)]["value"] is None,
            "a missing Sample is NA for both modules",
        )
        harness.check(
            by[("Region 1/A", first)]["x"] == "x"
            and by[("Region 1/A", first)]["y"] == "y",
            "image Region rows carry the image x/y axes",
        )
        _rs_page._rs_save(ctx, page)
        saved = json.loads((project.path / "project.json").read_text())
        stack = list(saved["workflow"]["tasks"])
        found = None
        while stack:
            task = stack.pop()
            if task.get("id") == "rs-1":
                found = task
                break
            stack.extend(task.get("children") or [])
        harness.check(found is not None, "Region Size task persisted")
        harness.eq(
            len(found["params"]["outputs"]["rows"]), 4,
            "the long rows are saved with the results",
        )
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.files_required", "L4", "region_size",
              tags=("fast",))
def files_required() -> None:
    """A new Region Size module starts with no image files selected."""
    from unittest.mock import patch

    project, _region_task, rsize, _first, _second = _two_file_project(
        "region_size_files_required"
    )
    rsize["params"].pop("files", None)
    project.save()
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        harness.eq(page._rs_files, [])
        harness.eq(page._rs_params.get("files"), [])
        harness.eq(page._rs_selected, [],
                   "a new module does not preselect Regions")
        harness.eq(page._rs_params.get("regions"), [])
        harness.eq(page._rs_table_area, "coordinate_area",
                   "table Regions default to Coordinate area")
        harness.eq(page._rs_save_btn.text(), "Save")
        harness.eq(page._rs_copy_btn.text(), "Copy table")
        with harness.patch_dialogs(
            _rs_page, information=QMessageBox.StandardButton.Ok
        ):
            _rs_page._rs_start_calculate(ctx, page)
        harness.check(page._rs_state is None)
        harness.eq(page._rs_params.get("outputs"), {})
        harness.check(
            not window._task_locked(window._find_task_by_id("reg-1"))
        )

        names = [
            rec.get("name")
            for rec in _rs_page._rs_file_records(ctx, "rs-1")
        ]
        harness.check(len(names) >= 2)
        with patch.object(
            _rs_page._widgets_picker, "_pick_items_dialog",
            return_value=names,
        ):
            _rs_page._rs_select_files(ctx, page)
        harness.eq(len(page._rs_files), len(names))
        harness.eq(page._rs_selected, [],
                   "selecting files does not select Regions")
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.empty_selection", "L4", "region_size",
              tags=("fast",))
def empty_selection() -> None:
    """Calculate refuses empty file/Region selections and saves nothing."""
    project, region_task, _rs_task, _first, _second = _two_file_project(
        "region_size_empty"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_selected = []
        _rs_page._rs_rebuild_panels(ctx, page)
        with harness.patch_dialogs(
            _rs_page, information=QMessageBox.StandardButton.Ok
        ):
            _rs_page._rs_start_calculate(ctx, page)
        harness.check(page._rs_state is None)
        harness.eq(page._rs_params.get("outputs"), {})

        page._rs_files = []
        _rs_page._rs_rebuild_panels(ctx, page)
        with harness.patch_dialogs(
            _rs_page, information=QMessageBox.StandardButton.Ok
        ):
            _rs_page._rs_start_calculate(ctx, page)
        harness.check(page._rs_state is None)
        harness.eq(page._rs_params.get("outputs"), {})
        harness.check(
            not window._task_locked(window._find_task_by_id("reg-1")),
            "nothing is locked without results",
        )
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.save", "L4", "region_size",
              tags=("fast",))
def save_results() -> None:
    """Calculated results stay pending until Save; closing warning works."""
    project, region_task, _rs_task, first, second = _two_file_project(
        "region_size_save"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        region_task = _write_store(ctx, region_task, first, second)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_options = _rs_page._rs_region_options(ctx, "rs-1")
        page._rs_selected = [item["key"] for item in page._rs_options]
        _rs_page._rs_rebuild_panels(ctx, page)
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="Region Size calculation",
        )
        harness.pump(300)
        harness.eq(page._rs_params.get("outputs"), {})
        harness.check(page._rs_pending is not None)
        harness.check(not window._task_locked(
            window._find_task_by_id("reg-1")
        ))

        # Closing with an unsaved table asks first; No keeps the page.
        with harness.patch_dialogs(
            _rs_page, question=QMessageBox.StandardButton.No
        ):
            _rs_page._rs_close(ctx, page)
        harness.check(page._rs_pending is not None,
                      "No keeps the unsaved table")

        outputs = page._rs_pending
        _rs_page._rs_save(ctx, page)
        harness.eq(page._rs_params["outputs"], outputs)
        harness.check(window._task_locked(window._find_task_by_id("reg-1")),
                      "Save locks upstream modules")
        harness.check(not page._rs_save_btn.isEnabled(),
                      "Save is disabled once stored")
    finally:
        e2e.close_window(window)


def _table_project(case_id: str):
    """A table file, a Region (table) module and a downstream Region Size."""
    import numpy as np
    import pandas as pd

    tasks = [harness.task_def(
        "region_table", task_id="rt-1", name="Region (table)",
        params={"files": []},
        children=[harness.task_def(
            "region_size", task_id="rs-1", name="Region Size", params={},
        )],
    )]
    n = 100
    x = np.tile(np.arange(n), n)
    y = np.repeat(np.arange(n), n)
    frame = pd.DataFrame({
        "x": x.astype("int32"),
        "y": y.astype("int32"),
        "FL1-A": np.full(n * n, 10.0).astype("float32"),
    })
    project = harness.new_project(case_id, rows=len(frame), tasks=tasks)
    parquet = project.data_dir / "case.parquet"
    frame.to_parquet(parquet, index=False)
    project.save_columns({parquet.name: list(frame.columns)})
    second = e2e.add_parquet(project, "second", frame)
    project.save()
    return project, str(parquet), str(second), frame


def _write_table_outputs(ctx, first, frame):
    """Store two table Regions and their converted 0/1 companion parquet."""
    import pandas as pd

    from smage.core.region_detection import region_parts_mask
    from smage.data import files as _data_files

    live = ctx._find_task_by_id("rt-1")
    params = live.setdefault("params", {})
    params["files"] = [first]
    params["axes"] = {"x": "x", "y": "y"}
    square = [[[10, 10], [20, 10], [20, 20], [10, 20]]]
    triangle = [[[40, 10], [50, 10], [40, 20]]]
    store = {
        "version": 1,
        "files": [first],
        "gates": [],
        "regions": [
            {
                "id": "t1", "name": "Square", "visible": True,
                "samples": {first: {"visible": True, "sub_regions": [{
                    "id": "t1s", "name": "1", "visible": True,
                    "kind": "region", "in": square, "out": [],
                }]}},
            },
            {
                "id": "t2", "name": "Triangle", "visible": True,
                "samples": {first: {"visible": True, "sub_regions": [{
                    "id": "t2s", "name": "1", "visible": True,
                    "kind": "region", "in": triangle, "out": [],
                }]}},
            },
        ],
    }
    channels = {
        "t1": {"downstream_visible": True, "files": {}},
        "t2": {"downstream_visible": True, "files": {}},
    }
    _regions._region_store_save(ctx, live, store)
    params["channels"] = channels
    rel = _data_files._module_rel(ctx, "rt-1", "case_regions.parquet")
    abs_path = ctx.project.path / rel
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    values = {}
    x = frame["x"].to_numpy(dtype="float64")
    y = frame["y"].to_numpy(dtype="float64")
    for region in store["regions"]:
        parts = [
            {"in": sub.get("in") or [], "out": sub.get("out") or []}
            for sub in region["samples"][first]["sub_regions"]
        ]
        values[region["name"]] = region_parts_mask(parts, x, y).astype(
            "int8"
        )
    pd.DataFrame(values).to_parquet(abs_path, index=False)
    params["outputs"] = {
        first: {
            "rel": rel,
            "columns": ["Square", "Triangle"],
            "signature": _regions._region_table_signature(
                store, channels, first
            ),
        },
    }
    ctx.project.save()
    return store, values


@harness.case("mod.region_size.table_regions", "L4", "region_size",
              tags=("fast",))
def table_region_areas() -> None:
    """Table Regions are listed with their axes and measured per Area mode."""
    project, first, second, frame = _table_project("region_size_table")
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        _store, masks = _write_table_outputs(ctx, first, frame)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        options = _rs_page._rs_region_options(ctx, "rs-1")
        harness.eq(
            sorted(item["label"] for item in options),
            ["Square", "Triangle"],
        )
        harness.check(
            all(item["kind"] == "region_table" for item in options),
            "table Regions report their kind",
        )
        harness.eq(options[0]["axes"], {"x": "x", "y": "y"},
                   "table Regions report their X/Y columns")
        page._rs_options = options
        page._rs_selected = [item["key"] for item in options]
        page._rs_files = [first, second]
        _rs_page._rs_rebuild_panels(ctx, page)
        harness.check(
            page._rs_area_events.isEnabled()
            and page._rs_area_coordinate.isEnabled(),
            "table Area choices enable for table Regions",
        )
        harness.eq(page._rs_table_area, "coordinate_area")
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="table Region Size",
        )
        harness.pump(300)
        rows = page._rs_pending["rows"]
        harness.eq(len(rows), 4, "NA rows stay for a file without a Sample")
        by = {(row["region_label"], row["sample"]): row for row in rows}
        harness.eq(by[("Square", first)]["kind"], "coordinate_area")
        harness.eq(by[("Square", first)]["value"], 100.0)
        harness.eq(by[("Triangle", first)]["value"], 50.0)
        harness.eq(by[("Square", first)]["x"], "x")
        harness.eq(by[("Square", first)]["y"], "y")
        harness.check(
            by[("Square", second)]["value"] is None,
            "a table Region with no Sample on a file is NA",
        )
        table = page._rs_table
        square_row = next(
            index for index, row in enumerate(rows)
            if row["region_label"] == "Square" and row["sample"] == first
        )
        harness.eq(table.item(square_row, 1).text(), "Square")
        harness.eq(table.item(square_row, 3).text(), "x")
        harness.eq(table.item(square_row, 4).text(), "y")
        harness.eq(table.item(square_row, 5).text(), "100")
        harness.eq(
            table.item(
                next(
                    index for index, row in enumerate(rows)
                    if row["region_label"] == "Square"
                    and row["sample"] == second
                ),
                5,
            ).text(),
            "NA",
        )

        # Switching to Events clears the pending table and counts events.
        page._rs_area_events.setChecked(True)
        harness.pump(100)
        harness.check(page._rs_pending is None,
                      "an Area change discards the old measurement")
        harness.eq(page._rs_params.get("table_area"), "events")
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="table Region Size (events)",
        )
        harness.pump(300)
        by = {
            (row["region_label"], row["sample"]): row
            for row in page._rs_pending["rows"]
        }
        harness.eq(by[("Square", first)]["kind"], "events")
        harness.eq(
            by[("Square", first)]["value"], int(masks["Square"].sum())
        )
        harness.eq(
            by[("Triangle", first)]["value"], int(masks["Triangle"].sum())
        )

        # Save, reopen: the Area setting and the long table come back.
        _rs_page._rs_save(ctx, page)
        ctx._close_module_page(page)
        harness.pump(150)
        window._open_module("rs-1", "region_size", "Region Size")
        harness.pump(400)
        reopened = window.tabs.currentWidget()
        harness.eq(reopened._rs_table_area, "events")
        harness.check(reopened._rs_area_events.isChecked(),
                      "the Area setting is restored")
        harness.eq(reopened._rs_table.rowCount(), 4)
        harness.check(
            any(
                reopened._rs_table.item(row, 5).text()
                == str(int(masks["Square"].sum()))
                for row in range(reopened._rs_table.rowCount())
            ),
            "the saved Events values are restored",
        )
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.migrate", "L4", "region_size",
              tags=("fast",))
def migrate_old_outputs() -> None:
    """An old File × Region matrix opens as long rows with pixel areas."""
    project, _region_task, rsize, first, _second = _two_file_project(
        "region_size_migrate"
    )
    rsize["params"]["outputs"] = {
        "files": [first],
        "file_labels": ["nuclei.tif"],
        "regions": [{"key": "reg-1|r1", "label": "A"}],
        "values": {first: {"reg-1|r1": 123}},
    }
    project.save()
    window = e2e.open_window(project)
    try:
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        outputs = page._rs_params.get("outputs") or {}
        harness.check("rows" in outputs, "old results migrate to long rows")
        harness.eq(len(outputs["rows"]), 1)
        row = outputs["rows"][0]
        harness.eq(row["value"], 123)
        harness.eq(row["kind"], "pixels")
        harness.eq(row["x"], "x")
        harness.eq(row["y"], "y")
        harness.eq(page._rs_table.item(0, 1).text(), "A")
        harness.eq(page._rs_table.item(0, 2).text(), "nuclei.tif")
        harness.eq(page._rs_table.item(0, 5).text(), "123")
    finally:
        e2e.close_window(window)


def _stub_boolean_dialog(first_key, op, other_keys):
    """A stand-in for _RSBooleanDialog that returns one definition."""

    class _Stub:
        def __init__(self, _ctx, _page):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def definition(self):
            return {
                "first": first_key,
                "op": op,
                "others": list(other_keys),
            }

    return _Stub


@harness.case("mod.region_size.boolean_dialog", "L4", "region_size",
              tags=("fast",))
def boolean_dialog_flow() -> None:
    """The Boolean dialog offers compatible Regions and returns a definition."""
    from smage.widgets import picker as _widgets_picker

    project, region_task, _rs_task, first, second = _two_file_project(
        "region_size_bool_dialog"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        region_task = _write_store(ctx, region_task, first, second)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_options = _rs_page._rs_region_options(ctx, "rs-1")
        by_label = {item["label"]: item["key"] for item in page._rs_options}
        page._rs_selected = [by_label["A"], by_label["B"]]
        _rs_page._rs_rebuild_panels(ctx, page)

        split = page._rs_regions_split
        harness.eq(split.count(), 3, "Regions | Boolean regions | Area")
        harness.check(page._rs_boolean_list is not None)
        harness.check(page._rs_boolean_add_btn.isEnabled(),
                      "two selected Regions allow a Boolean Region")

        dialog = _rs_page._RSBooleanDialog(ctx, page)
        try:
            harness.eq(dialog._first.count(), 2)
            dialog._first.setCurrentIndex(dialog._first.findData(by_label["A"]))
            original_pick = _widgets_picker._pick_items_dialog
            _widgets_picker._pick_items_dialog = lambda *a, **k: ["B"]
            try:
                dialog._choose_others()
            finally:
                _widgets_picker._pick_items_dialog = original_pick
            dialog._op.setCurrentIndex(dialog._op.findData("or"))
            definition = dialog.definition()
            harness.eq(definition["first"], by_label["A"])
            harness.eq(definition["op"], "or")
            harness.eq(definition["others"], [by_label["B"]])
            harness.eq(dialog._others.count(), 1)
            harness.check(dialog._ok.isEnabled(), "the dialog can be accepted")
        finally:
            dialog.deleteLater()

        original_dialog = _rs_page._RSBooleanDialog
        _rs_page._RSBooleanDialog = _stub_boolean_dialog(
            by_label["A"], "or", [by_label["B"]]
        )
        try:
            _rs_page._rs_add_boolean(ctx, page)
        finally:
            _rs_page._RSBooleanDialog = original_dialog
        harness.eq(len(page._rs_booleans), 1)
        harness.eq(page._rs_booleans[0]["name"], "A OR (B)")
        harness.eq(page._rs_boolean_list.count(), 1)
        harness.eq(
            len(page._rs_params.get("boolean_regions") or []), 1,
            "the definition is stored with the module",
        )
        harness.check(page._rs_boolean_del_btn.isEnabled(),
                      "the new Boolean Region is selected")
        page._rs_boolean_list.setCurrentRow(-1)
        harness.check(not page._rs_boolean_del_btn.isEnabled(),
                      "Delete needs a selected Boolean Region")
        page._rs_boolean_list.setCurrentRow(0)
        harness.check(page._rs_boolean_del_btn.isEnabled())
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.boolean_image", "L4", "region_size",
              tags=("fast",))
def boolean_image_regions() -> None:
    """AND / OR / NOT over Image Regions; missing components are empty."""
    project, region_task, _rs_task, first, second = _two_file_project(
        "region_size_bool_image"
    )
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        region_task = _write_store(ctx, region_task, first, second)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_options = _rs_page._rs_region_options(ctx, "rs-1")
        by_label = {item["label"]: item["key"] for item in page._rs_options}
        page._rs_selected = [by_label["A"], by_label["B"]]
        _rs_page._rs_rebuild_panels(ctx, page)
        channels = region_task["params"]["channels"]
        a_pixels = int(channels["r1"]["files"][first]["pixels"])
        b_pixels = int(channels["r2"]["files"][first]["pixels"])
        harness.check(a_pixels > 0 and b_pixels > 0, "fixture masks exist")

        original_dialog = _rs_page._RSBooleanDialog
        for op, name in (("or", "A OR (B)"), ("and", "A AND (B)"),
                         ("not", "A NOT (B)")):
            _rs_page._RSBooleanDialog = _stub_boolean_dialog(
                by_label["A"], op, [by_label["B"]]
            )
            try:
                _rs_page._rs_add_boolean(ctx, page)
            finally:
                _rs_page._RSBooleanDialog = original_dialog
            harness.eq(page._rs_booleans[-1]["name"], name)
            page._rs_boolean_list.setCurrentRow(
                page._rs_boolean_list.count() - 1
            )

        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="Boolean image Region calculation",
        )
        harness.pump(400)
        rows = page._rs_pending["rows"]
        by = {
            (row["region_label"], row["sample"]): row for row in rows
        }
        harness.eq(
            by[("A OR (B)", first)]["value"], a_pixels + b_pixels,
            "OR is the union of both masks",
        )
        harness.eq(
            by[("A AND (B)", first)]["value"], 0,
            "AND of disjoint Regions is empty",
        )
        harness.eq(
            by[("A NOT (B)", first)]["value"], a_pixels,
            "NOT subtracts the other Regions",
        )
        for label in ("A OR (B)", "A AND (B)", "A NOT (B)"):
            harness.eq(by[(label, first)]["kind"], "pixels")
            harness.eq(by[(label, second)]["value"], 0,
                       "a missing component is the empty set")
        log = page._rs_log.toPlainText()
        harness.check("missing Region 'B'" in log,
                      "a missing component is logged: " + log[-300:])

        # A component that is no longer selected marks the Boolean invalid
        # and is skipped with a warning.
        page._rs_selected = [by_label["A"]]
        _rs_page._rs_rebuild_panels(ctx, page)
        harness.check(
            "(missing region)" in page._rs_boolean_list.item(0).text(),
            "the Boolean list flags the missing Region",
        )
        with harness.patch_dialogs(
            _rs_page, warning=QMessageBox.StandardButton.Ok
        ):
            _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="calculation with skipped Boolean Regions",
        )
        harness.pump(300)
        labels = {row["region_label"] for row in page._rs_pending["rows"]}
        harness.check(
            not any(label.startswith("Boolean") for label in labels),
            "skipped Boolean Regions add no rows",
        )
        harness.check(
            "Skipped A OR (B)" in page._rs_log.toPlainText(),
            "the skipped Boolean Region is logged",
        )

        # Delete a Boolean Region and save the definitions with the table.
        page._rs_selected = [by_label["A"], by_label["B"]]
        _rs_page._rs_rebuild_panels(ctx, page)
        page._rs_boolean_list.setCurrentRow(0)
        _rs_page._rs_delete_boolean(ctx, page)
        harness.eq(len(page._rs_booleans), 2)
        harness.eq(page._rs_boolean_list.count(), 2)
        page._rs_boolean_list.setCurrentRow(0)
        _rs_page._rs_delete_boolean(ctx, page)
        harness.eq(len(page._rs_booleans), 1)
        harness.eq(page._rs_booleans[0]["op"], "not",
                   "the last Boolean Region stays")
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="recalculation after deleting Boolean Regions",
        )
        harness.pump(300)
        _rs_page._rs_save(ctx, page)
        stored = page._rs_params.get("boolean_regions") or []
        harness.eq(len(stored), 1)
        harness.eq(stored[0]["op"], "not")
        saved_rows = len(page._rs_params["outputs"]["rows"])
        harness.eq(saved_rows, 6, "2 Regions + 1 Boolean × 2 samples")

        # Reopening restores the Boolean Region and its rows in the table.
        ctx._close_module_page(page)
        harness.pump(150)
        window._open_module("rs-1", "region_size", "Region Size")
        harness.pump(400)
        reopened = window.tabs.currentWidget()
        harness.eq(len(reopened._rs_booleans), 1)
        harness.eq(reopened._rs_boolean_list.count(), 1)
        harness.eq(reopened._rs_table.rowCount(), saved_rows)
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.boolean_table", "L4", "region_size",
              tags=("fast",))
def boolean_table_regions() -> None:
    """Table Boolean Regions use exact coordinate areas or event counts."""
    project, first, second, frame = _table_project("region_size_bool_table")
    window = e2e.open_window(project)
    try:
        ctx = window._ctx
        _store, masks = _write_table_outputs(ctx, first, frame)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_options = _rs_page._rs_region_options(ctx, "rs-1")
        by_label = {item["label"]: item["key"] for item in page._rs_options}
        page._rs_selected = [by_label["Square"], by_label["Triangle"]]
        page._rs_files = [first, second]
        _rs_page._rs_rebuild_panels(ctx, page)

        original_dialog = _rs_page._RSBooleanDialog
        for op in ("or", "and", "not"):
            _rs_page._RSBooleanDialog = _stub_boolean_dialog(
                by_label["Square"], op, [by_label["Triangle"]]
            )
            try:
                _rs_page._rs_add_boolean(ctx, page)
            finally:
                _rs_page._RSBooleanDialog = original_dialog

        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="Boolean table coordinate areas",
        )
        harness.pump(400)
        by = {
            (row["region_label"], row["sample"]): row
            for row in page._rs_pending["rows"]
        }
        harness.eq(page._rs_table_area, "coordinate_area")
        names = [item["name"] for item in page._rs_booleans]
        harness.eq(names, ["Square OR (Triangle)", "Square AND (Triangle)",
                           "Square NOT (Triangle)"])
        harness.eq(by[(names[0], first)]["kind"], "coordinate_area")
        harness.eq(by[(names[0], first)]["value"], 150.0,
                   "OR coordinate area is the union (100 + 50)")
        harness.eq(by[(names[1], first)]["value"], 0.0,
                   "AND coordinate area of disjoint Regions is 0")
        harness.eq(by[(names[2], first)]["value"], 100.0,
                   "NOT coordinate area is Square minus Triangle")
        for name in names:
            harness.eq(
                by[(name, second)]["value"], 0.0,
                "a missing Table Region Sample is the empty set",
            )
        harness.check(
            "missing Region" in page._rs_log.toPlainText(),
            "missing table components are logged",
        )

        # Events counts the boolean columns instead of polygon areas.
        page._rs_area_events.setChecked(True)
        harness.pump(150)
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=30,
            message="Boolean table event counts",
        )
        harness.pump(400)
        by = {
            (row["region_label"], row["sample"]): row
            for row in page._rs_pending["rows"]
        }
        square_events = int(masks["Square"].sum())
        triangle_events = int(masks["Triangle"].sum())
        harness.eq(by[(names[0], first)]["kind"], "events")
        harness.eq(
            by[(names[0], first)]["value"],
            square_events + triangle_events,
            "OR events are the union of the converted columns",
        )
        harness.eq(by[(names[1], first)]["value"], 0,
                   "AND events of disjoint Regions is 0")
        harness.eq(by[(names[2], first)]["value"], square_events,
                   "NOT events keep the Square events")
    finally:
        e2e.close_window(window)


@harness.case("mod.region_size.progressive_cancel", "L4", "region_size",
              tags=("fast",))
def progressive_table_and_cancel() -> None:
    """The table fills file by file; Cancel aborts without storing a table."""
    import time

    project, region_task, _rs_task, first, second = _two_file_project(
        "region_size_progressive"
    )
    window = e2e.open_window(project)
    original = _rs_page._RegionSizeWorker._file_values
    try:
        ctx = window._ctx
        region_task = _write_store(ctx, region_task, first, second)
        page = e2e.open_page(window, "rs-1", "region_size", "Region Size")
        page._rs_options = _rs_page._rs_region_options(ctx, "rs-1")
        by_label = {item["label"]: item["key"] for item in page._rs_options}
        page._rs_selected = [by_label["A"]]
        _rs_page._rs_rebuild_panels(ctx, page)

        def slow(*args, **kwargs):
            time.sleep(0.5)
            return original(*args, **kwargs)

        _rs_page._RegionSizeWorker._file_values = staticmethod(slow)
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is not None
            and page._rs_state.get("done", 0) >= 1,
            timeout=20, message="the first file to finish",
        )
        harness.pump(150)
        outputs = page._rs_pending
        harness.check(outputs is not None, "a table exists while running")
        done_rows = [
            row for row in outputs["rows"] if row["sample"] == first
        ]
        pending_rows = [
            row for row in outputs["rows"] if row["sample"] == second
        ]
        harness.check(
            done_rows and all(
                row["value"] is not _rs_page._PENDING_VALUE
                for row in done_rows
            ),
            "the finished file's cells are filled",
        )
        harness.check(
            pending_rows and all(
                row["value"] is _rs_page._PENDING_VALUE
                for row in pending_rows
            ),
            "the unread file's cells stay pending",
        )
        pending_index = next(
            index for index, row in enumerate(outputs["rows"])
            if row["sample"] == second
        )
        harness.eq(
            page._rs_table.item(pending_index, 5).text(), "…",
            "the table marks files it has not read yet",
        )
        harness.check(
            not page._rs_save_btn.isEnabled(),
            "Save stays off while the calculation runs",
        )

        _rs_page._rs_cancel_calculation(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None, timeout=20,
            message="the cancelled calculation to stop",
        )
        harness.pump(200)
        harness.check(
            page._rs_pending is None, "a cancelled run stores no table"
        )
        harness.check(
            "cancelled" in page._rs_status.text().lower(),
            page._rs_status.text(),
        )
        harness.check(not page._rs_cancel_btn.isEnabled())
        harness.check(
            page._rs_calculate_btn.isEnabled(),
            "Calculate is available again after cancelling",
        )
        harness.check(not page._rs_save_btn.isEnabled())

        # The worker keeps working after a cancel.
        _rs_page._RegionSizeWorker._file_values = staticmethod(original)
        _rs_page._rs_start_calculate(ctx, page)
        harness.wait_for(
            lambda: page._rs_state is None and page._rs_pending is not None,
            timeout=30, message="a calculation after cancelling",
        )
        harness.check(page._rs_pending is not None)
        harness.check(
            all(
                row["value"] is not _rs_page._PENDING_VALUE
                for row in page._rs_pending["rows"]
            ),
            "the finished table has no pending cells",
        )
    finally:
        _rs_page._RegionSizeWorker._file_values = staticmethod(original)
        e2e.close_window(window)


@harness.case(
    "mod.region_size.copy_keys", "L4", "region_size", tags=("fast",)
)
def pasted_region_keys_follow_new_tasks() -> None:
    """Region Size's task|region keys are remapped when a branch is pasted."""
    from smage.data import gate_refs

    params = {
        "regions": ["gating-old|r1", "gating-keep|r2"],
        "boolean_regions": [{
            "first": "gating-old|r1",
            "others": ["gating-keep|r2", "x|y"],
        }],
    }
    gate_refs.remap_region_size_keys(
        params, {"gating-old": "gating-new"}
    )
    harness.eq(
        params["regions"], ["gating-new|r1", "gating-keep|r2"],
    )
    harness.eq(
        params["boolean_regions"][0]["first"], "gating-new|r1"
    )
    harness.eq(
        params["boolean_regions"][0]["others"],
        ["gating-keep|r2", "x|y"],
    )


if __name__ == "__main__":
    raise SystemExit(harness.main())
