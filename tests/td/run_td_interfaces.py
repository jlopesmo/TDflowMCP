"""Packaged component interface acceptance, real clients and matched TOP workflows."""
import argparse
from functools import partial
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_td_gate_tests as gate
import run_td_grouped_mutation as scalars
import run_td_mcp_tests as mcp
import run_td_network_intelligence as clients
from run_td_agent_efficiency import Sample
from run_td_templates import Evaluation, INSTANTIATE, UNDO_TEMPLATE, empty, ordinary_actions
from td_runner_interfaces import CASES, TRIALS
from tdflowmcp.templates import compile_template


GET = "tdflow_get_operator"
SET = "tdflow_set_parameters"
UNDO = "tdflow_undo"
CUSTOM = "tdflow_edit_custom_parameters"
SCRIPT = "tdflow_execute_script"
CREATE = "tdflow_create_operator"


def check(name, condition, **detail):
    gate.T("interface." + name, condition, **detail)


def approve(sample, tool, arguments):
    review = scalars.approval(arguments, sample.call(tool, arguments))
    sample.approvals += 1
    return review, sample.call(tool, arguments)


def controls(view):
    return {row["name"]: row for page in view["pages"] for row in page["controls"]}


class InterfaceEvaluation(Evaluation):
    def launch(self, tox, folder, *, enrollment="enabled", smoke=False):
        self.token = None
        run, project = (self.work / folder / name for name in ("run", "project"))
        run.mkdir(parents=True)
        project.mkdir()
        script = Path(__file__).with_name("td_runner_interfaces.py")
        shutil.copyfile(script, run / script.name)
        configured = "/project1/interfaces" if enrollment != "disabled" else ""
        env = {"TDFLOW_PRIVATE_ROOT": str(run.parent / "private"), "TDFLOW_INTERFACE_EVALUATION": configured,
               "TDFLOW_LAYOUT_EVALUATION": configured if enrollment == "overlap" else "",
               "TDFLOW_TEMPLATE_EVALUATION": "", "TDFLOW_TOPOLOGY_EVALUATION": "", "TDFLOW_PATTERN_EVALUATION": "",
               "TDFLOW_GROUP_EVALUATION": "", "TDFLOW_INTERFACE_FIXTURE_SMOKE": "1" if smoke else ""}
        handlers = {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved,
                    "interfaces_hidden": self.hidden, "interfaces_boundaries": self.boundaries,
                    "interfaces_existing": self.existing,
                    "interfaces_drift": self.drift, "interfaces_live": self.live_clients,
                    "interfaces_partial": self.partial}
        handlers["interfaces_connected"] = self.connected
        for case in CASES:
            for action in ("create", "link", "operate", "restore_value", "recover"):
                handlers[f"interface_{action}_{case}"] = getattr(self, action)
        for method, trial in TRIALS:
            key = f"{method}_{trial}"
            for phase in ("shell", "build", "undo"):
                handlers[f"interface_bench_{phase}_{key}"] = partial(self.benchmark, phase)
        mcp.STATE["cookies"], mcp.STATE["csrf"] = {}, None
        return gate.launch("interfaces", str(tox), str(run), str(project), env, handlers, deadline_s=2000)

    def hidden(self, data, _pid):
        actor = self.operator(data["parent"])
        status, reply, _ = actor.rpc("tools/list")
        found = {row["name"] for row in reply.get("result", {}).get("tools", [])}
        check("no_enrollment_hides_mutation", status == 200 and GET in found and not found.intersection({INSTANTIATE, UNDO_TEMPLATE}))

    def existing(self, data, _pid):
        actor = self.operator(data["parent"])
        view = actor.call(GET, {"path": data["path"], "interface": True})["interface"]
        knob = controls(view)["Strength"]
        check("owner_component_read_without_write_enrollment", view["inputs"][0]["name"] == "Incoming Image"
              and view["outputs"][0]["name"] == "output_top" and view["pages"][0]["name"] == "Owner Controls"
              and knob["default"] == knob["value"] == .25 and knob["description"].startswith("Set the strength"))

    def boundaries(self, data, _pid):
        parent = data["parent"]
        actor = self.operator(parent)
        args = dict(data, name="effect", recipe="top_image_interface", version=1)
        observer = mcp.MCP(self.enroll(parent, "observer", ["read"], "Interface observer"))
        check("write_permission_required", observer.call(INSTANTIATE, args).get("code") == "DENIED")
        builder = mcp.MCP(self.enroll(parent, "builder", ["read", "create", "update", "delete"], "No control definition grant"))
        check("stock_definition_requires_execute_grant", builder.call(INSTANTIATE, args).get("code") == "DENIED")
        denied = actor.call(CREATE, {"parent": parent, "name": "unmanaged", "type": "inTOP"})
        check("ordinary_create_cannot_enable_port", denied.get("code") == "DENIED", code=denied.get("code"))
        check("legacy_recipe_uses_its_own_profile", actor.call(INSTANTIATE, dict(args, recipe="top_color_treatment"))
              .get("code") == "GROUP_INELIGIBLE")

    def create(self, args, _pid):
        actor = self.operator(args["parent"])
        recipe = args["recipe"]
        steps, expected = compile_template(args)
        row = scalars.approval(args, actor.call(INSTANTIATE, args))
        check(recipe + ".exact_review", row["review"]["steps"] == steps
              and all(row["review"][key] == value for key, value in expected.items()) and empty(actor, args["parent"]))
        result = actor.call(INSTANTIATE, args)
        check(recipe + ".applied", result.get("verified") is True, code=result.get("code"),
              error=result.get("error_code"), details=result.get("message"), failed_step=result.get("failed_step"))
        if result.get("verified") is not True:
            return
        instance = result["instance"]
        view = actor.call(GET, {"path": instance["path"], "interface": True})["interface"]
        want = instance["controls"][0]
        control = controls(view)[want["name"]]
        check(recipe + ".read_ports", all([{k: port[k] for k in ("name", "path", "index", "family")} for port in view[side]]
              == instance[side] for side in ("inputs", "outputs")))
        check(recipe + ".read_page", view["pages"][0]["name"] == want["page"] and control["label"] == want["label"]
              and control["description"] == want["description"] and control["value"] == control["default"] == want["default"]
              and control["slider_range"] == want["range"] and control["links"] == [])
        layout = actor.call("tdflow_preview_layout", {"path": instance["path"], "direction": expected["direction"]})
        check(recipe + ".stable_placement", layout.get("displacement") == 0 and layout["before"] == instance["layout"])
        self.applied[recipe] = {"group": result["group_audit_seq"], "path": instance["path"],
                                "control": want["name"], "link_args": instance["control_setup"]["arguments"]}

    def drift(self, args, _pid):
        case = self.applied[args["recipe"]]
        actor = self.operator(args["parent"])
        result = actor.call(UNDO_TEMPLATE, {"group_audit_seq": case["group"]})
        check("owner_definition_drift_refused", result.get("code") == "UNDO_CONFLICT", code=result.get("code"))
        scoped = mcp.MCP(self.enroll(args["parent"], "builder", ["read", "update", "delete"], "Interface scoped delete"))
        agent = scoped.call("tdflow_whoami")["agent_id"]
        denied = mcp.admin("POST", "/api/grants/add", {"agent_id": agent, "scope": case["path"],
                           "actions": ["update"], "effect": "deny"})
        check("scoped_inlet_delete_requires_parent_update", denied["status"] == 200
              and scoped.call("tdflow_delete_operator", {"path": case["path"] + "/image_in"}).get("code") == "DENIED")

    def connected(self, args, _pid):
        actor = self.operator(args["parent"])
        case = self.applied[args["recipe"]]
        deletion = actor.call("tdflow_delete_operator", {"path": case["path"] + "/image_in"})
        check("connected_inlet_delete_refused", deletion.get("code") == "COMP_INPUT_IN_USE", code=deletion.get("code"))

    def link(self, args, _pid):
        case = self.applied[args["recipe"]]
        actor = self.operator(args["parent"])
        link = case["link_args"]
        if args["recipe"] == "top_image_interface":
            editor = mcp.MCP(self.enroll(args["parent"], "builder", ["read", "create", "update", "delete"], "No execute"))
            check("binding_requires_execute_grant", editor.call(SET, link).get("code") == "DENIED")
        scalars.approval(link, actor.call(SET, link))
        result = actor.call(SET, link)
        case["expression"] = result.get("audit_seq")
        view = actor.call(GET, {"path": case["path"], "interface": True})["interface"]
        links = controls(view)[case["control"]]["links"]
        check(args["recipe"] + ".separately_approved_link", mcp.ok(result) and links == [
            {"path": link["path"], "parameter": next(iter(link["expressions"])), "kind": "parent_parameter"}], result=result)
        if args["recipe"] == "top_image_interface":
            observer = mcp.MCP(self.enroll(args["parent"], "observer", ["read"], "Interface scoped read"))
            agent = observer.call("tdflow_whoami")["agent_id"]
            for hidden in (link["path"], case["path"] + "/image_out"):
                response = mcp.admin("POST", "/api/grants/add", {"agent_id": agent, "scope": hidden,
                                     "actions": ["read"], "effect": "deny"})
                check("interface_read_denial_added", response["status"] == 200)
            scoped = observer.call(GET, {"path": case["path"], "interface": True})["interface"]
            check("interface_hidden_links_and_ports", controls(scoped)[case["control"]]["links"] == []
                  and scoped["outputs"] == [] and scoped["inputs"][0]["name"] == "image_in")

    def operate(self, args, _pid):
        case = self.applied[args["recipe"]]
        actor = self.operator(args["parent"])
        result = actor.call(SET, {"path": case["path"], "values": {case["control"]: .75}})
        case["operation"] = result.get("audit_seq")
        check(args["recipe"] + ".control_update", mcp.ok(result), code=result.get("code"))

    def restore_value(self, args, _pid):
        case = self.applied[args["recipe"]]
        actor = self.operator(args["parent"])
        result = actor.call(UNDO, {"expected_audit_seq": case["operation"]})
        check(args["recipe"] + ".restored_control", result.get("verified") is True, result=result)

    def recover(self, args, _pid):
        case = self.applied[args["recipe"]]
        actor = self.operator(args["parent"])
        link = actor.call(UNDO, {"expected_audit_seq": case["expression"]})
        result = actor.call(UNDO_TEMPLATE, {"group_audit_seq": case["group"]})
        check(args["recipe"] + ".restore_expression_then_group", link.get("verified") is True
              and result.get("verified") is True and empty(actor, args["parent"]), result=result)

    def partial(self, args, _pid):
        actor = self.operator(args["parent"])
        scalars.approval(args, actor.call(INSTANTIATE, args))
        result = actor.call(INSTANTIATE, args)
        check("known_partial_before_output_wire", result.get("status") == "partial"
              and result.get("error_code") == "FIXTURE_STOP" and len(result.get("completed_audit_sequences", ())) == 6)
        restored = actor.call(UNDO_TEMPLATE, {"group_audit_seq": result.get("group_audit_seq", 0)})
        check("verified_partial_restore", restored.get("verified") is True and empty(actor, args["parent"]))

    def benchmark(self, phase, data, _pid):
        method, key = data["method"], data["trial"]
        args = {k: data[k] for k in ("parent", "name", "recipe", "version")}
        actor = self.operator(args["parent"])
        sample = Sample(actor, actor.call("tdflow_whoami")["agent_id"])
        steps, preview = compile_template(args)
        path = preview["instance_path"]
        link_args = preview["control_setup"]["arguments"]
        timings = self.evidence["benchmarks"].setdefault(key, {})
        if phase == "shell":
            body = {"parent": args["parent"], "name": args["name"], "type": "baseCOMP", "x": 0, "y": 0}
            result, timings[phase] = sample.run(lambda s: s.call(CREATE, body))
            if not mcp.ok(result):
                raise RuntimeError("The baseline shell could not be built")
            return

        def build(s):
            group = None
            if method == "reviewed":
                _, result = approve(s, INSTANTIATE, args)
                group = result["group_audit_seq"]
            else:
                actions = [(tool, body) for tool, body in ordinary_actions(args) if body.get("type") not in ("baseCOMP", "inTOP")]
                if method == "code_mode":
                    lines = ["result = []"]
                    for tool, body in actions:
                        fields = ", ".join(f"{k}={v!r}" for k, v in body.items())
                        lines.append(f"result.append(tdflow.{tool.removeprefix('tdflow_')}({fields}).get('audit_seq'))")
                    _, result = approve(s, SCRIPT, {"scope": path, "code": "\n".join(lines)})
                    if not mcp.ok(result) or result.get("calls") != len(actions) or not all(result.get("result", [])):
                        raise RuntimeError("The Code Mode baseline could not complete its approved graph")
                else:
                    for tool, body in actions:
                        if not mcp.ok(s.call(tool, body)):
                            raise RuntimeError("The individual baseline could not complete its graph")
                _, defined = approve(s, CUSTOM, dict(steps[0]["definition"], path=path))
                if not mcp.ok(defined):
                    raise RuntimeError("The baseline custom definition did not verify")
            _, linked = approve(s, SET, link_args)
            return group, linked["audit_seq"]

        if phase == "build":
            if method == "code_mode" and mcp.admin("POST", "/api/settings", {"code_mode": True})["status"] != 200:
                raise RuntimeError("Could not enable existing Code Mode in the disposable fixture")
            self.applied[key], timings[phase] = sample.run(build)
            view = actor.call(GET, {"path": path, "interface": True})["interface"]
            check("benchmark_graph_" + key, controls(view)["Opacity"]["links"] ==
                  [{"path": path + "/process", "parameter": "opacity", "kind": "parent_parameter"}]
                  and [view[side][0]["name"] for side in ("inputs", "outputs")] == ["image_in", "image_out"])
            return
        group, expression = self.applied[key]

        def recover(s):
            restored = s.call(UNDO, {"expected_audit_seq": expression}).get("verified") is True
            if group is not None:
                return restored and s.call(UNDO_TEMPLATE, {"group_audit_seq": group}).get("verified") is True
            return restored and mcp.ok(s.call("tdflow_delete_operator", {"path": path}))

        restored, timings[phase] = sample.run(recover)
        check("benchmark_verified_restore_" + key, restored and empty(actor, args["parent"]))

    def live_clients(self, data, _pid):
        if not self.live:
            return
        parent = data["parent"]
        for client, recipe in (("claude", "top_image_interface"), ("codex", "chop_signal_interface")):
            token = self.enroll(parent, "operator", ["read", "create", "update", "delete", "execute"], "Interface " + client)
            args = dict(data, recipe=recipe, version=1, name="effect")
            _, preview = compile_template(args)
            link = preview["control_setup"]["arguments"]
            work = self.work / client
            work.mkdir()
            tool = lambda prompt, allowed: clients.query_client(work, client, token, prompt, allowed)
            answer, phase1 = tool(f"Call {INSTANTIATE} with exactly {json.dumps(args)}. Stop for owner review. "
                                  "Return JSON containing code and approval_id.", (INSTANTIATE,))
            scalars.approval(args, answer)
            answer, phase2 = tool(f"The owner approved {INSTANTIATE} {json.dumps(args)}. Repeat it exactly, then call {GET} "
                                  f"with interface=true at {preview['instance_path']}. Request the separate control link using "
                                  f"{SET} with exactly {json.dumps(link)} and stop at that approval. Return JSON containing "
                                  "group_audit_seq, code, approval_id, input, output and control, using the inspected names.",
                                  (INSTANTIATE, GET, SET))
            scalars.approval(link, answer)
            group = answer["group_audit_seq"]
            family, signal, control, _ = CASES[recipe]
            check("live_" + client + "_guide", answer.get("input") == signal + "_in" and answer.get("output") == signal + "_out"
                  and answer.get("control") == control, answer=answer)
            answer, phase3 = tool(f"The owner approved {SET} with {json.dumps(link)}. Repeat it. Save its audit_seq. "
                                  f"At {preview['instance_path']}, inspect interface=true with {GET}. Update its public control "
                                  f"{control} to 0.75 using {SET} values. Undo that update with {UNDO} and its exact audit_seq. "
                                  f"Undo the linked expression with {UNDO} and its own exact audit_seq. Recover the construction "
                                  f"with {UNDO_TEMPLATE} group_audit_seq {group}. Return JSON containing only linked, operated, "
                                  "restored, as booleans from the tool results.", (GET, SET, UNDO, UNDO_TEMPLATE))
            check("live_" + client + "_verified", answer == {"linked": True, "operated": True, "restored": True}
                  and all(p["client_ok"] for p in (phase1, phase2, phase3)) and empty(mcp.MCP(token), parent), answer=answer)
            self.evidence["clients"][client] = {"phases": [phase1, phase2, phase3], "result": answer, "family": family}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tox", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--live-clients", action="store_true")
    args = parser.parse_args()
    tox = args.tox.resolve(strict=True)
    if any(gate.oslisteners.other_listeners(port, 0) for port in gate.base.PORTS):
        raise SystemExit("A TouchDesigner fixture port is in use.")
    work = Path(tempfile.mkdtemp(prefix="td-interfaces-", dir=Path(gate.ROOT) / ".tmp"))
    evaluation = InterfaceEvaluation(work, args.live_clients)
    disabled = evaluation.launch(tox, "disabled", enrollment="disabled")
    overlap = evaluation.launch(tox, "overlap", enrollment="overlap")
    enabled = evaluation.launch(tox, "enabled", smoke=args.smoke)
    runs = disabled, overlap, enabled
    check("all_projects_report_native_checks", all(run.get("tests") for run in runs))
    checks = [row for run in runs for row in run.get("tests", ())] + gate.H["tests"]
    errors = [error for run in runs for error in run.get("errors", ())]
    result = {"sha256": hashlib.sha256(tox.read_bytes()).hexdigest(), "version": enabled.get("component_version"),
              "td_build": enabled.get("td_build"), "checks": checks, "errors": errors,
              "outputs": enabled.get("outputs", {}), "evidence": evaluation.evidence,
              "owner_insert_ms": enabled.get("owner_insert_ms", {})}
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    failed = [row for row in checks if not row["ok"]]
    print(json.dumps({"checks": len(checks), "failed": failed, "errors": errors}))
    return int(bool(failed or errors))


if __name__ == "__main__":
    raise SystemExit(main())
