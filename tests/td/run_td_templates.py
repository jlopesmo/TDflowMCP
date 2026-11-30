"""Validate stock template packages on Windows with disposable TouchDesigner projects."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_td_agent_efficiency as efficiency
import run_td_gate_tests as gate
import run_td_grouped_mutation as scalars
import run_td_mcp_tests as mcp
import run_td_network_intelligence as clients
import run_td_topology as topology

from tdflowmcp.grouped_mutation import INSTANTIATE, UNDO_TEMPLATE
from tdflowmcp.templates import RECIPES, compile_template

FAMILIES = {"top": "top_color_treatment", "chop": "chop_signal_control"}


def request(parent, family):
    return {"parent": parent, "name": "instance", "recipe": FAMILIES[family], "version": 1}


def check(name, condition, **detail):
    gate.T("templates." + name, condition, **detail)


def empty(client, parent):
    graph = client.call(topology.GRAPH, {"path": parent})
    return mcp.ok(graph) and graph.get("operators") == [] and graph.get("edges") == []


def verify_graph(client, args):
    _, view = compile_template(args)
    recipe = RECIPES[args["recipe"], args["version"]]
    instance = client.call(topology.GET, {"path": view["instance_path"], "connectors": True})
    if not mcp.ok(instance) or instance.get("type") != "baseCOMP":
        return False
    graph = {"parent": view["instance_path"], "nodes": recipe["nodes"],
             "wires": [dict(src=src, src_index=si, dst=dst, dst_index=di) for src, si, dst, di in recipe["wires"]]}
    return topology.verify_graph(client, graph)


def ordinary_actions(args):
    for step in compile_template(args)[0]:
        if step["kind"] == "create":
            body = {key: step[key] for key in ("parent", "type", "x", "y")}
            yield "tdflow_create_operator", dict(body, name=step["path"].rsplit("/", 1)[1])
        elif step["kind"] == "configure":
            yield "tdflow_set_parameters", {key: step[key] for key in ("path", "values")}
        else:
            yield "tdflow_connect", {key: step[key] for key in ("src", "dst", "src_index", "dst_index")}


class Evaluation:
    def __init__(self, work, live):
        self.work, self.live = work, live
        self.applied = {}
        self.token = None
        self.evidence = {"instances": [], "benchmarks": {}, "clients": {}}

    def launch(self, tox, folder, parent, *, enrolled=True, smoke=False):
        self.token = None
        self.applied.clear()
        work = self.work / folder
        run, project = work / "run", work / "project"
        run.mkdir(parents=True)
        project.mkdir()
        runner = Path(__file__).with_name("td_runner_templates.py")
        shutil.copyfile(runner, run / runner.name)
        env = {"TDFLOW_TEMPLATE_EVALUATION": "/project1/" + parent if enrolled else "",
               "TDFLOW_TEMPLATE_FIXTURE_PARENT": parent, "TDFLOW_PRIVATE_ROOT": str(work / "private")}
        if smoke:
            env["TDFLOW_TEMPLATE_FIXTURE_SMOKE"] = "1"
        handlers = {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved,
                    "templates_hidden": self.hidden, "templates_occupied": self.occupied,
                    "templates_partial": self.partial, "templates_benchmark": self.benchmark,
                    "templates_live": self.live_clients,
                    **{f"templates_{action}_{family}": getattr(self, action)
                       for action in ("apply", "undo") for family in FAMILIES}}
        mcp.STATE["cookies"], mcp.STATE["csrf"] = {}, None
        return gate.launch("templates", str(tox), str(run), str(project), env, handlers, deadline_s=1000)

    @staticmethod
    def enroll(parent, role, actions, label):
        response = mcp.admin("POST", "/setup/api/tokens", {"display_name": label, "role": role,
                             "scope": parent + "/**", "actions": actions})
        token = (mcp.base.jbody(response) or {}).get("token")
        if response["status"] != 200 or not token:
            raise RuntimeError("Could not enroll a scoped disposable template client")
        return token

    def operator(self, parent):
        if self.token is None:
            self.token = self.enroll(parent, "operator", ["read", "create", "update", "delete", "execute"],
                                     "Template fixture operator")
        return mcp.MCP(self.token)

    def hidden(self, data, _pid):
        client = self.operator(data["parent"])
        result = client.call(INSTANTIATE, request(data["parent"], "top"))
        status, response, _ = client.rpc("tools/list")
        listed = {tool["name"] for tool in (response or {}).get("result", {}).get("tools", [])}
        error = result.get("_error") or {}
        check("disabled_requires_launch_enrollment", status == 200 and bool(listed)
              and not {INSTANTIATE, UNDO_TEMPLATE} & listed and error.get("code") == -32602, code=error.get("code"))

    def occupied(self, data, _pid):
        client = self.operator(data["parent"])
        args = request(data["parent"], "top")
        result = client.call(INSTANTIATE, args)
        check("occupied_target_is_refused", result.get("code") == "GROUP_INELIGIBLE", code=result.get("code"))
        observer = mcp.MCP(self.enroll(args["parent"], "observer", ["read"], "Template observer"))
        check("read_grant_alone_is_insufficient", observer.call(INSTANTIATE, args).get("code") == "DENIED")
        forward = mcp.MCP(self.enroll(args["parent"], "builder", ["read", "create", "update"], "Template forward only"))
        check("delete_grant_required_for_inverse", forward.call(INSTANTIATE, args).get("code") == "DENIED")
        check("unsupported_recipe_version", client.call(INSTANTIATE, dict(args, version=2)).get("code") == "TEMPLATE_VERSION")

    def apply(self, data, _pid):
        client = self.operator(data["parent"])
        args = request(data["parent"], data["family"])
        steps, preview = compile_template(args)
        row = scalars.approval(args, client.call(INSTANTIATE, args))
        check("complete_preview", row["review"]["steps"] == steps and all(row["review"][k] == v for k, v in preview.items())
              and empty(client, args["parent"]))
        result = client.call(INSTANTIATE, args)
        check("verified_application", result.get("verified") is True and verify_graph(client, args),
              code=result.get("code"), status=result.get("status"), error=result.get("error_code"), failed=result.get("failed_step"))
        self.applied[data["family"]] = result

    def undo(self, data, _pid):
        result = self.applied.get(data["family"], {})
        if not result.get("verified"):
            return
        client = self.operator(data["parent"])
        who = client.call("tdflow_whoami")
        check("exact_instance_identity", data.get("native_id") == result["instance"]["id"])
        undo = {"group_audit_seq": result["group_audit_seq"]}
        check("ordinary_inverses_refuse_template_steps",
              client.call("tdflow_undo", {"expected_audit_seq": result["completed_audit_sequences"][-1]}).get("code") == "UNDO_CONFLICT")
        recovered = client.call(UNDO_TEMPLATE, undo)
        check("native_recovery", recovered.get("verified") is True and empty(client, data["parent"]),
              code=recovered.get("code"), error=recovered.get("error_code"))
        audit = efficiency.Sample(client, who["agent_id"]).audit(after=result["completed_audit_sequences"][0] - 1, limit=100)
        inverses = sorted((e for e in audit["events"] if e["rule_id"] == "GROUP_UNDO" and e["kind"] == "outcome"),
                          key=lambda e: e["seq"])
        check("reverse_durable_step_order", [e["detail"]["undoes"] for e in inverses]
              == list(reversed(result["completed_audit_sequences"])))
        self.evidence["instances"].append(dict(data, instance=result["instance"]))

    def partial(self, data, _pid):
        client = self.operator(data["parent"])
        args = request(data["parent"], "chop")
        scalars.approval(args, client.call(INSTANTIATE, args))
        result = client.call(INSTANTIATE, args)
        check("known_partial_after_six_steps", result.get("status") == "partial" and result.get("failed_step") == 7
              and len(result["completed_audit_sequences"]) == 6 and "instance" not in result,
              code=result.get("code"), error=result.get("error_code"))
        if result.get("status") == "partial":
            recovered = client.call(UNDO_TEMPLATE, {"group_audit_seq": result["group_audit_seq"]})
            check("partial_recovered", recovered.get("verified") is True and empty(client, data["parent"]))

    def benchmark(self, data, _pid):
        client = self.operator(data["parent"])
        agent = client.call("tdflow_whoami")["agent_id"]
        if mcp.admin("POST", "/api/settings", {"code_mode": True})["status"] != 200:
            raise RuntimeError("Code Mode could not be enabled in the disposable fixture")
        for family in FAMILIES:
            args = request(data["parent"], family)
            actions = list(ordinary_actions(args))
            lines = ["result = []"]
            for tool, body in actions:
                values = ", ".join(f"{key}={value!r}" for key, value in body.items())
                lines.append(f"result.append(tdflow.{tool.removeprefix('tdflow_')}({values}).get('audit_seq'))")
            script = {"scope": args["parent"], "code": "\n".join(lines)}

            def apply(sample):
                if method == "individual":
                    return [sample.call(tool, body)["audit_seq"] for tool, body in actions]
                tool, body = (topology.SCRIPT, script) if method == "code_mode" else (INSTANTIATE, args)
                scalars.approval(body, sample.call(tool, body))
                sample.approvals += 1
                result = sample.call(tool, body)
                return result["result"] if method == "code_mode" else [result["group_audit_seq"]]

            def undo(sample):
                if method == "template":
                    return sample.call(UNDO_TEMPLATE, {"group_audit_seq": sequences[0]}).get("verified") is True
                return all(sample.call("tdflow_undo", {"expected_audit_seq": seq}).get("verified") is True
                           for seq in reversed(sequences))

            trials = self.evidence["benchmarks"][family] = {method: [] for method in ("individual", "code_mode", "template")}
            for _ in range(3):
                for method, methods in trials.items():
                    sequences, build = efficiency.Sample(client, agent).run(apply, script=method == "code_mode")
                    check(f"benchmark_{family}_{method}_exact_graph", verify_graph(client, args))
                    recovered, recovery = efficiency.Sample(client, agent).run(undo)
                    check(f"benchmark_{family}_{method}_recovery", recovered and empty(client, args["parent"]))
                    methods.append({"build": build, "undo": recovery})

    def live_clients(self, data, _pid):
        if not self.live:
            return
        for label, family in (("claude", "top"), ("codex", "chop")):
            args = request(data["parent"], family)
            token = self.enroll(args["parent"], "builder", ["read", "create", "update", "delete"], f"Template {label}")
            folder = self.work / label
            folder.mkdir()
            payload = json.dumps(args)
            answer, first = clients.query_client(folder, label, token, f"Call {INSTANTIATE} once with exactly {payload}. "
                                                 "Stop for owner review. Return JSON with code and approval_id.", (INSTANTIATE,))
            scalars.approval(args, answer)
            prompt = (f"Repeat {INSTANTIATE} with exactly {payload}. Inspect the instance with {topology.GRAPH}. "
                      f"Then use {UNDO_TEMPLATE} with the group audit sequence. Return JSON with verified, nodes and restored "
                      "(boolean, integer, boolean). The owner has approved the template. Use only the requested tools.")
            answer, second = clients.query_client(folder, label, token, prompt, (INSTANTIATE, topology.GRAPH, UNDO_TEMPLATE))
            check("live_" + label, answer == {"verified": True, "nodes": 3, "restored": True}
                  and empty(self.operator(args["parent"]), args["parent"]), answer=answer)
            self.evidence["clients"][label] = {"result": answer, "before_review": first, "after_review": second}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tox", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--live-clients", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    tox = args.tox.resolve(strict=True)
    if any(gate.oslisteners.other_listeners(port, 0) for port in gate.base.PORTS):
        raise SystemExit("A TouchDesigner fixture port is in use.")
    work = Path(tempfile.mkdtemp(prefix="td-templates-", dir=Path(gate.ROOT) / ".tmp"))
    evaluation = Evaluation(work, args.live_clients)
    a = evaluation.launch(tox, "first", "template_a", smoke=args.smoke)
    runs = [a]
    if not args.smoke:
        b = evaluation.launch(tox, "second", "template_b", smoke=True)
        off = evaluation.launch(tox, "disabled", "template_off", enrolled=False)
        runs.extend((b, off))
        check("matching_default_outputs", set(a.get("outputs", {})) == set(FAMILIES) and a["outputs"] == b.get("outputs"))
        instances = evaluation.evidence["instances"]
        check("different_readable_parents", len({(row["instance"]["path"], row["native_id"]) for row in instances}) == 4
              and len({row["parent"] for row in instances}) == 2)
    check("all_planned_projects_produced_native_checks", all(run.get("tests") for run in runs))
    checks = [check for run in runs for check in run.get("tests", [])] + gate.H["tests"]
    errors = [err for run in runs for err in run.get("errors", [])]
    result = {"sha256": hashlib.sha256(tox.read_bytes()).hexdigest(), "version": a.get("component_version"),
              "td_build": a.get("td_build"), "checks": checks, "errors": errors, "evidence": evaluation.evidence}
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    failed = [entry for entry in checks if not entry["ok"]]
    print(json.dumps({"checks": len(checks), "failed": failed, "errors": errors}))
    return 0 if not failed and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
