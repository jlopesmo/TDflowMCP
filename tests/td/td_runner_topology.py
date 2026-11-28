"""Owner-side checkpoints for the packaged topology pilot."""
import os
from pathlib import Path
import threading

import td

import td_runner_gate as gate


def run(comp, ext, T, frames, until, checkpoint, result):
    result["component_version"] = comp.par.Version.eval()
    project = td.op("/project1")
    project.op("boot").destroy()
    project.par.resizecomp = ""
    project.par.repocomp = ""
    target = project.create(td.baseCOMP, "fx")
    target.tags.add("tdflowtopology")
    data = {"parent": target.path}
    crash = os.environ.get("TDFLOW_TOPOLOGY_CRASH")
    if crash == "restart":
        comp.par.Opensetup.pulse()
        yield until(lambda: ext.worker is not None and ext.worker.ready.is_set(), 15, "reopen_topology_audit")
        T("topology.restart_audit_chain", bool((ext.worker.open_info or {}).get("verify", {}).get("ok")))
        yield from gate.enable(comp, until, "topology_restart_enable")
        yield checkpoint("topology_restart", data)
        T("topology.restart_empty", not target.children)
        return
    yield from gate.open_and_pair(comp, ext, T, frames, until, checkpoint)
    yield from gate.enable(comp, until, "topology_enable")
    td.ui.undo.clear()
    if crash == "prepare":
        append = ext.store.append

        def interrupt(kind, **fields):
            if kind == "outcome" and fields.get("tool") == "tdflow_create_operator" and fields.get("rule_id") == "GROUP":
                Path(os.environ["TDFLOW_TOPOLOGY_BARRIER"]).touch()
                if not threading.Event().wait(25):
                    raise RuntimeError("Disposable process did not stop at the audit boundary")
            return append(kind, **fields)

        ext.store.append = interrupt
        yield checkpoint("topology_crash", data, seconds=45)
        return
    yield checkpoint("topology_smoke", data, seconds=60)
    T("topology.native_empty_after_top_workflow", not target.children)
    if os.environ.get("TDFLOW_TOPOLOGY_SMOKE") == "1":
        return
    target.comment = "Owner changed the enrolled network"
    yield checkpoint("topology_parent_drift", data)
    target.comment = ""
    td.ui.undo.clear()
    yield checkpoint("topology_families", data, seconds=120)
    T("topology.native_empty_after_families", not target.children)

    original_resolve = ext.tdops.topology.resolve

    def stop_before_dispatch(step):
        if step["kind"] == "wire":
            from tdflowmcp.engine import ToolFailure
            raise ToolFailure("FIXTURE_STOP", "Disposable fault before wiring")
        return original_resolve(step)

    ext.tdops.topology.resolve = stop_before_dispatch
    try:
        yield checkpoint("topology_partial", data, seconds=60)
    finally:
        ext.tdops.topology.resolve = original_resolve
    T("topology.native_empty_after_partial", not target.children)
    yield checkpoint("topology_benchmark", data, seconds=240)
    yield checkpoint("topology_live", data, seconds=650)
    T("topology.native_empty_after_live", not target.children)
