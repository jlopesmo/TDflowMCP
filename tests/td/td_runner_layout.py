"""Owner-side state checks in disposable layout projects."""
import os

import td

import td_runner_gate as gate


def fixture(project, enrolled):
    root = project.create(td.baseCOMP, "layout")
    root.tags.add("tdflowlayout")
    clses = (td.constantTOP, td.levelTOP, td.levelTOP, td.nullTOP, td.nullTOP, td.overTOP, td.nullTOP)
    names = ("source", "first", "second", "first_tail", "second_tail", "merge", "output")
    points = ((0, 0), (300, 0), (300, 800), (600, 800), (600, 0), (900, 0), (900, 0))
    nodes = []
    for kind, name, point in zip(clses, names, points):
        op = root.create(kind, name)
        op.viewer = False
        op.nodeX, op.nodeY = point
        nodes.append(op)
    for src, dst, port in ((0, 1, 0), (0, 2, 0), (1, 3, 0), (2, 4, 0), (3, 5, 0), (4, 5, 1), (5, 6, 0)):
        nodes[dst].inputConnectors[port].connect(nodes[src].outputConnectors[0])
    nodes[1].par.opacity = .75
    nodes[0].par.colorr = .375
    protected = (project if enrolled else root).create(td.baseCOMP, "protected")
    protected.tags.add("tdflowProject")
    protected.nodeX, protected.nodeY = 700, -900
    hidden = root.create(td.nullTOP, "scope_hidden")
    hidden.viewer = False
    hidden.nodeX, hidden.nodeY = 380, -750
    hidden.inputConnectors[0].connect(nodes[2].outputConnectors[0])
    return root, protected


def state(root, protected):
    children = list(root.children)
    if protected.parent() != root:
        children.append(protected)
    return {str(op.path): {"id": int(op.id), "xy": [int(op.nodeX), int(op.nodeY)], "type": op.OPType,
                           "controls": [p.val for p in op.pars("colorr", "opacity")],
                           "inputs": [[peer.owner.path, int(peer.index), int(port.index)]
                                      for port in op.inputConnectors for peer in port.connections]}
            for op in children}


def run(comp, ext, T, frames, until, checkpoint, result):
    result["component_version"] = comp.par.Version.eval()
    project = td.op("/project1")
    project.op("boot").destroy()
    project.par.resizecomp = ""
    project.par.repocomp = ""
    enrolled = bool(os.environ.get("TDFLOW_LAYOUT_EVALUATION"))
    root, protected = fixture(project, enrolled)
    data = {"path": root.path, "protected": protected.path}
    yield from gate.open_and_pair(comp, ext, T, frames, until, checkpoint)
    yield from gate.enable(comp, until, "layout_enable")
    td.ui.undo.clear()
    before = state(root, protected)
    data["original"] = {op.path: before[op.path]["xy"] for op in root.children}
    yield checkpoint("layout_preview", data)
    T("layout.preview_preserves_native_state", state(root, protected) == before and not td.ui.undo.undoStack)
    hidden = root.op("scope_hidden")
    hidden.nodeX += 943
    hidden.tags.add("fixture_private_state")
    hidden.inputConnectors[0].connect(root.op("source").outputConnectors[0])
    yield checkpoint("layout_hidden_changed", data)
    hidden.nodeX -= 943
    hidden.tags.remove("fixture_private_state")
    hidden.inputConnectors[0].connect(root.op("second").outputConnectors[0])
    td.ui.undo.clear()
    if not enrolled:
        T("layout.write_tools_hidden", not {"tdflow_apply_layout", "tdflow_undo_layout"}.intersection(ext.active_tools))
        return
    applied = yield checkpoint("layout_apply", data)
    after = state(root, protected)
    planned = (applied or {}).get("positions", {})
    expected = {path: dict(row, xy=planned.get(path, row["xy"])) for path, row in before.items()}
    T("layout.native_only_changes_reviewed_positions", bool(planned) and after == expected)
    moved = root.op("first")
    x = moved.nodeX
    moved.nodeX = x + 37
    yield checkpoint("layout_recovery_drift", data)
    T("layout.drift_retained", moved.nodeX == x + 37)
    moved.nodeX = x
    yield checkpoint("layout_undo", data)
    T("layout.native_exact_inverse", state(root, protected) == before)
    yield checkpoint("layout_review_before_drift", data)
    x = moved.nodeX
    moved.nodeX = x + 60
    yield checkpoint("layout_review_after_drift", data)
    T("layout.stale_approved_request_wrote_nothing", moved.nodeX == x + 60)
    moved.nodeX = x
    adapter = ext.tdops
    mutate = adapter._mutate

    def fail_second_move(label, write):
        resolve = adapter._op
        lookups = 0

        def fail(path):
            nonlocal lookups
            lookups += 1
            if lookups == 2:
                raise ext._m.engine.ToolFailure("FIXTURE_STOP", "Stop between two position writes.")
            return resolve(path)

        adapter._op = fail
        try:
            return mutate(label, write)
        finally:
            adapter._op = resolve

    adapter._mutate = fail_second_move
    try:
        yield checkpoint("layout_rollback", data)
    finally:
        adapter._mutate = mutate
    T("layout.native_rollback_restored_exact_state", state(root, protected) == before)
    yield checkpoint("layout_live", data, seconds=650)
    T("layout.native_clients_restored_exact_state", state(root, protected) == before)
