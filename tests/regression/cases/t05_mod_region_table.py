"""L4: Region (table) — the Region page as its own module type.

The table module starts as a copy of the image Region page, so these checks
cover the wiring that makes it a separate module: its own task type, its own
store, and an independent tab next to the image Region module.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402

import numpy as np  # noqa: E402

from smage.app import workflow_tree  # noqa: E402
from smage.data import regions as _data_regions  # noqa: E402


def _open(case_id: str, image_region: bool = False):
    tasks = [harness.task_def(
        "region_table", task_id="rt-1", name="Region (table)"
    )]
    if image_region:
        tasks.append(harness.task_def("region", task_id="r-1", name="Region"))
    project = harness.new_project(case_id, rows=300, tasks=tasks)
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("rt-1", "region_table", "Region (table)")
    harness.pump(400)
    return window, project, window.tabs.currentWidget()


@harness.case("mod.region_table.page", "L4", "region_table", tags=("fast",))
def page_opens() -> None:
    """The module opens as its own type with the copied Region page."""
    from PySide6.QtWidgets import QHeaderView

    window, project, page = _open("region_table_page")
    try:
        # The Regions tree columns are draggable and start at 4:1:2:1:1.
        header = page._region_tree.header()
        harness.check(
            all(
                header.sectionResizeMode(column)
                == QHeaderView.ResizeMode.Interactive
                for column in range(5)
            ),
            "every Regions column can be dragged",
        )
        widths = [page._region_tree.columnWidth(c) for c in range(5)]
        unit = sum(widths) / 9.0
        harness.check(
            all(
                abs(width / unit - ratio) < 0.6
                for width, ratio in zip(widths, (4, 1, 2, 1, 1))
            ),
            f"column widths follow 4:1:2:1:1: {widths}",
        )
        harness.check(
            page.property("task_id") == "rt-1", "the tab shows the task"
        )
        harness.eq(window.tabs.tabText(window.tabs.currentIndex()),
                   "Region (table)")
        harness.check(
            hasattr(page, "_region_store") and hasattr(page, "_region_files"),
            "the module builds the Region page",
        )
        harness.eq(
            workflow_tree.TASK_TYPES["region_table"][0], "Region (table)"
        )
        harness.check(
            "region_table" in workflow_tree.ADDABLE_TYPES,
            "the Add Module dialog offers Region (table)",
        )
        store_path = _data_regions._region_store_path(
            window._ctx, {"id": "rt-1", "type": "region_table"}
        )
        harness.check(
            store_path is not None
            and "Module" in store_path.parts
            and store_path.name == "regions.json",
            f"the store lives in the module folder: {store_path}",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.store", "L4", "region_table", tags=("fast",)
)
def store_is_per_module() -> None:
    """The table module keeps its own Region store, next to image Regions."""
    window, project, page = _open("region_table_store", image_region=True)
    try:
        ctx = window._ctx
        table_task = ctx._find_task_by_id("rt-1")
        harness.check(
            table_task is not None
            and table_task.get("type") == "region_table",
            "the table task exists",
        )
        harness.check(
            table_task.get("type") in _data_regions.REGION_TASK_TYPES,
            "the Region store accepts the table type",
        )
        store = page._region_store
        harness.check(
            isinstance(store, dict) and "regions" in store,
            "the page loaded its own store",
        )
        store_path = _data_regions._region_store_path(ctx, table_task)
        harness.check(
            store_path is not None
            and str(store_path.parent).endswith("rt-1"),
            f"the store lives in the module folder: {store_path}",
        )
        # The image Region module keeps a separate store and task.
        image_task = ctx._find_task_by_id("r-1")
        harness.check(
            image_task is not None and image_task.get("type") == "region",
            "the image Region module is untouched",
        )
        harness.check(
            _data_regions._region_store_path(ctx, image_task)
            != store_path,
            "the two modules do not share a store file",
        )
    finally:
        harness.close_window(window)


def _grid_case(case_id: str, two_files: bool = False):
    """A 100x100 grid with one bright patch (x 20–39, y 60–79)."""
    import numpy as np
    import pandas as pd

    n = 100
    x = np.tile(np.arange(n), n)
    y = np.repeat(np.arange(n), n)
    signal = np.full(n * n, 10.0)
    bright = (x >= 20) & (x < 40) & (y >= 60) & (y < 80)
    signal[bright] = 1000.0
    frame = pd.DataFrame({
        "x": x.astype("int32"),
        "y": y.astype("int32"),
        "FL1-A": signal.astype("float32"),
    })
    project = harness.new_project(case_id, rows=len(frame), tasks=[harness.task_def(
        "region_table", task_id="rt-1", name="Region (table)",
        children=[harness.task_def("gating", task_id="g-1", name="Gating")],
    )])
    parquet = project.data_dir / "case.parquet"
    frame.to_parquet(parquet, index=False)
    columns = {parquet.name: list(frame.columns)}
    processed = project.workflow["tasks"][0].setdefault("params", {}).get(
        "processed"
    ) or []
    if two_files:
        second = project.data_dir / "second.parquet"
        frame.to_parquet(second, index=False)
        columns[second.name] = list(frame.columns)
        processed.append({
            "name": "second.fcs",
            "source": "",
            "parquet": str(second),
            "rows": int(len(frame)),
        })
        project.workflow["tasks"][0]["params"]["processed"] = processed
    project.save_columns(columns)
    project.save()
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("rt-1", "region_table", "Region (table)")
    harness.pump(300)
    page = window.tabs.currentWidget()
    ctx = window._ctx
    from smage.modules.region_table import page as rt

    page._region_files = [str(parquet)]
    page._region_store["files"] = [str(parquet)]
    page._region_preview["file"] = str(parquet)
    page._region_detect_files = [str(parquet)]
    page._region_axes.update({
        "x": "x", "y": "y",
        "x_scale": {"method": "linear"},
        "y_scale": {"method": "linear"},
    })
    page._region_detect.update({
        "signal": "FL1-A", "grid_w": 50, "grid_h": 50,
        "range_lo": 0.1, "range_hi": 99.9, "cutoff_top": 10.0,
        "min_events": 1, "smooth": 0.0, "expand": 0,
        "fill_holes": True, "fill_max_area": 0,
        "min_area": 2, "tolerance": 0.0,
        "threshold_mode": "otsu", "percentile": 70.0, "threshold": 0.0,
    })
    rt._region_rebuild_axes(ctx, page)
    rt._region_rebuild_files(ctx, page)
    rt._region_rebuild_detect_panel(ctx, page)
    rt._region_switch_file(ctx, page, str(parquet))
    # The preview reads a sampled pool; under load it may still be building
    # when the switch returns, so wait for the scatter instead of assuming a
    # fixed delay is enough.
    harness.wait_for(
        lambda: getattr(page, "_region_scatter_item", None) is not None,
        timeout=30, message="the preview scatter to be drawn",
    )
    return window, project, page, ctx, str(parquet), rt


@harness.case(
    "mod.region_table.detect_convert", "L4", "region_table", tags=("fast",)
)
def detect_and_convert() -> None:
    """Detection finds the bright patch and Convert publishes its column."""
    import numpy as np

    window, _project, page, ctx, parquet, rt = _grid_case("rt_detect")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        regions = page._region_store.get("regions") or []
        harness.check(len(regions) == 1, f"one Region was created: {len(regions)}")
        region = regions[0]
        sample = (region.get("samples") or {}).get(parquet)
        harness.check(sample is not None, "the file has a Sample")
        subs = sample.get("sub_regions") or []
        harness.check(bool(subs), "the bright patch became sub-region(s)")
        xs = [point[0] for sub in subs for ring in sub.get("in") or [] for point in ring]
        ys = [point[1] for sub in subs for ring in sub.get("in") or [] for point in ring]
        harness.check(
            15.0 <= min(xs) and max(xs) <= 45.0,
            f"x extent is around the patch: {min(xs)}…{max(xs)}",
        )
        harness.check(
            55.0 <= min(ys) and max(ys) <= 85.0,
            f"y extent is around the patch: {min(ys)}…{max(ys)}",
        )
        # A cell's value is the median of its signals above the top-10%
        # cut-off; the bright patch passes and the background does not.
        harness.check(
            all(len(ring) >= 3 for sub in subs for ring in sub.get("in") or []),
            "rings are polygons in data coordinates",
        )

        rt._region_convert_channel(ctx, page, region["id"])
        harness.wait_for(
            lambda: page._region_channel_state is None, timeout=60,
            message="conversion to finish",
        )
        rt._region_set_downstream_visible(ctx, page, region["id"], True)
        harness.pump(200)
        columns = ctx._column_data("g-1", parquet, [region["name"]])
        harness.check(
            region["name"] in columns,
            "the converted Region is a downstream column",
        )
        values = np.asarray(columns[region["name"]])
        inside = values > 0
        # The patch holds 400 events; smoothing and the cell-sized polygon
        # add a border, so the column covers them plus a margin.
        # Marching squares rounds the mask's corners by half a cell, so a
        # few corner points of the synthetic patch fall outside the traced
        # polygon; the rest of the patch must be inside.
        harness.check(
            380 <= int(inside.sum()) <= 900,
            f"the patch events are inside: {int(inside.sum())}",
        )
        x = ctx._column_data("g-1", parquet, ["x"])["x"]
        y = ctx._column_data("g-1", parquet, ["y"])["y"]
        harness.check(
            bool(np.all((x[inside] >= 14) & (x[inside] < 46))),
            "no inside row lies outside the patch margin in x",
        )
        harness.check(
            bool(np.all((y[inside] >= 54) & (y[inside] < 86))),
            "no inside row lies outside the patch margin in y",
        )
        # A patch centre is inside; a far corner is not.
        centre = (x == 30) & (y == 70)
        corner = (x == 0) & (y == 0)
        harness.check(bool(inside[centre][0]), "the patch centre is inside")
        harness.check(not bool(inside[corner][0]), "a far corner is outside")
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.axis_column", "L4", "region_table", tags=("fast",)
)
def axis_column_clears_regions() -> None:
    """Changing an axis column asks first, then clears the Region tree."""
    from PySide6.QtWidgets import QMessageBox

    window, _project, page, ctx, parquet, rt = _grid_case("rt_axis")
    try:
        rt._region_add_region(ctx, page)
        region = page._region_store["regions"][-1]
        region.setdefault("samples", {})[parquet] = {
            "visible": True, "sub_regions": [],
        }
        combo = page._region_axes_combos["x"]
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(["x", "y", "FL1-A"])
        combo.setCurrentIndex(0)
        combo.blockSignals(False)
        with harness.patch_dialogs(
            rt, question=QMessageBox.StandardButton.Yes
        ):
            combo.setCurrentIndex(2)
        harness.pump(100)
        harness.check(
            not page._region_store.get("regions"),
            "changing the X column cleared the Regions",
        )
        harness.check(
            page._region_axes.get("x") == "FL1-A",
            "the new axis column is in use",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.gate_geometry", "L4", "region_table", tags=("fast",)
)
def gate_geometry_roundtrip() -> None:
    """Gates live in data coordinates and draw in the transformed plane."""
    window, _project, page, ctx, _parquet, rt = _grid_case("rt_gate")
    try:
        page._region_axes["x_scale"] = {"method": "log10"}
        page._region_axes["y_scale"] = {"method": "linear"}
        gate = {"type": "rect", "pos": [2.0, 3.0], "size": [5.0, 7.0]}
        plot = rt._region_gate_plot_geometry(page, gate)
        back = rt._region_gate_data_geometry(page, plot)
        harness.check(
            abs(back["pos"][0] - 2.0) < 1e-9
            and abs(back["pos"][1] - 3.0) < 1e-9
            and abs(back["size"][0] - 5.0) < 1e-9
            and abs(back["size"][1] - 7.0) < 1e-9,
            f"rect gate round-trips: {back}",
        )
        polygon = {
            "type": "polygon",
            "points": [[2.0, 2.0], [10.0, 2.0], [10.0, 20.0], [2.0, 20.0]],
        }
        plot = rt._region_gate_plot_geometry(page, polygon)
        back = rt._region_gate_data_geometry(page, plot)
        harness.check(
            np.allclose(back["points"], polygon["points"]),
            f"polygon gate round-trips: {back['points']}",
        )
        harness.check(
            abs(plot["points"][1][0] - 1.0) < 1e-9,
            "the x axis is drawn in log10 space",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.persistence", "L4", "region_table", tags=("fast",)
)
def persistence() -> None:
    """Save, close and reopen keeps the Regions, axes and converted column."""
    window, _project, page, ctx, parquet, rt = _grid_case("rt_persist")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        region = (page._region_store.get("regions") or [])[0]
        rt._region_convert_channel(ctx, page, region["id"])
        harness.wait_for(
            lambda: page._region_channel_state is None, timeout=60,
            message="conversion to finish",
        )
        rt._region_set_downstream_visible(ctx, page, region["id"], True)
        rt._region_set_image_levels(ctx, page, 500.0, 1200.0)
        harness.pump(150)
        rt._region_save_now(ctx, page)
        ctx._close_module_page(page)
        harness.pump(150)
        window._open_module("rt-1", "region_table", "Region (table)")
        harness.pump(400)
        reopened = window.tabs.currentWidget()
        harness.check(
            reopened is not page,
            "the module was reopened as a new page",
        )
        regions = reopened._region_store.get("regions") or []
        harness.check(len(regions) == 1, "the Region tree was restored")
        harness.check(
            reopened._region_axes.get("x") == "x"
            and reopened._region_axes.get("y") == "y",
            "the axes were restored",
        )
        harness.check(
            reopened._region_detect.get("grid_w") == 50,
            "the detection settings were restored",
        )
        harness.check(
            reopened._region_preview.get("channel") == "FL1-A"
            and reopened._region_preview.get("channel_max") == 1200.0,
            "the preview channel and its levels were restored",
        )
        exposed = ctx._region_table_applied_columns("g-1", parquet)
        harness.check(
            regions[0]["name"] in exposed,
            "the converted column is still published downstream",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.plot_channel", "L4", "region_table", tags=("fast",)
)
def plot_channel() -> None:
    """Plot settings choose the colour channel and its Min/Max window."""
    from PySide6.QtWidgets import QPushButton

    window, _project, page, ctx, _parquet, rt = _grid_case("rt_plot")
    try:
        combo = page._region_channel_combo
        harness.check(
            combo.currentText() == "FL1-A",
            f"the preview channel defaults to a non-axis column: "
            f"{combo.currentText()}",
        )
        item = page._region_scatter_item
        harness.check(item is not None, "the scatter was drawn")
        brushes = item.data["brush"]
        distinct = len({id(brush) for brush in brushes})
        harness.check(
            distinct >= 2,
            f"points are coloured by the channel: {distinct} colour(s)",
        )
        # A window above every value maps all points to one colour, so the
        # Min/Max fields really drive the colour range.
        rt._region_set_image_levels(ctx, page, 5000.0, 6000.0)
        harness.pump(200)
        item = page._region_scatter_item
        brushes = item.data["brush"]
        harness.check(
            len({id(brush) for brush in brushes}) == 1,
            "a Min/Max window above the data clamps every point",
        )
        buttons = [b.text() for b in page.findChildren(QPushButton)]
        harness.check("Auto set" in buttons, "the Auto set button exists")
        harness.check("Reset" in buttons, "the Reset button exists")
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.detect_files", "L4", "region_table", tags=("fast",)
)
def detect_files_subset() -> None:
    """Detection runs only on the files chosen in the Detect panel."""
    window, _project, page, ctx, parquet, rt = _grid_case(
        "rt_files", two_files=True
    )
    try:
        second = str(Path(parquet).parent / "second.parquet")
        page._region_files = [parquet, second]
        page._region_store["files"] = [parquet, second]
        page._region_detect_files = [second]
        page._region_detect["files"] = [second]
        rt._region_rebuild_files(ctx, page)
        rt._region_rebuild_detect_panel(ctx, page)
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        region = page._region_store["regions"][-1]
        samples = list((region.get("samples") or {}).keys())
        harness.check(
            samples == [second],
            f"only the chosen file has a Sample: {samples}",
        )
        harness.check(
            page._region_detect_files_btn is not None
            and "1 / 2" in page._region_detect_files_btn.text(),
            f"the button shows the subset: "
            f"{page._region_detect_files_btn.text()}",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.show_toggle", "L4", "region_table", tags=("fast",)
)
def show_toggle() -> None:
    """Hiding a Region removes its overlay and nothing accumulates."""
    from PySide6.QtWidgets import QGraphicsPathItem

    window, _project, page, ctx, parquet, rt = _grid_case("rt_show")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        harness.check(
            bool(page._region_overlay_items), "the Region has an overlay"
        )
        region = page._region_store["regions"][-1]
        region["visible"] = False
        rt._region_render_overlays(ctx, page)
        harness.check(
            not page._region_overlay_items,
            "unchecking Show removes the overlay items",
        )
        paths = [
            item for item in page._region_viewbox.childItems()
            if isinstance(item, QGraphicsPathItem)
        ]
        harness.check(not paths, f"no stale overlay is left: {len(paths)}")
        # Re-rendering must not stack another copy of the overlay.
        region["visible"] = True
        rt._region_render_overlays(ctx, page)
        first = len(page._region_overlay_items)
        rt._region_render_image(ctx, page)
        harness.pump(150)
        harness.check(
            len(page._region_overlay_items) <= first,
            f"a re-render does not add copies: {len(page._region_overlay_items)}"
            f" vs {first}",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.axes_linear", "L4", "region_table", tags=("fast",)
)
def axes_linear() -> None:
    """The Axes panel offers columns only (no display transform)."""
    window, _project, page, ctx, _parquet, rt = _grid_case("rt_linear")
    try:
        harness.check(
            page._region_axes.get("x_scale") == {"method": "linear"}
            and page._region_axes.get("y_scale") == {"method": "linear"},
            f"the axes are linear: {page._region_axes}",
        )
        harness.check(
            not getattr(page, "_region_axes_scales", {}),
            "there are no transform combo boxes",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.cell_value", "L4", "region_table", tags=("fast",)
)
def cell_value_modes() -> None:
    """'Median (all events)' uses every event; the cut-off mode does not."""
    window, _project, page, ctx, parquet, rt = _grid_case("rt_cell")
    try:
        detect = page._region_detect
        base = {
            "ctx": ctx,
            "task_id": page._region_task_id,
            "x": "x", "y": "y",
            "x_scale": {"method": "linear"},
            "y_scale": {"method": "linear"},
            "signal": "FL1-A",
            "grid_w": 50, "grid_h": 50,
            "range_lo": 0.1, "range_hi": 99.9,
            "cutoff_top": 10.0,
            "min_events": 1, "smooth": 0.0, "expand": 0,
            "fill_holes": False, "fill_max_area": 0,
            "min_area": 1, "tolerance": 0.5,
            "threshold_mode": "percentile", "percentile": 95.0,
            "threshold": 0.0,
            "gates": [], "per_file": {}, "gate_id": None,
        }
        worker = rt._RegionDetectWorker
        stats_all = {}
        for mode in ("median_all", "median_above"):
            job = dict(base, cell_value=mode)
            parts, error, used, stats = worker._detect_file(
                job, parquet, lambda *a, **k: None
            )
            harness.check(error is None, f"{mode}: {error}")
            stats_all[mode] = stats["cells"]
        # With the 10% cut-off only the bright patch cells remain; using all
        # events also fills the background cells, so many more cells have
        # data.
        harness.check(
            stats_all["median_all"] > stats_all["median_above"],
            f"all events fill more cells: {stats_all}",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.detection_defaults", "L4", "region_table",
    tags=("fast",),
)
def detection_defaults() -> None:
    """New modules start with the cell-table friendly detection defaults."""
    from PySide6.QtWidgets import QComboBox

    window, _project, page = _open("rt_defaults")
    try:
        detect = page._region_detect
        harness.eq(detect.get("cell_value"), "median_all")
        harness.eq(detect.get("threshold_mode"), "percentile")
        harness.check(
            float(detect.get("percentile")) == 95.0,
            f"default percentile: {detect.get('percentile')}",
        )
        harness.eq(int(detect.get("expand")), 1)
        combos = page.findChildren(QComboBox)
        harness.check(
            any(c.findData("median_above") >= 0 for c in combos),
            "the Detect panel offers both cell-value modes",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.grid_show", "L4", "region_table", tags=("fast",)
)
def grid_show() -> None:
    """The Show checkbox draws the detection grid and removes it again."""
    from PySide6.QtWidgets import QCheckBox

    window, _project, page, ctx, parquet, rt = _grid_case("rt_grid")
    try:
        box = next(
            b for b in page.findChildren(QCheckBox) if b.text() == "Show"
        )
        harness.check(not box.isChecked(), "the grid starts hidden")
        harness.check(
            not page._region_grid_items, "no grid item before showing"
        )
        box.setChecked(True)
        harness.pump(400)
        harness.check(
            bool(page._region_grid_items),
            "the grid is drawn after Show is checked",
        )
        geometry = rt._rt_grid_geometry(
            ctx, page._region_task_id, parquet, "x", "y",
            {"method": "linear"}, {"method": "linear"},
            0.1, 99.9, 50, 50,
        )
        rect = page._region_grid_items[0].path().boundingRect()
        harness.check(
            abs(rect.left()
                - (geometry["x_lo"] - geometry["cell_w"])) < 0.2
            and abs(rect.right()
                    - (geometry["x_hi"] + geometry["cell_w"])) < 0.2
            and abs(rect.top()
                    - (geometry["y_lo"] - geometry["cell_h"])) < 0.2
            and abs(rect.bottom()
                    - (geometry["y_hi"] + geometry["cell_h"])) < 0.2,
            f"the grid covers the analysis extent: {rect}",
        )
        box.setChecked(False)
        harness.pump(400)
        harness.check(
            not page._region_grid_items,
            "unchecking Show removes the grid",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.tree_state", "L4", "region_table", tags=("fast",)
)
def tree_state() -> None:
    """The tree remembers expansion and Show state across updates and saves."""
    from PySide6.QtCore import Qt

    window, _project, page, ctx, _parquet, rt = _grid_case("rt_tree")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        tree = page._region_tree
        top = tree.topLevelItem(0)
        harness.check(
            top.isExpanded(),
            "a freshly detected Region is shown expanded",
        )
        tree.collapseItem(top)
        top.setCheckState(1, Qt.CheckState.Unchecked)
        rt._region_rebuild_region_tree(ctx, page)
        top = tree.topLevelItem(0)
        harness.check(
            not top.isExpanded(),
            "a rebuild keeps the row collapsed",
        )
        harness.check(
            top.childCount() == 1
            and rt._region_item_key(top.child(0)) is None,
            "a collapsed Region keeps only the expander placeholder",
        )
        top.setExpanded(True)
        harness.pump(100)
        harness.check(
            top.childCount() > 0,
            "expanding the Region builds its rows",
        )
        tree.collapseItem(top)
        harness.check(
            top.checkState(1) == Qt.CheckState.Unchecked,
            "a rebuild keeps the row unchecked",
        )
        # Adding another Region must not expand or check the first one.
        rt._region_add_region(ctx, page)
        harness.pump(150)
        top = tree.topLevelItem(0)
        harness.check(
            not top.isExpanded()
            and top.checkState(1) == Qt.CheckState.Unchecked,
            "adding a Region leaves the existing row as it was",
        )
        # Save and reopen: both states survive.
        rt._region_save_now(ctx, page)
        ctx._close_module_page(page)
        harness.pump(150)
        window._open_module("rt-1", "region_table", "Region (table)")
        harness.pump(400)
        reopened = window.tabs.currentWidget()
        top = reopened._region_tree.topLevelItem(0)
        harness.check(
            not top.isExpanded(),
            "the collapsed state survives a save and reopen",
        )
        harness.check(
            top.checkState(1) == Qt.CheckState.Unchecked,
            "the unchecked state survives a save and reopen",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.click_keeps_zoom", "L4", "region_table", tags=("fast",)
)
def click_keeps_zoom() -> None:
    """Clicking a Sub-region selects it without resetting the view."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtWidgets import QGraphicsSceneMouseEvent

    window, _project, page, ctx, _parquet, rt = _grid_case("rt_clickzoom")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        viewbox = page._region_plot_widget.getPlotItem().getViewBox()
        viewbox.setRange(xRange=(15.0, 45.0), yRange=(55.0, 85.0), padding=0)
        harness.pump(100)
        scene_pos = viewbox.mapViewToScene(QPointF(30.0, 70.0))
        event = QGraphicsSceneMouseEvent(QEvent.Type.GraphicsSceneMousePress)
        event.setButton(Qt.MouseButton.LeftButton)
        event.setButtons(Qt.MouseButton.LeftButton)
        event.setScenePos(scene_pos)
        event.setPos(scene_pos)
        rt._region_on_image_click(ctx, page, event)
        harness.pump(100)
        harness.check(
            page._region_selected_sub_id is not None,
            "the click selected a Sub-region",
        )
        x_range, y_range = viewbox.viewRange()
        harness.check(
            abs(x_range[0] - 15.0) < 0.5 and abs(x_range[1] - 45.0) < 0.5
            and abs(y_range[0] - 55.0) < 0.5 and abs(y_range[1] - 85.0) < 0.5,
            f"the view kept its zoom: {x_range} {y_range}",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.region_in_out", "L4", "region_table", tags=("fast",)
)
def region_in_out_booleans() -> None:
    """Region in unions and Region out subtracts, like the image module.

    Appending raw rings made two overlapping in-polygons leave an even-odd
    hole in their overlap, and a Region out that covered the whole area left
    an empty Sub-region behind.  Every edit now combines the polygon with the
    existing area and re-traces the boundary.
    """
    from PySide6.QtCore import QPointF
    from smage.core.region_detection import region_parts_mask

    window, _project, page, ctx, _parquet, rt = _grid_case("rt_in_out")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        region = (page._region_store.get("regions") or [])[0]
        path = next(iter(region.get("samples") or {}))
        sub = region["samples"][path]["sub_regions"][0]

        class _FakeRoi:
            def __init__(self, polygon):
                self._polygon = polygon

            def pos(self):
                return QPointF(0.0, 0.0)

            def getState(self):
                return {
                    "points": [
                        QPointF(float(x), float(y))
                        for x, y in self._polygon
                    ]
                }

        def inside(points) -> list[bool]:
            return [
                bool(value)
                for value in region_parts_mask(
                    [sub],
                    np.asarray([point[0] for point in points]),
                    np.asarray([point[1] for point in points]),
                )
            ]

        page._region_region_target = {
            "region": region.get("id"), "sample": path,
            "sub": sub.get("id"), "key": "region_in",
        }
        page._region_region_tool = "region_in"
        rt._region_on_region_shape(
            ctx, page, "region_in",
            _FakeRoi([[30.0, 60.0], [70.0, 60.0], [70.0, 90.0], [30.0, 90.0]]),
        )
        harness.check(
            len(sub.get("in") or []) == 1,
            f"the union re-traced one in ring: {len(sub.get('in') or [])}",
        )
        overlap, added, outside = inside(
            [(35.0, 70.0), (50.0, 80.0), (5.0, 5.0)]
        )
        harness.check(overlap, "overlapping Region in polygons stay filled")
        harness.check(added, "Region in adds the drawn area")
        harness.check(not outside, "Region in does not add elsewhere")

        page._region_region_target = {
            "region": region.get("id"), "sample": path,
            "sub": sub.get("id"), "key": "region_out",
        }
        page._region_region_tool = "region_out"
        with harness.patch_dialogs(rt):
            rt._region_on_region_shape(
                ctx, page, "region_out",
                _FakeRoi([[-10.0, -10.0], [110.0, -10.0],
                          [110.0, 110.0], [-10.0, 110.0]]),
            )
        harness.check(
            sub not in (region["samples"][path].get("sub_regions") or []),
            "a Region out that removes everything deletes the Sub-region",
        )
        harness.check(
            page._region_selected_sub_id is None,
            "the deleted Sub-region is no longer selected",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.region_edit_exact", "L4", "region_table",
    tags=("fast",),
)
def region_edits_are_exact() -> None:
    """Region in/out never move the boundary they do not touch.

    The old raster round-trip re-quantised the whole ring on a 512-cell
    grid derived from the combined bounding box, so an unchanged Sub-region
    visibly shifted (and a far-away polygon coarsened it further).
    """
    from PySide6.QtCore import QPointF
    from shapely.geometry import Polygon

    window, _project, page, ctx, _parquet, rt = _grid_case("rt_edit_exact")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        region = (page._region_store.get("regions") or [])[0]
        path = next(iter(region.get("samples") or {}))
        sub = region["samples"][path]["sub_regions"][0]

        def geometry():
            # Even-odd set of the stored rings, built independently of the
            # page helper under test.
            result = None
            for ring in list(sub.get("in") or []) + list(sub.get("out") or []):
                polygon = Polygon([tuple(point) for point in ring])
                result = (
                    polygon if result is None
                    else result.symmetric_difference(polygon)
                )
            return result

        class _FakeRoi:
            def __init__(self, polygon):
                self._polygon = polygon

            def pos(self):
                return QPointF(0.0, 0.0)

            def getState(self):
                return {
                    "points": [
                        QPointF(float(x), float(y))
                        for x, y in self._polygon
                    ]
                }

        def edit(key, polygon):
            page._region_region_target = {
                "region": region.get("id"), "sample": path,
                "sub": sub.get("id"), "key": key,
            }
            page._region_region_tool = key
            rt._region_on_region_shape(ctx, page, key, _FakeRoi(polygon))

        base = geometry()
        base_area = base.area
        base_bounds = base.bounds
        base_vertices = {
            (float(x), float(y))
            for ring in sub.get("in") or []
            for x, y in ring
        }

        # A Region in far from the Sub-region must not move it: the old
        # raster grid would have covered the whole span at a coarse cell.
        edit("region_in", [
            [1000.0, 1000.0], [1010.0, 1000.0],
            [1010.0, 1010.0], [1000.0, 1010.0],
        ])
        after = geometry()
        harness.check(
            base.difference(after).area <= 1e-9 * max(1.0, base_area),
            "the existing area is preserved by a distant Region in: "
            f"{base.difference(after).area}",
        )
        minx, miny, maxx, maxy = after.bounds
        harness.check(
            minx <= base_bounds[0] + 1e-9
            and miny <= base_bounds[1] + 1e-9
            and maxx >= base_bounds[2] - 1e-9
            and maxy >= base_bounds[3] - 1e-9,
            f"the old bounding box is still covered: {after.bounds}",
        )
        after_vertices = {
            (float(x), float(y))
            for ring in sub.get("in") or []
            for x, y in ring
        }
        harness.check(
            base_vertices <= after_vertices,
            "the untouched boundary kept every vertex",
        )

        # A cut inside the Sub-region removes exactly the overlap and leaves
        # the outside boundary in place.
        before = geometry()
        cut = [[28.0, 68.0], [32.0, 68.0], [32.0, 72.0], [28.0, 72.0]]
        cut_polygon = Polygon([tuple(point) for point in cut])
        removed = before.intersection(cut_polygon).area
        harness.check(removed > 0, "the cut overlaps the Sub-region")
        edit("region_out", cut)
        after = geometry()
        harness.check(
            abs(after.area - (before.area - removed))
            <= 1e-9 * max(1.0, before.area),
            "Region out removes exactly the cutoff: "
            f"{after.area} vs {before.area - removed}",
        )
        harness.check(
            after.intersection(cut_polygon).area <= 1e-9 * max(1.0, cut_polygon.area),
            "the cut area is gone",
        )
        kept = {
            (float(x), float(y))
            for ring in sub.get("in") or []
            for x, y in ring
        }
        harness.check(
            base_vertices <= kept,
            "the cut left the outside boundary's vertices alone",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.collapsed_expander", "L4", "region_table",
    tags=("fast",),
)
def collapsed_region_keeps_expander() -> None:
    """A collapsed, lazily built Region still shows its expand arrow."""
    window, _project, page, ctx, _parquet, rt = _grid_case("rt_expander")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        harness.pump(200)
        region = (page._region_store.get("regions") or [])[0]
        rt._region_tree_state(page)[
            rt._region_tree_state_key("region", region["id"])
        ] = False
        rt._region_rebuild_region_tree(ctx, page)
        harness.pump(100)
        item = page._region_tree.topLevelItem(0)
        harness.check(not item.isExpanded(), "the Region starts collapsed")
        harness.eq(
            item.childCount(), 1,
            "the placeholder child keeps the expander visible",
        )
        harness.check(
            rt._region_item_key(item.child(0)) is None,
            "the placeholder is not a Sample row",
        )
        item.setExpanded(True)
        harness.pump(100)
        harness.eq(
            item.childCount(), len(region.get("samples") or {}),
            "expanding replaces the placeholder with the Sample rows",
        )
        sample_key = rt._region_item_key(item.child(0))
        harness.check(
            sample_key is not None and sample_key[0] == "sample",
            f"the first real child is a Sample: {sample_key}",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.feature_output_paths", "L4", "region_table",
    tags=("fast",),
)
def feature_output_paths() -> None:
    """A Feature Down output remains visible when its spelling differs.

    A saved ``project://`` path is decoded with ``Path.resolve`` (canonical
    on-disk case), while a Feature Down record built its path from the saved
    relative name.  On a project whose output name was written with another
    case, the two strings differed and the Region column silently vanished
    from downstream modules.
    """
    import pandas as pd

    n = 100
    x = np.tile(np.arange(n), n)
    y = np.repeat(np.arange(n), n)
    frame = pd.DataFrame({
        "x": x.astype("int32"),
        "y": y.astype("int32"),
        "FL1-A": np.full(n * n, 10.0, dtype="float32"),
    })
    tasks = [harness.task_def(
        "aggregation", task_id="feat-1", name="Feature Down", params={},
        children=[harness.task_def(
            "region_table", task_id="rt-1", name="Region (table)",
            params={"files": []},
            children=[harness.task_def(
                "gating", task_id="g-1", name="Gating"
            )],
        )],
    )]
    project = harness.new_project(
        "rt_feature_paths", rows=len(frame), tasks=tasks
    )
    source = project.data_dir / "case.parquet"
    frame.to_parquet(source, index=False)
    project.save_columns({source.name: list(frame.columns)})
    project.save()

    window = harness.new_window()
    try:
        harness.open_project(window, project)
        ctx = window._ctx
        from smage.data import feature_outputs as fo
        from smage.data import files as _files
        from smage.data import regions as R
        from smage.modules.region_table import page as rt

        feat = ctx._find_task_by_id("feat-1")
        params = feat.setdefault("params", {})
        params.update({
            "feature": "Mask",
            "rules": [{"method": "feature", "name": "Mask"}],
        })
        rel = _files._module_rel(ctx, "feat-1", "agg.parquet")
        out_path = ctx.project.path / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(out_path, index=False)
        # The module saved the output name with a different case than the
        # file on disk — legal on Windows, and exactly the old failure.
        spelled_rel = rel.replace("agg.parquet", "AGG.parquet")
        params["outputs"] = {str(source): {
            "path": spelled_rel,
            "name": "agg_Mask",
            "columns": list(frame.columns),
            "signature": fo._feature_signature(
                ctx, params, str(source), "feat-1"
            ),
        }}
        ctx.project.save()
        spelled = str(ctx.project.path / spelled_rel)
        harness.check(Path(spelled).is_file(),
                      "the spelled Feature output resolves on Windows")

        window._open_module("rt-1", "region_table", "Region (table)")
        harness.pump(600)
        page = window.tabs.currentWidget()
        page._region_files = [spelled]
        store = {
            "version": 1, "files": [spelled], "gates": [],
            "regions": [{
                "id": "r1", "name": "R", "visible": True,
                "samples": {spelled: {"visible": True, "sub_regions": [{
                    "id": "s1", "name": "1", "visible": True,
                    "kind": "region",
                    "in": [[[20, 60], [40, 60], [40, 80], [20, 80]]],
                    "out": [],
                }]}},
            }],
        }
        page._region_store = store
        R._region_store_save(ctx, page._region_task_def, store)
        page._region_axes.update({"x": "x", "y": "y"})
        rt._region_rebuild_files(ctx, page)
        rt._region_rebuild_axes(ctx, page)
        rt._region_rebuild_region_tree(ctx, page)
        rt._region_convert_channel(ctx, page, "r1")
        harness.wait_for(
            lambda: page._region_channel_state is None, timeout=60,
            message="conversion to finish",
        )
        rt._region_set_downstream_visible(ctx, page, "r1", True)
        harness.pump(200)
    finally:
        harness.close_window(window)

    # Reopen: the saved keys decode to the canonical case, like the project
    # that failed on the other computer.
    window = harness.new_window()
    try:
        harness.open_project(window, project)
        ctx = window._ctx
        feature_paths = [
            rec.get("parquet") for rec in ctx._available_files("g-1")
            if "feat-1" in str(rec.get("parquet"))
        ]
        harness.check(bool(feature_paths), "the Feature output is available")
        canonical = feature_paths[0]
        harness.check(
            Path(canonical).name == "agg.parquet",
            f"the record path is canonicalised: {canonical}",
        )
        for path in (canonical, spelled):
            cols = ctx._columns_for(path, "g-1")
            harness.check(
                "R" in cols,
                f"the Region column is visible for {Path(path).name}: {cols}",
            )
        values = ctx._column_data("g-1", canonical, ["R"]).get("R")
        harness.check(values is not None, "the column reads downstream")
        harness.eq(int(np.count_nonzero(values)), 20 * 20,
                   "every event inside the square is marked")

        # A gate drawn on the generated column must show its count/percent.
        # The statistics worker reads the data file itself, so a companion
        # parquet column is invisible to it unless the module hands the
        # values over.
        from smage.modules.gating import page as gp
        from smage.widgets.gate_editor import editor as ge

        window._open_module("g-1", "gating", "Gating")
        harness.pump(600)
        gate_page = window.tabs.currentWidget()
        gate_page._gating_files = [canonical]
        gp._gating_refresh_files(ctx, gate_page)
        gp._gating_update_tools(ctx, gate_page)
        gp._gating_reload_rois(ctx, gate_page)
        ge._gating_render(ctx, gate_page)
        gp._gating_update_roi_visibility(ctx, gate_page)
        ge._gating_rebuild_settings(ctx, gate_page)
        harness.pump(200)
        gate_page._gating_preview["x"] = "R"
        gate_page._gating_preview["y"] = "x"
        gp._gating_add_gate(ctx, gate_page, "range", (0.5, 1.5))
        gate = gate_page._gating_gates[-1]
        harness.wait_for(
            lambda: gate["id"] in getattr(gate_page, "_gating_last_stats", {}),
            timeout=30, message="the gate statistics",
        )
        count, pct = gate_page._gating_last_stats[gate["id"]]
        harness.eq(count, 20 * 20,
                   "the gate on the generated column counts its events")
        harness.check(
            pct is not None and pct > 0,
            f"the gate shows a percentage: {pct}",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.convert_name_conflict", "L4", "region_table",
    tags=("fast",),
)
def convert_checks_name_in_background() -> None:
    """Convert refuses a name already used by a data column.

    The check runs in the conversion worker; the click returns at once and
    the warning arrives when the preflight finishes.
    """
    window, _project, page, ctx, _parquet, rt = _grid_case("rt_conflict")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        region = (page._region_store.get("regions") or [])[0]
        region["name"] = "x"
        rt._region_rebuild_region_tree(ctx, page)
        with harness.patch_dialogs(rt):
            rt._region_convert_channel(ctx, page, region["id"])
            harness.wait_for(
                lambda: page._region_channel_state is None, timeout=60,
                message="the background name check",
            )
        entry = ((page._region_params.get("channels") or {}).get(
            str(region["id"])
        ) or {})
        harness.check(
            not (entry.get("files") or {}),
            "the conflicting Region converted no file",
        )
        harness.eq(
            page._region_params.get("outputs"), {},
            "no companion output was written",
        )
    finally:
        harness.close_window(window)


def _plot_case(case_id: str):
    """A 100x100 grid under a Gating module with two range gates."""
    import json

    import pandas as pd

    n = 100
    x = np.tile(np.arange(n), n)
    y = np.repeat(np.arange(n), n)
    frame = pd.DataFrame({
        "x": x.astype("int32"),
        "y": y.astype("int32"),
        "FL1-A": np.full(n * n, 10.0).astype("float32"),
    })
    region_task = harness.task_def(
        "region_table", task_id="rt-1", name="Region (table)"
    )
    gating = harness.task_def(
        "gating", task_id="g-1", name="Gating", children=[region_task]
    )
    project = harness.new_project(case_id, rows=len(frame), tasks=[gating])
    first = project.data_dir / "case.parquet"
    second = project.data_dir / "second.parquet"
    frame.to_parquet(first, index=False)
    frame.to_parquet(second, index=False)
    project.save_columns({
        first.name: list(frame.columns),
        second.name: list(frame.columns),
    })
    processed = project.workflow["tasks"][0].setdefault("params", {}).get(
        "processed"
    ) or []
    processed.extend([
        {
            "name": "case.fcs", "source": "",
            "parquet": str(first), "rows": int(len(frame)),
        },
        {
            "name": "second.fcs", "source": "",
            "parquet": str(second), "rows": int(len(frame)),
        },
    ])
    project.workflow["tasks"][0]["params"]["processed"] = processed
    folder = project.path / "Module" / "g-1"
    folder.mkdir(parents=True, exist_ok=True)
    gates = [
        {
            "id": "left", "name": "Left", "type": "range",
            "x": "x", "y": None, "x1": 0.0, "x2": 45.0, "parent": None,
        },
        {
            "id": "bottom", "name": "Bottom", "type": "range",
            "x": "y", "y": None, "x1": 0.0, "x2": 45.0, "parent": None,
        },
    ]
    (folder / "gates.json").write_text(
        json.dumps({
            "files": [str(first), str(second)],
            "gates": gates,
            "per_file": {},
        }),
        encoding="utf-8",
    )
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("rt-1", "region_table", "Region (table)")
    harness.pump(300)
    page = window.tabs.currentWidget()
    ctx = window._ctx
    from smage.modules.region_table import page as rt

    page._region_files = [str(first), str(second)]
    page._region_store["files"] = list(page._region_files)
    page._region_preview["file"] = str(first)
    page._region_axes.update({
        "x": "x", "y": "y",
        "x_scale": {"method": "linear"},
        "y_scale": {"method": "linear"},
    })
    rt._region_rebuild_axes(ctx, page)
    rt._region_rebuild_files(ctx, page)
    rt._region_switch_file(ctx, page, str(first))
    harness.wait_for(
        lambda: getattr(page, "_region_scatter_item", None) is not None,
        timeout=30, message="the preview scatter",
    )
    return window, project, page, ctx, str(first), str(second), rt


@harness.case(
    "mod.region_table.plot_types", "L4", "region_table", tags=("fast",)
)
def plot_types_and_overlay() -> None:
    """Scatter keeps a palette; overlay reuses Figure's gate layers."""
    from PySide6.QtWidgets import QCheckBox, QPushButton

    from smage.widgets import picker as _widgets_picker
    from smage.widgets.controls import _LogStepSpinBox

    window, _project, page, ctx, first, second, rt = _plot_case(
        "region_table_plot_types"
    )
    try:
        harness.eq(page._region_plot_combo.count(), 2)
        harness.eq(
            page._region_plot_combo.currentData(), "scatter",
            "scatter is the default plot type",
        )
        harness.check(page._region_palette_combo is not None)
        harness.eq(page._region_filter_combo.count(), 3,
                   "None + two upstream gates")
        host = page._region_settings_layout.parentWidget()
        fixed = next(
            box for box in host.findChildren(QCheckBox)
            if box.text() == "Fixed"
        )
        harness.check(not fixed.isChecked(), "points use the default size")

        # Palette and point size are kept in the preview and the params.
        # Pick a palette different from the current one so the change signal
        # actually fires (Random labels is now the first entry).
        current_palette = page._region_palette_combo.currentIndex()
        palette_index = 1 if current_palette != 1 else 2
        palette_name = page._region_palette_combo.itemData(palette_index)
        page._region_palette_combo.setCurrentIndex(palette_index)
        harness.pump(150)
        harness.eq(page._region_preview["palette"], palette_name)
        harness.eq(page._region_params["preview_palette"], palette_name)
        fixed.setChecked(True)
        harness.pump(100)
        host = page._region_settings_layout.parentWidget()
        spins = host.findChildren(_LogStepSpinBox)
        spins[-1].edit.setText("7")
        spins[-1].edit.editingFinished.emit()
        harness.pump(150)
        harness.check(page._region_preview["fixed_point_size"])
        harness.eq(page._region_preview["point_size"], 7.0)
        harness.eq(page._region_params["preview_point_size"], 7.0)

        # Point size is in pixels: the arrows change it by one, not ten.
        spins[-1]._up.click()
        harness.pump(100)
        harness.eq(
            page._region_preview["point_size"], 8.0,
            "the up arrow adds one pixel",
        )
        spins[-1]._down.click()
        harness.pump(100)
        harness.eq(
            page._region_preview["point_size"], 7.0,
            "the down arrow removes one pixel",
        )

        # Overlay: the channel/palette controls are replaced by gate layers.
        page._region_plot_combo.setCurrentIndex(
            page._region_plot_combo.findData("overlay")
        )
        harness.pump(200)
        harness.eq(page._region_preview["plot_type"], "overlay")
        harness.eq(page._region_params["preview_plot_type"], "overlay")
        harness.check(page._region_channel_combo is None)
        harness.check(page._region_palette_combo is None)
        host = page._region_settings_layout.parentWidget()
        pick = next(
            button for button in host.findChildren(QPushButton)
            if button.text() == "Select gates…"
        )
        original_pick = _widgets_picker._pick_items_dialog
        _widgets_picker._pick_items_dialog = lambda *a, **k: [
            "Left", "Bottom",
        ]
        try:
            pick.click()
        finally:
            _widgets_picker._pick_items_dialog = original_pick
        harness.pump(300)
        layers = page._region_preview["layers"]
        harness.eq(len(layers), 2, "both gates became layers")
        harness.eq(
            {layer["gate_id"] for layer in layers}, {"left", "bottom"}
        )
        harness.check(all(layer.get("color") for layer in layers))
        harness.eq(len(page._region_params["preview_layers"]), 2)
        harness.wait_for(
            lambda: getattr(page, "_region_scatter_item", None) is not None,
            timeout=20, message="the overlay scatter",
        )
        item = page._region_scatter_item
        harness.eq(
            len({brush.color().getRgb()[:3] for brush in item.data["brush"]}),
            3,
            "two layer colours plus the neutral colour",
        )

        # The shared filter narrows the points for both plot types.
        before = int(np.asarray(item.data["x"]).size)
        filter_index = next(
            index for index in range(page._region_filter_combo.count())
            if (
                (page._region_filter_combo.itemData(index) or {}).get(
                    "gate_id"
                ) == "left"
            )
        )
        page._region_filter_combo.setCurrentIndex(filter_index)
        harness.pump(300)
        harness.eq(
            page._region_preview["filter"],
            {"task_id": "g-1", "gate_id": "left"},
        )
        harness.eq(
            page._region_params["preview_filter"],
            {"task_id": "g-1", "gate_id": "left"},
        )
        item = page._region_scatter_item
        after = int(np.asarray(item.data["x"]).size)
        harness.check(after < before, f"filter keeps fewer points: {after}")

        # Switching files keeps every overlay setting.
        rt._region_switch_file(ctx, page, second)
        harness.pump(300)
        harness.eq(page._region_preview["file"], second)
        harness.eq(page._region_preview["plot_type"], "overlay")
        harness.eq(page._region_preview["palette"], palette_name)
        harness.check(page._region_preview["fixed_point_size"])
        harness.eq(page._region_preview["point_size"], 7.0)
        harness.eq(len(page._region_preview["layers"]), 2)
        harness.eq(page._region_preview["filter"]["gate_id"], "left")

        # Save and reopen: everything is restored.
        rt._region_save_now(ctx, page)
        ctx._close_module_page(page)
        harness.pump(150)
        window._open_module("rt-1", "region_table", "Region (table)")
        harness.pump(500)
        reopened = window.tabs.currentWidget()
        harness.eq(reopened._region_preview["plot_type"], "overlay")
        harness.eq(reopened._region_preview["palette"], palette_name)
        harness.check(reopened._region_preview["fixed_point_size"])
        harness.eq(reopened._region_preview["point_size"], 7.0)
        harness.eq(len(reopened._region_preview["layers"]), 2)
        harness.eq(
            reopened._region_preview["filter"],
            {"task_id": "g-1", "gate_id": "left"},
        )
        harness.eq(reopened._region_plot_combo.currentData(), "overlay")
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.draw_over_points", "L4", "region_table", tags=("fast",)
)
def draw_over_points() -> None:
    """Polygon anchors stick even over a plotted point or a detection gate."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest

    window, _project, page, ctx, first, _second, rt = _plot_case(
        "region_table_draw_over_points"
    )
    try:
        viewbox = page._region_viewbox
        plot_widget = page._region_plot_widget
        # A gate covering the anchor positions: its ROI (and handles) must
        # let the drawing click through as well.
        page._region_store["gates"] = [{
            "id": "det", "name": "Detect", "type": "rect",
            "pos": [5.0, 5.0], "size": [30.0, 30.0], "parent": None,
        }]
        rt._region_sync_gate_rois(ctx, page)
        gate_roi = page._region_gate_rois["det"]
        rt._region_add_region(ctx, page)
        rt._region_set_region_tool(ctx, page, "region_in")
        harness.eq(page._region_region_tool, "region_in")
        harness.check(
            not gate_roi.translatable,
            "the gate ROI lets a drawing click through",
        )

        def click(x, y, button=Qt.MouseButton.LeftButton):
            scene_pos = viewbox.mapViewToScene(QPointF(x, y))
            pos = plot_widget.mapFromScene(scene_pos)
            # Hover first: a movable ROI accepts clicks from its hover, and
            # the click must still reach the ViewBox.
            QTest.mouseMove(plot_widget.viewport(), pos)
            harness.pump(50)
            QTest.mouseClick(
                plot_widget.viewport(), button,
                Qt.KeyboardModifier.NoModifier, pos,
            )
            harness.pump(50)

        # (10, 20) is a plotted point inside the gate rectangle.
        click(10.0, 20.0)
        harness.eq(
            len(viewbox._polygon_pts), 1,
            "a click on a plotted point places an anchor",
        )
        click(12.0, 20.0)
        click(12.0, 24.0)
        harness.eq(len(viewbox._polygon_pts), 3)
        click(50.0, 70.0, Qt.MouseButton.RightButton)
        harness.eq(viewbox._polygon_pts, [], "the polygon finished")
        region = page._region_store["regions"][0]
        sample = region["samples"][first]
        harness.eq(
            len(sample.get("sub_regions") or []), 1,
            "the drawn polygon became a Sub-region",
        )
        harness.check(
            gate_roi.translatable,
            "the gate ROI is editable again after drawing",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.region_move", "L4", "region_table", tags=("fast",)
)
def region_move_tool() -> None:
    """Region move drags the selected Sub-region without saving."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtWidgets import QMessageBox

    window, _project, page, ctx, _parquet, rt = _grid_case("rt_region_move")
    try:
        rt._region_start_detect(ctx, page)
        harness.wait_for(
            lambda: page._region_detect_state is None, timeout=60,
            message="detection to finish",
        )
        region = page._region_store["regions"][0]
        path = next(iter(region.get("samples") or {}))
        sub = region["samples"][path]["sub_regions"][0]
        page._region_selected_region_id = region["id"]
        page._region_selected_sample = path
        page._region_selected_sub_id = sub["id"]

        # A detection gate covering the plot: its ROI must not take the drag.
        page._region_store["gates"] = [{
            "id": "det", "name": "Detect", "type": "rect",
            "pos": [0.0, 0.0], "size": [100.0, 100.0], "parent": None,
        }]
        rt._region_sync_gate_rois(ctx, page)
        gate_roi = page._region_gate_rois["det"]

        button = page._region_move_btn
        harness.eq(button.text(), "Region move")
        button.click()
        harness.pump(100)
        harness.check(page._region_move_mode)
        harness.check(button.isChecked())
        harness.check(
            not gate_roi.translatable,
            "gate ROIs let the move drag through",
        )
        harness.eq(
            page._region_plot_widget.viewport().cursor().shape(),
            Qt.CursorShape.CrossCursor,
        )

        old = [[float(x), float(y)] for x, y in sub["in"][0]]
        save_calls = []
        original_save = rt._region_save_now
        rt._region_save_now = lambda *a, **k: save_calls.append(1)

        class _Drag:
            def __init__(self, down, cur, start=False, finish=False):
                self._down = down
                self._cur = cur
                self._start = start
                self._finish = finish

            def button(self):
                return Qt.MouseButton.LeftButton

            def isStart(self):
                return self._start

            def isFinish(self):
                return self._finish

            def buttonDownScenePos(self):
                return self._down

            def scenePos(self):
                return self._cur

            def accept(self):
                pass

        viewbox = page._region_viewbox
        harness.check(viewbox._move_tool)
        harness.check(callable(viewbox._on_move_drag))

        def scene(point):
            return viewbox.mapViewToScene(QPointF(*point))

        def drag(start, end):
            # Route through the ViewBox, as a real drag does.
            viewbox.mouseDragEvent(
                _Drag(scene(start), scene(start), start=True)
            )
            viewbox.mouseDragEvent(_Drag(scene(start), scene(end)))
            viewbox.mouseDragEvent(
                _Drag(scene(start), scene(end), finish=True)
            )
            harness.pump(100)

        try:
            drag((30.0, 70.0), (35.0, 72.0))
            moved = [[float(x), float(y)] for x, y in sub["in"][0]]
            harness.check(
                np.allclose(
                    moved, [[x + 5.0, y + 2.0] for x, y in old], atol=1e-6
                ),
                "the first drag moves the Sub-region by the view delta",
            )

            drag((35.0, 72.0), (39.0, 75.0))
            moved = [[float(x), float(y)] for x, y in sub["in"][0]]
            harness.check(
                np.allclose(
                    moved, [[x + 9.0, y + 5.0] for x, y in old], atol=1e-6
                ),
                "a second drag accumulates without leaving the mode",
            )
            harness.check(page._region_dirty)
            harness.eq(save_calls, [], "dragging never saves on its own")
        finally:
            rt._region_save_now = original_save

        button.click()
        harness.pump(100)
        harness.check(not page._region_move_mode)
        harness.check(not button.isChecked())
        harness.check(
            gate_roi.translatable, "gate ROIs are editable again"
        )
        harness.eq(
            page._region_plot_widget.viewport().cursor().shape(),
            Qt.CursorShape.ArrowCursor,
        )

        # A hidden Sub-region cannot be moved or edited, matching Region in /
        # Region out.
        sub["visible"] = False
        with harness.patch_dialogs(
            rt, information=QMessageBox.StandardButton.Ok
        ):
            button.click()
            harness.pump(50)
            harness.check(
                not page._region_move_mode,
                "a hidden Sub-region cannot be moved",
            )
            harness.check(not button.isChecked())
            rt._region_set_region_tool(ctx, page, "region_in")
            harness.check(
                page._region_region_tool is None,
                "Region in refuses a hidden Sub-region",
            )
            rt._region_set_region_tool(ctx, page, "region_out")
            harness.check(
                page._region_region_tool is None,
                "Region out refuses a hidden Sub-region",
            )
        sub["visible"] = True
        with harness.patch_dialogs(rt):
            rt._region_set_region_tool(ctx, page, "region_in")
        harness.eq(
            page._region_region_tool, "region_in",
            "showing the Sub-region enables Region in again",
        )
        rt._region_cancel_drawing(ctx, page)
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.anchor_delete", "L4", "region_table", tags=("fast",)
)
def anchor_delete_keys() -> None:
    """Delete / Backspace undo the last anchor while drawing a polygon."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest

    window, _project, page, ctx, _first, _second, rt = _plot_case(
        "rt_anchor_delete"
    )
    try:
        viewbox = page._region_viewbox
        plot_widget = page._region_plot_widget
        rt._region_add_region(ctx, page)
        rt._region_set_region_tool(ctx, page, "region_in")
        harness.eq(page._region_region_tool, "region_in")
        harness.check(
            all(
                shortcut.isEnabled()
                for shortcut in page._region_anchor_shortcuts
            ),
            "the anchor keys are enabled while drawing",
        )

        class _Click:
            def __init__(self, x, y):
                self._scene = viewbox.mapViewToScene(
                    QPointF(float(x), float(y))
                )

            def button(self):
                return Qt.MouseButton.LeftButton

            def scenePos(self):
                return self._scene

            def accept(self):
                pass

        for x, y in ((10.0, 20.0), (12.0, 20.0), (12.0, 24.0)):
            viewbox.mouseClickEvent(_Click(x, y))
        harness.eq(len(viewbox._polygon_pts), 3)

        plot_widget.setFocus()
        harness.pump(50)
        QTest.keyClick(plot_widget, Qt.Key.Key_Delete)
        harness.pump(50)
        harness.eq(
            len(viewbox._polygon_pts), 2,
            "Delete removes the anchor added last",
        )
        QTest.keyClick(plot_widget, Qt.Key.Key_Backspace)
        harness.pump(50)
        harness.eq(
            len(viewbox._polygon_pts), 1,
            "Backspace removes the anchor added last",
        )

        # Repeated presses keep removing down to zero, then do nothing.
        QTest.keyClick(plot_widget, Qt.Key.Key_Delete)
        harness.pump(50)
        harness.eq(len(viewbox._polygon_pts), 0)
        QTest.keyClick(plot_widget, Qt.Key.Key_Delete)
        QTest.keyClick(plot_widget, Qt.Key.Key_Backspace)
        harness.pump(50)
        harness.eq(len(viewbox._polygon_pts), 0)

        # A new click starts the polygon again.
        viewbox.mouseClickEvent(_Click(10.0, 20.0))
        harness.eq(len(viewbox._polygon_pts), 1)

        rt._region_cancel_drawing(ctx, page)
        harness.check(
            not any(
                shortcut.isEnabled()
                for shortcut in page._region_anchor_shortcuts
            ),
            "the anchor keys are disabled after drawing ends",
        )
        harness.eq(viewbox._polygon_pts, [])

        # The detection-gate polygon tool uses the same keys.
        rt._region_set_gate_tool(ctx, page, "polygon")
        harness.check(
            all(
                shortcut.isEnabled()
                for shortcut in page._region_anchor_shortcuts
            ),
        )
        rt._region_set_gate_tool(ctx, page, "polygon")
        harness.check(
            not any(
                shortcut.isEnabled()
                for shortcut in page._region_anchor_shortcuts
            ),
        )
    finally:
        harness.close_window(window)


def _synthetic_regions(page, rt, count: int = 120) -> list:
    """Many simple Regions on the previewed file (no conversion data)."""
    from uuid import uuid4

    path = page._region_preview.get("file")
    regions = page._region_store.setdefault("regions", [])
    created = []
    for index in range(count):
        x0 = 5.0 + (index % 10) * 8.0
        y0 = 5.0 + (index // 10) * 8.0
        region = {
            "id": uuid4().hex,
            "name": f"Perf {index + 1}",
            "visible": True,
            "style": rt._region_default_style(index),
            "samples": {path: {"visible": True, "sub_regions": [{
                "id": uuid4().hex,
                "name": "Sub-region",
                "visible": True,
                "kind": "region",
                "in": [[
                    [x0, y0], [x0 + 4.0, y0],
                    [x0 + 4.0, y0 + 4.0], [x0, y0 + 4.0],
                ]],
                "out": [],
            }]}},
        }
        regions.append(region)
        created.append(region)
    return created


@harness.case(
    "mod.region_table.many_regions_incremental", "L4", "region_table",
    tags=("fast",),
)
def many_regions_stay_incremental() -> None:
    """With hundreds of Regions, clicks/add/edit skip whole-tree rebuilds."""
    from PySide6.QtCore import QPointF, Qt

    window, _project, page, ctx, first, _second, rt = _plot_case(
        "rt_many_regions"
    )
    try:
        viewbox = page._region_viewbox
        regions = _synthetic_regions(page, rt)
        rt._region_rebuild_region_tree(ctx, page)
        rt._region_render_overlays(ctx, page)
        harness.pump(100)
        harness.eq(len(page._region_store["regions"]), 120)

        calls = []
        original_rebuild = rt._region_rebuild_region_tree
        rt._region_rebuild_region_tree = lambda *a, **k: calls.append(1)

        class _Click:
            def __init__(self, x, y):
                self._scene = viewbox.mapViewToScene(
                    QPointF(float(x), float(y))
                )

            def button(self):
                return Qt.MouseButton.LeftButton

            def scenePos(self):
                return self._scene

            def isAccepted(self):
                return False

        try:
            target_region = regions[2]
            target_sub = target_region["samples"][first]["sub_regions"][0]
            other_region = regions[5]
            other_sub = other_region["samples"][first]["sub_regions"][0]
            other_key = (other_region["id"], other_sub["id"])
            other_item = page._region_overlay_items_by_sub[other_key]

            # Click inside region 3: selection must not rebuild the tree.
            rt._region_on_image_click(ctx, page, _Click(22.0, 6.0))
            harness.eq(calls, [], "selecting a Region does not rebuild the tree")
            harness.eq(page._region_selected_sub_id, target_sub["id"])
            harness.check(
                page._region_overlay_items_by_sub[other_key] is other_item,
                "unchanged Sub-region overlays are reused, not rebuilt",
            )

            # Adding a Region inserts one row.
            before = page._region_tree.topLevelItemCount()
            rt._region_add_region(ctx, page)
            harness.eq(calls, [], "adding a Region does not rebuild the tree")
            harness.eq(page._region_tree.topLevelItemCount(), before + 1)

            # Editing an existing Sub-region also skips the rebuild.
            page._region_selected_region_id = target_region["id"]
            page._region_selected_sample = first
            page._region_selected_sub_id = target_sub["id"]
            page._region_selected_subs = [{
                "region": target_region["id"], "sample": first,
                "sub": target_sub["id"],
            }]
            page._region_region_target = {
                "region": target_region["id"], "sample": first,
                "sub": target_sub["id"], "key": "region_in",
            }
            page._region_region_tool = "region_in"

            class _FakeRoi:
                def __init__(self, polygon):
                    self._polygon = polygon

                def pos(self):
                    return QPointF(0.0, 0.0)

                def getState(self):
                    return {"points": [
                        QPointF(float(x), float(y))
                        for x, y in self._polygon
                    ]}

            rt._region_on_region_shape(
                ctx, page, "region_in",
                _FakeRoi([[20.0, 4.0], [28.0, 4.0], [28.0, 12.0],
                          [20.0, 12.0]]),
            )
            harness.eq(calls, [], "editing a Sub-region does not rebuild the tree")
            harness.eq(len(target_sub.get("in") or []), 1)

            # Creating a new Sub-region adds only its row.
            page._region_selected_sub_id = None
            page._region_region_target = {
                "region": target_region["id"], "sample": first,
                "sub": None, "key": "region_in",
            }
            page._region_region_tool = "region_in"
            rt._region_on_region_shape(
                ctx, page, "region_in",
                _FakeRoi([[40.0, 40.0], [44.0, 40.0], [44.0, 44.0],
                          [40.0, 44.0]]),
            )
            harness.eq(calls, [], "a new Sub-region does not rebuild the tree")
            harness.eq(
                len(target_region["samples"][first]["sub_regions"]), 2
            )
            item = page._region_tree.currentItem()
            harness.check(
                item is not None and rt._region_item_key(item)[0] == "sub",
                "the new Sub-region row is selected",
            )
        finally:
            rt._region_rebuild_region_tree = original_rebuild
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.drawing_click_ignored", "L4", "region_table",
    tags=("fast",),
)
def drawing_close_click_does_not_select() -> None:
    """Closing a polygon over another Region must not jump to that Region."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest

    window, _project, page, ctx, first, _second, rt = _plot_case(
        "rt_drawing_click"
    )
    try:
        region = {
            "id": "r-1", "name": "Two subs", "visible": True,
            "style": rt._region_default_style(0),
            "samples": {first: {"visible": True, "sub_regions": [
                # B comes first: the click under it is found before the
                # edited A, so a stray selection would become visible.
                {
                    "id": "b", "name": "B", "visible": True,
                    "kind": "region",
                    "in": [[[55.0, 65.0], [65.0, 65.0], [65.0, 75.0],
                            [55.0, 75.0]]],
                    "out": [],
                },
                {
                    "id": "a", "name": "A", "visible": True,
                    "kind": "region",
                    "in": [[[5.0, 15.0], [15.0, 15.0], [15.0, 25.0],
                            [5.0, 25.0]]],
                    "out": [],
                },
            ]}},
        }
        page._region_store["regions"] = [region]
        page._region_selected_region_id = "r-1"
        page._region_selected_sample = first
        page._region_selected_sub_id = "a"
        page._region_selected_subs = [
            {"region": "r-1", "sample": first, "sub": "a"}
        ]
        rt._region_rebuild_region_tree(ctx, page)
        rt._region_render_overlays(ctx, page)
        harness.pump(100)

        rt._region_set_region_tool(ctx, page, "region_in")
        harness.eq(page._region_region_target["sub"], "a")

        viewbox = page._region_viewbox
        plot_widget = page._region_plot_widget

        def click(x, y):
            scene_pos = viewbox.mapViewToScene(QPointF(x, y))
            QTest.mouseClick(
                plot_widget.viewport(), Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                plot_widget.mapFromScene(scene_pos),
            )
            harness.pump(50)

        # Draw over Region B and close by clicking the first anchor again.
        click(60.0, 70.0)
        click(64.0, 70.0)
        click(64.0, 74.0)
        harness.eq(len(viewbox._polygon_pts), 3)
        click(60.0, 70.0)
        harness.eq(viewbox._polygon_pts, [], "the polygon closed")
        harness.eq(
            page._region_selected_sub_id, "a",
            "closing the polygon did not select the Region underneath",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.space_anchor", "L4", "region_table", tags=("fast",)
)
def space_adds_anchor() -> None:
    """Space adds an anchor at the cursor without panning or pressing buttons."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest

    window, _project, page, ctx, _first, _second, rt = _plot_case(
        "rt_space_anchor"
    )
    try:
        viewbox = page._region_viewbox
        plot_widget = page._region_plot_widget
        space = page._region_anchor_shortcuts[-1]
        harness.eq(space.key(), Qt.Key.Key_Space)
        harness.check(
            not space.isEnabled(), "Space is disabled outside drawing"
        )

        rt._region_add_region(ctx, page)
        rt._region_set_region_tool(ctx, page, "region_in")
        harness.check(space.isEnabled(), "Space is enabled while drawing")

        def move(x, y):
            scene_pos = viewbox.mapViewToScene(QPointF(float(x), float(y)))
            QTest.mouseMove(
                plot_widget.viewport(),
                plot_widget.mapFromScene(scene_pos),
            )
            harness.pump(50)

        before_range = viewbox.viewRange()
        move(10.0, 20.0)
        harness.check(viewbox._polygon_hover is not None)

        plot_widget.setFocus()
        harness.pump(50)
        QTest.keyClick(plot_widget, Qt.Key.Key_Space)
        harness.pump(50)
        harness.eq(
            len(viewbox._polygon_pts), 1,
            "Space places an anchor at the cursor",
        )
        # Pressing Space again without moving must not duplicate the point.
        QTest.keyClick(plot_widget, Qt.Key.Key_Space)
        harness.pump(50)
        harness.eq(len(viewbox._polygon_pts), 1)

        move(14.0, 20.0)
        QTest.keyClick(plot_widget, Qt.Key.Key_Space)
        harness.pump(50)
        harness.eq(len(viewbox._polygon_pts), 2)

        # The focus is usually on the Region in button after starting:
        # Space must still add an anchor there, not toggle the button.
        button = page._region_region_buttons["region_in"]
        button.setFocus()
        move(14.0, 24.0)
        QTest.keyClick(button, Qt.Key.Key_Space)
        harness.pump(50)
        harness.eq(
            len(viewbox._polygon_pts), 3,
            "Space works while the Region in button has focus",
        )
        harness.eq(
            page._region_region_tool, "region_in",
            "Space did not press the focused button",
        )

        after_range = viewbox.viewRange()
        harness.check(
            all(
                abs(before_range[axis][edge] - after_range[axis][edge]) < 1e-9
                for axis in (0, 1) for edge in (0, 1)
            ),
            "Space never pans or zooms the plot",
        )

        # Space anchors can be undone with Delete / Backspace.
        plot_widget.setFocus()
        QTest.keyClick(plot_widget, Qt.Key.Key_Delete)
        harness.pump(50)
        harness.eq(len(viewbox._polygon_pts), 2)

        rt._region_cancel_drawing(ctx, page)
        harness.check(
            not space.isEnabled(),
            "Space is disabled again after drawing ends",
        )

        # The detection-gate Polygon tool supports the same key.
        rt._region_set_gate_tool(ctx, page, "polygon")
        harness.check(space.isEnabled())
        move(30.0, 40.0)
        plot_widget.setFocus()
        QTest.keyClick(plot_widget, Qt.Key.Key_Space)
        harness.pump(50)
        harness.eq(
            len(viewbox._polygon_pts), 1,
            "the gate polygon tool places anchors with Space",
        )
        rt._region_cancel_drawing(ctx, page)
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.preview_refs_heal", "L4", "region_table",
    tags=("fast",),
)
def stale_preview_gate_refs_are_healed() -> None:
    """Opening the module re-attaches preview gates to its own ancestors."""
    window, project, page, ctx, first, _second, rt = _plot_case(
        "rt_preview_refs_heal"
    )
    try:
        ctx._close_module_page(page)
        harness.pump(150)
        task = ctx._find_task_by_id("rt-1")
        params = task.setdefault("params", {})
        params["files"] = [first, _second]
        params["preview_filter"] = {
            "task_id": "g-old", "gate_id": "left",
        }
        params["preview_layers"] = [
            {"task_id": "g-old", "gate_id": "missing",
             "name": "Left", "color": [1, 2, 3], "visible": True},
            {"task_id": "g-old", "gate_id": "bottom",
             "name": "Bottom", "color": [4, 5, 6], "visible": True},
            {"task_id": "g-old", "gate_id": "missing",
             "name": "Gone", "color": [7, 8, 9], "visible": True},
        ]
        window.project.save()

        window._open_module("rt-1", "region_table", "Region (table)")
        harness.pump(400)
        reopened = window.tabs.currentWidget()
        preview = reopened._region_preview
        harness.eq(
            preview["filter"], {"task_id": "g-1", "gate_id": "left"},
            "the filter follows the current Gating ancestor",
        )
        harness.eq(
            [layer["task_id"] for layer in preview["layers"]],
            ["g-1", "g-1"],
        )
        harness.eq(
            [layer["gate_id"] for layer in preview["layers"]],
            ["left", "bottom"],
            "layers are matched by name and by gate id",
        )
        harness.eq(
            reopened._region_params["preview_filter"],
            {"task_id": "g-1", "gate_id": "left"},
            "the healed settings are kept in the module params",
        )
        harness.check(
            not reopened._region_dirty,
            "healing a stale reference does not mark the module modified",
        )
        harness.eq(preview["file"], first)
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.preview_refs_nearest", "L4", "region_table",
    tags=("fast",),
)
def preview_refs_prefer_the_nearest_gating() -> None:
    """A copied module uses its own Gating ancestor, not an older one."""
    import json

    project = harness.new_project("rt_preview_nearest", rows=40)
    parquet = str(project.data_dir / "case.parquet")
    for task_id, gate_id in (("g-old", "old"), ("g-new", "new")):
        folder = project.path / "Module" / task_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "gates.json").write_text(
            json.dumps({
                "files": [parquet],
                "gates": [
                    {"id": "clean", "name": "Clean Area", "type": "split",
                     "x": "FL1-A", "y": None, "x1": 0.0, "x2": 50.0,
                     "parent": None},
                    {"id": gate_id, "name": "CD8 T cells", "type": "rect",
                     "pos": [1.0, 1.0], "size": [5.0, 5.0],
                     "parent": "clean"},
                ],
                "per_file": {},
            }),
            encoding="utf-8",
        )
    region = harness.task_def(
        "region_table", task_id="rt-2", name="Region (table)",
        params={
            "files": [parquet],
            "preview_filter": {"task_id": "g-old", "gate_id": "clean"},
            "preview_layers": [{
                "task_id": "g-old", "gate_id": "old",
                "name": "CD8 T cells", "color": [1, 2, 3],
                "visible": True,
            }],
        },
    )
    new_gating = harness.task_def(
        "gating", task_id="g-new", name="Gating new", children=[region]
    )
    old_gating = harness.task_def(
        "gating", task_id="g-old", name="Gating old", children=[new_gating]
    )
    project.workflow["tasks"][0]["children"].append(old_gating)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    try:
        window._open_module("rt-2", "region_table", "Region (table)")
        harness.pump(400)
        page = window.tabs.currentWidget()
        preview = page._region_preview
        harness.eq(
            preview["filter"], {"task_id": "g-new", "gate_id": "clean"},
            "the filter follows the nearest Gating ancestor",
        )
        harness.eq(preview["layers"][0]["task_id"], "g-new")
        harness.eq(
            preview["layers"][0]["gate_id"], "new",
            "the layer is re-bound to the refined gate",
        )
    finally:
        harness.close_window(window)


@harness.case(
    "mod.region_table.label_palette", "L4", "region_table", tags=("fast",)
)
def label_palette_preview() -> None:
    """The preview colours points by value and hides the transparent value."""
    from smage.widgets import colormap as _widgets_colormap

    window, _project, page, ctx, _first, _second, rt = _plot_case(
        "region_table_label_palette"
    )
    try:
        page._region_preview["channel"] = "x"
        page._region_preview["palette"] = _widgets_colormap.LABEL_PALETTE
        page._region_preview["label_transparent"] = 0
        rt._region_sync_preview_params(ctx, page)
        rt._region_render_image(ctx, page)
        harness.wait_for(
            lambda: getattr(page, "_region_scatter_item", None) is not None,
            timeout=20,
            message="the label scatter",
        )
        item = page._region_scatter_item
        xs = np.asarray(item.data["x"])
        brushes = list(item.data["brush"])
        colors = _widgets_colormap._label_palette_colors()
        step = max(1, len(xs) // 40)
        for position in range(0, len(xs), step):
            value = int(round(float(xs[position])))
            red, green, blue, alpha = brushes[position].color().getRgb()
            if value == 0:
                harness.eq(alpha, 0, f"x=0 is transparent at {position}")
            else:
                harness.eq(
                    (red, green, blue),
                    tuple(colors[value % len(colors)]),
                    f"x={value} at {position}",
                )
        harness.eq(
            page._region_params.get("preview_label_transparent"), 0.0
        )
    finally:
        harness.close_window(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
