"""Resolve persisted gate references against a module's task chain.

Modules such as Region (table) and Figure store a preview filter and overlay
layers as ``{"task_id", "gate_id"}``.  Copying a module gives every task a new
id, and a copied Gating module may later have its gate tree rebuilt (new gate
ids).  A stored reference can therefore point at a task outside the copied
module's chain, so the preview keeps showing another module's gates.

The helpers here re-resolve such a reference inside the module's own chain:
the stored task/gate first, then the same gate name in the nearest Gating
ancestor, then the same gate id in any ancestor.  Unresolvable references are
dropped instead of silently using another branch.
"""
from __future__ import annotations

from smage.data import files as _data_files
from smage.data import stores as _data_stores


def _chain_gating_tasks(ctx, task_id) -> list:
    """Gating ancestors of ``task_id``, nearest first."""
    chain = _data_files._task_chain(ctx, task_id)
    tasks = [
        task for task in chain[:-1] if task.get("type") == "gating"
    ]
    tasks.reverse()
    return tasks


def _task_gates(ctx, task) -> list:
    try:
        return list(_data_stores._gating_gates_for(ctx, task) or [])
    except Exception:  # noqa: BLE001 - a missing store means no gates
        return []


def heal_gate_ref(ctx, task_id, ref, mapping=None) -> dict | None:
    """Return a gate reference valid for ``task_id``'s chain, or ``None``.

    ``mapping`` is an optional ``{old task id: new task id}`` from a paste;
    it is applied before matching.  The layer name is used when the gate id
    no longer exists because the gate tree was rebuilt.
    """
    if not isinstance(ref, dict):
        return None
    gate_id = str(ref.get("gate_id") or "")
    if not gate_id:
        return None
    name = str(ref.get("name") or "")
    stored_task = ref.get("task_id")
    if mapping and stored_task is not None:
        stored_task = mapping.get(str(stored_task), stored_task)
    stored_task = str(stored_task) if stored_task else ""
    candidates = _chain_gating_tasks(ctx, task_id)

    def result(task, gate) -> dict:
        updated = dict(ref)
        updated["task_id"] = str(task.get("id"))
        updated["gate_id"] = str(gate.get("id"))
        # Filters are stored as {task_id, gate_id} only; do not add a name
        # field they never had.
        if "name" in ref:
            updated["name"] = str(gate.get("name") or name)
        return updated

    stored_index = None
    for index, task in enumerate(candidates):
        if str(task.get("id")) == stored_task:
            stored_index = index
            break
    # 0. A nearer Gating ancestor is the module's own Gating copy (a pasted
    # or refined branch).  When it has the same gate name — or, for a filter
    # without a name, the same gate id — the reference belongs to it, not to
    # the older ancestor stored by the copy.
    if stored_index is not None:
        for task in candidates[:stored_index]:
            for gate in _task_gates(ctx, task):
                if (
                    (name and str(gate.get("name") or "") == name)
                    or str(gate.get("id")) == gate_id
                ):
                    return result(task, gate)

    # 1. The stored task still applies and still has that gate.
    for task in candidates:
        if str(task.get("id")) != stored_task:
            continue
        gates = _task_gates(ctx, task)
        for gate in gates:
            if str(gate.get("id")) == gate_id:
                return result(task, gate)
        if not gates:
            # The store could not be read (or is temporarily missing): keep
            # the reference rather than dropping a possibly valid setting.
            return dict(ref)
    # 2. A rebuilt gate tree: match the layer's gate name, nearest first.
    if name:
        for task in candidates:
            for gate in _task_gates(ctx, task):
                if str(gate.get("name") or "") == name:
                    return result(task, gate)
    # 3. A copied gate tree keeps its ids: match the id in any ancestor.
    for task in candidates:
        for gate in _task_gates(ctx, task):
            if str(gate.get("id")) == gate_id:
                return result(task, gate)
    return None


def remap_region_size_keys(params, mapping) -> None:
    """Rewrite the ``task_id|region_id`` keys of a pasted Region Size module.

    Region Size selects upstream Regions by key, but those keys are not
    paths, so ``_remap_pasted_paths`` does not touch them.
    """
    if not isinstance(params, dict) or not mapping:
        return

    def remap(key):
        if not isinstance(key, str) or "|" not in key:
            return key
        task_id, _, region_id = key.partition("|")
        new = mapping.get(task_id)
        return f"{new}|{region_id}" if new else key

    regions = params.get("regions")
    if isinstance(regions, list):
        params["regions"] = [remap(key) for key in regions]
    for boolean in params.get("boolean_regions") or []:
        if not isinstance(boolean, dict):
            continue
        boolean["first"] = remap(boolean.get("first"))
        others = boolean.get("others")
        if isinstance(others, list):
            boolean["others"] = [remap(key) for key in others]


def heal_gate_refs_in_plot(ctx, task_id, plot, mapping=None) -> bool:
    """Repair ``filter`` and ``layers`` in one plot dictionary.

    Returns True when anything changed, so the caller can persist the healed
    settings without marking the module as user-modified on open.
    """
    changed = False
    ref = plot.get("filter")
    if isinstance(ref, dict):
        healed = heal_gate_ref(ctx, task_id, ref, mapping)
        if healed is None:
            plot["filter"] = None
            changed = True
        elif healed != ref:
            plot["filter"] = healed
            changed = True
    layers = plot.get("layers")
    if isinstance(layers, list):
        kept = []
        for layer in layers:
            if not isinstance(layer, dict):
                continue
            healed = heal_gate_ref(ctx, task_id, layer, mapping)
            if healed is None:
                changed = True
                continue
            merged = dict(layer)
            merged["task_id"] = healed["task_id"]
            merged["gate_id"] = healed["gate_id"]
            merged["name"] = healed.get("name") or layer.get("name")
            if merged != layer:
                changed = True
            kept.append(merged)
        if len(kept) != len(layers):
            changed = True
        plot["layers"] = kept
    return changed
