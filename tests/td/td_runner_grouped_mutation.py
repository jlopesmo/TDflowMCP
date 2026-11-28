"""Owner-side disposable fixture for reviewed scalar edits."""
import os
from pathlib import Path
import threading

import td

import td_runner_gate as gate


def run(comp, ext, T, frames, until, checkpoint, result):
    result["component_version"] = comp.par.Version.eval()
    td.op("/project1/boot").destroy()
    project = td.op("/project1")
    # The minimal generated .toe leaves these two optional panel targets set by the loader.
    project.par.resizecomp = ""
    project.par.repocomp = ""
    root = project.create(td.baseCOMP, "fx")
    colors = []
    for index in range(3):
        color = root.create(td.constantTOP, f"palette{index + 1}")
        color.viewer = False
        color.tags.add("tdflowgroup")
        colors.append(color)
    unmarked = root.create(td.constantTOP, "unmarked")
    watcher = root.create(td.constantTOP, "dynamic")
    watcher.tags.add("tdflowgroup")
    linked = root.create(td.constantTOP, "linked")
    linked.tags.add("tdflowgroup")
    sink = root.create(td.nullTOP, "sink")
    sink.inputConnectors[0].connect(linked.outputConnectors[0])
    fields = {"root": root.path, "colors": [color.path for color in colors],
              "unmarked": unmarked.path, "linked": linked.path, "dynamic": watcher.path}
    crash = os.environ.get("TDFLOW_GROUP_CRASH")
    if crash == "restart":
        comp.par.Opensetup.pulse()
        yield until(lambda: ext.worker is not None and ext.worker.ready.is_set(), 15, "reopen_group_audit")
        T("grouped.crash_audit_chain_valid", bool((ext.worker.open_info or {}).get("verify", {}).get("ok")))
        yield from gate.enable(comp, until, "grouped_restart_enable")
        yield checkpoint("grouped_restart", fields)
        events = yield from gate.store_op(ext, until, "events", limit=200)
        parent = [row for row in events if row["kind"] == "intent" and row["tool"] == "tdflow_set_parameter_group"]
        child = [row for row in events if row["kind"] == "intent" and row["rule_id"] == "GROUP"
                 and row["tool"] == "tdflow_set_parameters"]
        T("grouped.crash_exact_parent_and_child_intents", len(parent) == len(child) == 1)
        T("grouped.crash_no_replay_outcomes", not any(row["kind"] == "outcome" and row["rule_id"] == "GROUP"
                                                   for row in events))
        return
    yield from gate.open_and_pair(comp, ext, T, frames, until, checkpoint)
    yield from gate.enable(comp, until, "grouped_mutation_enable")
    td.ui.undo.clear()
    if os.environ.get("TDFLOW_GROUP_LIVE_ONLY") == "1":
        yield checkpoint("grouped_live", fields, seconds=990)
        T("grouped.owner_verified_live_recovery", all(color.par.colorr.val == 1 for color in colors))
        return
    if crash == "prepare":
        saved_append = ext.store.append

        def stop_before_durability(kind, **fields):
            if kind == "outcome" and fields.get("tool") == "tdflow_set_parameters" and fields.get("rule_id") == "GROUP":
                Path(os.environ["TDFLOW_GROUP_BARRIER"]).write_text("native change verified before durable outcome",
                                                                  encoding="utf-8")
                if not threading.Event().wait(25):
                    raise RuntimeError("The test process was not terminated at the durable boundary.")
            return saved_append(kind, **fields)

        ext.store.append = stop_before_durability
        yield checkpoint("grouped_crash", fields, seconds=40)
        return
    if os.environ.get("TDFLOW_GROUP_CANDIDATE") == "1":
        fields["closestyle"] = str(colors[0].par.colorr.style)
        fields["root_operators"] = [node.path for node in td.op("/").children]
        yield checkpoint("grouped_smoke", fields)
        watcher.par.colorr.expr = "op('/project1/fx/palette1').par.colorr"
        yield checkpoint("grouped_dynamic_observer", fields)
        watcher.par.colorr.val = 1
        for name, parent in (("project", root), ("external", td.op("/")),
                             ("local_system", td.op("/local")), ("component", comp)):
            callback = parent.create(td.parameterexecuteDAT, "observer")
            callback.text = ("def onValueChange(par, prev):\n"
                             "    me.store('seen', me.fetch('seen', 0) + 1)\n")
            callback.par.op = colors[0].path
            callback.par.pars = "colorr"
            callback.par.valuechange = True
            callback.par.active = True
            yield checkpoint("grouped_ambient_" + name, fields)
            T("grouped.ambient_callback_not_triggered_" + name, callback.fetch("seen", 0) == 0)
            callback.destroy()
        system_callback = td.op("/local/time/forcecook_override")
        saved_text = system_callback.text
        system_callback.text += "\n# disposable fixture change\n"
        yield checkpoint("grouped_altered_system_callback", fields)
        system_callback.text = saved_text
    yield checkpoint("grouped_benchmark", fields, seconds=240)
    if os.environ.get("TDFLOW_GROUP_CANDIDATE") != "1":
        return

    def alter_eligibility(step):
        if step["path"] == colors[1].path and colors[0].par.colorr.val == .375:
            colors[1].tags.discard("tdflowgroup")
        return inspect_scalar(step)

    inspect_scalar = ext.tdops.group_scalar
    ext.tdops.group_scalar = alter_eligibility
    try:
        yield checkpoint("grouped_partial", fields)
    finally:
        ext.tdops.group_scalar = inspect_scalar
    T("grouped.owner_verified_partial_recovery", all(color.par.colorr.val == 1 for color in colors))
    yield checkpoint("grouped_live", fields, seconds=990)
    T("grouped.owner_verified_live_recovery", all(color.par.colorr.val == 1 for color in colors))
