"""Disposable owner-side diagnostic fixtures and independent outcome checks."""
import os

import td

import td_runner_gate as gate


def constant(parent, name, red):
    top = parent.create(td.constantTOP, name)
    top.par.colorr = red
    return top


def value(top):
    top.cook(force=True)
    return float(top.numpyArray()[0, 0, 0])


def counts(ops):
    return {op.name: op.totalCooks for op in ops}


def scoped_fixture(parent, T, checkpoint):
    network = parent.create(td.baseCOMP, "diagnosis")
    source = constant(network, "source", .4)
    wrong = constant(network, "other", .8)
    hidden = constant(network, "hidden_feed", .1)
    levels = {}
    for name, input_op in (("missing", None), ("wrong", wrong), ("healthy", source), ("opaque", hidden),
                           ("stale", None), ("downstream", None)):
        level = network.create(td.levelTOP, name)
        level.viewer = False
        levels[name] = level
        if input_op is not None:
            level.inputConnectors[0].connect(input_op.outputConnectors[0])
    levels["downstream"].inputConnectors[0].connect(levels["missing"].outputConnectors[0])
    levels["downstream"].par.opacity.expr = "1 / 0"
    for level in levels.values():
        try:
            level.cook(force=True)
        except td.Error:
            pass
    cold = constant(network, "cold", .3)
    cold.viewer = False
    large = parent.create(td.baseCOMP, "diagnosis_large")
    large_source = constant(large, "source", .2)
    large_known = large.create(td.levelTOP, "known")
    large_known.inputConnectors[0].connect(large_source.outputConnectors[0])
    large.create(td.levelTOP, "empty")
    for n in range(62):
        large.create(td.tableDAT, f"unrelated{n}")
    ops = (*levels.values(), source, wrong, hidden, cold)
    before = counts(ops)
    wires = {op.name: [item.path for item in op.inputs] for op in ops}
    T("scoped_fixture.error_seeded", bool(levels["stale"].errors(recurse=False)))
    yield checkpoint("scoped_diagnosis_seeded", {"path": network.path, "large_path": large.path})
    T("scoped_fixture.passive_reads_preserve_cooks_and_wiring",
      counts(ops) == before and wires == {op.name: [item.path for item in op.inputs] for op in ops})
    levels["opaque"].inputConnectors[0].disconnect()
    T("scoped_fixture.hidden_disconnect_preserves_cook_sample",
      levels["opaque"].totalCooks == before["opaque"])
    stale = levels["stale"]
    stamp = (stale.totalCooks, stale.cookAbsFrame)
    stale.inputConnectors[0].connect(source.outputConnectors[0])
    T("scoped_fixture.rewire_preserves_sample", (stale.totalCooks, stale.cookAbsFrame) == stamp)
    yield checkpoint("scoped_diagnosis_rewired", {"recorded_error": bool(stale.errors(recurse=False))})
    T("scoped_fixture.stale_read_did_not_cook", (stale.totalCooks, stale.cookAbsFrame) == stamp)
    stale.cook(force=True)
    T("scoped_fixture.next_cook_clears_error", stale.totalCooks > stamp[0] and not stale.errors(recurse=False))
    yield checkpoint("scoped_diagnosis_cooked", {})


def run(comp, ext, T, frames, until, checkpoint, R):
    fx = td.op("/project1").create(td.baseCOMP, "fx")
    broken = fx.create(td.baseCOMP, "broken")
    source = constant(broken, "source", .6)
    output = broken.create(td.levelTOP, "output")
    output.par.opacity.expr = "1 / 0"
    try:
        output.cook(force=True)
    except td.Error:
        pass

    cost = fx.create(td.baseCOMP, "cost")
    cheap = constant(cost, "cheap", .5)
    expensive = cost.create(td.scriptTOP, "expensive")
    expensive.viewer = False
    callback = next(child for child in expensive.docked if child.isDAT)
    callback.text = ("import time\n"
                     "import numpy\n"
                     "def onCook(scriptOp):\n"
                     "    time.sleep(.012)\n"
                     "    scriptOp.copyNumpyArray(numpy.ones((8, 8, 4), dtype=numpy.float32))\n"
                     "    scriptOp.store('calls', scriptOp.fetch('calls', 0) + 1)\n")
    cheap.cook(force=True)
    expensive.cook(force=True)

    visual = fx.create(td.baseCOMP, "visual")
    left = constant(visual, "left", .25)
    right = constant(visual, "right", .75)
    black = constant(visual, "black", 0)
    black.par.colorg = 0
    black.par.colorb = 0
    for top in (left, right, black):
        top.viewer = False
        top.cook(force=True)
        top.lock = True
    unlocked = constant(visual, "unlocked", .5)
    oversized = constant(visual, "oversized", .5)
    oversized.viewer = False
    oversized.par.outputresolution = "custom"
    oversized.par.resolutionw = 1024
    oversized.par.resolutionh = 512
    oversized.cook(force=True)
    oversized.lock = True
    outside = constant(td.op("/project1"), "outside_diagnostics", .5)
    bypassed = visual.create(td.baseCOMP, "bypassed")
    bypassed_top = constant(bypassed, "locked", .5)
    for top in (outside, bypassed_top):
        top.viewer = False
        top.cook(force=True)
        top.lock = True
    bypassed.bypass = True
    # Exercise a locked cached read over executable upstream work in this owner fixture.
    observed = cost.create(td.nullTOP, "observed")
    observed.inputConnectors[0].connect(expensive.outputConnectors[0])
    observed.viewer = False
    observed.cook(force=True)
    observed.lock = True
    calls = expensive.fetch("calls", 0)
    probe_before = counts((expensive, observed))
    pixels = observed.numpyArray(delayed=False)
    T("visual.owner_probe_has_cached_pixels", pixels is not None and len(pixels.shape) == 3)
    T("visual.owner_probe_preserves_cook_and_callback_counts",
      counts((expensive, observed)) == probe_before and expensive.fetch("calls", 0) == calls)

    restore = fx.create(td.baseCOMP, "restore")
    original = constant(restore, "original", .45)
    final = restore.create(td.levelTOP, "final")
    untouched = constant(restore, "untouched", .8)
    final.inputConnectors[0].connect(original.outputConnectors[0])
    expected = value(final)
    T("restore.initial_output", abs(expected - .45) < .02)
    final.inputConnectors[0].disconnect()
    final.cook(force=True)

    yield from gate.open_and_pair(comp, ext, T, frames, until, checkpoint)
    yield from gate.enable(comp, until, "diagnostic_workflow_enable")
    fields = (source, output, cheap, expensive, observed, left, right, black, unlocked, oversized, original, final, untouched)
    seen = counts(fields)
    calls = expensive.fetch("calls", 0)
    flags = yield checkpoint("diagnostic_inspection", {})
    T("inspection.cook_counts_unchanged", counts(fields) == seen, before=seen, after=counts(fields))
    T("inspection.callback_count_unchanged", expensive.fetch("calls", 0) == calls)
    if flags.get("candidate"):
        tdops = ext._m.tdops
        verified = tdops._top_reads_verified
        tdops._top_reads_verified = lambda: False
        try:
            yield checkpoint("diagnostic_unsupported_runtime", {})
        finally:
            tdops._top_reads_verified = verified
    before_live = counts(fields)
    calls = expensive.fetch("calls", 0)
    yield checkpoint("diagnostic_live", {})
    T("live_inspection.counters_unchanged", counts(fields) == before_live and expensive.fetch("calls", 0) == calls)
    yield checkpoint("diagnostic_repairs", {})
    T("repair.output_restored", bool(output.inputs) and output.inputs[0] == source and abs(value(output) - .6) < .02
      and not output.errors())
    T("restore.unrelated_operator_intact", abs(untouched.par.colorr.eval() - .8) < .001 and not untouched.inputs)
    T("restore.output_restored", bool(final.inputs) and final.inputs[0] == original and abs(value(final) - expected) < .02)
    yield checkpoint("diagnostic_verification", {})
    if os.environ.get("TDFLOW_TEST_SCOPED_DIAGNOSIS") == "1":
        yield from scoped_fixture(fx, T, checkpoint)
    R["component_version"] = str(comp.par.Version.eval())
    comp.par.Enablemcp = False
    yield frames(5)
