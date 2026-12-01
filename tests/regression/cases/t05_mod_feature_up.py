"""L4: Feature Up — map aggregated features onto a keyed target file."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PySide6.QtWidgets import QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402

from smage.modules.feature_up import page as feature_up_page  # noqa: E402
from smage.modules.feature_up import page as feature_up_page


def _open(case_id: str):
    project = harness.new_project(case_id, rows=8)
    to_path = project.data_dir / "cells.parquet"
    from_path = project.data_dir / "agg.parquet"
    pd.DataFrame({
        "cell": np.arange(1, 9, dtype="int32"),
        "x": np.arange(1, 9, dtype="int32"),
        "y": np.arange(1, 9, dtype="int32"),
        "FL1-A": np.arange(1, 9, dtype="float32"),
    }).to_parquet(to_path, index=False)
    pd.DataFrame({
        "cell": np.arange(1, 9, dtype="int32"),
        "area": np.arange(1, 9, dtype="float64") * 10,
    }).to_parquet(from_path, index=False)

    columns = project.load_columns()
    columns["cells.parquet"] = ["cell", "x", "y", "FL1-A"]
    columns["agg.parquet"] = ["cell", "area"]
    project.save_columns(columns)
    processed = project.workflow["tasks"][0]["params"]["processed"]
    processed.extend([
        {"name": "cells.fcs", "source": "C:/data/cells.fcs",
         "parquet": str(to_path), "rows": 8},
        {"name": "agg.fcs", "source": "C:/data/agg.fcs",
         "parquet": str(from_path), "rows": 8},
    ])

    task = harness.task_def(
        "map", task_id="fup-1", name="Feature Up",
        params={
            "from_files": [str(from_path)],
            "to_files": [str(to_path)],
            "key_from": "cell",
            "key_to": "cell",
            "features": [{"source": "area", "name": "cell_area"}],
            "matches": {str(from_path): str(to_path)},
        },
    )
    task["output"] = {"saved": False}
    project.workflow["tasks"][0]["children"].append(task)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fup-1", "map", "Feature Up")
    harness.pump(350)
    return window, project, window.tabs.currentWidget(), str(to_path)


def _close(window) -> None:
    harness.close_window(window)


def _wait_calc(page) -> None:
    harness.wait_for(
        lambda: not getattr(page, "_fup_running", False),
        timeout=60,
        message="Feature Up calculation to finish",
    )


@harness.case("mod.feature_up.calculate", "L4", "feature_up", tags=("fast",))
def calculate() -> None:
    window, project, page, to_path = _open("feature_up_calc")
    try:
        ctx = window._ctx
        feature_up_page._fup_calculate(ctx, page)
        _wait_calc(page)
        outputs = page._fup_params.get("outputs") or {}
        harness.check(to_path in outputs, f"outputs: {outputs}")
        record = outputs[to_path]
        harness.eq(record["columns"], ["cell_area"])

        output = project.path / record["path"]
        harness.check(output.is_file())
        frame = pd.read_parquet(output)
        harness.eq(frame["cell_area"].tolist(), [float(v * 10) for v in range(1, 9)])
        harness.eq(len(frame), 8)
        harness.check(
            page._fup_task_def["output"] == {"saved": True},
            "the module records its saved output",
        )
    finally:
        _close(window)


@harness.case("mod.feature_up.nonblocking", "L4", "feature_up", tags=("fast",))
def calculate_runs_in_background() -> None:
    """Calculate returns while the mapping continues on a worker thread."""
    import time

    window, _project, page, _to_path = _open("feature_up_nonblocking")
    original = feature_up_page._fup_compute_file

    def slow(*args, **kwargs):
        time.sleep(0.8)
        return original(*args, **kwargs)

    feature_up_page._fup_compute_file = slow
    try:
        ctx = window._ctx
        started = time.perf_counter()
        feature_up_page._fup_calculate(ctx, page)
        elapsed = time.perf_counter() - started
        harness.check(
            elapsed < 0.5,
            f"Calculate blocked the UI for {elapsed:.2f}s",
        )
        harness.check(
            page._fup_running,
            "the calculation continues after Calculate returns",
        )
        _wait_calc(page)
        harness.check(not page._fup_running)
    finally:
        feature_up_page._fup_compute_file = original
        _close(window)


@harness.case("mod.feature_up.validation", "L4", "feature_up", tags=("fast",))
def validation() -> None:
    window, _project, page, _to_path = _open("feature_up_validation")
    try:
        ctx = window._ctx
        page._fup_params["from_files"] = []
        with harness.patch_dialogs(feature_up_page,
                                   warning=QMessageBox.StandardButton.Ok):
            feature_up_page._fup_calculate(ctx, page)
        _wait_calc(page)
        harness.check(not page._fup_params.get("outputs"))

        page._fup_params["from_files"] = list(page._fup_params["matches"].keys())
        page._fup_params["features"] = []
        with harness.patch_dialogs(feature_up_page,
                                   warning=QMessageBox.StandardButton.Ok):
            feature_up_page._fup_calculate(ctx, page)
        _wait_calc(page)
        harness.check(not page._fup_params.get("outputs"))
    finally:
        _close(window)


@harness.case("mod.feature_up.match", "L4", "feature_up", tags=("fast",))
def match_uses_display_names() -> None:
    """Match pairs hashed To parquet files by their visible names."""
    project = harness.new_project("feature_up_match", rows=4)
    to_path = project.data_dir / "4ffec2de1d4b41409aa5364df06e3889.parquet"
    from_path = project.data_dir / "raw_sample.ome_Mask.parquet"
    pd.DataFrame({
        "cell": np.arange(1, 5, dtype="int32"),
        "x": np.arange(1, 5, dtype="int32"),
        "y": np.arange(1, 5, dtype="int32"),
    }).to_parquet(to_path, index=False)
    pd.DataFrame({
        "cell": np.arange(1, 5, dtype="int32"),
        "area": np.arange(1, 5, dtype="float64"),
    }).to_parquet(from_path, index=False)
    columns = project.load_columns()
    columns[to_path.name] = ["cell", "x", "y"]
    columns[from_path.name] = ["cell", "area"]
    project.save_columns(columns)
    project.workflow["tasks"][0]["params"]["processed"].extend([
        {"name": "raw_sample.ome.tiff", "source": "C:/data/sample.tiff",
         "parquet": str(to_path), "rows": 4},
        {"name": "raw_sample.ome_Mask", "source": "C:/data/sample_Mask",
         "parquet": str(from_path), "rows": 4},
    ])
    task = harness.task_def(
        "map", task_id="fup-match", name="Feature Up",
        params={
            "from_files": [str(from_path)],
            "to_files": [str(to_path)],
            "key_from": "cell",
            "key_to": "cell",
            "features": [{"source": "area", "name": "area"}],
        },
    )
    project.workflow["tasks"][0]["children"].append(task)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fup-match", "map", "Feature Up")
    harness.pump(300)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        # The stored To stem is a hash; the display name is what matches.
        harness.check(
            not Path(str(to_path)).stem.startswith("raw_sample"),
            "the To parquet uses an opaque name",
        )
        from smage.data import naming as _data_naming

        harness.eq(
            _data_naming._comp_file_name(ctx, str(to_path), "fup-match"),
            "raw_sample.ome.tiff",
            "the To display name comes from its record",
        )
        harness.eq(
            _data_naming._comp_file_name(ctx, str(from_path), "fup-match"),
            "raw_sample.ome_Mask",
            "the From display name comes from its record",
        )
        harness.eq(page._fup_params.get("key_from"), "cell")
        harness.eq(page._fup_params.get("key_to"), "cell")
        harness.eq(
            page._fup_params.get("from_files"), [str(from_path)],
            "the From selection survives opening",
        )
        harness.eq(
            page._fup_params.get("to_files"), [str(to_path)],
            "the To selection survives opening",
        )
        harness.check(
            feature_up_page._fup_display_core(
                ctx, str(from_path), "fup-match"
            ).startswith(
                feature_up_page._fup_display_core(
                    ctx, str(to_path), "fup-match"
                )
            ),
            "the sample names share a prefix",
        )
        harness.eq(
            feature_up_page._fup_default_to(ctx, page, str(from_path)),
            str(to_path),
            "the display-name prefix pairs the files",
        )
        # The same rule works in the other direction: the event file is the
        # From side and the feature table is the To side.
        page._fup_params["to_files"] = [str(from_path)]
        harness.eq(
            feature_up_page._fup_default_to(ctx, page, str(to_path)),
            str(from_path),
            "the pairing also works when the feature table is the To side",
        )
        page._fup_params["to_files"] = [str(to_path)]
        harness.eq(
            feature_up_page._fup_name_match("cells", "cells_Mask"), 5,
            "a suffix at a separator is a match",
        )
        harness.eq(
            feature_up_page._fup_name_match("cells", "cells2"), 0,
            "a different sample name is not a prefix match",
        )
        with harness.patch_dialogs(
            feature_up_page, information=QMessageBox.StandardButton.Ok
        ):
            feature_up_page._fup_match(ctx, page)
            harness.wait_for(
                lambda: not page._fup_match_running, timeout=30,
                message="the background match",
            )
        harness.eq(
            page._fup_params.get("matches", {}).get(str(from_path)),
            str(to_path),
        )
        harness.eq(
            page._fup_params.get("match_stats"), {},
            "Match only pairs the files",
        )
        with harness.patch_dialogs(
            feature_up_page, information=QMessageBox.StandardButton.Ok
        ):
            feature_up_page._fup_check_overlap(ctx, page)
            harness.wait_for(
                lambda: not page._fup_match_running, timeout=30,
                message="the key overlap check",
            )
        stats = (page._fup_params.get("match_stats") or {}).get(str(from_path))
        harness.check(
            isinstance(stats, dict) and stats.get("from_keys") == 4,
            f"the key statistics are stored: {stats}",
        )

        with harness.patch_dialogs(
            feature_up_page,
            information=QMessageBox.StandardButton.Ok,
            question=QMessageBox.StandardButton.Yes,
        ):
            feature_up_page._fup_calculate(ctx, page)
        _wait_calc(page)
        mapped = [
            line for line in page._fup_log_lines
            if "mapped.parquet" in line
        ]
        harness.check(mapped, "a per-file mapping line was logged")
        last = mapped[-1] if mapped else ""
        harness.check(
            "raw_sample.ome_mapped.parquet" in last,
            f"the log uses the display name: {last}",
        )
        harness.check(
            Path(str(to_path)).stem not in last,
            f"the internal file id is hidden: {last}",
        )
    finally:
        _close(window)


@harness.case("mod.feature_up.save", "L4", "feature_up", tags=("fast",))
def save_clears_dirty() -> None:
    """The Save button persists the settings and clears the dirty flag."""
    window, project, page, _to_path = _open("feature_up_save")
    try:
        ctx = window._ctx
        page._fup_params["key_from"] = "cell"
        feature_up_page._fup_mark_dirty(ctx, page)
        harness.check(page._fup_dirty, "the edit marks the module dirty")
        page._fup_save_btn.click()
        harness.pump(150)
        harness.check(not page._fup_dirty, "Save clears the dirty flag")
        from smage.project import Project

        saved = Project.load(project.path)
        task = saved.workflow["tasks"][0]["children"][0]
        harness.eq(task["params"]["key_from"], "cell")
    finally:
        _close(window)


def _persisted_project(case_id: str, with_stats: bool = False):
    """A Map project with one From/To pair, optionally pre-matched."""
    project = harness.new_project(case_id, rows=4)
    to_path = project.data_dir / "cells.parquet"
    from_path = project.data_dir / "agg.parquet"
    pd.DataFrame({
        "cell": np.arange(1, 5, dtype="int32"),
        "x": np.arange(1, 5, dtype="int32"),
        "y": np.arange(1, 5, dtype="int32"),
    }).to_parquet(to_path, index=False)
    pd.DataFrame({
        "cell": np.arange(1, 5, dtype="int32"),
        "area": np.arange(1, 5, dtype="float64"),
    }).to_parquet(from_path, index=False)
    columns = project.load_columns()
    columns[to_path.name] = ["cell", "x", "y"]
    columns[from_path.name] = ["cell", "area"]
    project.save_columns(columns)
    project.workflow["tasks"][0]["params"]["processed"].extend([
        {"name": "cells.tiff", "source": "C:/data/cells.tiff",
         "parquet": str(to_path), "rows": 4},
        {"name": "cells_Mask", "source": "C:/data/cells_Mask",
         "parquet": str(from_path), "rows": 4},
    ])
    params = {
        "from_files": [str(from_path)],
        "to_files": [str(to_path)],
        "key_from": "cell",
        "key_to": "cell",
        "features": [{"source": "area", "name": "area"}],
    }
    if with_stats:
        params["matches"] = {str(from_path): str(to_path)}
        params["match_stats"] = {str(from_path): {
            "to": str(to_path), "key_from": "cell", "key_to": "cell",
            "from_keys": 4, "to_keys": 4, "from_only": 0, "to_only": 0,
        }}
    task = harness.task_def(
        "map", task_id="fup-match", name="Map", params=params
    )
    project.workflow["tasks"][0]["children"].append(task)
    project.save()
    return project


@harness.case("mod.feature_up.match_persisted", "L4", "feature_up",
              tags=("fast",))
def match_table_is_saved() -> None:
    """Reopening shows the saved match table without reading the files."""
    project = _persisted_project("feature_up_persisted")
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fup-match", "map", "Map")
    harness.pump(300)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        with harness.patch_dialogs(
            feature_up_page, information=QMessageBox.StandardButton.Ok
        ):
            feature_up_page._fup_match(ctx, page)
            harness.wait_for(
                lambda: not page._fup_match_running, timeout=30,
                message="the background match",
            )
            feature_up_page._fup_check_overlap(ctx, page)
            harness.wait_for(
                lambda: not page._fup_match_running, timeout=30,
                message="the key overlap check",
            )
        feature_up_page._fup_save_now(ctx, page)
    finally:
        harness.close_window(window)

    calls = []
    original = feature_up_page._fup_key_values

    def no_reads(*args, **kwargs):
        calls.append(args)
        raise AssertionError("the match table read a key column on open")

    feature_up_page._fup_key_values = no_reads
    window = harness.new_window()
    try:
        harness.open_project(window, project)
        window._open_module("fup-match", "map", "Map")
        harness.pump(300)
        page = window.tabs.currentWidget()
        table = page._fup_match_table
        harness.eq(table.rowCount(), 1)
        harness.eq(
            [table.item(0, col).text() for col in (2, 3, 4, 5)],
            ["4", "4", "0", "0"],
            "the saved key counts are shown again",
        )
        harness.eq(calls, [], "opening the module did not read key columns")
    finally:
        feature_up_page._fup_key_values = original
        harness.close_window(window)


@harness.case("mod.feature_up.match_without_stats", "L4", "feature_up",
              tags=("fast",))
def match_without_stats() -> None:
    """A project without saved counts shows '—' until the user matches."""
    project = _persisted_project("feature_up_no_stats")
    # An older project may carry the pairing but not the counts.
    task = project.workflow["tasks"][0]["children"][0]
    task["params"]["matches"] = {
        str(project.data_dir / "agg.parquet"):
            str(project.data_dir / "cells.parquet")
    }
    project.save()
    window = harness.new_window()
    try:
        harness.open_project(window, project)
        window._open_module("fup-match", "map", "Map")
        harness.pump(300)
        page = window.tabs.currentWidget()
        table = page._fup_match_table
        harness.eq(
            [table.item(0, col).text() for col in (2, 3, 4, 5)],
            ["—", "—", "—", "—"],
            "missing counts are shown as unavailable, not recomputed",
        )
    finally:
        harness.close_window(window)


@harness.case("mod.feature_up.match_pairs_only", "L4", "feature_up",
              tags=("fast",))
def match_pairs_without_reading() -> None:
    """Match pairs the files without reading any key column."""
    project = _persisted_project("feature_up_pairs_only")
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fup-match", "map", "Map")
    harness.pump(300)
    original = feature_up_page._fup_key_values
    calls = []

    def no_reads(*args, **kwargs):
        calls.append(args)
        return None

    feature_up_page._fup_key_values = no_reads
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        harness.eq(page._fup_match_btn.text(), "Match")
        harness.eq(
            page._fup_check_btn.text(), "Check key overlap",
            "the overlap check is a separate button",
        )
        with harness.patch_dialogs(
            feature_up_page, information=QMessageBox.StandardButton.Ok
        ):
            feature_up_page._fup_match(ctx, page)
            harness.wait_for(
                lambda: not page._fup_match_running, timeout=30,
                message="the name match",
            )
        from_path = str(project.data_dir / "agg.parquet")
        to_path = str(project.data_dir / "cells.parquet")
        harness.eq(page._fup_params["matches"].get(from_path), to_path)
        harness.eq(
            page._fup_params.get("match_stats"), {},
            "no key statistics were read or stored",
        )
        table = page._fup_match_table
        harness.eq(
            [table.item(0, col).text() for col in (2, 3, 4, 5)],
            ["—", "—", "—", "—"],
            "the counts stay empty until Check key overlap fills them",
        )
        harness.eq(calls, [], "no key column was read")
    finally:
        feature_up_page._fup_key_values = original
        harness.close_window(window)


@harness.case("mod.feature_up.channel_order", "L4", "feature_up",
              tags=("fast",))
def channel_order_is_draggable() -> None:
    """Dragging a channel row changes the output column order."""
    from PySide6.QtWidgets import QAbstractItemView

    project = harness.new_project("feature_up_channel_order", rows=4)
    to_path = project.data_dir / "cells.parquet"
    from_path = project.data_dir / "cells_Mask.parquet"
    pd.DataFrame({
        "cell": np.arange(1, 5, dtype="int32"),
        "x": np.arange(1, 5, dtype="int32"),
        "y": np.arange(1, 5, dtype="int32"),
    }).to_parquet(to_path, index=False)
    pd.DataFrame({
        "cell": np.arange(1, 5, dtype="int32"),
        "area": np.arange(1, 5, dtype="float64"),
        "perimeter": np.arange(1, 5, dtype="float64") * 2,
    }).to_parquet(from_path, index=False)
    columns = project.load_columns()
    columns[to_path.name] = ["cell", "x", "y"]
    columns[from_path.name] = ["cell", "area", "perimeter"]
    project.save_columns(columns)
    project.workflow["tasks"][0]["params"]["processed"].extend([
        {"name": "cells.tiff", "source": "C:/data/cells.tiff",
         "parquet": str(to_path), "rows": 4},
        {"name": "cells_Mask", "source": "C:/data/cells_Mask",
         "parquet": str(from_path), "rows": 4},
    ])
    task = harness.task_def(
        "map", task_id="fup-order", name="Map",
        params={
            "from_files": [str(from_path)],
            "to_files": [str(to_path)],
            "key_from": "cell",
            "key_to": "cell",
            "matches": {str(from_path): str(to_path)},
            "features": [
                {"source": "area", "name": "area"},
                {"source": "perimeter", "name": "perimeter"},
            ],
        },
    )
    project.workflow["tasks"][0]["children"].append(task)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fup-order", "map", "Map")
    harness.pump(300)
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        table = page._fup_features_table
        harness.eq(
            table.dragDropMode(),
            QAbstractItemView.DragDropMode.InternalMove,
            "the channels table accepts row drags",
        )
        # Drag the first channel below the second, as a drop would.
        feature_up_page._fup_move_feature(ctx, page, 0, 2)
        harness.eq(
            [f["source"] for f in page._fup_params["features"]],
            ["perimeter", "area"],
            "the dragged order is stored",
        )
        harness.eq(table.item(0, 0).text(), "perimeter")
        harness.check(page._fup_dirty, "the drag marks the module unsaved")

        with harness.patch_dialogs(
            feature_up_page,
            question=QMessageBox.StandardButton.Yes,
            information=QMessageBox.StandardButton.Ok,
        ):
            feature_up_page._fup_calculate(ctx, page)
        _wait_calc(page)
        record = (page._fup_params.get("outputs") or {}).get(str(to_path))
        harness.check(isinstance(record, dict), "the mapped file was written")
        frame = pd.read_parquet(project.path / record["path"])
        harness.eq(
            list(frame.columns), ["perimeter", "area"],
            "the new columns follow the dragged order",
        )
    finally:
        harness.close_window(window)


@harness.case("mod.feature_up.to_selection", "L4", "feature_up",
              tags=("fast",))
def to_selection_prunes_pairings() -> None:
    """Deselecting a To file clears the pairings that pointed at it."""
    project = _persisted_project("feature_up_to_selection", with_stats=True)
    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("fup-match", "map", "Map")
    harness.pump(300)
    original = feature_up_page._widgets_picker._pick_items_dialog
    try:
        ctx = window._ctx
        page = window.tabs.currentWidget()
        harness.check(
            page._fup_params.get("match_stats"),
            "the fixture starts with saved counts",
        )
        # Selecting the same To files again keeps the counts.
        feature_up_page._widgets_picker._pick_items_dialog = (
            lambda *args, **kwargs: ["cells.tiff"]
        )
        feature_up_page._fup_select_files(ctx, page, "to")
        harness.eq(len(page._fup_params.get("matches") or {}), 1)
        harness.check(
            page._fup_params.get("match_stats"),
            "an unchanged To selection keeps the pairings and counts",
        )

        # Removing it drops the pairing, its counts and the row's display.
        feature_up_page._widgets_picker._pick_items_dialog = (
            lambda *args, **kwargs: []
        )
        feature_up_page._fup_select_files(ctx, page, "to")
        harness.eq(page._fup_params.get("matches"), {})
        harness.eq(page._fup_params.get("match_stats"), {})
        table = page._fup_match_table
        harness.eq(table.cellWidget(0, 1).currentData(), None)
        harness.eq(
            [table.item(0, col).text() for col in (2, 3, 4, 5)],
            ["", "", "", ""],
            "the row no longer shows counts for a removed To file",
        )
    finally:
        feature_up_page._widgets_picker._pick_items_dialog = original
        harness.close_window(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
