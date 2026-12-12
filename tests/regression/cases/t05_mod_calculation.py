"""L4: Calculation — map-stage rows, pipeline values and the module page."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from PySide6.QtWidgets import QMessageBox, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402
import _e2e_helpers as e2e  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402

from smage.core.calculation import (  # noqa: E402
    _apply_calculation,
    _calculation_dependencies,
    _calculation_outputs,
    _calculation_stage,
    _curve_lut,
)
from smage.core.pipeline import _pipeline_dependencies  # noqa: E402
from smage.data import columns as _data_columns  # noqa: E402
from smage.modules.calculation import page as _calc_page  # noqa: E402
from smage.modules.figure import page as _figure_page  # noqa: E402


def _project_with_calculation(case_id: str, rows: list, children=None):
    project = harness.new_project(case_id, rows=200)
    parquet = str(project.data_dir / "case.parquet")
    task = harness.task_def(
        "calculation", task_id="calc-1", name="Calculation",
        params={"files": [parquet], "rows": rows},
        children=list(children or []),
    )
    project.workflow["tasks"][0].setdefault("children", []).append(task)
    project.save()
    return project, parquet


def _open(project):
    window = harness.new_window()
    harness.open_project(window, project)
    return window


def _close(window) -> None:
    harness.close_window(window)


@harness.case("calc.core", "L3", "calculation", tags=("fast",))
def core_rows() -> None:
    rows = [
        {
            "id": "r1", "type": "clip", "files": ["f"], "output": "c1",
            "visible": True, "source": {"column": "x"}, "min": 1, "max": 3,
        },
        {
            "id": "r2", "type": "add", "files": ["f"], "output": "c2",
            "visible": True,
            "terms": [
                {"weight": 2.0, "source": {"row": "r1"}},
                {"weight": 1.0, "source": {"column": "y"}},
            ],
        },
        {
            "id": "r3", "type": "contrast", "files": ["f"], "output": "c3",
            "visible": False, "source": {"row": "r2"},
            "domain": {"auto": False, "min": 0.0, "max": 20.0},
            "anchors": [[0.0, 1.0], [1.0, 0.0]],
        },
    ]
    stage = _calculation_stage({"rows": rows})
    harness.check(stage is not None)
    harness.eq([row["output"] for row in stage["rows"]], ["c1", "c2", "c3"])
    harness.eq(_calculation_dependencies(stage, {"c2"}), {"x", "y"})
    harness.eq(_calculation_dependencies(stage, {"c3"}), {"x", "y"})

    values = {
        "x": np.array([0.0, 2.0, 4.0]),
        "y": np.array([10.0, 10.0, 10.0]),
    }
    _apply_calculation(stage, values, "f")
    harness.check(np.allclose(values["c1"], [1.0, 2.0, 3.0]))
    harness.check(np.allclose(values["c2"], [12.0, 14.0, 16.0]))
    # The reverse curve maps the normalized input to its complement.
    harness.check(np.allclose(values["c3"], [8.0, 6.0, 4.0]))

    # A row hidden downstream still feeds the rows below it.
    hidden_feed = _calculation_stage({"rows": [
        {**rows[0]},
        {**rows[1], "visible": False},
        {**rows[2], "visible": True},
    ]})
    values = {
        "x": np.array([0.0, 2.0, 4.0]),
        "y": np.array([10.0, 10.0, 10.0]),
    }
    _apply_calculation(hidden_feed, values, "f")
    harness.check(np.allclose(values["c3"], [8.0, 6.0, 4.0]))
    harness.eq(
        _calculation_outputs(hidden_feed, visible_only=True), ["c1", "c3"],
        "only the visible rows are exposed downstream",
    )

    identity = _curve_lut([[0.0, 0.0], [1.0, 1.0]])
    harness.check(abs(float(identity[0])) < 1e-6)
    harness.check(abs(float(identity[-1]) - 1.0) < 1e-6)
    reverse = _curve_lut([[0.0, 1.0], [1.0, 0.0]])
    harness.check(abs(float(reverse[0]) - 1.0) < 1e-6)
    harness.check(abs(float(reverse[-1])) < 1e-6)


@harness.case("calc.add_constant", "L3", "calculation", tags=("fast",))
def add_constant_values() -> None:
    """An Add row adds its constant once, after the weighted sum."""
    rows = [
        {
            "id": "r1", "type": "add", "files": ["f"], "output": "sum",
            "visible": True,
            "terms": [
                {"weight": 2.0, "source": {"column": "a"}},
                {"weight": -1.0, "source": {"column": "b"}},
            ],
            "constant": 2.5,
        },
        {
            "id": "r2", "type": "add", "files": ["f"], "output": "offset",
            "visible": True,
            "terms": [{"weight": 0.0, "source": {"column": "a"}}],
            "constant": -4.0,
        },
        {
            "id": "r3", "type": "add", "files": ["f"], "output": "plain",
            "visible": True,
            "terms": [{"weight": 1.0, "source": {"column": "a"}}],
        },
    ]
    stage = _calculation_stage({"rows": rows})
    harness.check(stage is not None)
    values = {"a": np.array([1.0, 2.0]), "b": np.array([0.5, 1.0])}
    _apply_calculation(stage, values, "f")
    harness.check(np.allclose(values["sum"], [4.0, 5.5]))
    harness.check(np.allclose(values["offset"], [-4.0, -4.0]))
    harness.check(
        np.allclose(values["plain"], [1.0, 2.0]),
        "a missing constant defaults to zero",
    )

    # The constant is part of the stage identity (caches must refresh).
    original = _calculation_stage({"rows": [rows[0]]})
    changed = _calculation_stage({"rows": [{**rows[0], "constant": 3.0}]})
    harness.check(changed["signature"] != original["signature"])

    # A non-numeric saved constant falls back to zero.
    garbage = _calculation_stage({"rows": [{**rows[0], "constant": "x"}]})
    values = {"a": np.array([1.0]), "b": np.array([1.0])}
    _apply_calculation(garbage, values, "f")
    harness.check(np.allclose(values["sum"], [1.0]))


@harness.case("calc.pipeline", "L3", "calculation", tags=("fast",))
def pipeline_values() -> None:
    rows = [
        {
            "id": "r1", "type": "clip", "files": [], "output": "clipped",
            "visible": True, "source": {"column": "FL1-A"},
            "min": 40.0, "max": 100.0,
        },
        {
            "id": "r2", "type": "add", "files": [], "output": "hidden_sum",
            "visible": False,
            "terms": [
                {"weight": 1.0, "source": {"row": "r1"}},
                {"weight": 1.0, "source": {"column": "FL2-A"}},
            ],
        },
    ]
    project, parquet = _project_with_calculation("calc_pipeline", [])
    rows[0]["files"] = [parquet]
    rows[1]["files"] = [parquet]
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = rows
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    task.setdefault("children", []).append(figure)
    project.save()

    window = _open(project)
    try:
        ctx = window._ctx
        columns = _data_columns._columns_for(ctx, parquet, "fig-1")
        harness.check("clipped" in columns,
                      f"downstream columns: {columns}")
        harness.check("hidden_sum" not in columns,
                      "hidden rows stay out of downstream channel lists")

        values = ctx._column_data("fig-1", parquet, ["clipped"])
        base = harness.base_frame(200)
        expected = np.clip(
            base["FL1-A"].to_numpy(dtype="float64"), 40.0, 100.0
        )
        harness.check(
            np.allclose(values["clipped"], expected),
            "the saved stage produces the clipped values",
        )
        stages = _data_columns._map_stages(
            ctx, "fig-1", parquet_path=parquet
        )
        harness.check(any(kind == "calculation" for kind, _ in stages))
        dependencies = _pipeline_dependencies(stages, {"clipped"}, parquet)
        harness.check("FL1-A" in dependencies)
        harness.check(
            "clipped" not in dependencies,
            "a calculation output is not listed as a source column",
        )
    finally:
        _close(window)


@harness.case("calc.figure", "L4", "calculation", tags=("fast",))
def figure_downstream() -> None:
    rows = [{
        "id": "r1", "type": "clip", "files": [], "output": "clipped",
        "visible": True, "source": {"column": "FL1-A"},
        "min": 40.0, "max": 100.0,
    }]
    project, parquet = _project_with_calculation("calc_figure", [])
    rows[0]["files"] = [parquet]
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = rows
    task.setdefault("children", []).append(
        harness.task_def("figure", task_id="fig-1", name="Figure")
    )
    project.save()

    window = _open(project)
    try:
        window._open_module("fig-1", "figure", "Figure")
        harness.pump(400)
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(300)
        plot = page._fig_plots[0]
        plot["x"], plot["y"] = "clipped", "FL2-A"
        plot["xmin"] = plot["xmax"] = None
        plot["ymin"] = plot["ymax"] = None
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        widget = page._fig_cards[0].plot_widget()
        harness.wait_for(
            lambda: (
                getattr(widget, "_data_xmin", None) is not None
                and widget._data_xmin >= 40.0 - 1e-6
            ),
            timeout=15,
            message="the Figure scatter on the calculated channel",
        )
        harness.check(widget._data_xmax <= 100.0 + 1e-6)
    finally:
        _close(window)


@harness.case("calc.page", "L4", "calculation", tags=("fast",))
def page_flow() -> None:
    rows = [{
        "id": "r1", "type": "clip", "files": [], "output": "channel_1",
        "visible": True, "source": {"column": "FL1-A"},
        "min": None, "max": None, "auto_range": True,
    }]
    project, parquet = _project_with_calculation("calc_page", [])
    rows[0]["files"] = [parquet]
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = rows
    task.setdefault("children", []).append(
        harness.task_def("figure", task_id="fig-1", name="Figure")
    )
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        harness.eq(page._calc_files, [parquet])
        harness.eq(len(page._calc_rows), 1)
        harness.eq(page._calc_selected_id, "r1")

        # The initial row has no thresholds: the worker fills them from the
        # channel data range.
        harness.wait_for(
            lambda: page._calc_rows[0].get("min") is not None,
            timeout=15,
            message="the data range to be computed",
        )
        row = page._calc_rows[0]
        harness.check(row["min"] <= row["max"])
        harness.eq(page._calc_preview["x"], "channel_1")
        harness.eq(page._calc_preview["type"], "scatter")

        # A conflicting name is flagged and blocks saving.
        row["output"] = "FL1-A"
        _calc_page._calc_rebuild_rows(ctx, page, select_id="r1")
        errors = _calc_page._calc_row_errors(ctx, page)
        harness.check("r1" in errors)
        with harness.patch_dialogs(
            _calc_page, warning=QMessageBox.StandardButton.Ok
        ):
            _calc_page._calc_save_now(ctx, page)
        harness.check(page._calc_dirty, "an invalid page is not saved")

        row["output"] = "channel_1"
        _calc_page._calc_rebuild_rows(ctx, page, select_id="r1")
        with harness.patch_dialogs(
            _calc_page, warning=QMessageBox.StandardButton.Ok
        ):
            _calc_page._calc_save_now(ctx, page)
        harness.check(not page._calc_dirty)
        saved = window.project.workflow["tasks"][0]["children"][0]
        harness.eq(saved["params"]["rows"][0]["output"], "channel_1")
        columns = _data_columns._columns_for(ctx, parquet, "fig-1")
        harness.check("channel_1" in columns)
    finally:
        _close(window)


@harness.case("calc.page.add_constant", "L4", "calculation", tags=("fast",))
def page_add_constant() -> None:
    """The Add editor exposes the constant and it is saved with the module."""
    rows = [{
        "id": "r1", "type": "clip", "files": [], "output": "channel_1",
        "visible": True, "source": {"column": "FL1-A"},
        "min": 40.0, "max": 100.0,
    }]
    project, parquet = _project_with_calculation("calc_page_constant", [])
    rows[0]["files"] = [parquet]
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = rows
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        row = page._calc_rows[0]
        # Make the row an Add with one weighted channel.
        row["type"] = "add"
        row["terms"] = [{"weight": 2.0, "source": {"column": "FL1-A"}}]
        row["constant"] = 0.0
        _calc_page._calc_rebuild_rows(ctx, page, select_id="r1")
        harness.pump(200)
        editor = page._calc_row_widgets["r1"]._calc_editor
        spin = getattr(editor, "_calc_constant", None)
        harness.check(spin is not None, "the Add editor has a Constant field")
        harness.check(abs(spin.value()) < 1e-9, "the constant defaults to zero")

        spin.setValue(2.5)
        harness.pump(150)
        harness.eq(row["constant"], 2.5)
        harness.check(page._calc_dirty, "editing the constant marks the page")

        with harness.patch_dialogs(
            _calc_page, warning=QMessageBox.StandardButton.Ok
        ):
            _calc_page._calc_save_now(ctx, page)
        harness.check(not page._calc_dirty)
        saved = window.project.workflow["tasks"][0]["children"][0]
        harness.eq(saved["params"]["rows"][0]["constant"], 2.5)

        _calc_page._calc_close(ctx, page)
        harness.pump(100)
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        editor = page._calc_row_widgets["r1"]._calc_editor
        harness.check(
            abs(editor._calc_constant.value() - 2.5) < 1e-9,
            "the saved constant is shown again",
        )
    finally:
        _close(window)


@harness.case("calc.page.close_prompt", "L4", "calculation", tags=("fast",))
def page_close_prompt() -> None:
    """Close prompts only for real edits, and the prompt has a widget parent."""
    rows = [{
        "id": "r1", "type": "clip", "files": [], "output": "channel_1",
        "visible": True, "source": {"column": "FL1-A"},
        "min": None, "max": None, "auto_range": True,
    }]
    project, parquet = _project_with_calculation("calc_close_prompt", [])
    rows[0]["files"] = [parquet]
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = rows
    project.save()

    class SpyBox:
        StandardButton = QMessageBox.StandardButton
        calls = []
        answer = QMessageBox.StandardButton.No

        @classmethod
        def question(cls, parent, *_args, **_kwargs):
            cls.calls.append(parent)
            return cls.answer

        @classmethod
        def warning(cls, *_args, **_kwargs):
            return QMessageBox.StandardButton.Ok

        @classmethod
        def information(cls, *_args, **_kwargs):
            return QMessageBox.StandardButton.Ok

    original_box = _calc_page.QMessageBox
    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        harness.wait_for(
            lambda: page._calc_rows[0].get("min") is not None,
            timeout=15, message="the data range",
        )
        harness.pump(300)
        # Save the filled auto range, then reopen: recomputing it must not
        # mark the module as modified.
        with harness.patch_dialogs(
            _calc_page, warning=QMessageBox.StandardButton.Ok
        ):
            _calc_page._calc_save_now(ctx, page)
        _calc_page._calc_close(ctx, page)
        harness.pump(100)

        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(1500)
        page = window.tabs.currentWidget()
        harness.check(
            not page._calc_dirty,
            "opening a saved module is not a modification",
        )
        harness.check(
            not page._calc_save_btn.isEnabled(),
            "nothing to save after opening",
        )

        _calc_page.QMessageBox = SpyBox
        try:
            SpyBox.calls.clear()
            _calc_page._calc_close(ctx, page)
            harness.pump(100)
            harness.eq(
                SpyBox.calls, [], "a clean module closes without a prompt"
            )
            harness.check(window.tabs.indexOf(page) < 0, "the page is closed")

            # Reopen, edit, and cancel the discard prompt.
            window._open_module("calc-1", "calculation", "Calculation")
            harness.pump(400)
            page = window.tabs.currentWidget()
            page._calc_rows[0]["output"] = "renamed"
            _calc_page._calc_mark_dirty(ctx, page)
            SpyBox.answer = QMessageBox.StandardButton.No
            SpyBox.calls.clear()
            _calc_page._calc_close(ctx, page)
            harness.pump(100)
            harness.check(
                window.tabs.indexOf(page) >= 0, "No keeps the page open"
            )
            harness.eq(len(SpyBox.calls), 1, "the discard prompt is shown")
            harness.check(
                isinstance(SpyBox.calls[0], QWidget),
                "the prompt is parented to a widget, not the context object",
            )
            harness.check(
                SpyBox.calls[0] is ctx.host,
                "the prompt is parented to the main window",
            )

            SpyBox.answer = QMessageBox.StandardButton.Yes
            _calc_page._calc_close(ctx, page)
            harness.pump(100)
            harness.check(
                window.tabs.indexOf(page) < 0, "Yes discards and closes"
            )
            saved = window.project.workflow["tasks"][0]["children"][0]
            harness.eq(
                saved["params"]["rows"][0]["output"], "channel_1",
                "the discarded edit does not reach the saved params",
            )
        finally:
            _calc_page.QMessageBox = original_box
    finally:
        _close(window)


@harness.case("calc.page.preview", "L4", "calculation", tags=("fast",))
def page_preview() -> None:
    project, parquet = _project_with_calculation("calc_preview", [])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = []
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        row = page._calc_rows[0]
        # New rows start as Compare; switch this one to Clip so the data
        # range is filled before the preview is checked.
        combo = page._calc_row_widgets[row["id"]]._calc_type_combo
        combo.setCurrentIndex(combo.findData("clip"))
        harness.pump(150)
        harness.eq(row["type"], "clip")
        harness.wait_for(
            lambda: row.get("min") is not None, timeout=15,
            message="the Clip data range",
        )
        harness.wait_for(
            lambda: getattr(page._calc_plot_widget, "_data_xmin", None)
            is not None
            and page._calc_plot_widget._data_xmin >= row["min"] - 1e-6,
            timeout=15,
            message="the clipped scatter preview",
        )
        harness.check(
            page._calc_plot_widget._data_xmax <= row["max"] + 1e-6,
            "the preview plots the clipped channel",
        )

        # Switch the row to Contrast through the type combo.
        widget = page._calc_row_widgets[row["id"]]
        combo = widget._calc_type_combo
        combo.setCurrentIndex(combo.findData("contrast"))
        harness.pump(150)
        harness.eq(row["type"], "contrast")
        harness.wait_for(
            lambda: (row.get("domain") or {}).get("min") is not None,
            timeout=15,
            message="the Contrast input range",
        )
        editor = page._calc_row_widgets[row["id"]]._calc_editor._calc_curve
        editor.set_anchors([[0.0, 1.0], [1.0, 0.0]])
        editor.changed.emit()
        harness.pump(300)

        stage = _calculation_stage({"rows": page._calc_rows})
        base = ctx._column_data(
            "calc-1", parquet, ["FL1-A"]
        )["FL1-A"]
        values = {"FL1-A": base}
        _apply_calculation(stage, values, parquet)
        domain = row["domain"]
        span = domain["max"] - domain["min"]
        expected = domain["min"] + (
            1.0 - np.clip(
                (base - domain["min"]) / span, 0.0, 1.0
            )
        ) * span
        out = values[row["output"]]
        finite = np.isfinite(out)
        harness.check(
            np.allclose(out[finite], expected[finite]),
            "the reverse contrast curve is applied",
        )
    finally:
        _close(window)


@harness.case("calc.page.image", "L4", "calculation", tags=("fast",))
def page_image_preview() -> None:
    calc = harness.task_def(
        "calculation", task_id="calc-img", name="Calculation",
        params={"files": [], "rows": []},
    )
    project, parquet = e2e.image_project("calc_image", tasks=[calc])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["files"] = [parquet]
    task["params"]["rows"] = [{
        "id": "r1", "type": "clip", "files": [parquet],
        "output": "channel_1", "visible": True,
        "source": {"column": "Channel 1"}, "min": 0.0, "max": 100.0,
    }]
    project.save()

    window = e2e.open_window(project)
    try:
        page = e2e.open_page(
            window, "calc-img", "calculation", "Calculation"
        )
        ctx = window._ctx
        page._calc_preview["type"] = "image"
        page._calc_preview["file"] = parquet
        page._calc_preview["file_name"] = "nuclei.tif"
        page._calc_preview["image_channel"] = "channel_1"
        _calc_page._calc_rebuild_settings(ctx, page)
        _calc_page._calc_render_preview(ctx, page)
        harness.pump(400)
        plot = page._calc_plot_widget
        harness.check(
            getattr(plot, "_img_item", None) is not None,
            "a calculated channel renders as an image layer",
        )
        harness.check(
            getattr(plot, "_img_extent", None) is not None,
            "the image extent is available",
        )
        harness.check(
            getattr(plot, "_img_data", None) is not None,
            "the calculated channel is actually rastered, not left blank",
        )
        harness.check(
            getattr(plot, "_image_probe", None) is not None,
            "the cursor probe follows the calculated image",
        )
        harness.eq(page._calc_preview.get("x"), "x",
                   "the image preview fixes X to x")
        harness.eq(page._calc_preview.get("y"), "y",
                   "the image preview fixes Y to y")
        harness.eq(
            plot.getPlotItem().getAxis("bottom").labelText, "x",
            "the calculation image uses pixel x as the X axis",
        )
        harness.eq(
            plot.getPlotItem().getAxis("left").labelText, "y",
            "the calculation image uses pixel y as the Y axis",
        )
    finally:
        e2e.close_window(window)


@harness.case("calc.scale", "L3", "calculation", tags=("fast",))
def scale_rows() -> None:
    """Log/Asinh rows dispatch to the scale maths and keep chained inputs."""
    from smage.core.scale_math import _apply_scale_transform

    rows = [
        {
            "id": "r1", "type": "scale", "files": ["f"], "output": "log",
            "visible": True, "source": {"column": "x"},
            "method": "log10",
        },
        {
            "id": "r2", "type": "scale", "files": ["f"], "output": "asinh",
            "visible": True, "source": {"row": "r1"},
            "method": "arcsinh", "cofactor": 5.0,
        },
    ]
    stage = _calculation_stage({"rows": rows})
    harness.eq(_calculation_dependencies(stage, {"log"}), {"x"})
    harness.eq(_calculation_dependencies(stage, {"asinh"}), {"x"})

    base = np.array([-100.0, -10.0, 0.0, 10.0, 100.0])
    values = {"x": base.copy()}
    _apply_calculation(stage, values, "f")
    harness.check(
        np.allclose(
            values["log"],
            _apply_scale_transform(base, {"method": "log10", "param": None}),
        ),
        "the Log row applies log10",
    )
    harness.check(
        np.allclose(
            values["asinh"],
            _apply_scale_transform(
                values["log"], {"method": "arcsinh", "param": 5.0}
            ),
        ),
        "the Asinh row reads the row above",
    )
    harness.check(np.allclose(values["x"], base),
                  "calculation does not modify its inputs")

    fallback = _calculation_stage({"rows": [{
        "id": "r", "type": "scale", "files": ["f"], "output": "s",
        "source": {"column": "x"}, "method": "unknown", "cofactor": -1,
    }]})
    harness.eq(
        fallback["rows"][0]["payload"],
        {"method": "log10", "cofactor": 5.0},
        "invalid scale settings fall back to log10 / 5",
    )


@harness.case("calc.file_scope", "L4", "calculation", tags=("fast",))
def file_scope() -> None:
    """A row applies only to its own files; other files do not see it."""
    project = harness.new_project("calc_scope", rows=60)
    first = str(project.data_dir / "case.parquet")
    second = e2e.add_parquet(
        project, "second", harness.base_frame(40).copy()
    )
    task = harness.task_def(
        "calculation", task_id="calc-1", name="Calculation",
        params={
            "files": [first, second],
            "rows": [
                {
                    "id": "r1", "type": "clip", "files": [first],
                    "output": "first_only", "visible": True,
                    "source": {"column": "FL1-A"},
                    "min": 0.0, "max": 10.0,
                },
                {
                    "id": "r2", "type": "add", "files": [first, second],
                    "output": "both", "visible": True,
                    "terms": [
                        {"weight": 1.0, "source": {"column": "x"}},
                        {"weight": 1.0, "source": {"column": "y"}},
                    ],
                },
                {
                    "id": "r3", "type": "scale", "files": [second],
                    "output": "second_only", "visible": True,
                    "source": {"column": "FL2-A"}, "method": "log10",
                },
            ],
        },
        children=[harness.task_def("figure", task_id="fig-1", name="Figure")],
    )
    project.workflow["tasks"][0].setdefault("children", []).append(task)
    project.save()

    window = _open(project)
    try:
        ctx = window._ctx
        first_columns = _data_columns._columns_for(ctx, first, "fig-1")
        second_columns = _data_columns._columns_for(ctx, second, "fig-1")
        harness.check("first_only" in first_columns)
        harness.check("both" in first_columns)
        harness.check("second_only" not in first_columns)
        harness.check("both" in second_columns)
        harness.check("second_only" in second_columns)
        harness.check("first_only" not in second_columns)

        first_values = ctx._column_data(
            "fig-1", first, ["first_only", "both"]
        )
        second_values = ctx._column_data(
            "fig-1", second, ["first_only", "both", "second_only"]
        )
        harness.check("first_only" in first_values)
        harness.check("first_only" not in second_values,
                      "a row is not evaluated on files outside its scope")
        harness.check("both" in first_values and "both" in second_values)
        harness.check("second_only" in second_values)
    finally:
        _close(window)


@harness.case("calc.page.files_visible", "L4", "calculation",
              tags=("fast",))
def page_files_visible() -> None:
    """The row file picker and visibility checkbox reach the saved stage."""
    from unittest.mock import patch

    project = harness.new_project("calc_files_visible", rows=80)
    first = str(project.data_dir / "case.parquet")
    second = e2e.add_parquet(
        project, "second", harness.base_frame(40).copy()
    )
    task = harness.task_def(
        "calculation", task_id="calc-1", name="Calculation",
        params={"files": [first, second], "rows": []},
        children=[harness.task_def("figure", task_id="fig-1", name="Figure")],
    )
    project.workflow["tasks"][0].setdefault("children", []).append(task)
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx

        _calc_page._calc_add_row(ctx, page)
        first_row = page._calc_rows[0]
        first_name = _calc_page._calc_file_name(
            ctx, first, page._calc_task_id
        )
        with patch.object(
            _calc_page._widgets_picker, "_pick_items_dialog",
            return_value=[first_name],
        ):
            _calc_page._calc_choose_row_files(ctx, page, first_row)
        harness.eq(first_row["files"], [first])
        first_row.update({"min": 0.0, "max": 100.0})
        _calc_page._calc_changed(ctx, page, first_row)

        _calc_page._calc_add_row(ctx, page)
        second_row = page._calc_rows[1]
        second_row["output"] = "hidden_row"
        second_row.update({"min": 0.0, "max": 100.0})
        widget = page._calc_row_widgets[second_row["id"]]
        widget._calc_visible.setChecked(False)
        harness.check(second_row["visible"] is False)

        _calc_page._calc_save_now(ctx, page)
        harness.check(not page._calc_dirty)
        saved = window.project.workflow["tasks"][0]["children"][0]
        rows = saved["params"]["rows"]
        harness.eq(rows[0]["files"], [first])
        harness.check(rows[1]["visible"] is False)

        harness.check(
            "channel_1" in _data_columns._columns_for(ctx, first, "fig-1")
        )
        harness.check(
            "channel_1" not in _data_columns._columns_for(
                ctx, second, "fig-1"
            ),
            "the first row is scoped to its file",
        )
        for path in (first, second):
            harness.check(
                "hidden_row" not in _data_columns._columns_for(
                    ctx, path, "fig-1"
                ),
                "a hidden row is not exposed downstream",
            )
    finally:
        _close(window)


@harness.case("calc.page.files_required", "L4", "calculation",
              tags=("fast",))
def page_files_required() -> None:
    """A new Calculation module starts with no files selected."""
    from unittest.mock import patch

    project = harness.new_project("calc_files_required", rows=40)
    task = harness.task_def(
        "calculation", task_id="calc-1", name="Calculation", params={},
    )
    project.workflow["tasks"][0].setdefault("children", []).append(task)
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        harness.eq(page._calc_files, [])
        harness.check(page._calc_preview["file"] is None,
                      "the preview does not pick a file automatically")
        harness.eq(page._calc_files_count.text(), "0 file(s) selected")

        with harness.patch_dialogs(
            _calc_page, information=QMessageBox.StandardButton.Ok
        ):
            _calc_page._calc_add_row(ctx, page)
        harness.eq(page._calc_rows, [],
                   "a row cannot be added before choosing files")

        names = [
            rec.get("name")
            for rec in _calc_page._calc_available_files(ctx, "calc-1")
        ]
        harness.check(bool(names))
        with patch.object(
            _calc_page._widgets_picker, "_pick_items_dialog",
            return_value=names,
        ):
            _calc_page._calc_select_files(ctx, page)
        harness.eq(len(page._calc_files), len(names))
        harness.check(page._calc_preview["file"] in page._calc_files)

        _calc_page._calc_add_row(ctx, page)
        harness.eq(len(page._calc_rows), 1)
        harness.eq(page._calc_rows[0]["files"], page._calc_files)
    finally:
        _close(window)


@harness.case("calc.page.dependencies", "L4", "calculation", tags=("fast",))
def page_dependencies() -> None:
    project, parquet = _project_with_calculation("calc_dependencies", [])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = []
    project.save()
    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx

        _calc_page._calc_add_row(ctx, page)
        harness.pump(100)
        first = page._calc_rows[0]
        _calc_page._calc_add_row(ctx, page)
        harness.pump(100)
        second = page._calc_rows[1]

        # Second row reads the first row's output.
        second["type"] = "scale"
        second["source"] = {"row": first["id"]}
        second["method"] = "log10"
        _calc_page._calc_rebuild_rows(ctx, page, select_id=second["id"])
        errors = _calc_page._calc_row_errors(ctx, page)
        harness.check(second["id"] not in errors,
                      f"valid dependency: {errors}")

        # Moving the first row below the second breaks the dependency and is
        # refused, leaving the order unchanged.
        with harness.patch_dialogs(
            _calc_page, warning=QMessageBox.StandardButton.Ok
        ):
            _calc_page._calc_reorder(
                ctx, page, str(first["id"]), len(page._calc_rows)
            )
        harness.eq(page._calc_rows[0]["id"], first["id"])
        harness.eq(page._calc_rows[1]["id"], second["id"])

        # Deleting the row another row uses is refused.
        page._calc_selected_id = str(first["id"])
        with harness.patch_dialogs(
            _calc_page, warning=QMessageBox.StandardButton.Ok
        ):
            _calc_page._calc_delete_row(ctx, page)
        harness.eq(len(page._calc_rows), 2)
    finally:
        _close(window)


@harness.case("calc.boolean_core", "L3", "calculation", tags=("fast",))
def boolean_core() -> None:
    """Truth tables, non-zero = true, NaN = false, and arity rules."""

    def row(rid, op, sources):
        return {
            "id": rid, "type": "boolean", "files": ["f"],
            "output": rid, "visible": True, "op": op,
            "terms": [
                {"source": {"column": name}} for name in sources
            ],
        }

    rows = [
        row("and", "and", ["x", "y"]),
        row("or", "or", ["x", "y"]),
        row("not", "not", ["x"]),
        row("xor", "xor", ["x", "y"]),
        row("nand", "nand", ["x", "y"]),
        row("nor", "nor", ["x", "y"]),
    ]
    stage = _calculation_stage({"rows": rows})
    harness.check(stage is not None)
    x = np.array([0.0, 1.0, 0.3, -2.0, np.nan, 1.0])
    y = np.array([0.0, 0.0, 1.0, 1.0, 1.0, np.nan])
    values = {"x": x, "y": y}
    _apply_calculation(stage, values, "f")
    harness.eq(values["and"].tolist(), [0, 0, 1, 1, 0, 0])
    harness.eq(values["or"].tolist(), [0, 1, 1, 1, 1, 1])
    harness.eq(values["not"].tolist(), [1, 0, 0, 0, 1, 0])
    harness.eq(values["xor"].tolist(), [0, 1, 0, 0, 1, 1])
    harness.eq(values["nand"].tolist(), [1, 1, 0, 0, 1, 1])
    harness.eq(values["nor"].tolist(), [1, 0, 0, 0, 0, 0])
    harness.eq(
        _calculation_dependencies(stage, {"xor"}), {"x", "y"}
    )

    # Wrong input counts are rejected before they reach the pipeline.
    harness.check(
        _calculation_stage({"rows": [row("bad", "not", ["x", "y"])]})
        is None
    )
    harness.check(
        _calculation_stage({"rows": [row("bad", "xor", ["x"])]}) is None
    )
    harness.check(
        _calculation_stage({"rows": [row("bad", "and", ["x"])]}) is None
    )

    # The operation is part of the stage identity (caches must refresh).
    first = _calculation_stage({"rows": [row("a", "and", ["x", "y"])]})
    second = _calculation_stage({"rows": [row("a", "or", ["x", "y"])]})
    harness.check(first["signature"] != second["signature"])


@harness.case("calc.boolean_pipeline", "L3", "calculation", tags=("fast",))
def boolean_pipeline() -> None:
    """Boolean rows feed downstream modules and can consume earlier rows."""
    import pandas as pd

    project, parquet = _project_with_calculation("calc_boolean_pipeline", [])
    frame = pd.read_parquet(parquet)
    a = np.zeros(len(frame), dtype="float64")
    b = np.zeros(len(frame), dtype="float64")
    a[:8] = [0, 1, 0, 1, np.nan, 1, 0, 1]
    b[:8] = [0, 0, 1, 1, 1, np.nan, 0, 1]
    frame["flag_a"] = a
    frame["flag_b"] = b
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns["case.parquet"] = list(frame.columns)
    project.save_columns(columns)

    task = project.workflow["tasks"][0]["children"][0]
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    task.setdefault("children", []).append(figure)
    task["params"] = {
        "files": [parquet],
        "rows": [
            {
                "id": "r1", "type": "boolean", "files": [parquet],
                "output": "both", "visible": True, "op": "and",
                "terms": [
                    {"source": {"column": "flag_a"}},
                    {"source": {"column": "flag_b"}},
                ],
            },
            {
                "id": "r2", "type": "boolean", "files": [parquet],
                "output": "neither", "visible": True, "op": "nor",
                "terms": [
                    {"source": {"row": "r1"}},
                    {"source": {"column": "flag_b"}},
                ],
            },
        ],
    }
    project.save()

    window = _open(project)
    try:
        ctx = window._ctx
        values = ctx._column_data("fig-1", parquet, ["both", "neither"])
        truth_a = np.isfinite(a) & (a != 0)
        truth_b = np.isfinite(b) & (b != 0)
        harness.check(
            np.allclose(values["both"], (truth_a & truth_b).astype(float)),
            "AND output",
        )
        expected = (~((truth_a & truth_b) | truth_b)).astype(float)
        harness.check(
            np.allclose(values["neither"], expected),
            "NOR with an earlier Boolean row as input",
        )
    finally:
        _close(window)


@harness.case("calc.page.boolean", "L4", "calculation", tags=("fast",))
def page_boolean_editor() -> None:
    """The Boolean editor switches operations and keeps its inputs."""
    import pandas as pd
    from PySide6.QtWidgets import QComboBox, QPushButton

    project, parquet = _project_with_calculation("calc_boolean_ui", [])
    frame = pd.read_parquet(parquet)
    frame["flag_a"] = (np.arange(len(frame)) % 2).astype("float64")
    frame["flag_b"] = (np.arange(len(frame)) % 3 == 0).astype("float64")
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns["case.parquet"] = list(frame.columns)
    project.save_columns(columns)
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["files"] = [parquet]
    task["params"]["rows"] = []
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        harness.pump(200)
        row = page._calc_rows[0]
        widget = page._calc_row_widgets[row["id"]]
        combo = widget._calc_type_combo
        combo.setCurrentIndex(combo.findData("boolean"))
        harness.pump(250)
        harness.eq(row["type"], "boolean")
        harness.eq(row.get("op"), "and")
        harness.eq(len(row.get("terms") or []), 2)

        editor = page._calc_row_widgets[row["id"]]._calc_editor
        op_combo = editor._calc_op
        harness.eq(op_combo.count(), 6)
        harness.eq(len(editor.findChildren(QComboBox)), 3)

        def pick(source_combo, value) -> bool:
            for index in range(source_combo.count()):
                if source_combo.itemData(index) == value:
                    source_combo.setCurrentIndex(index)
                    return True
            return False

        sources = [
            item for item in editor.findChildren(QComboBox)
            if item is not op_combo
        ]
        harness.check(pick(sources[0], ("column", "flag_a")))
        harness.check(pick(sources[1], ("column", "flag_b")))
        harness.pump(200)
        harness.eq(_calc_page._calc_row_errors(ctx, page), {})

        # NOT keeps a single input and hides Add/Delete.
        op_combo.setCurrentIndex(op_combo.findData("not"))
        harness.pump(250)
        editor = page._calc_row_widgets[row["id"]]._calc_editor
        op_combo = editor._calc_op
        harness.eq(len(row.get("terms") or []), 1)
        sources = [
            item for item in editor.findChildren(QComboBox)
            if item is not op_combo
        ]
        harness.eq(len(sources), 1)
        harness.check(not any(
            button.text() in ("Add channel", "Delete")
            for button in editor.findChildren(QPushButton)
        ))
        harness.eq(row["terms"][0].get("source"), {"column": "flag_a"})

        # XOR needs exactly two inputs; the second one is blank again.
        op_combo.setCurrentIndex(op_combo.findData("xor"))
        harness.pump(250)
        harness.eq(len(row.get("terms") or []), 2)
        editor = page._calc_row_widgets[row["id"]]._calc_editor
        sources = [
            item for item in editor.findChildren(QComboBox)
            if item is not editor._calc_op
        ]
        harness.check(pick(sources[1], ("column", "flag_b")))
        harness.pump(200)
        harness.eq(_calc_page._calc_row_errors(ctx, page), {})

        _calc_page._calc_save_now(ctx, page)
        saved = window.project.workflow["tasks"][0]["children"][0]
        harness.eq(saved["params"]["rows"][0]["op"], "xor")
        harness.eq(len(saved["params"]["rows"][0]["terms"]), 2)
    finally:
        _close(window)


@harness.case("calc.compare_core", "L3", "calculation", tags=("fast",))
def compare_core() -> None:
    """Every comparison, NaN handling and the stage signature."""

    def row(rid, op, value, source="x"):
        return {
            "id": rid, "type": "compare", "files": ["f"],
            "output": rid, "visible": True,
            "source": {"column": source}, "op": op, "value": value,
        }

    rows = [
        row("lt", "lt", 0.0),
        row("le", "le", 0.0),
        row("eq", "eq", 0.0),
        row("ge", "ge", 0.0),
        row("gt", "gt", 0.0),
    ]
    stage = _calculation_stage({"rows": rows})
    harness.check(stage is not None)
    x = np.array([-2.0, 0.0, 0.3, 1.0, np.nan])
    values = {"x": x.copy()}
    _apply_calculation(stage, values, "f")
    harness.eq(values["lt"].tolist(), [1, 0, 0, 0, 0])
    harness.eq(values["le"].tolist(), [1, 1, 0, 0, 0])
    harness.eq(values["eq"].tolist(), [0, 1, 0, 0, 0])
    harness.eq(values["ge"].tolist(), [0, 1, 1, 1, 0])
    harness.eq(values["gt"].tolist(), [0, 0, 1, 1, 0])
    harness.eq(_calculation_dependencies(stage, {"gt"}), {"x"})
    harness.check(
        np.allclose(values["x"], x, equal_nan=True),
        "compare does not modify its input",
    )

    # The operation and the value are part of the stage identity.
    base = _calculation_stage({"rows": [row("a", "gt", 1.0)]})
    other_op = _calculation_stage({"rows": [row("a", "ge", 1.0)]})
    other_value = _calculation_stage({"rows": [row("a", "gt", 2.0)]})
    harness.check(base["signature"] != other_op["signature"])
    harness.check(base["signature"] != other_value["signature"])

    # A non-finite value cannot enter the pipeline.
    harness.check(
        _calculation_stage({"rows": [row("bad", "gt", float("nan"))]})
        is None
    )
    harness.check(
        _calculation_stage({"rows": [row("bad", "gt", float("inf"))]})
        is None
    )
    harness.check(
        _calculation_stage({"rows": [row("bad", "gt", "abc")]}) is None
    )
    fallback = _calculation_stage({"rows": [row("f", "unknown", 0.5)]})
    harness.eq(fallback["rows"][0]["payload"], {"op": "gt", "value": 0.5})


@harness.case("calc.compare_pipeline", "L3", "calculation", tags=("fast",))
def compare_pipeline() -> None:
    """Compare rows feed downstream modules and a Boolean row."""
    import pandas as pd

    project, parquet = _project_with_calculation("calc_compare_pipeline", [])
    frame = pd.read_parquet(parquet)
    score = np.zeros(len(frame), dtype="float64")
    score[:6] = [0.0, 0.5, 1.0, -1.0, np.nan, 2.0]
    flag = np.zeros(len(frame), dtype="float64")
    flag[:6] = [1.0, 1.0, 1.0, 0.0, 1.0, 0.0]
    frame["score"] = score
    frame["flag"] = flag
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns["case.parquet"] = list(frame.columns)
    project.save_columns(columns)

    task = project.workflow["tasks"][0]["children"][0]
    task.setdefault("children", []).append(
        harness.task_def("figure", task_id="fig-1", name="Figure")
    )
    task["params"] = {
        "files": [parquet],
        "rows": [
            {
                "id": "r1", "type": "compare", "files": [parquet],
                "output": "above", "visible": True,
                "source": {"column": "score"}, "op": "gt", "value": 0.5,
            },
            {
                "id": "r2", "type": "compare", "files": [parquet],
                "output": "small", "visible": True,
                "source": {"column": "score"}, "op": "le", "value": 0.5,
            },
            {
                "id": "r3", "type": "boolean", "files": [parquet],
                "output": "selected", "visible": True, "op": "and",
                "terms": [
                    {"source": {"row": "r1"}},
                    {"source": {"column": "flag"}},
                ],
            },
        ],
    }
    project.save()

    window = _open(project)
    try:
        ctx = window._ctx
        values = ctx._column_data(
            "fig-1", parquet, ["above", "small", "selected"]
        )
        harness.eq(values["above"][:6].tolist(), [0, 0, 1, 0, 0, 1])
        harness.eq(values["small"][:6].tolist(), [1, 1, 0, 1, 0, 0])
        harness.eq(
            values["selected"][:6].tolist(), [0, 0, 1, 0, 0, 0],
            "the Boolean row reads the Compare row above it",
        )
        harness.eq(values["above"][6:].tolist(), [0.0] * (len(score) - 6))
    finally:
        _close(window)


@harness.case("calc.page.compare", "L4", "calculation", tags=("fast",))
def page_compare_editor() -> None:
    """The Compare editor picks the operation and the threshold."""
    from PySide6.QtWidgets import QComboBox

    project, parquet = _project_with_calculation("calc_compare_ui", [])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["files"] = [parquet]
    task["params"]["rows"] = []
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        harness.pump(200)
        row = page._calc_rows[0]
        widget = page._calc_row_widgets[row["id"]]
        combo = widget._calc_type_combo
        combo.setCurrentIndex(combo.findData("compare"))
        harness.pump(250)
        harness.eq(row["type"], "compare")
        harness.eq(row.get("op"), "gt")
        harness.eq(row.get("value"), 0.0)

        editor = page._calc_row_widgets[row["id"]]._calc_editor
        op_combo = editor._calc_op
        harness.eq(op_combo.count(), 5)
        harness.eq(
            [op_combo.itemData(i) for i in range(op_combo.count())],
            ["lt", "le", "eq", "ge", "gt"],
        )
        threshold = editor._calc_value
        harness.check(abs(threshold.value()) < 1e-9)

        def pick(source_combo, value) -> bool:
            for index in range(source_combo.count()):
                if source_combo.itemData(index) == value:
                    source_combo.setCurrentIndex(index)
                    return True
            return False

        harness.check(pick(editor._calc_source, ("column", "FL1-A")))
        op_combo.setCurrentIndex(op_combo.findData("ge"))
        threshold.setValue(50.0)
        harness.pump(200)
        harness.eq(row["op"], "ge")
        harness.eq(row["value"], 50.0)
        harness.eq(_calc_page._calc_row_errors(ctx, page), {})
        harness.check(page._calc_dirty)

        # A missing channel blocks saving.
        row["source"] = None
        _calc_page._calc_rebuild_rows(ctx, page, select_id=row["id"])
        errors = _calc_page._calc_row_errors(ctx, page)
        harness.check(row["id"] in errors, f"errors: {errors}")
        harness.check(
            any("source" in message for message in errors[row["id"]])
        )

        editor = page._calc_row_widgets[row["id"]]._calc_editor
        pick(editor._calc_source, ("column", "FL1-A"))
        harness.pump(200)
        _calc_page._calc_save_now(ctx, page)
        saved = window.project.workflow["tasks"][0]["children"][0]
        harness.eq(saved["params"]["rows"][0]["op"], "ge")
        harness.eq(saved["params"]["rows"][0]["value"], 50.0)

        _calc_page._calc_close(ctx, page)
        harness.pump(100)
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        editor = page._calc_row_widgets[row["id"]]._calc_editor
        harness.eq(editor._calc_op.currentData(), "ge")
        harness.check(abs(editor._calc_value.value() - 50.0) < 1e-9)
        harness.eq(len(editor.findChildren(QComboBox)), 2)
    finally:
        _close(window)


@harness.case("calc.page.type_default", "L4", "calculation",
              tags=("fast",))
def page_type_default() -> None:
    """New rows start as Compare, and Compare is the first dropdown item."""
    project, parquet = _project_with_calculation("calc_type_default", [])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = []
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        row = page._calc_rows[0]
        harness.eq(row["type"], "compare")
        harness.eq(row.get("op"), "gt")
        harness.eq(row.get("value"), 0.0)
        harness.check(
            bool(row.get("source")), "a new row picks a source automatically"
        )
        combo = page._calc_row_widgets[row["id"]]._calc_type_combo
        harness.eq(combo.itemData(0), "compare")
        harness.eq(combo.currentData(), "compare")
    finally:
        _close(window)


@harness.case("calc.page.range_scope", "L4", "calculation", tags=("fast",))
def page_range_scope() -> None:
    """Clip uses the first file until Check min max is confirmed."""
    import pandas as pd

    project, first = _project_with_calculation("calc_range_scope", [])
    second_frame = harness.base_frame(200, seed=7)
    second_frame["FL1-A"] = second_frame["FL1-A"] + 10_000.0
    second = e2e.add_parquet(project, "second", second_frame)
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["files"] = [first, second]
    task["params"]["rows"] = []
    project.save()

    def column_range(path):
        values = pd.read_parquet(path, columns=["FL1-A"])["FL1-A"]
        values = pd.to_numeric(values, errors="coerce")
        return float(values.min()), float(values.max())

    first_range = column_range(first)
    second_range = column_range(second)
    harness.check(second_range[1] > first_range[1])

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        row = page._calc_rows[0]
        harness.eq(row["files"], [first, second])
        combo = page._calc_row_widgets[row["id"]]._calc_type_combo
        combo.setCurrentIndex(combo.findData("clip"))
        harness.pump(150)
        harness.wait_for(
            lambda: row.get("min") is not None, timeout=15,
            message="the first file's range",
        )
        harness.eq(row["min"], first_range[0])
        harness.eq(row["max"], first_range[1])
        harness.eq(row.get("range_scope"), "first")
        editor = page._calc_row_widgets[row["id"]]._calc_editor
        harness.contains(editor._calc_status.text(), "Temporary")

        # Cancelling the confirmation keeps the temporary range.
        with harness.patch_dialogs(
            _calc_page, question=QMessageBox.StandardButton.No
        ):
            editor._calc_check_btn.click()
        harness.pump(300)
        harness.eq(row["max"], first_range[1])
        harness.eq(row.get("range_scope"), "first")

        # Confirming checks every file and widens Max to the second file.
        with harness.patch_dialogs(
            _calc_page, question=QMessageBox.StandardButton.Yes
        ):
            editor._calc_check_btn.click()
        harness.wait_for(
            lambda: row.get("range_scope") == "all"
            and row.get("max") == second_range[1],
            timeout=20,
            message="the full min/max check",
        )
        harness.eq(row["min"], min(first_range[0], second_range[0]))
        harness.contains(editor._calc_status.text(), "Checked all 2")
    finally:
        _close(window)


@harness.case("calc.page.input_commit", "L4", "calculation",
              tags=("fast",))
def page_input_commit() -> None:
    """Typing in a number field only applies when editing finishes."""
    project, parquet = _project_with_calculation("calc_input_commit", [])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = []
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        row = page._calc_rows[0]
        editor = page._calc_row_widgets[row["id"]]._calc_editor
        spin = editor._calc_value
        harness.check(not spin.keyboardTracking())
        harness.wait_for(
            lambda: not page._calc_preview_timer.isActive(), timeout=10,
            message="the initial preview",
        )

        spin.lineEdit().setText("12.5")
        harness.pump(350)
        harness.eq(row["value"], 0.0, "typing applied the intermediate value")
        harness.check(
            not page._calc_preview_timer.isActive(),
            "typing scheduled a preview",
        )

        spin.interpretText()
        harness.pump(50)
        harness.eq(row["value"], 12.5)
    finally:
        _close(window)


@harness.case("calc.page.type_switch", "L4", "calculation", tags=("fast",))
def page_type_switch_rebuilds_one_row() -> None:
    """A type switch rebuilds only that row and reuses cached column lists."""
    project, parquet = _project_with_calculation("calc_type_switch", [])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = []
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        first = page._calc_rows[0]
        _calc_page._calc_add_row(ctx, page)
        second = page._calc_rows[1]
        first_widget = page._calc_row_widgets[first["id"]]
        second_widget = page._calc_row_widgets[second["id"]]
        harness.check(bool(page._calc_common_cache), "column lists are cached")

        combo = first_widget._calc_type_combo
        combo.setCurrentIndex(combo.findData("clip"))
        harness.pump(250)
        harness.eq(first["type"], "clip")
        harness.check(
            page._calc_row_widgets[first["id"]] is not first_widget,
            "the edited row was rebuilt",
        )
        harness.check(
            page._calc_row_widgets[second["id"]] is second_widget,
            "an unrelated row was rebuilt too",
        )
    finally:
        _close(window)


@harness.case("calc.page.column_widths", "L4", "calculation",
              tags=("fast",))
def page_column_widths() -> None:
    """The calculation columns can be widened and stay that way."""
    project, parquet = _project_with_calculation("calc_col_widths", [])
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["rows"] = []
    project.save()

    window = _open(project)
    try:
        window._open_module("calc-1", "calculation", "Calculation")
        harness.pump(400)
        page = window.tabs.currentWidget()
        ctx = window._ctx
        _calc_page._calc_add_row(ctx, page)
        row = page._calc_rows[0]
        harness.eq(page._calc_col_widths["name"], 136)
        harness.eq(page._calc_col_widths["type"], 96)

        _calc_page._calc_set_col_width(page, "name", 220)
        harness.pump(50)
        harness.eq(page._calc_header_labels["name"].width(), 220)
        harness.eq(
            page._calc_row_widgets[row["id"]]._calc_name_edit.width(), 220
        )

        # Widths are clamped and survive a row rebuild.
        _calc_page._calc_set_col_width(page, "type", 10)
        harness.eq(page._calc_col_widths["type"], 70)
        _calc_page._calc_rebuild_rows(ctx, page, select_id=row["id"])
        harness.pump(100)
        widget = page._calc_row_widgets[row["id"]]
        harness.eq(widget._calc_name_edit.width(), 220)
        harness.eq(widget._calc_type_combo.width(), 70)
        harness.eq(page._calc_header_labels["type"].width(), 70)

        # The header columns sit above the row columns (the frame border can
        # shift the first columns by a pixel or two).
        header = {
            key: label.mapTo(page, QPoint(0, 0)).x()
            for key, label in page._calc_header_labels.items()
        }
        row_x = {
            key: getattr(widget, attr).mapTo(page, QPoint(0, 0)).x()
            for key, attr in _calc_page._COL_WIDTH_ATTRS.items()
        }
        for key, x in header.items():
            harness.check(
                abs(row_x[key] - x) <= 3,
                f"{key}: header at {x}, row at {row_x[key]}",
            )
        # Resizing never makes the row controls overlap.
        params = widget._calc_params_host
        harness.check(
            widget._calc_files_btn.geometry().right()
            < params.geometry().left()
            and params.geometry().right()
            < widget._calc_name_edit.geometry().left(),
            "row columns overlap after resizing",
        )

        # The Parameters/New channel boundary resizes Parameters itself.
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication

        handle = next(
            item for item in page._calc_col_handles
            if item._key == "params"
        )
        before_params = page._calc_params_header.width()
        before_name = page._calc_col_widths["name"]
        local = QPointF(handle.width() / 2.0, handle.height() / 2.0)
        global_x = float(handle.mapToGlobal(local.toPoint()).x())

        def drag(kind, x, buttons):
            event = QMouseEvent(
                kind, local, QPointF(x, 0.0),
                Qt.MouseButton.LeftButton, buttons,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(handle, event)

        drag(QEvent.Type.MouseButtonPress, global_x,
             Qt.MouseButton.LeftButton)
        drag(QEvent.Type.MouseMove, global_x + 40.0,
             Qt.MouseButton.LeftButton)
        drag(QEvent.Type.MouseButtonRelease, global_x + 40.0,
             Qt.MouseButton.NoButton)
        harness.pump(150)
        harness.check(
            page._calc_params_header.width() >= before_params + 30,
            f"the Parameters boundary did not widen Parameters: "
            f"{page._calc_params_header.width()} vs {before_params}",
        )
        harness.eq(
            page._calc_col_widths["name"], before_name,
            "the Parameters boundary changed New channel instead",
        )
        harness.eq(
            widget._calc_params_host.width(),
            page._calc_params_header.width(),
        )

        # Double-clicking the boundary restores the auto-fill width.
        double = QMouseEvent(
            QEvent.Type.MouseButtonDblClick, local, QPointF(global_x, 0.0),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(handle, double)
        harness.pump(150)
        harness.check(
            page._calc_params_width is None,
            "double-click did not restore automatic Parameters width",
        )
    finally:
        _close(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
