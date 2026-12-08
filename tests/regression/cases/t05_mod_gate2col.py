"""L4: Gate2Col — convert a gate into a 0/1 column and validate the rules."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PySide6.QtWidgets import QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402

from smage.modules.gate2col import page as gate2col_page  # noqa: E402
from smage.modules.gate2col import page as gate2col_page


def _open(case_id: str):
    project = harness.new_project(case_id, rows=80)
    parquet = str(project.data_dir / "case.parquet")
    gates = [{
        "id": "in", "name": "In", "type": "range", "x": "FL1-A", "y": None,
        "x1": 0.0, "x2": 60.0, "parent": None,
    }]
    folder = project.path / "Module" / "g-1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "gates.json").write_text(
        json.dumps({"files": [parquet], "gates": gates, "per_file": {}}),
        encoding="utf-8",
    )
    task = harness.task_def(
        "gate2col", task_id="g2c-1", name="Gate2Col",
        params={
            "files": [parquet],
            "rules": [{"gate_task": "g-1", "gate_id": "in", "name": "in_gate"}],
        },
    )
    task["output"] = {"saved": False}
    gating = harness.task_def("gating", task_id="g-1", name="Gating",
                              children=[task])
    project.workflow["tasks"][0]["children"].append(gating)
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    window._open_module("g2c-1", "gate2col", "Gate2Col")
    harness.pump(350)
    return window, project, window.tabs.currentWidget(), parquet


def _close(window) -> None:
    harness.close_window(window)


def _wait_calc(page) -> None:
    harness.wait_for(
        lambda: not getattr(page, "_g2c_running", False),
        timeout=60,
        message="Gate2Col conversion to finish",
    )


@harness.case("mod.gate2col.calculate", "L4", "gate2col", tags=("fast",))
def calculate() -> None:
    window, project, page, parquet = _open("gate2col_calc")
    try:
        ctx = window._ctx
        gate2col_page._g2c_calculate(ctx, page)
        _wait_calc(page)
        outputs = page._g2c_params.get("outputs") or {}
        harness.check(parquet in outputs, f"outputs: {outputs}")
        record = outputs[parquet]
        harness.eq(record["columns"], ["in_gate"])
        harness.eq(record["kind"], "table")

        output = project.path / record["path"]
        harness.check(output.is_file())
        frame = pd.read_parquet(output)
        expected = (
            (pd.read_parquet(parquet)["FL1-A"] >= 0)
            & (pd.read_parquet(parquet)["FL1-A"] <= 60)
        ).astype("int8").to_numpy()
        harness.check(np.array_equal(frame["in_gate"].to_numpy(), expected))
        harness.eq(int(frame["in_gate"].sum()), int(expected.sum()))
    finally:
        _close(window)


@harness.case("mod.gate2col.nonblocking", "L4", "gate2col", tags=("fast",))
def convert_runs_in_background() -> None:
    """Convert returns while the conversion continues on a worker thread."""
    import time

    window, _project, page, _parquet = _open("gate2col_nonblocking")
    original = gate2col_page._g2c_compute_file

    def slow(*args, **kwargs):
        time.sleep(0.8)
        return original(*args, **kwargs)

    gate2col_page._g2c_compute_file = slow
    try:
        ctx = window._ctx
        started = time.perf_counter()
        gate2col_page._g2c_calculate(ctx, page)
        elapsed = time.perf_counter() - started
        harness.check(
            elapsed < 0.5,
            f"Convert blocked the UI for {elapsed:.2f}s",
        )
        harness.check(
            page._g2c_running,
            "the conversion continues after Convert returns",
        )
        _wait_calc(page)
        harness.check(not page._g2c_running)
    finally:
        gate2col_page._g2c_compute_file = original
        _close(window)


@harness.case("mod.gate2col.validation", "L4", "gate2col", tags=("fast",))
def validation() -> None:
    window, _project, page, _parquet = _open("gate2col_validation")
    try:
        ctx = window._ctx
        page._g2c_params["rules"] = []
        with harness.patch_dialogs(gate2col_page,
                                   warning=QMessageBox.StandardButton.Ok):
            gate2col_page._g2c_calculate(ctx, page)
        _wait_calc(page)
        harness.check(not page._g2c_params.get("outputs"))

        page._g2c_params["rules"] = [
            {"gate_task": "g-1", "gate_id": "in", "name": "x"}
        ]
        with harness.patch_dialogs(gate2col_page,
                                   warning=QMessageBox.StandardButton.Ok):
            gate2col_page._g2c_calculate(ctx, page)
        _wait_calc(page)
        harness.check(not page._g2c_params.get("outputs"),
                      "a name colliding with an existing column is rejected")
    finally:
        _close(window)


@harness.case("mod.gate2col.copy_refs", "L4", "gate2col", tags=("fast",))
def copied_rules_follow_the_new_gating() -> None:
    """Pasted rules point at the copied Gating task and its rebuilt gates."""
    window, _project, _page, _parquet = _open("gate2col_copy_refs")
    try:
        import_task = window.project.workflow["tasks"][0]
        source = next(
            child for child in import_task["children"]
            if child["type"] == "gating"
        )
        # The rule UI records the original gate name for re-attachment.
        source_rule = source["children"][0]["params"]["rules"][0]
        source_rule["name"] = "In"
        source_rule["_default"] = "In"
        window._copy_task(source, with_branch=True)
        window._paste_task(import_task, with_branch=True)
        pasted = import_task["children"][-1]
        new_id = pasted["id"]
        pasted_rule = pasted["children"][0]["params"]["rules"][0]
        harness.eq(
            pasted_rule["gate_task"], new_id,
            "the pasted rule follows the pasted Gating task",
        )
        harness.eq(pasted_rule["gate_id"], "in")

        # Rebuild the gate tree: the gate keeps its name but gets a new id.
        store_path = window.project.path / "Module" / new_id / "gates.json"
        store = json.loads(store_path.read_text(encoding="utf-8"))
        store["gates"][0]["id"] = "in-new"
        store_path.write_text(json.dumps(store), encoding="utf-8")
        # The module host caches gate stores; drop it to simulate the next
        # session, which reads the rebuilt gate tree from disk.
        window._gating_store_cache = {}

        window._open_module(
            pasted["children"][0]["id"], "gate2col", "Gate2Col"
        )
        harness.pump(400)
        reopened = window.tabs.currentWidget()
        healed = reopened._g2c_params["rules"][0]
        harness.eq(healed["gate_task"], new_id)
        harness.eq(
            healed["gate_id"], "in-new",
            "the rule is re-attached by gate name",
        )
        harness.check(
            reopened._g2c_dirty,
            "a re-attached rule is marked as unsaved",
        )
    finally:
        _close(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
