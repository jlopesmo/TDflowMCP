"""Independent native output and recovery checks for procedural templates."""
import os
from math import prod
from time import perf_counter


TOP = "top_split_recombine"
SOP = "sop_transform_chain"
FIXTURES = {
    "top_fixed": {"recipe": TOP, "version": 1},
    "sop_fixed": {"recipe": SOP, "version": 1},
    "top_branches": {"recipe": TOP, "version": 2, "direction": "vertical", "parameters": {"branch_opacities": [.5, .25, .75]}},
    "sop_repeats": {"recipe": SOP, "version": 2, "parameters": {"stages": 4, "translate_x": .5}},
}
METHODS = ("individual", "code_mode", "fixed_template", "configurable")
TRIALS = 3
BENCH_PARAMETERS = {"top": {"branch_opacities": [.5, .25]}, "sop": {"stages": 2, "translate_x": .25}}


def benchmark_cases():
    for family in ("top", "sop"):
        for number in range(1, TRIALS + 1):
            for method in METHODS:
                yield f"{family}_{method}_{number}", family, method, number


def native_output(instance, args):
    params = args.get("parameters", {})
    if instance is None or not instance.op("output"):
        return False, {}
    output = instance.op("output")
    expected_family = "TOP" if args["recipe"] == TOP else "SOP"
    if output.family != expected_family:
        return False, {"family": output.family}
    if args["recipe"] == TOP:
        array = output.numpyArray(delayed=False)
        rgba = [float(value) for value in array[0, 0]]
        alpha = 1 - prod(1 - value for value in params.get("branch_opacities", (.5, .25)))
        expected = [alpha * value for value in (.25, .5, .75, 1)]
        ok = tuple(array.shape) == (256, 256, 4) and all(abs(a - b) < .012 for a, b in zip(rgba, expected))
        return ok, {"shape": list(array.shape), "rgba": rgba}
    before = [tuple(point.P) for point in instance.op("source").points]
    after = [tuple(point.P) for point in output.points]
    shift = params.get("stages", 2) * params.get("translate_x", .25)
    displacement = [sorted({round(b[i] - a[i], 6) for a, b in zip(before, after)}) for i in range(3)]
    ok = len(before) == len(after) == 400 and output.numPrims == 1 and displacement == [[shift], [0.0], [0.0]]
    return ok, {"points": len(after), "primitives": output.numPrims, "displacement": displacement}


def benchmark(adapter, target, data, T, checkpoint, result):
    execute, undo = adapter.execute, adapter.undo
    timings = []

    def measure(fn, args):
        started = perf_counter()
        try:
            return fn(*args)
        finally:
            timings.append((perf_counter() - started) * 1000)

    def timed_execute(tool, args, res, label, readable):
        call = tool, args, res, label, readable
        return measure(execute, call) if label else execute(*call)

    def timed_undo(record, snapshot):
        return measure(undo, (record, snapshot))

    adapter.execute, adapter.undo = timed_execute, timed_undo
    result["benchmarks"] = {}
    try:
        for key, family, method, _ in benchmark_cases():
            args = dict(FIXTURES[family + "_fixed"], parent=target.path, name="instance")
            if method == "configurable":
                args.update(version=2, parameters=BENCH_PARAMETERS[family])
            timings.clear()
            yield checkpoint("patterns_bench_build_" + key, dict(data, args=args, method=method), seconds=150)
            build_ms = round(sum(timings), 3)
            ok, observed = native_output(target.op("instance"), args)
            T("patterns.bench_" + key + "_output", ok, **observed)
            timings.clear()
            yield checkpoint("patterns_bench_undo_" + key, data)
            result["benchmarks"][key] = {"build_native_ms": build_ms, "undo_native_ms": round(sum(timings), 3)}
            T("patterns.bench_" + key + "_native_restore", not target.children)
    finally:
        adapter.execute, adapter.undo = execute, undo


def run(comp, ext, T, frames, until, checkpoint, result):
    import td
    import td_runner_gate as gate

    result["component_version"] = comp.par.Version.eval()
    project = td.op("/project1")
    project.op("boot").destroy()
    project.par.resizecomp = ""
    project.par.repocomp = ""
    target = project.create(td.baseCOMP, "patterns")
    target.tags.add("tdflowpattern")
    sentinel = project.create(td.baseCOMP, "untouched")
    sentinel.nodeX, sentinel.nodeY = 830, -110
    sentinel_state = (int(sentinel.id), int(sentinel.nodeX), int(sentinel.nodeY))
    data = {"parent": target.path}
    yield from gate.open_and_pair(comp, ext, T, frames, until, checkpoint)
    yield from gate.enable(comp, until, "patterns_enable")
    td.ui.undo.clear()
    if not ext._pattern_root:
        T("patterns.hidden_without_optin", not {"tdflow_instantiate_template", "tdflow_undo_template"}.intersection(ext.active_tools))
        yield checkpoint("patterns_hidden", data)
        return
    yield checkpoint("patterns_boundaries", data)
    result["outputs"] = {}
    for case, recipe in FIXTURES.items():
        args = dict(recipe, parent=target.path, name="instance")
        yield checkpoint("patterns_build_" + case, dict(data, args=args, case=case))
        ok, observed = native_output(target.op("instance"), args)
        T("patterns.native_output_" + case, ok, **observed)
        result["outputs"][case] = observed
        if case == "sop_fixed" and ok:
            stage = target.op("instance/stage1")
            stage.par.ty = .125
            yield checkpoint("patterns_sibling_drift", dict(data, case=case))
            T("patterns.unreviewed_y_preserved", stage.valid and stage.par.ty.val == .125)
            stage.par.ty = 0
        yield checkpoint("patterns_undo_" + case, dict(data, case=case))
        T("patterns.native_restore_" + case, not target.children)

    adapter = ext.tdops.patterns
    resolve = adapter.resolve

    def stop_before_merge(step):
        if step["kind"] == "wire" and step["dst"].endswith("/merge2"):
            raise ext._m.engine.ToolFailure("FIXTURE_STOP", "Stop before the recombine stage.")
        return resolve(step)

    adapter.resolve = stop_before_merge
    try:
        yield checkpoint("patterns_partial", data)
    finally:
        adapter.resolve = resolve
    T("patterns.native_restore_partial", not target.children)
    if not os.environ.get("TDFLOW_PATTERN_FIXTURE_SMOKE"):
        yield from benchmark(ext.tdops, target, data, T, checkpoint, result)
        yield checkpoint("patterns_live", data, seconds=740)
        T("patterns.native_restore_live", not target.children)
    T("patterns.sentinel_preserved", sentinel_state == (int(sentinel.id), int(sentinel.nodeX), int(sentinel.nodeY)))
