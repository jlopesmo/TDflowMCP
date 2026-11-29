"""Verify public ports and metadata independently of the component compiler."""
import os
from time import perf_counter


CASES = {
    "top_image_interface": ("TOP", "image", "Opacity", .5),
    "chop_signal_interface": ("CHOP", "signal", "Gain", .5),
    "sop_geometry_interface": ("SOP", "geometry", "Offsetx", .25),
}
TRIALS = tuple((method, i) for i in range(1, 4) for method in ("ordinary", "code_mode", "reviewed"))


def attach(td, parent, instance, family):
    producer, consumer = {"TOP": (td.constantTOP, td.nullTOP), "CHOP": (td.constantCHOP, td.nullCHOP),
                          "SOP": (td.gridSOP, td.nullSOP)}[family]
    td.ui.undo.startBlock("Disposable interface consumer")
    try:
        source, sink = parent.create(producer, "provider"), parent.create(consumer, "consumer")
        if family == "TOP":
            source.par.colorr, source.par.colorg, source.par.colorb = .4, .2, .6
        if family == "CHOP":
            source.par.const0name, source.par.const0value = "signal", .8
        source.outputConnectors[0].connect(instance.inputConnectors[0])
        instance.outputConnectors[0].connect(sink.inputConnectors[0])
        return source, sink
    finally:
        td.ui.undo.endBlock()


def sample(source, sink, family, value):
    if family == "TOP":
        array = sink.numpyArray(delayed=False)
        rgba = [round(float(x), 5) for x in array[0, 0]]
        target = [v * value for v in (.4, .2, .6, 1)]
        return all(abs(a - b) < .012 for a, b in zip(rgba, target)), rgba
    sink.cook(force=True, recurse=True)
    if family == "CHOP":
        signals = {channel.name: float(channel[0]) for channel in sink.chans()} if sink.numSamples else {}
        return set(signals) == {"signal"} and abs(signals["signal"] - .8 * value) < 1e-6, signals
    vectors = [tuple(point.P) for point in sink.points]
    if source is None:
        return not vectors, {"points": len(vectors)}
    initial = [tuple(point.P) for point in source.points]
    deltas = [sorted({round(b[i] - a[i], 6) for a, b in zip(initial, vectors)}) for i in range(3)]
    return len(vectors) == len(initial) == 400 and deltas == [[value], [0.0], [0.0]], {"points": len(vectors), "deltas": deltas}


def run(comp, ext, T, frames, until, checkpoint, result):
    import td
    import td_runner_gate as gate

    result["component_version"] = comp.par.Version.eval()
    project = td.op("/project1")
    project.op("boot").destroy()
    project.par.resizecomp = project.par.repocomp = ""
    root = project.create(td.baseCOMP, "interfaces")
    root.tags.add("tdflowinterface")
    neighbor = project.create(td.baseCOMP, "untouched")
    sentinel = (int(neighbor.id), int(neighbor.nodeX), int(neighbor.nodeY))
    yield from gate.open_and_pair(comp, ext, T, frames, until, checkpoint)
    yield from gate.enable(comp, until, "interfaces_enable")
    td.ui.undo.clear()
    data = {"parent": root.path}
    if not ext._interface_root:
        T("interfaces.inactive", "tdflow_instantiate_template" not in ext.active_tools)
        existing = root.create(td.baseCOMP, "existing")
        inlet = existing.create(td.inTOP, "input_top")
        inlet.par.label = "Incoming Image"
        outlet = existing.create(td.outTOP, "output_top")
        inlet.outputConnectors[0].connect(outlet.inputConnectors[0])
        page = existing.appendCustomPage("Owner Controls")
        knob = page.appendFloat("Strength", label="Strength")[0]
        knob.default = knob.val = .25
        knob.normMin, knob.normMax = .1, .9
        knob.help = "Set the strength of the owner-authored component."
        before = [op.totalCooks for op in (existing, inlet, outlet)]
        yield checkpoint("interfaces_existing", dict(data, path=existing.path))
        T("interfaces.passive_existing_read", before == [op.totalCooks for op in (existing, inlet, outlet)])
        yield checkpoint("interfaces_hidden", data)
        return
    yield checkpoint("interfaces_boundaries", data)
    result["outputs"] = {}
    for case, (family, signal, control, default) in CASES.items():
        request = dict(data, name="effect", recipe=case, version=1, direction="vertical" if family == "CHOP" else "horizontal")
        yield checkpoint("interface_create_" + case, request)
        instance = root.op("effect")
        if instance is None:
            raise RuntimeError("Reviewed interface creation did not create the fixture")
        inlet, outlet = instance.op(signal + "_in"), instance.op(signal + "_out")
        T(case + ".native_ports", len(instance.inputConnectors) == len(instance.outputConnectors) == 1
          and instance.inputConnectors[0].inOP == inlet and instance.outputConnectors[0].outOP == outlet)
        if inlet is None or outlet is None:
            return
        par = getattr(instance.par, control)
        T(case + ".native_control", par.default == par.val == default and par.help and par.normMin == 0 and par.normMax == 1)
        disconnected, observation = sample(None, outlet, family, 0)
        if family == "CHOP":
            disconnected = not observation
        T(case + ".disconnected", disconnected, value=observation)
        if family == "TOP":
            original_help = par.help
            par.help = "Owner changed this control description."
            yield checkpoint("interfaces_drift", request)
            T("interfaces.owner_help_preserved", par.help == "Owner changed this control description.")
            par.help = original_help
        yield checkpoint("interface_link_" + case, request)
        prior = list(td.ui.undo.undoStack)
        source, sink = attach(td, root, instance, family)
        yield frames(4)
        if family == "TOP":
            yield checkpoint("interfaces_connected", request)
        ok, at_default = sample(source, sink, family, default)
        T(case + ".connected_default", ok, value=at_default)
        yield checkpoint("interface_operate_" + case, request)
        yield frames(4)
        ok, changed = sample(source, sink, family, .75)
        T(case + ".connected_change", ok, value=changed)
        result["outputs"][case] = {"disconnected": observation, "default": at_default, "changed": changed}
        yield checkpoint("interface_restore_value_" + case, request)
        td.ui.undo.undo()
        T(case + ".owner_fixture_removed", list(td.ui.undo.undoStack) == prior and list(root.children) == [instance])
        yield checkpoint("interface_recover_" + case, request)
        T(case + ".restored", not root.children and not td.ui.undo.undoStack)
    adapter = ext.tdops.interfaces
    resolve = adapter.resolve

    def stop_before_output(step):
        if step.get("component_output"):
            raise ext._m.engine.ToolFailure("FIXTURE_STOP", "Stop before connecting the component output.")
        return resolve(step)

    adapter.resolve = stop_before_output
    try:
        yield checkpoint("interfaces_partial", dict(data, recipe="top_image_interface", version=1, name="effect"))
    finally:
        adapter.resolve = resolve
    T("interfaces.native_partial_restore", not root.children and not td.ui.undo.undoStack)
    if not os.environ.get("TDFLOW_INTERFACE_FIXTURE_SMOKE"):
        result["owner_insert_ms"] = {}
        for method, trial in TRIALS:
            key = f"{method}_{trial}"
            request = dict(data, name="effect", recipe="top_image_interface", version=1, method=method, trial=key)
            if method != "reviewed":
                yield checkpoint("interface_bench_shell_" + key, request)
                started = perf_counter()
                root.op("effect").create(td.inTOP, "image_in")
                root.op("effect/image_in").nodeX = root.op("effect/image_in").nodeY = 0
                result["owner_insert_ms"][key] = round((perf_counter() - started) * 1000, 3)
            yield checkpoint("interface_bench_build_" + key, request, seconds=90)
            instance = root.op("effect")
            source, sink = attach(td, root, instance, "TOP")
            yield frames(4)
            ok, value = sample(source, sink, "TOP", .5)
            T("interfaces.benchmark_output_" + key, ok, value=value)
            td.ui.undo.undo()
            yield checkpoint("interface_bench_undo_" + key, request)
            T("interfaces.benchmark_restore_" + key, not root.children)
            td.ui.undo.clear()
        yield checkpoint("interfaces_live", data, seconds=1200)
        T("interfaces.live_restored", not root.children)
    T("interfaces.neighbor_preserved", sentinel == (int(neighbor.id), int(neighbor.nodeX), int(neighbor.nodeY)))
