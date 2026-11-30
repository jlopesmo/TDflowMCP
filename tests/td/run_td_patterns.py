"""Packaged procedural pattern acceptance and matched construction benchmarks."""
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
import run_td_topology as topology
from run_td_agent_efficiency import Sample
from run_td_templates import Evaluation, empty, ordinary_actions
from td_runner_patterns import FIXTURES, benchmark_cases

from tdflowmcp.grouped_mutation import INSTANTIATE, UNDO_TEMPLATE
from tdflowmcp.patterns import pattern_recipe
from tdflowmcp.templates import compile_template


def check(name, condition, **detail):
    gate.T("patterns." + name, condition, **detail)


def verify_graph(client, args):
    steps, view = compile_template(args)
    path = view["instance_path"]
    recipe = pattern_recipe(args)
    graph = {"parent": path, "nodes": recipe["nodes"], "wires": [
        dict(src=src, src_index=si, dst=dst, dst_index=di) for src, si, dst, di in recipe["wires"]]}
    if not topology.verify_graph(client, graph):
        return False
    positions = {step["path"]: [step["x"], step["y"]] for step in steps if step["kind"] == "create" and step["parent"] == path}
    preview = client.call("tdflow_preview_layout", {"path": path, "direction": view["direction"]})
    return (preview.get("displacement") == 0 and preview.get("before") == view["layout"]
            and {row["path"]: row["before"] for row in preview["nodes"]} == positions)


class PatternEvaluation(Evaluation):
    def launch(self, tox, folder, *, enrolled=True, smoke=False, overlap=False):
        self.token = None
        self.applied.clear()
        work = self.work / folder
        run, project = work / "run", work / "project"
        run.mkdir(parents=True)
        project.mkdir()
        shutil.copyfile(Path(__file__).with_name("td_runner_patterns.py"), run / "td_runner_patterns.py")
        env = {"TDFLOW_PRIVATE_ROOT": str(work / "private"),
               "TDFLOW_TEMPLATE_EVALUATION": "", "TDFLOW_TOPOLOGY_EVALUATION": "", "TDFLOW_LAYOUT_EVALUATION": "",
               "TDFLOW_GROUP_EVALUATION": "",
               "TDFLOW_PATTERN_EVALUATION": "/project1/patterns" if enrolled else "",
               "TDFLOW_PATTERN_FIXTURE_SMOKE": "1" if smoke else ""}
        if overlap:
            env["TDFLOW_LAYOUT_EVALUATION"] = env["TDFLOW_PATTERN_EVALUATION"]
        handlers = {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved,
                    "patterns_hidden": self.hidden_tools, "patterns_boundaries": self.boundaries,
                    "patterns_partial": self.partial_pattern, "patterns_live": self.live_patterns,
                    "patterns_sibling_drift": self.sibling_drift}
        for case in FIXTURES:
            handlers["patterns_build_" + case] = self.apply_pattern
            handlers["patterns_undo_" + case] = self.undo_pattern
        for key, *_ in benchmark_cases():
            handlers["patterns_bench_build_" + key] = partial(self.bench_build, key)
            handlers["patterns_bench_undo_" + key] = partial(self.bench_undo, key)
        return gate.launch("patterns", str(tox), str(run), str(project), env, handlers, deadline_s=1200)

    def hidden_tools(self, data, _pid):
        actor = self.operator(data["parent"])
        status, response, _ = actor.rpc("tools/list")
        active = {row["name"] for row in response.get("result", {}).get("tools", [])}
        result = actor.call(INSTANTIATE, dict(FIXTURES["top_fixed"], parent=data["parent"], name="instance"))
        check("no_optin_hides_write_and_undo", status == 200 and bool(active)
              and not {INSTANTIATE, UNDO_TEMPLATE} & active and result.get("_error", {}).get("code") == -32602)

    def boundaries(self, data, _pid):
        parent = data["parent"]
        actor = self.operator(parent)
        args = dict(FIXTURES["top_fixed"], parent=parent, name="instance")
        observer = mcp.MCP(self.enroll(parent, "observer", ["read"], "Pattern observer"))
        builder = mcp.MCP(self.enroll(parent, "builder", ["read", "create", "update"], "Pattern forward only"))
        check("observer_cannot_construct", observer.call(INSTANTIATE, args).get("code") == "DENIED")
        check("requires_inverse_delete_grant", builder.call(INSTANTIATE, args).get("code") == "DENIED")
        check("legacy_recipe_requires_original_enrollment", actor.call(INSTANTIATE, dict(args, recipe="top_color_treatment"))
              .get("code") == "GROUP_INELIGIBLE")
        check("config_for_wrong_family_refused", actor.call(INSTANTIATE, dict(args, version=2, parameters={"stages": 2}))
              .get("code") == "INVALID_ARGS")

    def apply_pattern(self, data, _pid):
        args, case = data["args"], data["case"]
        actor = self.operator(data["parent"])
        steps, expected = compile_template(args)
        review = scalars.approval(args, actor.call(INSTANTIATE, args))["review"]
        check("exact_review_" + case, review["steps"] == steps and all(review[key] == value for key, value in expected.items())
              and empty(actor, data["parent"]))
        result = actor.call(INSTANTIATE, args)
        self.applied[case] = result
        check("verified_" + case, result.get("verified") is True and len(result["completed_audit_sequences"]) == len(steps)
              and result["instance"]["outputs"] == expected["outputs"] and verify_graph(actor, args), result=result)

    def undo_pattern(self, data, _pid):
        result = self.applied[data["case"]]
        actor = self.operator(data["parent"])
        undo = actor.call(UNDO_TEMPLATE, {"group_audit_seq": result["group_audit_seq"]})
        check("verified_restore_" + data["case"], undo.get("verified") is True and empty(actor, data["parent"]), undo=undo)

    def sibling_drift(self, data, _pid):
        seq = self.applied[data["case"]]["group_audit_seq"]
        result = self.operator(data["parent"]).call(UNDO_TEMPLATE, {"group_audit_seq": seq})
        check("changed_y_component_refuses_undo", result.get("code") == "UNDO_CONFLICT")

    def partial_pattern(self, data, _pid):
        args = dict(FIXTURES["top_branches"], parent=data["parent"], name="instance")
        actor = self.operator(data["parent"])
        scalars.approval(args, actor.call(INSTANTIATE, args))
        result = actor.call(INSTANTIATE, args)
        check("known_prefix_before_recombine", result.get("status") == "partial" and result.get("error_code") == "FIXTURE_STOP"
              and len(result.get("completed_audit_sequences", ())) == 15, result=result)
        if result.get("status") == "partial":
            undo = actor.call(UNDO_TEMPLATE, {"group_audit_seq": result["group_audit_seq"]})
            check("verified_partial_recovery", undo.get("verified") is True and empty(actor, data["parent"]), undo=undo)

    def bench_build(self, key, data, _pid):
        args, method = data["args"], data["method"]
        actor = self.operator(data["parent"])
        aid = actor.call("tdflow_whoami")["agent_id"]
        actions = list(ordinary_actions(args))
        if method == "code_mode":
            reply = mcp.admin("POST", "/api/settings", {"code_mode": True})
            if reply["status"] != 200:
                raise RuntimeError("Code Mode could not be enabled in the disposable fixture")

        def build(sample):
            if method == "individual":
                return [sample.call(tool, body)["audit_seq"] for tool, body in actions]
            tool, body = INSTANTIATE, args
            if method == "code_mode":
                lines = ["result = []"]
                for name, arguments in actions:
                    fields = ", ".join(f"{k}={v!r}" for k, v in arguments.items())
                    lines.append(f"result.append(tdflow.{name.removeprefix('tdflow_')}({fields}).get('audit_seq'))")
                tool, body = topology.SCRIPT, {"scope": data["parent"], "code": "\n".join(lines)}
            scalars.approval(body, sample.call(tool, body))
            sample.approvals += 1
            result = sample.call(tool, body)
            if method == "code_mode":
                if not mcp.ok(result) or result.get("calls") != len(actions):
                    raise RuntimeError("Approved Code Mode construction did not complete")
                return result["result"]
            if result.get("verified") is not True:
                raise RuntimeError("The reviewed benchmark plan did not verify")
            return [result["group_audit_seq"]]

        ids, stats = Sample(actor, aid).run(build, script=method == "code_mode",
                                          duration_tool=INSTANTIATE if method.endswith("template") or method == "configurable" else None)
        self.applied[key] = (method, ids)
        self.evidence["benchmarks"][key] = {"build": stats}
        check("bench_" + key + "_graph", verify_graph(actor, args))

    def bench_undo(self, key, data, _pid):
        method, ids = self.applied[key]
        actor = self.operator(data["parent"])
        aid = actor.call("tdflow_whoami")["agent_id"]

        def undo(sample):
            if method in ("fixed_template", "configurable"):
                return sample.call(UNDO_TEMPLATE, {"group_audit_seq": ids[0]}).get("verified") is True
            return all(sample.call("tdflow_undo", {"expected_audit_seq": seq}).get("verified") is True for seq in reversed(ids))

        restored, stats = Sample(actor, aid).run(undo)
        self.evidence["benchmarks"][key]["undo"] = stats
        check("bench_" + key + "_verified_restore", restored and empty(actor, data["parent"]))

    def live_patterns(self, data, _pid):
        if not self.live:
            return
        for label, case, count in (("claude", "top_branches", 7), ("codex", "sop_repeats", 6)):
            args = dict(FIXTURES[case], parent=data["parent"], name="instance")
            token = self.enroll(data["parent"], "builder", ["read", "create", "update", "delete"], "Pattern " + label)
            folder = self.work / label
            folder.mkdir()
            prompt = (f"Call {INSTANTIATE} once with exactly {json.dumps(args)} and stop for owner review. "
                      "Return JSON containing code and approval_id.")
            answer, first = clients.query_client(folder, label, token, prompt, (INSTANTIATE,))
            scalars.approval(args, answer)
            prompt = (f"Owner approved the pattern. Repeat {INSTANTIATE} with {json.dumps(args)}. Inspect its instance "
                      f"with {topology.GRAPH} and call tdflow_preview_layout at the instance with the same direction "
                      "(horizontal if unspecified) to verify zero displacement. "
                      f"Restore with {UNDO_TEMPLATE} using the exact group_audit_seq. Return JSON containing verified, "
                      "nodes, stable and restored using the tool results.")
            tools = (INSTANTIATE, topology.GRAPH, "tdflow_preview_layout", UNDO_TEMPLATE)
            answer, second = clients.query_client(folder, label, token, prompt, tools)
            check("live_" + label, answer == {"verified": True, "nodes": count, "stable": True, "restored": True}
                  and first["client_ok"] and second["client_ok"] and empty(self.operator(data["parent"]), data["parent"]), answer=answer)
            self.evidence["clients"][label] = {"result": answer, "before_review": first, "after_review": second}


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
    work = Path(tempfile.mkdtemp(prefix="td-patterns-", dir=Path(gate.ROOT) / ".tmp"))
    evaluation = PatternEvaluation(work, args.live_clients)
    disabled = evaluation.launch(tox, "disabled", enrolled=False)
    overlap = evaluation.launch(tox, "overlap", overlap=True)
    enabled = evaluation.launch(tox, "enabled", smoke=args.smoke)
    check("all_projects_report_native_checks", all(run.get("tests") for run in (disabled, overlap, enabled)))
    timings = enabled.get("benchmarks", {})
    if not args.smoke:
        check("all_benchmark_timings_recorded", set(timings) == {key for key, *_ in benchmark_cases()})
    for key, native in timings.items():
        evaluation.evidence["benchmarks"].setdefault(key, {}).update(native)
    checks = [row for run in (disabled, overlap, enabled) for row in run.get("tests", [])] + gate.H["tests"]
    errors = [error for run in (disabled, overlap, enabled) for error in run.get("errors", [])]
    result = {"sha256": hashlib.sha256(tox.read_bytes()).hexdigest(), "version": enabled.get("component_version"),
              "td_build": enabled.get("td_build"), "checks": checks, "errors": errors,
              "native_outputs": enabled.get("outputs", {}), "evidence": evaluation.evidence}
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    failed = [row for row in checks if not row["ok"]]
    print(json.dumps({"checks": len(checks), "failed": failed, "errors": errors}))
    return int(bool(failed or errors))


if __name__ == "__main__":
    raise SystemExit(main())
