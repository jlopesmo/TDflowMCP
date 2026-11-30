"""Owner-side checks for the two packaged stock template workflows."""
import os

import td

import td_runner_gate as gate


def run(comp, ext, T, frames, until, checkpoint, result):
    result["component_version"] = comp.par.Version.eval()
    project = td.op("/project1")
    project.op("boot").destroy()
    project.par.resizecomp = ""
    project.par.repocomp = ""
    target = project.create(td.baseCOMP, os.environ["TDFLOW_TEMPLATE_FIXTURE_PARENT"])
    target.tags.add("tdflowtemplate")
    data = {"parent": target.path}
    result["outputs"] = {}
    yield from gate.open_and_pair(comp, ext, T, frames, until, checkpoint)
    yield from gate.enable(comp, until, "templates_enable")
    td.ui.undo.clear()
    if not os.environ.get("TDFLOW_TEMPLATE_EVALUATION"):
        template_tools = {"tdflow_instantiate_template", "tdflow_undo_template"}
        T("templates.native_tools_hidden_without_optin", not template_tools.intersection(ext.active_tools))
        yield checkpoint("templates_hidden", data)
        return

    occupied = target.create(td.baseCOMP, "instance")
    yield checkpoint("templates_occupied", data)
    T("templates.occupied_identity_preserved", target.op("instance") == occupied and not occupied.children)
    occupied.destroy()
    td.ui.undo.clear()
    for family in ("top", "chop"):
        subject = dict(data, family=family)
        yield checkpoint("templates_apply_" + family, subject)
        instance = target.op("instance")
        if instance is not None:
            output = instance.op("output")
            if family == "top":
                pixels = output.numpyArray(delayed=False)
                rgba = [float(v) for v in pixels[0, 0]]
                T("templates.color_pixels", tuple(pixels.shape) == (256, 256, 4)
                  and all(abs(actual - expected) < .006 for actual, expected in zip(rgba, (.125, .25, .375, .5))), rgba=rgba)
                native = {"shape": list(pixels.shape), "rgba": rgba}
            else:
                samples = [float(output[0][i]) for i in range(output.numSamples)]
                T("templates.signal_samples", output.numChans == 1 and output[0].name == "chan1" and samples == [.375],
                  samples=samples)
                native = {"channels": [output[0].name], "samples": samples}
            result["outputs"][family] = native
            subject.update(native, native_id=int(instance.id))
        yield checkpoint("templates_undo_" + family, subject)
        T("templates.native_empty_after_" + family, not target.children)
    T("templates.both_native_outputs_present", set(result["outputs"]) == {"top", "chop"})
    if os.environ.get("TDFLOW_TEMPLATE_FIXTURE_SMOKE"):
        return

    native_resolve = ext.tdops.templates.resolve

    def stop_before_wiring(step):
        if step["kind"] == "wire":
            from tdflowmcp.engine import ToolFailure
            raise ToolFailure("FIXTURE_STOP", "Disposable stop before native wiring")
        return native_resolve(step)

    ext.tdops.templates.resolve = stop_before_wiring
    try:
        yield checkpoint("templates_partial", data)
    finally:
        ext.tdops.templates.resolve = native_resolve
    T("templates.native_empty_after_partial", not target.children)
    yield checkpoint("templates_benchmark", data, seconds=440)
    yield checkpoint("templates_live", data, seconds=650)
    T("templates.native_empty_after_live", not target.children)
