"""L4: Figure — add/duplicate/delete plots, breaks and saved plot definitions."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import numpy as np
import tifffile
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QToolTip,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402
import _e2e_helpers as e2e  # noqa: E402

from smage.modules.figure.page import _FigurePermuteDialog  # noqa: E402
from smage.modules.figure import page as _figure_page
from smage.data import workers as _workers  # noqa: E402
from smage.data.image_index import _build_image_index_files  # noqa: E402
from smage.widgets.controls import _SizeField  # noqa: E402
from smage.widgets import picker as _widgets_picker  # noqa: E402
from smage.widgets.plot import export as _widgets_plot_export  # noqa: E402
from smage.widgets.plot import renderer as _widgets_plot_renderer  # noqa: E402


def _open(case_id: str):
    task = harness.task_def("figure", task_id="fig-1", name="Figure")
    project = harness.new_project(case_id, rows=60, tasks=[task])
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(450)
    return window, project, window.tabs.currentWidget()


def _close(window) -> None:
    harness.close_window(window)


def _assert_axis_margin(test, view_range, lo, hi, label) -> None:
    """The configured min/max sit at 5 % and 95 % of the visible axis."""
    span = view_range[1] - view_range[0]
    test.check(span > 0, f"{label}: empty view range {view_range}")
    pos_lo = (lo - view_range[0]) / span
    pos_hi = (hi - view_range[0]) / span
    test.check(
        abs(pos_lo - 0.05) < 1e-6,
        f"{label}: min at 5 % of the axis, got {pos_lo:.4f} ({view_range})",
    )
    test.check(
        abs(pos_hi - 0.95) < 1e-6,
        f"{label}: max at 95 % of the axis, got {pos_hi:.4f} ({view_range})",
    )


@harness.case("mod.figure.add", "L4", "figure", tags=("fast",))
def add_plots() -> None:
    window, _project, page = _open("figure_add")
    try:
        ctx = window._ctx
        harness.eq(page._fig_plots, [])
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(300)
        harness.eq(len(page._fig_plots), 1)
        harness.eq(len(page._fig_cards), 1)
        plot = page._fig_plots[0]
        harness.eq(plot["type"], "scatter")
        harness.check(plot["file"] is not None)
        harness.check(bool(plot["x"]) and bool(plot["y"]))
        harness.eq(page._fig_selected, [0])

        _figure_page._figure_add_plot(ctx, page, "histogram")
        harness.pump(250)
        harness.eq(len(page._fig_plots), 2)
        harness.eq(page._fig_plots[1]["type"], "histogram")
        harness.eq(page._fig_plots[1]["y"], None)
    finally:
        _close(window)


@harness.case(
    "mod.figure.range_fallback", "L4", "figure", tags=("fast",)
)
def range_fallback() -> None:
    """From scale stays selected without a Scale and uses the data extent."""
    window, _project, page = _open("figure_range_fallback")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(300)
        plot = page._fig_plots[0]
        harness.eq(plot.get("x_range_mode"), "scale")
        harness.eq(plot.get("y_range_mode"), "scale")

        combos = [
            combo for combo in page._fig_settings_layout.parentWidget()
            .findChildren(QComboBox)
            if combo.findData("auto") >= 0
            and combo.findData("manual") >= 0
        ]
        harness.eq(len(combos), 2)
        harness.check(
            all(combo.findData("scale") >= 0 for combo in combos),
            "From scale remains an option without a Scale",
        )
        harness.check(
            all(combo.currentData() == "scale" for combo in combos),
            "the user's From scale choice is kept",
        )
        hints = [
            label.text()
            for label in page._fig_settings_layout.parentWidget()
            .findChildren(QLabel)
        ]
        harness.check(
            any("using the data extent" in text for text in hints),
            f"the fallback explains the data extent: {hints}",
        )
    finally:
        _close(window)


@harness.case(
    "mod.figure.range_kept_on_file_switch", "L4", "figure", tags=("fast",)
)
def range_kept_on_file_switch() -> None:
    """Switching to a file without a Scale keeps the From scale choice."""
    import pandas as pd

    project = harness.new_project("figure_range_file_switch", rows=60)
    first = project.data_dir / "case.parquet"
    second = project.data_dir / "second.parquet"
    frame = pd.read_parquet(first)
    frame.to_parquet(second, index=False)
    columns = project.load_columns()
    columns[second.name] = list(columns[first.name])
    project.save_columns(columns)
    processed = project.workflow["tasks"][0]["params"]["processed"]
    processed.append({
        "name": "second.fcs",
        "source": "C:/data/second.fcs",
        "parquet": str(second),
        "rows": int(len(frame)),
    })
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    scale = harness.task_def(
        "scale", task_id="s-1", name="Scale",
        params={
            "files": [str(first)],
            "columns": [
                {"name": "FSC-A", "method": "linear", "param": None,
                 "min": 10_000.0, "max": 90_000.0},
                {"name": "SSC-A", "method": "linear", "param": None,
                 "min": 10_000.0, "max": 50_000.0},
            ],
        },
        children=[figure],
    )
    project.workflow["tasks"][0]["children"].append(scale)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(400)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(300)
        plot = page._fig_plots[0]
        harness.eq(plot.get("x_range_mode"), "scale")
        harness.eq(plot.get("y_range_mode"), "scale")

        settings = page._fig_settings_layout.parentWidget()
        file_combo = next(
            combo for combo in settings.findChildren(QComboBox)
            if combo.findData(str(second)) >= 0
        )
        file_combo.setCurrentIndex(file_combo.findData(str(second)))
        harness.pump(300)
        harness.eq(plot.get("file"), str(second))
        harness.eq(
            plot.get("x_range_mode"), "scale",
            "switching files must not turn From scale into Auto",
        )
        harness.eq(plot.get("y_range_mode"), "scale")
        combos = [
            combo for combo in settings.findChildren(QComboBox)
            if combo.findData("auto") >= 0
            and combo.findData("manual") >= 0
        ]
        harness.check(
            all(combo.currentData() == "scale" for combo in combos),
            "the range dropdowns still show From scale",
        )
    finally:
        _close(window)


@harness.case("mod.figure.range_modes", "L4", "figure", tags=("fast",))
def range_modes() -> None:
    """New scatters use From scale, and Manual pre-fills the current range."""
    project = harness.new_project("figure_range_modes", rows=80)
    parquet = str(project.data_dir / "case.parquet")
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    scale = harness.task_def(
        "scale", task_id="s-1", name="Scale",
        params={
            "files": [parquet],
            "columns": [
                {"name": "x", "method": "linear", "param": None,
                 "min": 1.0, "max": 9.0},
                {"name": "y", "method": "linear", "param": None,
                 "min": 0.0, "max": 2.0},
            ],
        },
        children=[figure],
    )
    project.workflow["tasks"][0]["children"].append(scale)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(400)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(300)
        plot = page._fig_plots[0]
        harness.eq(plot.get("x_range_mode"), "scale")
        harness.eq(plot.get("y_range_mode"), "scale")
        widget = page._fig_cards[0].plot_widget()
        xr, yr = widget.getPlotItem().getViewBox().viewRange()
        _assert_axis_margin(harness, xr, 1.0, 9.0, "from-scale x")
        _assert_axis_margin(harness, yr, 0.0, 2.0, "from-scale y")

        combos = [
            combo for combo in page._fig_settings_layout.parentWidget()
            .findChildren(QComboBox)
            if combo.findData("scale") >= 0
            and combo.findData("manual") >= 0
        ]
        harness.eq(len(combos), 2)
        harness.check(
            all(combo.currentData() == "scale" for combo in combos),
            "new scatter defaults to From scale",
        )

        x_combo = combos[0]
        x_combo.setCurrentIndex(x_combo.findData("manual"))
        harness.pump(120)
        harness.eq(plot.get("x_range_mode"), "manual")
        harness.check(plot.get("xmin") is not None)
        harness.check(plot.get("xmax") is not None)
        harness.check(abs(plot["xmin"] - 1.0) < 1e-6)
        harness.check(abs(plot["xmax"] - 9.0) < 1e-6)

        x_combo.setCurrentIndex(x_combo.findData("auto"))
        harness.pump(120)
        harness.eq(plot.get("x_range_mode"), "auto")
        xr, _yr = widget.getPlotItem().getViewBox().viewRange()
        data_min = getattr(widget, "_data_xmin", None)
        data_max = getattr(widget, "_data_xmax", None)
        harness.check(
            data_min is not None and data_max is not None,
            "Auto has a data extent",
        )
        _assert_axis_margin(
            harness, xr, data_min, data_max, "auto x"
        )
    finally:
        _close(window)


@harness.case("mod.figure.channel_ranges", "L4", "figure", tags=("fast",))
def channel_range_records() -> None:
    """Each channel keeps its own mode and manual range."""
    from smage.widgets.plot import renderer

    plot = {
        "type": "scatter", "file": "f", "x": "Channel 1",
        "x_range_mode": "manual", "xmin": 1.0, "xmax": 9.0,
    }
    renderer._figure_sync_range_record(plot, "x")
    harness.eq(plot["x_ranges"]["Channel 1"]["mode"], "manual")

    plot["x"] = "Channel 2"
    renderer._figure_sync_range_record(plot, "x")
    harness.eq(plot["x_range_mode"], "scale")
    harness.check(plot["xmin"] is None and plot["xmax"] is None)

    plot["x_range_mode"] = "auto"
    renderer._figure_save_range_record(plot, "x", "auto")
    plot["x"] = "Channel 1"
    renderer._figure_sync_range_record(plot, "x")
    harness.eq(plot["x_range_mode"], "manual")
    harness.eq(plot["xmin"], 1.0)
    harness.eq(plot["xmax"], 9.0)

    plot["x"] = "Channel 2"
    renderer._figure_sync_range_record(plot, "x")
    harness.eq(plot["x_range_mode"], "auto")


@harness.case("mod.figure.scale_defaults", "L4", "figure", tags=("fast",))
def scale_axis_defaults() -> None:
    """Auto axes take their default range from the nearest upstream Scale."""
    project = harness.new_project("figure_scale_defaults", rows=80)
    parquet = str(project.data_dir / "case.parquet")
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    scale = harness.task_def(
        "scale", task_id="s-1", name="Scale",
        params={
            "files": [parquet],
            "columns": [
                {"name": "FL1-A", "method": "linear", "param": None,
                 "min": 10.0, "max": 90.0},
                # Only the lower side is configured on this channel.
                {"name": "FL2-A", "method": "linear", "param": None,
                 "min": 5.0, "max": None},
            ],
        },
        children=[figure],
    )
    project.workflow["tasks"][0]["children"].append(scale)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(400)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(250)
        plot = page._fig_plots[0]
        card = page._fig_cards[0]

        plot["x"], plot["y"] = "FL1-A", "FL2-A"
        plot["xmin"] = plot["xmax"] = None
        plot["ymin"] = plot["ymax"] = None
        # Changing the axis rebuilds the settings; the automatic fallback is
        # then replaced by From scale for FL1-A (which has both sides).
        _figure_page._figure_rebuild_settings(ctx, page)
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        harness.pump(150)
        xr, _yr = card.plot_widget().getPlotItem().getViewBox().viewRange()
        _assert_axis_margin(harness, xr, 10.0, 90.0, "FL1-A x")

        # The range inputs show the same Scale default as the view.
        _figure_page._figure_rebuild_settings(ctx, page)
        harness.pump(100)
        texts = {
            edit.text()
            for edit in page._fig_settings_layout.parentWidget()
            .findChildren(QLineEdit)
        }
        harness.check(
            "10.0" in texts and "90.0" in texts,
            f"range fields show the Scale bounds: {texts}",
        )

        # Manual mode wins over the Scale default.
        plot["x_range_mode"] = "manual"
        plot["xmin"], plot["xmax"] = 20.0, 40.0
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        harness.pump(150)
        xr, _yr = card.plot_widget().getPlotItem().getViewBox().viewRange()
        _assert_axis_margin(harness, xr, 20.0, 40.0, "manual x")

        # A Scale with only one side does not qualify: From scale falls back
        # to the data extent on both sides.
        plot["x"] = "FL2-A"
        plot["x_range_mode"] = "scale"
        plot["xmin"] = plot["xmax"] = None
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        harness.pump(150)
        xr, _yr = card.plot_widget().getPlotItem().getViewBox().viewRange()
        data_min = getattr(card.plot_widget(), "_data_xmin", None)
        data_max = getattr(card.plot_widget(), "_data_xmax", None)
        harness.check(
            data_min is not None and data_max is not None,
            "the fallback has a data extent",
        )
        _assert_axis_margin(
            harness, xr, data_min, data_max, "one-sided Scale fallback"
        )
    finally:
        _close(window)


@harness.case("mod.figure.axis_margin", "L4", "figure", tags=("fast",))
def axis_margin() -> None:
    """Data plots keep a 5 % border; the saved range values stay unpadded."""
    window, _project, page = _open("figure_axis_margin")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(300)
        _figure_page._figure_add_plot(ctx, page, "histogram")
        harness.pump(300)

        scatter = page._fig_cards[0].plot_widget()
        xr, yr = scatter.getPlotItem().getViewBox().viewRange()
        _assert_axis_margin(
            harness, xr, scatter._data_xmin, scatter._data_xmax, "scatter x"
        )
        _assert_axis_margin(
            harness, yr, scatter._data_ymin, scatter._data_ymax, "scatter y"
        )

        hist = page._fig_cards[1].plot_widget()
        hx, hy = hist.getPlotItem().getViewBox().viewRange()
        _assert_axis_margin(
            harness, hx, hist._data_xmin, hist._data_xmax, "histogram x"
        )
        # Counts follow the strict rule, so 0 sits just above the bottom edge.
        _assert_axis_margin(
            harness, hy, hist._data_ymin, hist._data_ymax, "histogram y"
        )

        # Empty or missing ranges are left to auto-range.
        harness.check(
            _widgets_plot_renderer._figure_pad_range(5.0, 5.0) is None,
            "an empty range is not padded",
        )
        harness.check(
            _widgets_plot_renderer._figure_pad_range(None, 1.0) is None,
            "a missing bound is not padded",
        )
    finally:
        _close(window)


@harness.case(
    "mod.figure.multi_manual_ranges", "L4", "figure", tags=("fast",)
)
def multi_manual_ranges() -> None:
    """Multi-plot Manual ranges convert original units on each channel."""
    import math

    from smage.widgets.controls import _LogStepSpinBox

    project = harness.new_project("figure_multi_manual", rows=80)
    parquet = str(project.data_dir / "case.parquet")
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    scale = harness.task_def(
        "scale", task_id="s-1", name="Scale",
        params={
            "files": [parquet],
            "columns": [
                {"name": "FL1-A", "method": "arcsinh", "param": 1000.0,
                 "min": 0.0, "max": 65535.0},
                {"name": "FL2-A", "method": "arcsinh", "param": 1000.0,
                 "min": 0.0, "max": 65535.0},
                {"name": "FL3-A", "method": "linear", "param": None,
                 "min": 0.0, "max": 65535.0},
            ],
        },
        children=[figure],
    )
    project.workflow["tasks"][0]["children"].append(scale)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(400)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        for _ in range(2):
            _figure_page._figure_add_plot(ctx, page, "scatter")
            harness.pump(200)
        plots = page._fig_plots
        plots[0]["x"], plots[0]["y"] = "FL1-A", "FL2-A"
        plots[1]["x"], plots[1]["y"] = "FL3-A", "FL2-A"
        for i, plot in enumerate(plots):
            _widgets_plot_renderer._figure_sync_range_record(plot, "x")
            _widgets_plot_renderer._figure_sync_range_record(plot, "y")
            _figure_page._figure_apply_change(ctx, page, i, plot)
        _figure_page._figure_set_selection(ctx, page, [0, 1])
        harness.pump(200)
        host = page._fig_settings_layout.parentWidget()

        # Put both the X and Y rows into Manual (each change rebuilds).
        for _ in range(2):
            modes = [
                combo for combo in host.findChildren(QComboBox)
                if combo.findData("manual") >= 0
                and combo.findData("auto") >= 0
            ]
            target = next(
                (combo for combo in modes if combo.currentData() != "manual"),
                None,
            )
            if target is None:
                break
            target.setCurrentIndex(target.findData("manual"))
            harness.pump(150)

        spins = host.findChildren(_LogStepSpinBox)
        harness.check(len(spins) >= 4, f"range spins: {len(spins)}")
        # The point-size/bins fields come first; the two range rows are last.
        for spin, value in zip(spins[-4:], (0, 10000, 0, 10000)):
            spin.edit.setText(str(value))
            spin.edit.editingFinished.emit()
        harness.pump(200)

        # FL1-A is arcsinh: 10000 original becomes asinh(10) plot units.
        arc = math.asinh(10000 / 1000.0)
        harness.check(
            abs(plots[0]["xmax"] - arc) < 1e-6,
            f"arcsinh x max: {plots[0]['xmax']} vs {arc}",
        )
        harness.check(abs(plots[0]["xmin"]) < 1e-9)
        # FL3-A is linear: the value is stored unchanged.
        harness.check(abs(plots[1]["xmax"] - 10000.0) < 1e-6)
        # Both Y axes use FL2-A (arcsinh).
        harness.check(abs(plots[0]["ymax"] - arc) < 1e-6)
        harness.check(abs(plots[1]["ymax"] - arc) < 1e-6)

        # The single-plot display converts back without a NaN.
        configs = _widgets_plot_renderer._figure_axis_scale_configs(
            ctx, page._fig_task_id, parquet, "FL1-A",
            page._fig_column_transforms,
        )
        shown = _widgets_plot_renderer._figure_display_range_value(
            plots[0]["xmax"], configs
        )
        harness.check(math.isfinite(shown))
        harness.check(abs(shown - 10000.0) < 1e-6)
    finally:
        _close(window)


@harness.case("mod.figure.image_readout", "L4", "figure", tags=("fast",))
def image_cursor_readout() -> None:
    """An image plot reports x/y and every visible layer's value."""
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, _parquet = e2e.image_project("figure_readout", tasks=[figure])
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(350)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(400)
        widget = page._fig_cards[0].plot_widget()
        probe = getattr(widget, "_image_probe", None)
        harness.check(probe is not None, "the image probe is retained")
        harness.check(bool(probe.get("layers")), "one layer is probeable")
        harness.eq(
            widget.getPlotItem().getAxis("bottom").labelText, "x",
            "the image X axis is the pixel x coordinate",
        )
        harness.eq(
            widget.getPlotItem().getAxis("left").labelText, "y",
            "the image Y axis is the pixel y coordinate",
        )

        viewbox = widget.getPlotItem().getViewBox()
        scene_pos = viewbox.mapViewToScene(QPointF(7.0, 7.0))
        _widgets_plot_renderer._figure_update_cursor_readout(
            widget, scene_pos
        )
        text = widget.getPlotItem().readoutText.text()
        harness.check("x: 7" in text and "y: 7" in text, text)
        harness.check("Channel 1:" in text, text)
        harness.check("200.0" in text, "one-decimal intensity: " + text)
        harness.check("—" not in text, text)
    finally:
        _close(window)


@harness.case("mod.figure.image_async_open", "L4", "figure", tags=("fast",))
def image_loads_after_module_opens() -> None:
    """A Figure module opens before its image raster is read.

    The raster lives on the background worker, so a slow (large) read can
    neither delay the module window nor blank an image that is already on
    screen when the view changes.
    """
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, _parquet = e2e.image_project("figure_async_open", tasks=[figure])
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(300)
    original = _workers._FigureRasterWorker._compute
    started = threading.Event()
    release = threading.Event()
    view_started = threading.Event()
    view_release = threading.Event()
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.wait_for(
            lambda: getattr(
                page._fig_cards[0].plot_widget(), "_img_data", None
            ) is not None,
            timeout=20, message="the first image",
        )
        _figure_page._figure_save_now(ctx, page)
        _figure_page._figure_close(ctx, page)
        harness.pump(100)

        def blocked(worker_self, *args, **kwargs):
            started.set()
            release.wait(20)
            return original(worker_self, *args, **kwargs)

        _workers._FigureRasterWorker._compute = blocked
        began = time.perf_counter()
        window._open_module("fig-1", "figure", "Figure")
        opened = time.perf_counter() - began
        page = window.tabs.currentWidget()
        widget = page._fig_cards[0].plot_widget()
        harness.check(
            opened < 5.0,
            f"the module opens while the image is read ({opened:.2f}s)",
        )
        harness.check(
            getattr(widget, "_img_path", None) is not None,
            "the image plot is built",
        )
        harness.check(
            getattr(widget, "_img_data", None) is None,
            "no raster before the worker answers",
        )
        harness.check(started.wait(10), "the worker started reading")
        release.set()
        harness.wait_for(
            lambda: getattr(widget, "_img_data", None) is not None,
            timeout=20, message="the image after the worker finished",
        )

        # A new view while a crop is being read keeps the old image visible.
        def blocked_view(worker_self, *args, **kwargs):
            view_started.set()
            view_release.wait(20)
            return original(worker_self, *args, **kwargs)

        _workers._FigureRasterWorker._compute = blocked_view
        previous = widget._img_data
        viewbox = widget.getPlotItem().getViewBox()
        viewbox.setRange(xRange=(0, 16), yRange=(0, 16), padding=0)
        harness.wait_for(
            lambda: view_started.is_set(), timeout=10,
            message="the zoom starts a read",
        )
        harness.check(
            widget._img_data is previous,
            "the previous image stays on screen while the zoom loads",
        )
        view_release.set()
        harness.wait_for(
            lambda: widget._img_data is not previous,
            timeout=20, message="the zoomed image",
        )
    finally:
        release.set()
        view_release.set()
        _workers._FigureRasterWorker._compute = original
        _close(window)


@harness.case("mod.figure.image_many_layers", "L4", "figure", tags=("fast",))
def image_many_layers() -> None:
    """An image with more layers than the old cache still draws, once."""
    from smage.core.image_ops import (
        _image_level_for_view, _image_uses_raw,
    )

    # Raw reads are capped for interactive views; exports keep exact pixels.
    levels = [{"block": 4}, {"block": 8}, {"block": 16}]
    harness.check(
        _image_uses_raw((0, 500, 0, 500), 2, levels, 4_000_000),
        "a small deep-zoom area reads raw pixels",
    )
    harness.check(
        not _image_uses_raw((0, 3000, 0, 3000), 2, levels, 4_000_000),
        "a full-frame view of a large image uses the pyramid",
    )
    harness.check(
        _image_uses_raw((0, 3000, 0, 3000), 2, levels, None),
        "an export (no cap) still reads raw pixels",
    )
    harness.eq(_image_level_for_view(2, levels)["block"], 4)
    harness.eq(_image_level_for_view(5, levels)["block"], 8)
    harness.eq(_image_level_for_view(100, levels)["block"], 16)

    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, parquet = e2e.image_project("figure_many_layers", tasks=[figure])
    import pandas as pd

    frame = pd.read_parquet(parquet)
    names = ["Channel 1"]
    for index in range(2, 13):
        name = f"Channel {index}"
        frame[name] = frame["Channel 1"] * (index % 3)
        names.append(name)
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns[Path(parquet).name] = list(frame.columns)
    project.save_columns(columns)
    project.save()
    _build_image_index_files(parquet)

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(300)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "image")
        plot = page._fig_plots[0]
        plot["layers"] = [
            {"parameter": name, "color": (40, 120, 200), "name": name}
            for name in names
        ]
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        widget = page._fig_cards[0].plot_widget()
        harness.wait_for(
            lambda: getattr(widget, "_img_data", None) is not None,
            timeout=30, message="all 12 layers",
        )
        # Every layer of the view stays cached (the old six-entry limit
        # could never gather them, so the plot redrew and re-read forever).
        keys = list(widget._fig_raster_keys)
        harness.eq(len(keys), 12, "one crop per layer")
        harness.check(
            all(key in page._fig_raster_cache for key in keys),
            "all layer crops are cached",
        )
        harness.eq(page._fig_raster_pending, {}, "nothing is still loading")
        harness.pump(400)
        harness.eq(
            [ref() for ref in page._fig_raster_waiting if ref() is not None],
            [], "the plot stopped waiting (no redraw loop)",
        )
        harness.eq(len(plot["layers"]), 12)

        # An unsampleable channel offers no histogram instead of a
        # full-column read on the UI thread.
        view = {"row": 0, "channel": "NotAChannel", "apply": lambda v: None}
        status = _figure_page._figure_hist_update(
            ctx, page, view, page._fig_task_id, parquet, "NotAChannel"
        )
        harness.eq(status, "unavailable")
        harness.check(
            not hasattr(page, "_fig_hist_sync_key"),
            "the deferred exact read is gone",
        )
    finally:
        _close(window)


@harness.case("mod.figure.image_deep_zoom", "L4", "figure", tags=("fast",))
def image_deep_zoom_raster() -> None:
    """Zooming past 1:1 samples one pixel per cell (no black grid)."""
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, parquet = e2e.image_project("figure_deep_zoom", tasks=[figure])
    window = harness.new_window()
    harness.open_project(window, project)
    try:
        ctx = window._ctx
        manifest = ctx._ensure_image_index(parquet)["manifest"]
        # Inside one bright square: every pixel there is 200, so a cell
        # without a sample would show up as the black 0 of the old grid.
        bbox = (5.3, 9.7, 5.3, 9.7)
        for spacing in (0.9, 0.25, 0.05):
            chan, rect, _frac = ctx._image_raster_raw(
                parquet, manifest, bbox, "Channel 1", spacing=spacing
            )
            harness.check(chan is not None, f"raster at spacing {spacing}")
            harness.eq(
                int((np.asarray(chan) == 0).sum()), 0,
                f"no empty cells at spacing {spacing}",
            )
            harness.eq(
                (rect.x(), rect.y(), rect.width(), rect.height()),
                (5.0, 5.0, 5.0, 5.0),
                "the raster is snapped to whole pixels",
            )
    finally:
        _close(window)


@harness.case("mod.figure.image_histogram", "L4", "figure", tags=("fast",))
def image_layer_histogram() -> None:
    """The channel histogram is sampled in the background, never on click."""
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, parquet = e2e.image_project("figure_histogram", tasks=[figure])
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(350)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(300)
        view = page._fig_hist_view
        harness.check(view is not None, "the panel asks for a distribution")
        key = view.get("key")
        harness.check(key is not None, "the view has a cache key")
        harness.wait_for(
            lambda: key in page._fig_hist_cache, timeout=20,
            message="the sampled histogram",
        )
        values = np.asarray(page._fig_hist_cache[key], dtype="float64")
        # The 32×32 test image is read in full (below the sample size):
        # two 5×5 squares of 200 on a zero background.
        harness.eq(values.size, 32 * 32, "the whole channel was sampled")
        harness.eq(int((values == 200.0).sum()), 50, "both squares are present")
        source = _figure_page._figure_hist_source(
            ctx, page._fig_task_id, parquet, "Channel 1"
        )
        harness.check(source is not None, "the channel resolves to a sample")
        harness.check(
            source[0] == parquet,
            "a base channel is sampled from its own parquet",
        )
    finally:
        _close(window)


@harness.case("mod.figure.origin_aspect", "L4", "figure", tags=("fast",))
def origin_matches_image_aspect() -> None:
    """Origin keeps H and gives W the image's width/height ratio."""
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, _parquet = e2e.image_project(
        "figure_origin_aspect", tasks=[figure], size=24, height=12
    )
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(350)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(300)
        plot = page._fig_plots[0]
        # Hide the legend so the card width is exactly H × image ratio
        # (a visible legend adds its own width to the card).
        plot["show_legend"] = False
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        harness.pump(120)

        host = page._fig_settings_layout.parentWidget()
        fields = host.findChildren(_SizeField)
        harness.check(len(fields) >= 3, f"size fields: {len(fields)}")
        width_field, height_field, resolution_field = fields[0], fields[1], fields[2]
        height_field.edit.setText("300")
        height_field._commit()
        harness.pump(120)
        harness.eq(plot["size"][1], 300, "H is committed")

        buttons = [
            button for button in host.findChildren(QPushButton)
            if button.text() == "Origin"
        ]
        harness.eq(len(buttons), 1, "one Origin button")
        buttons[0].click()
        harness.pump(120)
        # 24 wide / 12 high at H = 300 -> W = 600 (no legend).
        harness.eq(plot["size"], [600, 300])
        harness.eq(width_field.value(), 600)
        harness.eq(width_field.edit.text(), "600")
        harness.eq(resolution_field.value(), 60, "resolution follows W")

        # The multi-selection panel follows the same rule per image.
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(300)
        for index, image_plot in enumerate(page._fig_plots):
            image_plot["show_legend"] = False
            _figure_page._figure_resize_card(ctx, page, index, 440, 300)
            _figure_page._figure_apply_change(ctx, page, index, image_plot)
        harness.pump(150)
        _figure_page._figure_set_selection(ctx, page, [0, 1])
        harness.pump(200)
        host = page._fig_settings_layout.parentWidget()
        buttons = [
            button for button in host.findChildren(QPushButton)
            if button.text() == "Origin"
        ]
        harness.eq(len(buttons), 1, "one multi Origin button")
        buttons[0].click()
        harness.pump(150)
        for image_plot in page._fig_plots:
            harness.eq(image_plot["size"], [600, 300])
    finally:
        _close(window)


@harness.case("mod.figure.batch_save", "L4", "figure", tags=("fast",))
def batch_save_image() -> None:
    """Save batch writes one full-image PDF per file and keeps its log."""
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, _parquet = e2e.image_project(
        "figure_batch", tasks=[figure], size=24, height=12
    )
    second_tif = project.path.parent / "second.tif"
    tifffile.imwrite(
        second_tif,
        np.full((1, 12, 24), 120, dtype=np.uint8),
        metadata={"axes": "CYX"},
    )
    # The second file names its channel differently, so the plot's layer is
    # missing there (saved without it and logged).
    second_parquet, _ = e2e.import_into_project(
        project, "second", second_tif,
        params=[{"name": "Channel 1", "extract": True, "rename": "Other"}],
    )
    _build_image_index_files(second_parquet)

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(350)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(300)

        out_dir = project.path.parent / "batch_out"
        out_dir.mkdir(parents=True, exist_ok=True)
        _figure_page._figure_batch_open(ctx, page, 0)
        dialog = ctx._figure_batch_windows["fig-1"]
        harness.check(
            300 <= dialog.height() <= 520,
            f"the dialog is sized to its content ({dialog.height()} px)",
        )
        harness.check(page._fig_batch_active, "the page is locked")
        harness.check(
            not page._fig_settings_top.isEnabled(), "settings are locked"
        )
        harness.eq(len(dialog._selected), 2, "both files are selected")
        harness.eq(dialog._sample_list.count(), 2)
        # The picker can narrow the sample set.
        original_pick = _widgets_picker._pick_items_dialog
        _widgets_picker._pick_items_dialog = (
            lambda *a, **k: ["second.tif"]
        )
        try:
            dialog._choose_samples()
        finally:
            _widgets_picker._pick_items_dialog = original_pick
        harness.eq(len(dialog._selected), 1)
        harness.eq(dialog._sample_list.count(), 1)
        dialog._selected = list(dialog._records)
        dialog._refresh_samples()
        dialog._folder_field.setText(str(out_dir))
        dialog._resolution_field.setValue(0.5)
        dialog._suffix_field.setText("_x")
        dialog._on_start()
        harness.wait_for(
            lambda: not dialog._running and dialog._index >= len(dialog._queue),
            timeout=90, message="batch save",
        )
        names = sorted(path.name for path in out_dir.glob("*.pdf"))
        harness.eq(names, ["nuclei.tif_x.pdf", "second.tif_x.pdf"])
        for path in out_dir.glob("*.pdf"):
            harness.check(path.stat().st_size > 0, path.name)
        text = page._fig_log_edit.toPlainText()
        harness.check("Saved 1/2" in text, text)
        harness.check("Saved 2/2" in text, text)
        harness.check(
            "channel 'Channel 1' not available" in text,
            "a missing channel is logged: " + text,
        )

        with harness.patch_dialogs(
            _figure_page, information=QMessageBox.StandardButton.Ok
        ):
            dialog.close()
        harness.check(not page._fig_batch_active, "the page is unlocked")
        harness.check(page._fig_settings_top.isEnabled())

        # A filter whose module is gone is skipped and logged; the files are
        # still saved.
        out_dir_filter = project.path.parent / "batch_filter"
        out_dir_filter.mkdir(parents=True, exist_ok=True)
        page._fig_plots[0]["filter"] = {
            "task_id": "missing-gating", "gate_id": "g1",
        }
        _figure_page._figure_batch_open(ctx, page, 0)
        dialog = ctx._figure_batch_windows["fig-1"]
        dialog._folder_field.setText(str(out_dir_filter))
        dialog._on_start()
        harness.wait_for(
            lambda: not dialog._running and dialog._index >= len(dialog._queue),
            timeout=90, message="batch save without a valid filter",
        )
        harness.eq(len(list(out_dir_filter.glob("*.pdf"))), 2)
        harness.check(
            "filter not applied" in page._fig_log_edit.toPlainText(),
            "an unusable filter is logged",
        )
        with harness.patch_dialogs(
            _figure_page, information=QMessageBox.StandardButton.Ok
        ):
            dialog.close()
        page._fig_plots[0]["filter"] = None

        # The log is part of the module: saving and reopening the page
        # keeps it (the plot has to be saved for the page to reopen with it).
        _figure_page._figure_save_now(ctx, page)
        _figure_page._figure_close(ctx, page)
        window._open_module("fig-1", "figure", "Figure")
        harness.pump(300)
        page = window.tabs.currentWidget()
        harness.check(
            "Saved 2/2" in page._fig_log_edit.toPlainText(),
            "the log survives closing and reopening the module",
        )

        # Pause stops before any file; Continue saves them.
        out_dir2 = project.path.parent / "batch_paused"
        out_dir2.mkdir(parents=True, exist_ok=True)
        _figure_page._figure_batch_open(ctx, page, 0)
        dialog = ctx._figure_batch_windows["fig-1"]
        dialog._folder_field.setText(str(out_dir2))
        dialog._on_start()
        dialog._on_pause()
        harness.pump(300)
        harness.eq(list(out_dir2.glob("*.pdf")), [], "paused saves nothing")
        dialog._on_continue()
        harness.wait_for(
            lambda: not dialog._running and dialog._index >= len(dialog._queue),
            timeout=90, message="batch save after pause",
        )
        harness.eq(
            len(list(out_dir2.glob("*.pdf"))), 2,
            "Continue saves every file",
        )
        with harness.patch_dialogs(
            _figure_page, information=QMessageBox.StandardButton.Ok
        ):
            dialog.close()

        # The window follows the module: it hides when the page closes
        # (pausing a running batch) and comes back when the page reopens.
        out_dir3 = project.path.parent / "batch_hidden"
        out_dir3.mkdir(parents=True, exist_ok=True)
        _figure_page._figure_batch_open(ctx, page, 0)
        dialog = ctx._figure_batch_windows["fig-1"]
        dialog._folder_field.setText(str(out_dir3))
        dialog._on_start()
        with harness.patch_dialogs(
            _figure_page, question=QMessageBox.StandardButton.Yes
        ):
            _figure_page._figure_close(ctx, page)
        harness.check(
            not dialog.isVisible(), "the window hides with its module"
        )
        harness.check(dialog._paused, "a running batch pauses while hidden")
        harness.eq(
            list(out_dir3.glob("*.pdf")), [],
            "nothing is saved while the module is closed",
        )
        window._open_module("fig-1", "figure", "Figure")
        harness.pump(300)
        page = window.tabs.currentWidget()
        harness.check(
            dialog.isVisible(), "the window returns with the module"
        )
        harness.check(dialog._paused, "it returns in the paused state")
        harness.check(
            not page._fig_settings_top.isEnabled(),
            "the reopened page is locked while the batch window is open",
        )
        harness.check(
            ctx._figure_batch_windows.get("fig-1") is dialog,
            "the batch window keeps its state across the module close",
        )
        with harness.patch_dialogs(
            _figure_page, warning=QMessageBox.StandardButton.Yes
        ):
            dialog.close()
        harness.check(
            page._fig_settings_top.isEnabled(),
            "closing the window unlocks the reopened page",
        )
        harness.check(
            "fig-1" not in ctx._figure_batch_windows,
            "the closed window is forgotten",
        )
    finally:
        _close(window)


@harness.case("mod.figure.batch_low_resolution", "L4", "figure",
              tags=("fast",))
def batch_low_resolution_image() -> None:
    """A small resolution composes the whole image, without gaps."""
    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, parquet = e2e.image_project(
        "figure_batch_lowres", tasks=[figure], size=64, height=32,
        squares=((0, 64),), value=200,
    )
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(350)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(300)
        _figure_page._figure_batch_open(ctx, page, 0)
        dialog = ctx._figure_batch_windows["fig-1"]
        dialog._resolution_field.setValue(0.1)
        widget = dialog._build_full_widget(parquet, "nuclei.tif")
        rgba = np.asarray(widget._img_data)
        harness.eq(rgba.shape, (3, 6, 4), "target pixels for a 0.1 scale")
        # A uniform image must stay uniform (its single value normalises to
        # full intensity): the old band stitching copied rows at the wrong
        # scale and left a tall transparent/black gap in the middle.
        for channel in (0, 3):
            harness.eq(int(rgba[..., channel].min()), 255)
            harness.eq(int(rgba[..., channel].max()), 255)
        _figure_page._figure_batch_widget_discard(widget)
        dialog.force_close()
    finally:
        _close(window)


@harness.case("mod.figure.duplicate_delete", "L4", "figure", tags=("fast",))
def duplicate_delete() -> None:
    window, _project, page = _open("figure_dup")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(250)
        _figure_page._figure_duplicate_selected(ctx, page)
        harness.pump(250)
        harness.eq(len(page._fig_plots), 2)
        harness.eq(len(page._fig_cards), 2)
        harness.eq(page._fig_plots[0]["type"], page._fig_plots[1]["type"])

        page._fig_selected = [0]
        _figure_page._figure_delete_selected(ctx, page)
        harness.pump(250)
        harness.eq(len(page._fig_plots), 1)
        harness.eq(len(page._fig_cards), 1)
    finally:
        _close(window)


@harness.case("mod.figure.break_and_save", "L4", "figure", tags=("fast",))
def break_and_save() -> None:
    window, _project, page = _open("figure_save")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(250)
        plot = page._fig_plots[0]
        harness.check(not plot.get("break_before"))
        _figure_page._figure_toggle_break(ctx, page, [0])
        harness.check(page._fig_plots[0].get("break_before"))

        _figure_page._figure_save_now(ctx, page)
        task = window.project.workflow["tasks"][0]["children"][0]
        harness.eq(len(task["params"]["plots"]), 1)
        harness.check(task["params"]["plots"][0]["break_before"])

        from smage.project import Project

        saved = Project.load(window.project.path)
        child = saved.workflow["tasks"][0]["children"][0]
        harness.eq(len(child["params"]["plots"]), 1)
    finally:
        _close(window)


@harness.case("mod.figure.nxn", "L4", "figure", tags=("fast",))
def nxn() -> None:
    window, _project, page = _open("figure_nxn")
    try:
        ctx = window._ctx
        _widgets_picker._pick_items_dialog = lambda *a, **k: ["x", "y", "FL1-A"]
        _figure_page._figure_add_nxn(ctx, page)
        harness.pump(600)
        harness.eq(len(page._fig_plots), 3, "three variables give three pairs")
        harness.eq(len(page._fig_cards), 3)
        axes = {(plot["x"], plot["y"]) for plot in page._fig_plots}
        harness.eq(axes, {("x", "y"), ("x", "FL1-A"), ("y", "FL1-A")})
    finally:
        _close(window)


@harness.case("mod.figure.permute", "L4", "figure", tags=("fast",))
def permute() -> None:
    window, _project, page = _open("figure_permute")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(250)

        class FakeDialog:
            def exec(self):
                return QDialog.DialogCode.Accepted

            def dimension(self):
                return _FigurePermuteDialog.X_AXIS

            def values(self):
                return ["FL1-A", "FL2-A"]

            def new_row(self):
                return False

        window._figure_permute_dialog = lambda *a, **k: FakeDialog()
        _figure_page._figure_permute(ctx, page, 0)
        harness.pump(500)
        harness.eq(len(page._fig_plots), 3)
        harness.eq(
            [plot["x"] for plot in page._fig_plots],
            ["x", "FL1-A", "FL2-A"],
        )
    finally:
        _close(window)


@harness.case("mod.figure.image_overlay", "L4", "figure", tags=("fast",))
def image_overlay() -> None:
    task = harness.task_def("figure", task_id="fig-img", name="Figure")
    project, _parquet = e2e.image_project("figure_image", tasks=[task])
    window = e2e.open_window(project)
    try:
        page = e2e.open_page(window, "fig-img", "figure", "Figure")
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(500)
        harness.eq(page._fig_plots[0]["type"], "image")
        harness.check(bool(page._fig_plots[0].get("layers")),
                      "the image plot starts with one color layer")
        harness.eq(len(page._fig_cards), 1)
        harness.check(
            hasattr(page._fig_cards[0]._plot_widget, "_legend_widget"),
            "the image card has a side legend widget",
        )

        # Saving an image plot also writes its side legend.
        exported = project.data_dir / "image_plot.pdf"
        harness.check(
            _widgets_plot_export._plot_export_pdf(
                page._fig_cards[0].plot_widget(), exported
            ),
            "image plot with legend exports to PDF",
        )
        harness.check(exported.exists() and exported.stat().st_size > 1000,
                      "image PDF has content")

        _figure_page._figure_add_plot(ctx, page, "overlay")
        harness.pump(400)
        harness.eq(page._fig_plots[1]["type"], "overlay")
        harness.eq(page._fig_plots[1]["color_mode"], "overlay")
        harness.eq(len(page._fig_cards), 2)
    finally:
        e2e.close_window(window)


@harness.case("mod.figure.multi_image_channels", "L4", "figure",
              tags=("fast",))
def multi_image_channels() -> None:
    """Two selected images share a Channels table and batch edits apply."""
    import pandas as pd

    from smage.data.image_index import _build_image_index_files

    figure = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, parquet = e2e.image_project(
        "figure_multi_image", tasks=[figure]
    )
    frame = pd.read_parquet(parquet)
    frame["Channel 2"] = (frame["Channel 1"] > 0).astype("uint8") * 100
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns[Path(parquet).name] = list(frame.columns)
    project.save_columns(columns)
    project.save()
    _build_image_index_files(parquet)
    window = e2e.open_window(project)
    try:
        page = e2e.open_page(window, "fig-1", "figure", "Figure")
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(250)
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(250)
        _figure_page._figure_set_selection(ctx, page, [0, 1])
        harness.pump(200)

        settings = page._fig_settings_layout.parentWidget()
        tables = [
            table for table in settings.findChildren(QTableWidget)
            if table.columnCount() == 9
        ]
        harness.eq(len(tables), 1, "multi image shows one Channels table")
        table = tables[0]
        harness.eq(
            [table.horizontalHeaderItem(i).text() for i in range(9)],
            ["Show", "Parameter", "Palette", "Transp", "Color", "Min",
             "Max", "Name", "Alpha"],
        )
        harness.eq(table.rowCount(), 1)
        harness.eq(table.item(0, 1).text(), "Channel 1")

        table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        harness.pump(150)
        for plot in page._fig_plots[:2]:
            layer = plot["layers"][0]
            harness.check(not layer.get("visible"), "hide applied to both")
        table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        harness.pump(150)
        for plot in page._fig_plots[:2]:
            harness.check(plot["layers"][0].get("visible"), "show applied")

        min_edit = table.cellWidget(0, 5)
        min_edit.setText("5")
        min_edit.editingFinished.emit()
        harness.pump(150)
        for plot in page._fig_plots[:2]:
            harness.eq(plot["layers"][0].get("min"), 5.0)

        auto_btn = next(
            button for button in settings.findChildren(QPushButton)
            if button.text() == "Auto set"
        )
        auto_btn.click()
        harness.pump(200)
        for plot in page._fig_plots[:2]:
            harness.check(plot["layers"][0].get("min") is not None)
            harness.check(plot["layers"][0].get("max") is not None)

        original_picker = _widgets_picker._pick_items_dialog
        _widgets_picker._pick_items_dialog = lambda *a, **k: ["Channel 2"]
        try:
            add_btn = next(
                button for button in settings.findChildren(QPushButton)
                if button.text() == "Add channels…"
            )
            add_btn.click()
            harness.pump(250)
        finally:
            _widgets_picker._pick_items_dialog = original_picker
        tables = [
            table for table in settings.findChildren(QTableWidget)
            if table.columnCount() == 9
        ]
        table = tables[0]
        harness.eq(table.rowCount(), 2, "add channels grew the union")
        for plot in page._fig_plots[:2]:
            harness.eq(len(plot["layers"]), 2)
            harness.eq(plot["layers"][1]["parameter"], "Channel 2")

        row = next(
            index for index in range(table.rowCount())
            if table.item(index, 1).text() == "Channel 2"
        )
        table.setCurrentCell(row, 0)
        remove_btn = next(
            button for button in settings.findChildren(QPushButton)
            if button.text() == "Remove"
        )
        remove_btn.click()
        harness.pump(250)
        tables = [
            table for table in settings.findChildren(QTableWidget)
            if table.columnCount() == 9
        ]
        harness.eq(tables[0].rowCount(), 1, "remove dropped the channel")
        for plot in page._fig_plots[:2]:
            harness.eq(len(plot["layers"]), 1)

        labels = {label.text() for label in settings.findChildren(QLabel)}
        harness.check("Y range" in labels, "image Y range is exposed")
        harness.check("Resolution" in labels, "multi image resolution is exposed")
    finally:
        e2e.close_window(window)


@harness.case("mod.figure.image_layer_color", "L4", "figure",
              tags=("fast",))
def image_layer_color() -> None:
    """Picking an image-layer color updates the settings swatch too."""
    task = harness.task_def("figure", task_id="fig-color", name="Figure")
    project, _parquet = e2e.image_project("figure_layer_color", tasks=[task])
    window = e2e.open_window(project)
    try:
        page = e2e.open_page(window, "fig-color", "figure", "Figure")
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(500)
        tables = [
            table for table in page.findChildren(QTableWidget)
            if table.columnCount() == 9
            and table.horizontalHeaderItem(4) is not None
            and table.horizontalHeaderItem(4).text() == "Color"
        ]
        harness.check(len(tables) == 1, f"image layer tables: {len(tables)}")
        table = tables[0]
        button = table.cellWidget(0, 4)
        harness.check(button is not None)
        harness.check(
            tuple(page._fig_plots[0]["layers"][0]["color"]) != (3, 200, 50)
        )

        with harness.patch_dialogs(
            _widgets_plot_renderer, color=QColor(3, 200, 50)
        ):
            button.click()
        harness.eq(
            tuple(page._fig_plots[0]["layers"][0]["color"]),
            (3, 200, 50),
            "the layer stores the chosen color",
        )
        harness.check(
            "rgb(3,200,50)" in button.styleSheet().replace(" ", ""),
            f"the settings swatch is refreshed: {button.styleSheet()}",
        )
    finally:
        e2e.close_window(window)


@harness.case("mod.figure.box_select", "L4", "figure", tags=("fast",))
def box_select() -> None:
    window, _project, page = _open("figure_box")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(250)
        _figure_page._figure_set_selection(ctx, page, [1])
        _figure_page._figure_add_plot(ctx, page, "histogram")
        harness.pump(250)

        bounds = page._fig_scene.itemsBoundingRect().adjusted(-20, -20, 20, 20)
        _figure_page._figure_box_select(ctx, page, bounds, False)
        harness.eq(sorted(page._fig_selected), [0, 1])

        positions = _figure_page._figure_flow_positions(ctx, page._fig_cards, page._fig_plots)
        harness.eq(len(positions), 2)
    finally:
        _close(window)


@harness.case("mod.figure.save_as", "L4", "figure", tags=("fast",))
def save_plot_as() -> None:
    """Save as… writes what is on screen, as image or editable PDF."""
    window, project, page = _open("figure_save_as")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(300)
        plot_widget = page._fig_cards[0].plot_widget()
        out_dir = project.data_dir / "figure_export"
        out_dir.mkdir(parents=True, exist_ok=True)

        png = out_dir / "plot.png"
        harness.check(
            _widgets_plot_export._plot_export_image(plot_widget, png, "png"),
            "PNG export returned success",
        )
        harness.check(png.exists() and png.stat().st_size > 1000,
                      "PNG file has content")
        image = QImage(str(png))
        harness.check(image.width() > plot_widget.width(),
                      f"PNG is rendered above screen size: {image.width()}")

        # The export follows the current view: zooming changes the output.
        def pixels(path):
            picture = QImage(str(path)).convertToFormat(
                QImage.Format.Format_RGBA8888
            )
            frame = np.frombuffer(
                picture.bits(), dtype=np.uint8
            ).reshape(picture.height(), picture.bytesPerLine())
            return frame[:, :picture.width() * 4].copy()

        default_pixels = pixels(png)
        viewbox = plot_widget.getPlotItem().getViewBox()
        viewbox.setRange(xRange=(0.0, 50.0), yRange=(0.0, 50.0), padding=0)
        harness.pump(200)
        zoomed = out_dir / "plot_zoom.png"
        harness.check(
            _widgets_plot_export._plot_export_image(
                plot_widget, zoomed, "png"
            )
        )
        harness.check(
            not np.array_equal(default_pixels, pixels(zoomed)),
            "the PNG export reflects the zoomed view",
        )

        pdf = out_dir / "plot.pdf"
        harness.check(
            _widgets_plot_export._plot_export_pdf(plot_widget, pdf),
            "PDF export returned success",
        )
        harness.check(pdf.exists() and pdf.stat().st_size > 1000,
                      "PDF file has content")
        harness.check(pdf.read_bytes()[:4] == b"%PDF",
                      "PDF has a PDF header")

        # The whole path: right-click the plot, pick "Save as…" from the
        # card menu, and write the file (only the native dialog is stubbed).
        jpg = out_dir / "plot.jpg"
        original_dialog = QFileDialog.getSaveFileName
        original_menu_cls = _figure_page.QMenu
        seen_actions = []

        class _FakeMenu(QMenu):
            def exec(self, *args, **kwargs):
                seen_actions.extend(
                    action.text()
                    for action in self.actions()
                    if not action.isSeparator()
                )
                return next(
                    action for action in self.actions()
                    if action.text() == "Save as…"
                )

        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (str(jpg), "JPEG image (*.jpg *.jpeg)")
        )
        _figure_page.QMenu = _FakeMenu
        try:
            QTest.mouseClick(
                plot_widget.viewport(), Qt.MouseButton.RightButton,
                Qt.KeyboardModifier.NoModifier, QPoint(60, 60),
            )
            harness.pump(100)
        finally:
            QFileDialog.getSaveFileName = original_dialog
            _figure_page.QMenu = original_menu_cls
        harness.check("Save as…" in seen_actions,
                      f"card menu actions: {seen_actions}")
        harness.check(jpg.exists() and jpg.stat().st_size > 1000,
                      "Save as… wrote the JPEG through the plot menu")

        # Cancelling the dialog writes nothing.
        before = {path.name for path in out_dir.iterdir()}
        original_dialog = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
        try:
            _figure_page._figure_save_plot_as(ctx, page, 0)
        finally:
            QFileDialog.getSaveFileName = original_dialog
        harness.eq(
            {path.name for path in out_dir.iterdir()}, before,
            "cancelling Save as… leaves no file",
        )
    finally:
        _close(window)


@harness.case(
    "mod.figure.color_tooltip", "L4", "figure", tags=("fast",)
)
def colour_swatch_tooltip_stays_light() -> None:
    """The mixed-colour swatch keeps the light tooltip palette."""
    window, _project, page = _open("figure_colour_tooltip")
    try:
        ctx = window._ctx
        for _ in range(2):
            _figure_page._figure_add_plot(ctx, page, "scatter")
            harness.pump(200)
        plots = page._fig_plots
        for index, colour in enumerate(((255, 0, 0), (0, 0, 255))):
            plots[index]["color_mode"] = "solid"
            plots[index]["solid_color"] = colour
            _figure_page._figure_apply_change(ctx, page, index, plots[index])
        _figure_page._figure_set_selection(ctx, page, [0, 1])
        harness.pump(250)

        host = page._fig_settings_layout.parentWidget()
        buttons = [
            button for button in host.findChildren(QPushButton)
            if button.toolTip() == "Colors differ"
        ]
        harness.check(bool(buttons), "the mixed-colour swatch is shown")
        button = buttons[0]
        QToolTip.showText(QPoint(10, 10), button.toolTip(), button)
        QApplication.processEvents()
        # Enumerating every widget allocates a PySide wrapper per widget; a
        # cyclic collection triggered inside that C++ call would finalise the
        # settings panels of earlier cases at an unsafe moment (a native heap
        # crash seen in parallel suite runs). Collect at a controlled point.
        import gc as _gc
        _gc.collect()
        tip = next(
            (
                child for child in QApplication.allWidgets()
                if child.metaObject().className() == "QTipLabel"
            ),
            None,
        )
        harness.check(tip is not None, "the swatch tooltip is shown")
        if tip is not None:
            colour = QColor(tip.palette().color(QPalette.ColorRole.Window))
            harness.check(
                colour.lightness() >= 200,
                f"tooltip background is light: {colour.name()}",
            )
        QToolTip.hideText()
        QApplication.processEvents()
    finally:
        _close(window)


# ---------------------------------------------------------------------------
# Random labels palette (mask / label values)
# ---------------------------------------------------------------------------

def _label_colors():
    from smage.widgets import colormap as _widgets_colormap

    return _widgets_colormap._label_palette_colors()


@harness.case("mod.figure.label_palette", "L4", "figure", tags=("fast",))
def label_palette_definition() -> None:
    """24 stable colours; neighbours differ; values map by value mod 24."""
    from smage.widgets import colormap as _widgets_colormap

    colors = _widgets_colormap._label_palette_colors()
    harness.eq(len(colors), _widgets_colormap.LABEL_COLOR_COUNT)
    harness.eq(colors, _widgets_colormap._label_palette_colors(),
               "the colour table must be deterministic")
    for index in range(len(colors) - 1):
        harness.check(
            colors[index] != colors[index + 1],
            f"labels {index} and {index + 1} share a colour",
        )
    for rgb in colors:
        luminance = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
        harness.check(luminance <= 205, f"colour too light: {rgb}")

    cmap = _widgets_colormap._figure_colormap(
        _widgets_colormap.LABEL_PALETTE
    )
    harness.eq(len(cmap.label_colors), len(colors))

    indices, finite = _widgets_colormap._label_indices(
        np.array([0.0, 1.0, 23.0, 24.0, 25.0, -1.0, np.nan])
    )
    harness.eq(
        indices.tolist()[:6],
        [0, 1, 23, 0, 1, 23],
        "colour index is value mod 24 and ignores the data range",
    )
    harness.check(not bool(finite[-1]), "NaN is not a label")
    harness.eq(
        _widgets_colormap._label_transparent_mask(
            np.array([0.0, 1.0, 0.4, 2.0]), 0
        ).tolist(),
        [True, False, True, False],
    )
    harness.eq(
        _widgets_colormap._label_transparent_mask(
            np.array([0.0, 1.0]), None
        ).tolist(),
        [False, False],
        "no transparent value hides nothing",
    )


def _mask_project(case_id: str, rows: int = 30):
    import pandas as pd

    task = harness.task_def("figure", task_id="fig-1", name="Figure")
    project = harness.new_project(case_id, rows=rows, tasks=[task])
    parquet = project.data_dir / "case.parquet"
    frame = pd.read_parquet(parquet)
    frame["mask"] = (np.arange(len(frame)) % 6).astype("int64")
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns["case.parquet"] = list(frame.columns)
    project.save_columns(columns)
    project.save()
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fig-1", "figure", "Figure")
    harness.pump(400)
    return window, window.tabs.currentWidget(), list(frame["mask"])


@harness.case("mod.figure.label_scatter", "L4", "figure", tags=("fast",))
def label_scatter_colors() -> None:
    """Scatter colours follow the label value; the transparent value is hidden."""
    import pyqtgraph as pg

    from smage.widgets import colormap as _widgets_colormap

    window, page, masks = _mask_project("figure_label_scatter")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(350)
        plot = page._fig_plots[0]
        plot["color_mode"] = "parameter"
        plot["color_param"] = "mask"
        plot["palette"] = _widgets_colormap.LABEL_PALETTE
        plot["label_transparent"] = 0
        _figure_page._figure_refresh_all(ctx, page)
        harness.pump(500)

        widget = page._fig_cards[0].plot_widget()
        item = next(
            item for item in widget.items()
            if isinstance(item, pg.ScatterPlotItem)
        )
        brushes = np.atleast_1d(item.data["brush"]).tolist()
        xs = np.asarray(item.data["x"], dtype="float64")
        colors = _label_colors()
        harness.eq(len(brushes), len(masks))
        for position in range(len(masks)):
            # Points are drawn in the pool's stable order, so read the label
            # from the drawn x value (x equals the row index here).
            value = int(round(float(xs[position]))) % 6
            red, green, blue, alpha = brushes[position].color().getRgb()
            if value == 0:
                harness.eq(alpha, 0, f"label 0 is transparent at {position}")
                continue
            harness.eq(
                (red, green, blue), tuple(colors[int(value) % len(colors)]),
                f"label {value} at {position}",
            )
            harness.eq(alpha, 200)
    finally:
        _close(window)


@harness.case("mod.figure.label_image", "L4", "figure", tags=("fast",))
def label_image_layer() -> None:
    """An image layer with Random labels colours pixels by value mod 24."""
    import pandas as pd

    from smage.widgets import colormap as _widgets_colormap

    task = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, parquet = e2e.image_project(
        "figure_label_image", tasks=[task]
    )
    frame = pd.read_parquet(parquet)
    frame["Mask"] = ((frame["x"].to_numpy() // 5) % 6).astype("int64")
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns[Path(parquet).name] = list(frame.columns)
    project.save_columns(columns)
    project.save()
    _build_image_index_files(parquet)

    window = e2e.open_window(project)
    try:
        page = e2e.open_page(window, "fig-1", "figure", "Figure")
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(350)
        settings = page._fig_settings_layout.parentWidget()

        def find_table():
            return next(
                table for table in settings.findChildren(QTableWidget)
                if table.columnCount() == 9
            )

        table = find_table()
        harness.check(
            table.isColumnHidden(3),
            "the Transp column stays hidden without a label palette",
        )
        parameter_combo = table.cellWidget(0, 1)
        parameter_combo.setCurrentIndex(parameter_combo.findText("Mask"))
        harness.pump(300)
        table = find_table()
        palette_combo = table.cellWidget(0, 2)
        palette_combo.setCurrentIndex(
            palette_combo.findData(_widgets_colormap.LABEL_PALETTE)
        )
        harness.pump(400)

        table = find_table()
        harness.check(
            not table.isColumnHidden(3),
            "the Transp column appears for a Random labels layer",
        )
        harness.check(
            not table.cellWidget(0, 4).isEnabled(),
            "the colour swatch is disabled for a palette layer",
        )
        harness.check(
            not table.cellWidget(0, 5).isEnabled(),
            "Min is disabled for a Random labels layer",
        )
        transparent_edit = table.cellWidget(0, 3)
        harness.check(transparent_edit.isEnabled())
        transparent_edit.setText("0")
        transparent_edit.editingFinished.emit()
        harness.pump(400)
        harness.eq(
            page._fig_plots[0]["layers"][0].get("label_transparent"), 0.0
        )

        widget = page._fig_cards[0].plot_widget()
        harness.wait_for(
            lambda: getattr(widget, "_img_data", None) is not None,
            timeout=20,
            message="the label image raster",
        )
        rgba = widget._img_data
        colors = _label_colors()
        expected = {(0, 0, 0)} | {
            tuple(colors[value % len(colors)]) for value in range(1, 6)
        }
        found = {
            tuple(int(c) for c in rgba[0, x, :3])
            for x in range(0, rgba.shape[1], 2)
        }
        harness.check(
            found <= expected,
            f"unexpected image colours: {sorted(found - expected)}",
        )
        harness.check(
            (0, 0, 0) in found,
            "label 0 pixels stay transparent (black background)",
        )
        harness.check(len(found) >= 3, f"labels were not coloured: {found}")
        if rgba.shape[0] >= 2 and rgba.shape[1] >= 12:
            harness.eq(tuple(int(c) for c in rgba[0, 1, :3]), (0, 0, 0))
            harness.eq(
                tuple(int(c) for c in rgba[0, 6, :3]), tuple(colors[1])
            )
            harness.eq(
                tuple(int(c) for c in rgba[0, 11, :3]), tuple(colors[2])
            )
    finally:
        e2e.close_window(window)


@harness.case("mod.figure.label_multi", "L4", "figure", tags=("fast",))
def label_palette_multi_selection() -> None:
    """The combined Channels table applies a palette to every selected image."""
    import pandas as pd

    from smage.widgets import colormap as _widgets_colormap

    task = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, parquet = e2e.image_project(
        "figure_label_multi", tasks=[task]
    )
    frame = pd.read_parquet(parquet)
    frame["Mask"] = ((frame["x"].to_numpy() // 5) % 6).astype("int64")
    frame.to_parquet(parquet, index=False)
    columns = project.load_columns()
    columns[Path(parquet).name] = list(frame.columns)
    project.save_columns(columns)
    project.save()
    _build_image_index_files(parquet)

    window = e2e.open_window(project)
    try:
        page = e2e.open_page(window, "fig-1", "figure", "Figure")
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(250)
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(250)
        for plot in page._fig_plots[:2]:
            layer = plot["layers"][0]
            layer["parameter"] = "Mask"
            layer["name"] = "Mask"
        _figure_page._figure_set_selection(ctx, page, [0, 1])
        harness.pump(350)
        settings = page._fig_settings_layout.parentWidget()

        def find_table():
            return next(
                table for table in settings.findChildren(QTableWidget)
                if table.columnCount() == 9
            )

        table = find_table()
        harness.check(table.isColumnHidden(3))
        row = next(
            index for index in range(table.rowCount())
            if table.item(index, 1) is not None
            and table.item(index, 1).text() == "Mask"
        )
        palette_combo = table.cellWidget(row, 2)
        palette_combo.setCurrentIndex(
            palette_combo.findData(_widgets_colormap.LABEL_PALETTE)
        )
        harness.pump(450)

        table = find_table()
        harness.check(
            not table.isColumnHidden(3),
            "the Transp column appears in the combined table",
        )
        for plot in page._fig_plots[:2]:
            layer = next(
                l for l in plot["layers"] if l.get("parameter") == "Mask"
            )
            harness.eq(
                layer.get("palette"), _widgets_colormap.LABEL_PALETTE
            )
        row = next(
            index for index in range(table.rowCount())
            if table.item(index, 1) is not None
            and table.item(index, 1).text() == "Mask"
        )
        edit = table.cellWidget(row, 3)
        harness.check(edit.isEnabled())
        edit.setText("0")
        edit.editingFinished.emit()
        harness.pump(350)
        for plot in page._fig_plots[:2]:
            layer = next(
                l for l in plot["layers"] if l.get("parameter") == "Mask"
            )
            harness.eq(layer.get("label_transparent"), 0.0)
        alpha_edit = table.cellWidget(row, 8)
        harness.check(alpha_edit is not None, "the Alpha column is missing")
        harness.eq(alpha_edit.text(), "1")
        alpha_edit.setText("0.4")
        alpha_edit.editingFinished.emit()
        harness.pump(300)
        for plot in page._fig_plots[:2]:
            layer = next(
                l for l in plot["layers"] if l.get("parameter") == "Mask"
            )
            harness.eq(layer.get("alpha"), 0.4)
    finally:
        e2e.close_window(window)


@harness.case("mod.figure.image_layer_alpha", "L4", "figure", tags=("fast",))
def image_layer_alpha_and_widths() -> None:
    """Alpha scales a layer's contribution; channel columns can be dragged."""
    from PySide6.QtWidgets import QHeaderView, QTableWidget

    task = harness.task_def("figure", task_id="fig-1", name="Figure")
    project, _parquet = e2e.image_project(
        "figure_layer_alpha", tasks=[task]
    )
    window = e2e.open_window(project)
    try:
        page = e2e.open_page(window, "fig-1", "figure", "Figure")
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "image")
        harness.pump(350)
        settings = page._fig_settings_layout.parentWidget()

        def find_table():
            return next(
                table for table in settings.findChildren(QTableWidget)
                if table.columnCount() == 9
            )

        table = find_table()
        alpha_edit = table.cellWidget(0, 8)
        harness.check(alpha_edit is not None, "the Alpha column is missing")
        harness.eq(alpha_edit.text(), "1", "alpha defaults to 1")

        widget = page._fig_cards[0].plot_widget()
        harness.wait_for(
            lambda: getattr(widget, "_img_data", None) is not None,
            timeout=20,
            message="the image raster",
        )
        before = tuple(int(c) for c in widget._img_data[7, 7, :3])

        alpha_edit.setText("0.5")
        alpha_edit.editingFinished.emit()
        harness.pump(500)
        harness.eq(page._fig_plots[0]["layers"][0].get("alpha"), 0.5)
        after = tuple(int(c) for c in widget._img_data[7, 7, :3])
        harness.check(
            all(abs(a - b * 0.5) <= 1 for a, b in zip(after, before)),
            f"alpha 0.5 scales the layer: before={before} after={after}",
        )

        # Out-of-range input is clamped to 0..1.
        alpha_edit.setText("2")
        alpha_edit.editingFinished.emit()
        harness.pump(250)
        harness.eq(page._fig_plots[0]["layers"][0].get("alpha"), None)
        harness.eq(alpha_edit.text(), "1")

        # Every column is draggable and the width survives a settings rebuild.
        header = table.horizontalHeader()
        harness.eq(
            header.sectionResizeMode(1), QHeaderView.ResizeMode.Interactive,
            "channel columns must be user-resizable",
        )
        table.setColumnWidth(1, 137)
        harness.pump(80)
        _figure_page._figure_rebuild_settings(ctx, page)
        harness.pump(350)
        table = find_table()
        harness.eq(table.columnWidth(1), 137, "the dragged width is kept")
        _widgets_plot_renderer._IMAGE_CHANNEL_WIDTHS.pop("Parameter", None)
    finally:
        e2e.close_window(window)


@harness.case("mod.figure.view_preserved", "L4", "figure", tags=("fast",))
def view_preserved_on_display_changes() -> None:
    """Colour/display changes keep the zoom; axis changes re-fit."""
    window, _project, page = _open("figure_view_preserved")
    try:
        ctx = window._ctx
        _figure_page._figure_add_plot(ctx, page, "scatter")
        harness.pump(400)
        plot = page._fig_plots[0]
        widget = page._fig_cards[0].plot_widget()
        harness.wait_for(
            lambda: getattr(widget, "_data_xmin", None) is not None,
            timeout=20, message="the scatter data",
        )
        view_box = widget.getPlotItem().getViewBox()

        def zoom() -> None:
            view_box.disableAutoRange()
            view_box.setRange(xRange=(0.0, 1.0), yRange=(0.0, 1.0), padding=0)
            harness.pump(100)

        def assert_zoomed(label: str) -> None:
            xr, yr = view_box.viewRange()
            harness.check(
                abs(xr[0]) < 1e-6 and abs(xr[1] - 1.0) < 1e-6
                and abs(yr[0]) < 1e-6 and abs(yr[1] - 1.0) < 1e-6,
                f"{label}: view reset to {xr} / {yr}",
            )

        zoom()
        plot["color_mode"] = "solid"
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        harness.pump(500)
        assert_zoomed("colour mode")

        plot["color_mode"] = "parameter"
        plot["color_param"] = plot.get("y")
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        harness.pump(500)
        assert_zoomed("colour parameter")

        # Switching an axis is a real change: the view is re-fitted.
        plot["x"], plot["y"] = plot.get("y"), plot.get("x")
        _figure_page._figure_apply_change(ctx, page, 0, plot)
        harness.pump(500)
        xr, _yr = view_box.viewRange()
        harness.check(
            abs(xr[0]) > 1e-6 or abs(xr[1] - 1.0) > 1e-6,
            f"an axis change kept the old zoom: {xr}",
        )

        # Histogram: changing the bin count keeps the zoomed window.
        _figure_page._figure_add_plot(ctx, page, "histogram")
        harness.pump(400)
        hist_plot = page._fig_plots[1]
        hist_widget = page._fig_cards[1].plot_widget()
        harness.wait_for(
            lambda: getattr(hist_widget, "_data_xmin", None) is not None,
            timeout=20, message="the histogram data",
        )
        hist_vb = hist_widget.getPlotItem().getViewBox()
        hist_vb.disableAutoRange()
        hist_vb.setRange(xRange=(0.0, 1.0), yRange=(0.0, 1.0), padding=0)
        harness.pump(100)
        hist_plot["bins"] = int(hist_plot.get("bins") or 20) + 7
        _figure_page._figure_apply_change(ctx, page, 1, hist_plot)
        harness.pump(500)
        xr, yr = hist_vb.viewRange()
        harness.check(
            abs(xr[0]) < 1e-6 and abs(xr[1] - 1.0) < 1e-6
            and abs(yr[0]) < 1e-6 and abs(yr[1] - 1.0) < 1e-6,
            f"histogram bins reset the view: {xr} / {yr}",
        )
    finally:
        _close(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
