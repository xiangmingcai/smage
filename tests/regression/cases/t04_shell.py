"""L5: menu bar, tabs, workflow editing, locking, project dialogs and logging."""
from __future__ import annotations

import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QEnterEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness  # noqa: E402

from smage.app import project_io, workflow_tree  # noqa: E402
from smage.modules.scale import page as _scale_page  # noqa: E402
from smage.widgets.controls import (  # noqa: E402
    _HoverLabel,
    _NoWheelComboBox,
    _NoWheelSpinBox,
)
from smage.widgets import settings as _widgets_settings


def _open(case_id: str, tasks=(), rows: int = 20):
    project = harness.new_project(case_id, rows=rows, tasks=tasks)
    window = harness.new_window()
    harness.open_project(window, project)
    return window, project


def _close(window) -> None:
    harness.close_window(window)


@harness.case("shell.menu.actions", "L5", "shell", tags=("smoke",))
def menu_actions() -> None:
    window, _project = _open("shell_menu")
    try:
        bar = window.menuBar()
        titles = [action.text().replace("&", "") for action in bar.actions()]
        harness.eq(titles, ["File", "Extension", "Settings", "Help"])

        def action_texts(menu_title):
            for action in bar.actions():
                if action.text().replace("&", "") == menu_title:
                    return [item.text() for item in action.menu().actions()]
            return []

        harness.eq(action_texts("File"),
                   ["New Project", "Open Project…", "Rename Project…",
                    "Save Project As…"])
        harness.eq(action_texts("Extension"), ["Manage Extension…"])
        harness.eq(action_texts("Settings"), ["Global Settings…"])
        harness.eq(action_texts("Help"), ["About Smage"])
    finally:
        _close(window)


@harness.case("shell.tabs.focus", "L5", "shell", tags=("smoke",))
def tabs_focus() -> None:
    task = harness.task_def("gating", task_id="g-1", name="Gating")
    window, _project = _open("shell_tabs", [task])
    try:
        harness.eq(type(window.tabs.tabBar()).__name__, "_PinnedFirstTabBar")
        harness.check(window.tabs.isMovable(), "module tabs can be reordered")
        harness.eq(window.tabs.count(), 1)

        window._open_module("g-1", "gating", "Gating")
        harness.pump(250)
        harness.eq(window.tabs.count(), 2)
        first = window.tabs.currentWidget()

        window._open_module("g-1", "gating", "Gating")
        harness.pump(80)
        harness.eq(window.tabs.count(), 2, "opening the same module focuses it")
        harness.check(window.tabs.currentWidget() is first)

        window._close_module_page(first)
        harness.pump(80)
        harness.eq(window.tabs.count(), 1)

        window._open_module("g-1", "gating", "Gating")
        harness.pump(200)
        window._reset_module_tabs()
        harness.pump(80)
        harness.eq(window.tabs.count(), 1, "reset keeps only the Workflow tab")
    finally:
        _close(window)


@harness.case("shell.tabs.space_focus", "L5", "shell", tags=("fast",))
def tab_switch_does_not_arm_buttons() -> None:
    """Opening a module never leaves Save/Close armed for the Space key."""
    from PySide6.QtWidgets import QPushButton, QTreeWidget

    tasks = [
        harness.task_def(
            "region_table", task_id="rt-1", name="Region (table)"
        ),
        harness.task_def("dimred", task_id="dr-1", name="Dimred"),
    ]
    window, _project = _open("shell_tab_focus", tasks)
    try:
        app = QApplication.instance()
        tree = next(
            widget for widget in window.findChildren(QTreeWidget)
            if widget.isVisible()
        )

        def open_and_check(task_id, task_type, name):
            tree.setFocus()
            harness.pump(50)
            window._open_module(task_id, task_type, name)
            harness.pump(300)
            focus = app.focusWidget()
            harness.check(
                focus is not None, f"{task_type}: a widget has focus"
            )
            harness.check(
                not isinstance(focus, QPushButton),
                f"{task_type}: opening does not focus a toolbar button "
                f"({type(focus).__name__})",
            )
            before = window.tabs.count()
            QTest.keyClick(focus, Qt.Key.Key_Space)
            harness.pump(150)
            harness.eq(
                window.tabs.count(), before,
                f"{task_type}: Space does not close the module",
            )

        # Region (table) used to focus Close (Save disabled until dirty).
        open_and_check("rt-1", "region_table", "Region (table)")
        # The branch that focuses an already-open module.
        window.tabs.setCurrentIndex(0)
        harness.pump(80)
        open_and_check("rt-1", "region_table", "Region (table)")
        # Dimred used to focus an enabled Save button.
        open_and_check("dr-1", "dimred", "Dimred")
    finally:
        _close(window)


@harness.case("shell.gc.idle_policy", "L5", "shell", tags=("fast",))
def idle_gc_policy() -> None:
    """Automatic cyclic GC is off; collection runs only from an idle check."""
    import gc as _gc

    from smage.app import gc_policy
    from smage.core import gc_guard

    window, _project = _open("shell_gc_policy")
    try:
        harness.check(gc_guard.automatic_gc_disabled())
        harness.check(not _gc.isenabled(), "automatic cyclic GC is off")
        state = gc_policy.gc_policy_state()
        harness.check(state["automatic_disabled"])
        harness.check(state["collector"], "the idle collector exists")
        harness.check(state["timer_active"], "the idle timer is running")

        # A nested guard must not turn automatic collection back on.
        with gc_guard._defer_gc():
            harness.check(not _gc.isenabled())
        harness.check(not _gc.isenabled())

        collector = gc_policy._collector
        harness.check(collector is not None)
        calls = []
        original = _gc.collect
        _gc.collect = lambda *a, **k: calls.append(1) or 0
        try:
            collector._last_collect = 0.0
            collector._maybe_collect()
            harness.eq(calls, [1], "an idle check collects cyclic garbage")
            collector._maybe_collect()
            harness.eq(calls, [1], "collections are rate-limited")
        finally:
            _gc.collect = original
    finally:
        _close(window)


@harness.case("shell.workflow.add", "L5", "shell", tags=("smoke",))
def workflow_add() -> None:
    window, _project = _open("shell_add")
    try:
        import_task = window.project.workflow["tasks"][0]
        window._add_module(import_task, "gating")
        harness.pump(80)
        child = import_task["children"][-1]
        harness.check(child["id"].startswith("gating-"), child["id"])
        harness.eq(child["type"], "gating")
        harness.check("output" not in child, "map modules have no saved-output state")

        window._add_module(import_task, "segmentation")
        harness.pump(80)
        generate = import_task["children"][-1]
        harness.eq(generate["output"], {"saved": False})

        from smage.project import Project

        saved = Project.load(window.project.path)
        harness.eq(len(saved.workflow["tasks"][0]["children"]), 2)
        harness.eq(saved.workflow["tasks"][0]["children"][-1]["type"], "segmentation")
    finally:
        _close(window)


@harness.case("shell.workflow.scroll_kept", "L5", "shell", tags=("fast",))
def workflow_scroll_kept() -> None:
    """Adding or deleting a module keeps the visible cards where they were."""
    tasks = [
        harness.task_def("scale", task_id=f"s-{index}", name=f"Scale {index}")
        for index in range(80)
    ]
    window, _project = _open("shell_scroll_kept", tasks)
    try:
        tree = window.workflow_tree
        harness.pump(150)
        bar = tree.verticalScrollBar()
        harness.check(
            bar.maximum() > 200,
            f"the fixture is tall enough to scroll ({bar.maximum()})",
        )
        bar.setValue(bar.maximum() // 2)
        harness.pump(60)
        anchor = tree.itemAt(QPoint(1, 100))
        harness.check(anchor is not None, "a card is visible in the view")
        anchor_id = anchor.data(0, Qt.ItemDataRole.UserRole)
        harness.check(bool(anchor_id), "the visible card is a task, not the header")
        anchor_top = tree.visualItemRect(anchor).top()

        parent = window.project.workflow["tasks"][0]["children"][0]
        window._add_module(parent, "gating")
        harness.pump(150)
        moved = window._workflow_tree_item(anchor_id)
        harness.check(moved is not None, "the anchored card still exists")
        harness.check(
            abs(tree.visualItemRect(moved).top() - anchor_top) <= 1,
            f"adding kept the card at {anchor_top}, now "
            f"{tree.visualItemRect(moved).top()}",
        )

        added = parent["children"][-1]
        with harness.patch_dialogs(
            workflow_tree, question=QMessageBox.StandardButton.Yes
        ):
            window._delete_task(added, parent, with_branch=False)
        harness.pump(150)
        moved = window._workflow_tree_item(anchor_id)
        harness.check(
            abs(tree.visualItemRect(moved).top() - anchor_top) <= 1,
            f"deleting kept the card at {anchor_top}, now "
            f"{tree.visualItemRect(moved).top()}",
        )
    finally:
        _close(window)


@harness.case("shell.workflow.copy_paste", "L5", "shell", tags=("fast",))
def workflow_copy_paste() -> None:
    """Copied modules paste as new children and survive a reload."""
    task = harness.task_def(
        "scale", task_id="s-1", name="Scale",
        children=[harness.task_def("export", task_id="e-1", name="Export")],
    )
    window, _project = _open("shell_copy_paste", [task])
    try:
        # open_project reloads the manifest: edit the window's project, not
        # the pre-open instance.
        project = window.project
        import_task = project.workflow["tasks"][0]
        source = import_task["children"][0]

        window._copy_task(source, with_branch=False)
        harness.check(window._clipboard is not None, "copy fills the clipboard")
        window._paste_task(import_task, with_branch=False)
        pasted = import_task["children"][-1]
        harness.eq(pasted["type"], "scale")
        harness.check(pasted["id"] != source["id"], "the pasted module gets a new id")
        harness.eq(pasted.get("children"), [], "single paste drops the children")

        window._copy_task(source, with_branch=True)
        window._paste_task(import_task, with_branch=True)
        branch = import_task["children"][-1]
        harness.eq(branch["type"], "scale")
        harness.eq([c["type"] for c in branch["children"]], ["export"])
        harness.check(branch["id"] != source["id"])
        harness.check(branch["children"][0]["id"] != source["children"][0]["id"],
                      "branch ids are reassigned too")

        from smage.project import Project

        saved = Project.load(project.path)
        harness.eq(len(saved.workflow["tasks"][0]["children"]), 3,
                   "single and branch pastes persist")
    finally:
        _close(window)


@harness.case("shell.workflow.gate_refs_remap", "L5", "shell", tags=("fast",))
def pasted_plots_follow_the_copied_gating() -> None:
    """A pasted plot points its filter/layers at the pasted Gating task."""
    import json

    project = harness.new_project("shell_gate_refs", rows=40)
    parquet = str(project.data_dir / "case.parquet")
    folder = project.path / "Module" / "g-1"
    folder.mkdir(parents=True, exist_ok=True)
    gates = [
        {"id": "clean", "name": "Clean Area", "type": "split",
         "x": "FL1-A", "y": None, "x1": 0.0, "x2": 50.0, "parent": None},
        {"id": "cd8", "name": "CD8 T cells", "type": "rect",
         "pos": [1.0, 1.0], "size": [5.0, 5.0], "parent": "clean"},
    ]
    (folder / "gates.json").write_text(
        json.dumps({
            "files": [parquet], "gates": gates, "per_file": {},
        }),
        encoding="utf-8",
    )
    child_plots = {
        "filter": {"task_id": "g-1", "gate_id": "clean"},
        "layers": [{
            "task_id": "g-1", "gate_id": "cd8",
            "name": "CD8 T cells", "color": [1, 2, 3], "visible": True,
        }],
    }
    region = harness.task_def(
        "region_table", task_id="rt-1", name="Region (table)",
        params={
            "files": [parquet],
            "preview_filter": dict(child_plots["filter"]),
            "preview_layers": [dict(child_plots["layers"][0])],
        },
    )
    figure = harness.task_def(
        "figure", task_id="fig-1", name="Figure",
        params={"plots": [{
            "type": "scatter",
            "filter": dict(child_plots["filter"]),
            "layers": [dict(child_plots["layers"][0])],
        }]},
    )
    gating = harness.task_def(
        "gating", task_id="g-1", name="Gating",
        children=[region, figure],
    )
    project.workflow["tasks"][0]["children"].append(gating)
    project.workflow["tasks"][0].setdefault("params", {}).setdefault(
        "processed", []
    ).append({
        "name": "case.fcs", "source": "", "parquet": parquet, "rows": 40,
    })
    project.save()

    window = harness.new_window()
    harness.open_project(window, project)
    try:
        # open_project reloads the project from disk: use the live copy so
        # the pasted tasks are part of the window's workflow.
        import_task = window.project.workflow["tasks"][0]
        source = next(
            child for child in import_task["children"]
            if child["type"] == "gating"
        )
        window._copy_task(source, with_branch=True)
        window._paste_task(import_task, with_branch=True)
        pasted = import_task["children"][-1]
        new_id = pasted["id"]
        harness.check(new_id != "g-1", "the Gating copy gets a new id")

        pasted_region = next(
            child for child in pasted["children"]
            if child["type"] == "region_table"
        )
        params = pasted_region["params"]
        harness.eq(
            params["preview_filter"],
            {"task_id": new_id, "gate_id": "clean"},
            "the Region (table) filter follows the copied Gating task",
        )
        harness.eq(params["preview_layers"][0]["task_id"], new_id)
        harness.eq(params["preview_layers"][0]["gate_id"], "cd8")

        pasted_figure = next(
            child for child in pasted["children"]
            if child["type"] == "figure"
        )
        plot = pasted_figure["params"]["plots"][0]
        harness.eq(
            plot["filter"],
            {"task_id": new_id, "gate_id": "clean"},
            "the Figure filter follows the copied Gating task",
        )
        harness.eq(plot["layers"][0]["task_id"], new_id)
        harness.eq(plot["layers"][0]["gate_id"], "cd8")
        harness.check(
            all(
                entry.get("task_id") != "g-1"
                for entry in (
                    [params["preview_filter"]] + params["preview_layers"]
                    + [plot["filter"]] + plot["layers"]
                )
            ),
            "no pasted plot still points at the source Gating task",
        )
    finally:
        _close(window)


@harness.case("shell.workflow.copy_files", "L5", "shell", tags=("fast",))
def workflow_copy_file_selections() -> None:
    """Copy/paste keeps saved Data files selections, even across branches."""
    from smage.data import regions as _regions

    scale = harness.task_def(
        "scale", task_id="s-copy", name="Scale",
        params={"files": [], "columns": []},
    )
    subset = harness.task_def(
        "subset", task_id="sub-copy", name="Subset",
        params={"files": [], "columns": []},
    )
    gating = harness.task_def("gating", task_id="g-copy", name="Gating")
    region = harness.task_def("region", task_id="r-copy", name="Region")
    window, _project = _open(
        "shell_copy_files", [scale, subset, gating, region]
    )
    try:
        ctx = window._ctx
        project = window.project
        import_task = project.workflow["tasks"][0]
        by_id = {t["id"]: t for t in import_task["children"]}
        parquet = str(project.data_dir / "case.parquet")
        by_id["s-copy"]["params"]["files"] = [parquet]
        by_id["sub-copy"]["params"]["files"] = [parquet]
        ctx._gating_store_save(
            by_id["g-copy"],
            {"files": [parquet], "gates": [], "per_file": {}},
        )
        _regions._region_store_save(ctx, by_id["r-copy"], {
            "files": [parquet], "gates": [], "per_file": {}, "regions": [],
        })
        project.save()

        for task_id, task_type in (
            ("s-copy", "scale"), ("sub-copy", "subset"),
            ("g-copy", "gating"), ("r-copy", "region"),
        ):
            source = by_id[task_id]
            window._copy_task(source)
            window._paste_task(import_task)
            pasted = import_task["children"][-1]
            harness.eq(pasted["type"], task_type)
            if task_type in ("scale", "subset"):
                harness.eq(
                    (pasted.get("params") or {}).get("files"), [parquet],
                    f"{task_type} keeps its selected files",
                )
            elif task_type == "gating":
                store = ctx._gating_store_load(pasted)
                harness.eq(store.get("files"), [parquet],
                           "Gating keeps its selected files")
            else:
                store = _regions._region_store_load(ctx, pasted)
                harness.eq(store.get("files"), [parquet],
                           "Region keeps its selected files")

        # The pasted Gating module must also keep the selection when opened,
        # even though the file is not available in this branch yet.
        pasted_gating = next(
            t for t in import_task["children"]
            if t["type"] == "gating" and t["id"] != "g-copy"
        )
        window._open_module(pasted_gating["id"], "gating", "Gating")
        harness.pump(300)
        page = window.tabs.currentWidget()
        harness.eq(page._gating_files, [parquet])
        harness.eq(
            (page._gating_task_def.get("params") or {}).get("preview", {}).get(
                "file"
            ),
            parquet,
        )
        window._close_module_page(page)
        harness.pump(80)
    finally:
        _close(window)


@harness.case("shell.workflow.remap_pasted_files", "L5", "shell",
              tags=("fast",))
def remap_pasted_file_selections() -> None:
    """Pasted selections point at the equivalent output of the new branch."""
    window, _project = _open("shell_remap_files")
    try:
        old = r"C:\proj\Module\feature-old\sample_Mask.parquet"
        new = r"C:\proj\Module\feature-new\sample_Mask.parquet"
        imported = r"C:\proj\data\imported.parquet"
        task = {
            "id": "gating-new",
            "type": "gating",
            "params": {
                "files": [old, imported],
                "preview": {"file": old},
                "matches": {old: imported},
            },
            "_gating_store": {
                "files": [old, r"C:\proj\Module\gone\missing.parquet"],
                "per_file": {old: {"pos": [0, 0]}},
            },
        }
        original = workflow_tree._data_files._available_files
        workflow_tree._data_files._available_files = (
            lambda ctx, task_id=None: [
                {"parquet": new, "name": "sample_Mask"},
                {"parquet": imported, "name": "sample.fcs"},
            ]
        )
        try:
            window._remap_pasted_files(task)
        finally:
            workflow_tree._data_files._available_files = original

        params = task["params"]
        harness.eq(params["files"], [new, imported])
        harness.eq(params["preview"]["file"], new)
        harness.eq(params["matches"], {new: imported})
        harness.eq(task["_gating_store"]["files"], [new])
        harness.eq(task["_gating_store"]["per_file"], {new: {"pos": [0, 0]}})
    finally:
        _close(window)


@harness.case("shell.workflow.lock", "L5", "shell", tags=("smoke",))
def workflow_lock() -> None:
    task = harness.task_def("scale", task_id="s-1", name="Scale")
    window, _project = _open("shell_lock", [task])
    try:
        task = window._find_task_by_id("s-1")
        with harness.patch_dialogs(
            workflow_tree, question=QMessageBox.StandardButton.No
        ):
            window._lock_task(task)
        harness.check(not task.get("locked"), "No cancels the lock")

        with harness.patch_dialogs(
            workflow_tree, question=QMessageBox.StandardButton.Yes
        ):
            window._lock_task(task)
        harness.check(task.get("locked"), "Yes sets the manual lock")
        harness.check(window._task_locked(task))

        window._session_unlocked.add("s-1")
        harness.check(not window._task_locked(task), "a session unlock overrides it")
        window._session_unlocked.discard("s-1")

        from smage.project import Project

        saved = Project.load(window.project.path)
        harness.check(
            saved.workflow["tasks"][0]["children"][0].get("locked") is True,
            "the lock is persisted",
        )
    finally:
        _close(window)


@harness.case("shell.workflow.auto_lock", "L5", "shell", tags=("smoke",))
def workflow_auto_lock() -> None:
    child = harness.task_def(
        "segmentation", task_id="seg-1", name="Segmentation",
        params={"outputs": {}},
    )
    child["output"] = {"saved": True}
    parent = harness.task_def(
        "scale", task_id="s-1", name="Scale", children=[child]
    )
    sibling = harness.task_def("gating", task_id="g-1", name="Gating")
    window, _project = _open("shell_auto_lock", [parent, sibling])
    try:
        harness.check(window._task_locked(parent), "saved output locks the parent")
        harness.check(not window._task_locked(child),
                      "a generate module is not locked by its own output")
        harness.check(not window._task_locked(sibling),
                      "an unrelated branch stays unlocked")
    finally:
        _close(window)


@harness.case("shell.workflow.delete", "L5", "shell", tags=("smoke",))
def workflow_delete() -> None:
    grandchild = harness.task_def("gating", task_id="g-1", name="Gating")
    scale = harness.task_def("scale", task_id="s-1", name="Scale",
                             children=[grandchild])
    other = harness.task_def("rename", task_id="r-1", name="Rename")
    window, _project = _open("shell_delete", [scale, other])
    try:
        import_task = window.project.workflow["tasks"][0]
        scale, other = import_task["children"][0], import_task["children"][1]
        with harness.patch_dialogs(
            workflow_tree, question=QMessageBox.StandardButton.Yes
        ):
            window._delete_task(scale, import_task, False)
        harness.pump(60)
        harness.eq(
            [task["id"] for task in import_task["children"]], ["g-1", "r-1"],
            "deleting a single task promotes its children",
        )

        scale = harness.task_def("scale", task_id="s-2", name="Scale",
                                 children=[harness.task_def("gating", task_id="g-2")])
        import_task["children"].append(scale)
        window.project.save()
        with harness.patch_dialogs(
            workflow_tree, question=QMessageBox.StandardButton.Yes
        ):
            window._delete_task(scale, import_task, True)
        harness.pump(60)
        harness.eq(
            [task["id"] for task in import_task["children"]], ["g-1", "r-1"],
            "deleting a branch removes its children",
        )

        from smage.project import Project

        saved = Project.load(window.project.path)
        harness.eq(
            [task["id"] for task in saved.workflow["tasks"][0]["children"]],
            ["g-1", "r-1"],
        )
    finally:
        _close(window)


@harness.case("shell.workflow.import_menu", "L5", "shell", tags=("smoke",))
def import_card_menu() -> None:
    """The Data Import card cannot be copied, pasted over or deleted."""
    scale = harness.task_def("scale", task_id="s-1", name="Scale")
    window, _project = _open("shell_import_menu", [scale])
    try:
        import_task = window.project.workflow["tasks"][0]
        child = import_task["children"][0]

        menu = window._build_actions_menu(import_task, None)
        labels = [action.text() for action in menu.actions() if action.text()]
        blocked = {
            "Copy", "Copy branch", "Delete", "Delete branch",
        }
        harness.check(not (blocked & set(labels)), str(labels))
        harness.check(
            {"Paste", "Paste branch"} <= set(labels),
            "the Paste actions stay: " + str(labels),
        )
        harness.check("Rename" in labels, labels)

        child_menu = window._build_actions_menu(child, import_task)
        child_labels = [
            action.text() for action in child_menu.actions() if action.text()
        ]
        harness.check(
            {"Copy", "Delete"} <= set(child_labels),
            "other module cards keep copy/delete: " + str(child_labels),
        )
    finally:
        _close(window)


@harness.case("shell.project.new_open", "L5", "shell", tags=("smoke",))
def project_new_open() -> None:
    window, project = _open("shell_project")
    try:
        parent = harness.RUN_DIR / "cases" / "shell_project" / "new"
        parent.mkdir(parents=True, exist_ok=True)
        with harness.patch_dialogs(
            project_io,
            directory=str(parent),
            text="fresh",
            question=QMessageBox.StandardButton.Yes,
        ):
            window._new_project()
        harness.eq(window.project.name, "fresh")
        harness.check((parent / "fresh.smage" / "project.json").is_file())

        with harness.patch_dialogs(
            project_io,
            directory=str(project.path),
            question=QMessageBox.StandardButton.Yes,
        ):
            window._open_project()
        harness.eq(window.project.name, project.name)
    finally:
        _close(window)


@harness.case("shell.project.rename", "L5", "shell", tags=("smoke",))
def project_rename() -> None:
    window, project = _open("shell_rename")
    old_path = project.path
    target = old_path.parent / "renamed.smage"

    class FakeRenameDialog:
        def __init__(self, _parent, _current):
            pass

        def exec(self):
            return project_io.QDialog.DialogCode.Accepted

        def project_name(self):
            return "renamed"

    original = project_io._RenameProjectDialog
    project_io._RenameProjectDialog = FakeRenameDialog
    try:
        window._rename_project()
    finally:
        project_io._RenameProjectDialog = original
    try:
        harness.check(window._rename_project_action.isEnabled())
        harness.check(not old_path.exists(), "the old folder moved")
        harness.check(target.is_dir(), "the new folder exists")
        harness.eq(window.project.name, "renamed")
        harness.check(
            str(window.project.path).endswith("renamed.smage"),
            "the project path follows the folder",
        )
        processed = window.project.workflow["tasks"][0]["params"]["processed"]
        harness.check(
            Path(processed[0]["parquet"]).is_file(),
            "imported data still resolves after the rename",
        )
    finally:
        _close(window)


@harness.case("shell.project.save_as", "L5", "shell", tags=("smoke",))
def project_save_as() -> None:
    window, project = _open("shell_save_as")
    module_file = project.path / "Module" / "g-1" / "gates.json"
    module_file.parent.mkdir(parents=True, exist_ok=True)
    module_file.write_text(
        '{"files": [], "gates": [], "per_file": {}}', encoding="utf-8"
    )
    try:
        parent = harness.RUN_DIR / "cases" / "shell_save_as" / "out"
        parent.mkdir(parents=True, exist_ok=True)
        with harness.patch_dialogs(
            project_io,
            directory=str(parent),
            text="copy",
            question=QMessageBox.StandardButton.Yes,
        ):
            window._save_project_as()

        harness.eq(window.project.name, "copy")
        copy = parent / "copy.smage"
        harness.check((copy / "project.json").is_file())
        harness.check((copy / "data" / "case.parquet").is_file(),
                      "the data files are copied")
        harness.check((copy / "Module" / "g-1" / "gates.json").is_file(),
                      "the module stores are copied")
        from smage.project import Project

        loaded = Project.load(copy)
        harness.eq(len(loaded.workflow["tasks"][0]["params"]["processed"]), 1)
    finally:
        _close(window)


@harness.case("shell.logging.session", "L5", "shell", tags=("smoke",))
def logging_session() -> None:
    from smage.runlog import runlog

    project = harness.new_project("shell_logging", rows=5)
    runlog.stop("test reset")
    runlog.start(project.path, {"version": "test"})
    runlog.info("test.marker", value=7)
    runlog.error("test.error", exc=ValueError("boom"))
    runlog.stop("test done")
    time.sleep(0.8)

    logs = sorted((project.path / "log").glob("*.log"))
    harness.check(bool(logs), "a session log was created")
    text = "\n".join(path.read_text(encoding="utf-8", errors="replace")
                     for path in logs)
    harness.check("app.start" in text, "the log starts with an app header")
    harness.check("test.marker" in text and "value=7" in text)
    harness.check("test.error" in text and "ValueError" in text)


def _reject_dialog(title: str):
    def tick() -> None:
        for widget in QApplication.topLevelWidgets():
            if (isinstance(widget, QDialog) and widget.isVisible()
                    and widget.windowTitle() == title):
                widget.reject()
                return

    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(tick)
    timer.start()
    return timer


@harness.case("shell.dialogs", "L5", "shell", tags=("fast",))
def settings_and_extension_dialogs() -> None:
    window, _project = _open("shell_dialogs")
    try:
        timer = _reject_dialog("Global Settings")
        try:
            _widgets_settings._open_settings(window._ctx)
        finally:
            timer.stop()

        timer = _reject_dialog("Manage Extensions")
        try:
            window._open_extension_manager()
        finally:
            timer.stop()

        harness.check(True, "both dialogs opened and closed")
    finally:
        _close(window)


@harness.case("shell.extension_runners", "L5", "extensions", tags=("fast",))
def extension_runners() -> None:
    """Every extension's runner script resolves inside the package."""
    from smage.extensions_registry import EXTENSION_DEFS

    window = harness.new_window()
    try:
        missing = [
            entry["id"]
            for entry in EXTENSION_DEFS
            if entry.get("runner")
            and not window._ext_runner_path(entry["id"]).is_file()
        ]
        harness.eq(missing, [], "runner scripts are missing")
    finally:
        harness.close_window(window)


@harness.case("shell.resource_indicator", "L5", "shell", tags=("fast",))
def resource_indicator() -> None:
    window, _project = _open("shell_resources")
    try:
        window._refresh_memory_usage()
        harness.check("RAM" in window._ram_label.text(),
                      window._ram_label.text())
        harness.check("Storage" in window._storage_label.text(),
                      window._storage_label.text())
        harness.check(bool(window._ram_label._tip_text))
        harness.check(bool(window._storage_label._tip_text))
    finally:
        _close(window)


@harness.case("shell.close_prompt", "L5", "shell", tags=("fast",))
def close_prompt() -> None:
    task = harness.task_def("scale", task_id="s-1", name="Scale")
    window, _project = _open("shell_close", [task])
    try:
        window._open_module("s-1", "scale", "Scale")
        harness.pump(300)
        page = window.tabs.currentWidget()
        _scale_page._scaling_mark_dirty(window._ctx, page)
        harness.check(window._has_unsaved_module_changes())

        with harness.patch_dialogs(
            project_io, question=QMessageBox.StandardButton.No
        ):
            window.close()
        harness.pump(120)
        harness.check(
            window.isVisible(),
            "No keeps the window open (known bug: ProjectIOMixin.closeEvent "
            "is shadowed by QMainWindow.closeEvent)",
        )

        with harness.patch_dialogs(
            project_io, question=QMessageBox.StandardButton.Yes
        ):
            window.close()
        harness.pump(120)
        harness.check(not window.isVisible(), "Yes closes the window")
    finally:
        _close(window)


@harness.case("shell.micro_interactions", "L5", "shell", tags=("fast",))
def micro_interactions() -> None:
    window, project = _open("shell_micro")
    try:
        label = _HoverLabel("Storage", window)
        label.set_tooltip("Hello")
        label.show()
        enter = QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(10, 10))
        label.enterEvent(enter)
        harness.check(label._tip.isVisible(), "the custom tooltip is shown")
        harness.eq(label._tip.text(), "Hello")
        label.leaveEvent(QEvent(QEvent.Type.Leave))
        harness.check(not label._tip.isVisible())

        wheel = QWheelEvent(
            QPointF(0, 0), QPointF(0, 0), QPoint(0, 0), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )
        combo = _NoWheelComboBox()
        combo.addItems(["one", "two"])
        combo.setCurrentIndex(0)
        combo.wheelEvent(wheel)
        harness.eq(combo.currentIndex(), 0,
                   "an unfocused combo ignores the wheel")

        spin = _NoWheelSpinBox()
        spin.setValue(5)
        spin.wheelEvent(wheel)
        harness.eq(spin.value(), 5, "an unfocused spin box ignores the wheel")

        import_task = window.project.workflow["tasks"][0]
        window._show_add_module_picker(import_task)
        harness.pump(150)
        overlay = getattr(window, "_add_module_overlay", None)
        harness.check(overlay is not None and overlay.isVisible(),
                      "the add-module overlay opens")
        overlay.close()
        harness.pump(60)
    finally:
        _close(window)


if __name__ == "__main__":
    raise SystemExit(harness.main())
