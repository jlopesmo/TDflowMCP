"""Evaluate reviewed topology on Windows with disposable TouchDesigner projects."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_td_agent_efficiency as efficiency
import run_td_gate_tests as gate
import run_td_grouped_mutation as scalars
import run_td_mcp_tests as mcp
import run_td_network_intelligence as clients

from tdflowmcp.topology import compile_plan

BUILD, UNDO = "tdflow_build_topology", "tdflow_undo_topology"
GET, GRAPH, SCRIPT = "tdflow_get_operator", "tdflow_describe_network", "tdflow_execute_script"
PARENT = "/project1/fx"
EVIDENCE = {}


def check(name, condition, **detail):
    gate.T("topology." + name, condition, **detail)


def plan(nodes, edges=()):
    return {"parent": PARENT, "nodes": [dict(name=name, type=kind, **fields) for name, kind, fields in nodes],
            "wires": [dict(src=src, dst=dst, src_index=0, dst_index=di) for src, dst, di in edges]}


TOP = plan([("plate", "constantTOP", {"values": {"colorr": .25}}),
            ("grade", "levelTOP", {"values": {"opacity": .375}}), ("display", "nullTOP", {})],
           [("plate", "grade", 0), ("grade", "display", 0)])


def verify_graph(client, args):
    graph = client.call(GRAPH, {"path": args["parent"]})
    paths = {args["parent"] + "/" + node["name"]: node for node in args["nodes"]}
    if not mcp.ok(graph) or {row["path"]: row["type"] for row in graph["operators"]} != {
            path: node["type"] for path, node in paths.items()}:
        return False
    ports = dict.fromkeys(paths, ())
    for wire in args.get("wires", ()):
        dst = args["parent"] + "/" + wire["dst"]
        ports[dst] = (*ports[dst], (wire["dst_index"], args["parent"] + "/" + wire["src"], wire["src_index"]))
    for path, node in paths.items():
        if node["type"].endswith(("TOP", "CHOP", "SOP")):
            inspected = client.call(GET, {"path": path, "connectors": True})
            inputs = inspected["connectors"]["inputs"]
            actual = [(row["index"], peer["path"], peer["index"]) for row in inputs["rows"] for peer in row["peers"]]
            if inputs["truncated"] or not all(row["complete"] for row in inputs["rows"]) or sorted(actual) != sorted(ports[path]):
                return False
        values = node.get("values", {})
        if values:
            read = client.call("tdflow_get_parameters", {"path": path, "names": sorted(values)})
            if {row["name"]: (row["mode"], row["value"]) for row in read["parameters"]} != {
                    key: ("CONSTANT", value) for key, value in values.items()}:
                return False
    return True


def empty(client):
    result = client.call(GRAPH, {"path": PARENT})
    return mcp.ok(result) and result.get("operators") == [] and result.get("edges") == []


def approval(args, response):
    return scalars.approval(args, response)


def operator():
    return mcp.MCP(mcp.TOKENS["E"])


def reviewed_case(client, label, args):
    sample = efficiency.Sample(client, client.call("tdflow_whoami")["agent_id"])
    row = approval(args, client.call(BUILD, args))
    preview = row["review"]
    check(label + "_ordered_preview", preview["parent"] == PARENT and preview["steps"] == compile_plan(args))
    result = client.call(BUILD, args)
    check(label + "_native_graph", result.get("verified") is True and verify_graph(client, args), code=result.get("code"),
          error_code=result.get("error_code"), message=result.get("message"))
    if result.get("status") != "ok":
        return
    undo = {"group_audit_seq": result["group_audit_seq"]}
    if label == "top":
        ordinary = client.call("tdflow_undo", {"expected_audit_seq": result["completed_audit_sequences"][-1]})
        check("ordinary_undo_refuses_group_child", ordinary.get("code") == "UNDO_CONFLICT" and verify_graph(client, args))
        scalar_undo = client.call("tdflow_undo_group", undo)
        check("scalar_undo_cannot_open_topology_receipt", not mcp.ok(scalar_undo) and verify_graph(client, args),
              code=scalar_undo.get("code"))
    inverse = client.call(UNDO, undo)
    check(label + "_native_recovery", inverse.get("verified") is True and empty(client), code=inverse.get("code"),
          error_code=inverse.get("error_code"), message=inverse.get("message"))
    report = sample.audit(after=sample.after, limit=150)
    events = sorted(report["events"], key=lambda event: event["seq"])
    children = [event for event in events if event["kind"] == "outcome" and event["outcome"] == "ok"
                and event["detail"].get("group_step")]
    inverses = [event["detail"].get("undoes") for event in events if event["kind"] == "outcome"
                and event["rule_id"] == "GROUP_UNDO"]
    check(label + "_audit_order", not report["more"] and len(children) == len(compile_plan(args))
          and [event["seq"] for event in children] == result["completed_audit_sequences"]
          and all(event["approval_id"] == row["id"] for event in children)
          and inverses == list(reversed(result["completed_audit_sequences"])))


def smoke(_data, _pid):
    client = operator()
    check("observer_refused", mcp.MCP(mcp.TOKENS["C"]).call(BUILD, TOP).get("code") == "DENIED")
    token = (mcp.base.jbody(mcp.admin("POST", "/setup/api/tokens", {
        "display_name": "Forward topology only", "role": "operator", "scope": PARENT + "/**",
        "actions": ["read", "create", "update"]})) or {})["token"]
    no_inverse = mcp.MCP(token).call(BUILD, TOP)
    check("inverse_rights_required", no_inverse.get("code") == "DENIED", code=no_inverse.get("code"))
    script = plan([("script", "scriptTOP", {})])
    check("script_ineligible", client.call(BUILD, script).get("code") == "GROUP_INELIGIBLE" and empty(client))
    bad_wire = dict(TOP, wires=[dict(TOP["wires"][0], dst_index=1)])
    check("exact_port_required", client.call(BUILD, bad_wire).get("code") == "GROUP_INELIGIBLE" and empty(client))
    reviewed_case(client, "top", TOP)


def families(_data, _pid):
    client = operator()
    at_limit = plan([("first", "constantTOP", {}), ("second", "constantTOP", {}), ("mix", "overTOP", {}),
                     ("color", "levelTOP", {}), ("display", "nullTOP", {}), ("merged", "overTOP", {})],
                    [("first", "mix", 0), ("second", "mix", 1), ("mix", "color", 0), ("color", "display", 0),
                     ("color", "merged", 0), ("display", "merged", 1)])
    over_limit = dict(at_limit, nodes=[dict(node, values={"opacity": .5}) if node["name"] == "color" else node
                                       for node in at_limit["nodes"]])
    check("plan_limit_refused_before_writing", client.call(BUILD, over_limit).get("code") == "GROUP_LIMIT" and empty(client))
    profiles = {
        "top_second_input": plan([("a", "constantTOP", {}), ("b", "constantTOP", {}), ("merged", "overTOP", {})],
                                 [("a", "merged", 0), ("b", "merged", 1)]),
        "chop": plan([("signal", "constantCHOP", {}), ("out", "nullCHOP", {})], [("signal", "out", 0)]),
        "sop": plan([("shape", "gridSOP", {}), ("out", "nullSOP", {})], [("shape", "out", 0)]),
        "dat_comp": plan([("data", "tableDAT", {}), ("empty", "baseCOMP", {})]),
        "at_plan_limit": at_limit,
    }
    for label, args in profiles.items():
        reviewed_case(client, label, args)
        if not empty(client):
            break


def partial(_data, _pid):
    client = operator()
    approval(TOP, client.call(BUILD, TOP))
    result = client.call(BUILD, TOP)
    check("known_partial", result.get("status") == "partial" and result.get("failed_step") == 6
          and len(result.get("completed_audit_sequences", ())) == 5 and verify_graph(client, dict(TOP, wires=[])),
          code=result.get("code"), error_code=result.get("error_code"))
    if result.get("status") == "partial":
        undo = client.call(UNDO, {"group_audit_seq": result["group_audit_seq"]})
        check("partial_recovered", undo.get("verified") is True and empty(client), code=undo.get("code"))


def ordinary_calls(args):
    for step in compile_plan(args):
        kind = step["kind"]
        if kind == "create":
            values = {key: step[key] for key in ("parent", "type", "x", "y")}
            yield "tdflow_create_operator", dict(values, name=step["path"].rsplit("/", 1)[1])
        elif kind == "configure":
            yield "tdflow_set_parameters", {key: step[key] for key in ("path", "values")}
        else:
            yield "tdflow_connect", {key: step[key] for key in ("src", "dst", "src_index", "dst_index")}


def benchmark(_data, _pid):
    client = operator()
    agent = client.call("tdflow_whoami")["agent_id"]
    if mcp.admin("POST", "/api/settings", {"code_mode": True})["status"] != 200:
        raise RuntimeError("Code Mode could not be enabled in the disposable fixture")
    actions = list(ordinary_calls(TOP))
    lines = ["result = []"]
    for tool, args in actions:
        call = ", ".join(f"{key}={value!r}" for key, value in args.items())
        lines.append(f"result.append(tdflow.{tool.removeprefix('tdflow_')}({call}).get('audit_seq'))")
    script = {"scope": PARENT, "code": "\n".join(lines)}

    def execute(sample, mode):
        if mode == "individual":
            return [sample.call(tool, args)["audit_seq"] for tool, args in actions]
        tool, args = (SCRIPT, script) if mode == "code_mode" else (BUILD, TOP)
        approval(args, sample.call(tool, args))
        sample.approvals += 1
        written = sample.call(tool, args)
        return written["result"] if mode == "code_mode" else [written["group_audit_seq"]]

    def recover(sample, mode, ids):
        if mode == "grouped":
            return sample.call(UNDO, {"group_audit_seq": ids[0]}).get("verified") is True
        return all(sample.call("tdflow_undo", {"expected_audit_seq": seq}).get("verified") is True for seq in reversed(ids))

    modes = ("individual", "code_mode", "grouped")
    EVIDENCE["trials"] = {mode: [] for mode in modes}
    for _ in range(3):
        for mode in modes:
            ids, build = efficiency.Sample(client, agent).run(lambda sample: execute(sample, mode), script=mode == "code_mode")
            check("benchmark_graph_" + mode, verify_graph(client, TOP))
            ok, undo = efficiency.Sample(client, agent).run(lambda sample: recover(sample, mode, ids))
            check("benchmark_recovery_" + mode, ok and empty(client))
            EVIDENCE["trials"][mode].append({"build": build, "undo": undo})


def live(work):
    EVIDENCE["clients"] = {}
    for label in ("claude", "codex"):
        response = mcp.admin("POST", "/setup/api/tokens", {"display_name": f"Topology {label}", "role": "operator",
                             "scope": PARENT + "/**", "actions": ["read", "create", "update", "delete"]})
        token = (mcp.base.jbody(response) or {}).get("token")
        if response["status"] != 200 or not token:
            raise RuntimeError("Could not enroll a scoped disposable client")
        folder = work / label
        folder.mkdir()
        request = json.dumps(TOP)
        answer, first = clients.query_client(folder, label, token, f"Call {BUILD} once with exactly {request}. "
                                            "Stop for owner review. Return JSON with code and approval_id.", (BUILD,))
        approval(TOP, answer)
        answer, second = clients.query_client(folder, label, token, f"The owner approved {request}. Repeat it with {BUILD}. "
                                             f"Use {GRAPH} on {PARENT} to count nodes and edges. Then use {UNDO} with the "
                                             f"group audit sequence, and {GRAPH} again to count remaining nodes. Return JSON "
                                             'with exactly {"nodes": integer, "edges": integer, "remaining": integer}.',
                                             (BUILD, GRAPH, UNDO))
        check("live_" + label, first["client_ok"] and first["calls"] == 1 and second["client_ok"]
              and [item["tool"] for item in second["tools"]] == [BUILD, GRAPH, UNDO, GRAPH]
              and answer == {"nodes": 3, "edges": 2, "remaining": 0} and empty(mcp.MCP(token)))
        EVIDENCE["clients"][label] = {"request": first, "apply_verify_recover": second}


def launch(tox, work, handlers, request_env=None, expect_kill=False, project=None):
    work.mkdir()
    run = work / "run"
    run.mkdir()
    if project is None:
        project = work / "project"
        project.mkdir()
    runner = Path(__file__).with_name("td_runner_topology.py")
    shutil.copyfile(runner, run / runner.name)
    env = {"TDFLOW_TOPOLOGY_EVALUATION": PARENT, "TDFLOW_PRIVATE_ROOT": str(work / "private")}
    return gate.launch("topology", str(tox), str(run), str(project), dict(env, **(request_env or {})), handlers,
                       expect_kill=expect_kill, deadline_s=1300 if not request_env else 100)


def crash(tox, work, handlers):
    barrier = work / "topology-before-child-outcome"
    credentials = {}
    private = str(work / "crash-private")

    def interrupt(_data, pid):
        client = operator()
        approval(TOP, client.call(BUILD, TOP))
        credentials["token"] = mcp.TOKENS["E"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(client.call, BUILD, TOP)
            deadline = time.monotonic() + 12
            while not barrier.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            check("crash_before_child_outcome", barrier.exists())
            if barrier.exists():
                killed = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
                if not killed.returncode:
                    gate.STATE["killed_pid"] = pid

    def restart(_data, _pid):
        client = mcp.MCP(credentials["token"])
        check("restart_refuses_unmatched_intent", client.call(BUILD, TOP).get("code") == "GROUP_OUTCOME_UNKNOWN"
              and client.call(UNDO, {"group_audit_seq": 1}).get("code") == "GROUP_OUTCOME_UNKNOWN" and empty(client))

    mcp.STATE["cookies"], mcp.STATE["csrf"] = {}, None
    launch(tox, work / "before-crash", dict(handlers, topology_crash=interrupt),
           {"TDFLOW_TOPOLOGY_CRASH": "prepare", "TDFLOW_TOPOLOGY_BARRIER": str(barrier), "TDFLOW_PRIVATE_ROOT": private}, True)
    return launch(tox, work / "after-crash", {"topology_restart": restart},
                  {"TDFLOW_TOPOLOGY_CRASH": "restart", "TDFLOW_PRIVATE_ROOT": private},
                  project=work / "before-crash" / "project")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tox", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--live-clients", action="store_true")
    parser.add_argument("--crash", action="store_true")
    args = parser.parse_args()
    tox = args.tox.resolve(strict=True)
    if any(gate.oslisteners.other_listeners(port, 0) for port in gate.base.PORTS):
        raise SystemExit("A TouchDesigner fixture port is in use.")
    work = Path(tempfile.mkdtemp(prefix="td-topology-", dir=Path(gate.ROOT) / ".tmp"))
    handlers = {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved}
    result = launch(tox, work / "evaluation", {
        **handlers, "topology_smoke": smoke, "topology_families": families, "topology_partial": partial,
        "topology_parent_drift": lambda *_: check("parent_comment_drift_refused", operator().call(BUILD, TOP).get("code")
                                                 == "GROUP_INELIGIBLE" and empty(operator())),
        "topology_benchmark": benchmark, "topology_live": lambda *_: live(work) if args.live_clients else None,
    }, {"TDFLOW_TOPOLOGY_SMOKE": "1"} if args.smoke else None)
    restarted = crash(tox, work, handlers) if args.crash else {}
    checks = result.get("tests", []) + restarted.get("tests", []) + gate.H["tests"]
    errors = result.get("errors", []) + restarted.get("errors", [])
    report = {"sha256": hashlib.sha256(tox.read_bytes()).hexdigest(), "version": result.get("component_version"),
              "td_build": result.get("td_build"), "checks": checks, "errors": errors, "evidence": EVIDENCE}
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    failures = [entry for entry in checks if not entry["ok"]]
    print(json.dumps({"checks": len(checks), "failed": failures, "errors": errors}))
    return 0 if result.get("tests") and not failures and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
