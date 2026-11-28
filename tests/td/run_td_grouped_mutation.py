"""Verify and benchmark reviewed scalar groups in disposable native TouchDesigner projects."""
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
import run_td_mcp_tests as mcp
import run_td_network_intelligence as clients

WRITE, UNDO = "tdflow_set_parameter_group", "tdflow_undo_group"
SET, SCRIPT, SINGLE_UNDO = "tdflow_set_parameters", "tdflow_execute_script", "tdflow_undo"
READ = "tdflow_get_parameters"
GROUP_READ = "tdflow_read_group"
EVIDENCE = {}


def step(path, name="colorr", value=.25):
    return dict(path=path, name=name, value=value)


def check(name, ok, **detail):
    gate.T("grouped." + name, bool(ok), **detail)


def values(client, steps):
    return [client.call(READ, {"path": s["path"], "names": [s["name"]]})["parameters"][0]["value"] for s in steps]


def approval(args, response):
    if response.get("code") != "APPROVAL_REQUIRED":
        raise ValueError(f"The exact plan did not request review: {response.get('code')}")
    rows = (mcp.base.jbody(mcp.admin("GET", "/api/approvals")) or {}).get("approvals", [])
    row = next(row for row in rows if row["id"] == response["approval_id"])
    if json.loads(row["args"]) != args:
        raise ValueError("The review did not match the disposable plan.")
    if mcp.approve_request(row["id"])["status"] != 200:
        raise ValueError("The disposable owner could not approve the exact preview.")
    return row


def group(client, steps):
    args = {"steps": steps}
    row = approval(args, client.call(WRITE, args))
    return row, client.call(WRITE, args)


def smoke(data):
    builder = mcp.MCP(mcp.TOKENS["A"])
    observer = mcp.MCP(mcp.TOKENS["C"])
    check("constant_top_style", data["closestyle"] == "RGBA", style=data["closestyle"],
          process_roots=data["root_operators"])
    for key in ("unmarked", "linked"):
        r = builder.call(WRITE, {"steps": [step(data[key])]})
        check("ineligible_" + key, r.get("code") == "GROUP_INELIGIBLE", code=r.get("code"), message=r.get("message"))
    target = step(data["colors"][0])
    denied = observer.call(WRITE, {"steps": [target]})
    check("observer_refused", denied.get("code") == "DENIED", code=denied.get("code"))
    lease = mcp.MCP(mcp.TOKENS["B"])
    lease_result = lease.call("tdflow_lease_scope", {"scope": data["colors"][0]})
    leased_group = builder.call(WRITE, {"steps": [target]})
    check("lease_blocks_group", mcp.ok(lease_result) and leased_group.get("code") == "LEASED",
          lease=lease_result.get("code"), group=leased_group.get("code"))
    lease.call("tdflow_lease_scope", {"scope": data["colors"][0], "release": True})
    args = {"steps": [target]}
    row = approval(args, builder.call(WRITE, args))
    check("ordered_owner_preview", row["review"]["steps"][0]["before"]["value"] == 1
          and row["review"]["steps"][0]["after"]["value"] == .25)
    perturb = builder.call(SET, {"path": target["path"], "values": {"colorr": .5}})
    stale = builder.call(WRITE, args)
    check("stale_approval_refused", mcp.ok(perturb) and stale.get("code") == "APPROVAL_TARGETS_CHANGED",
          code=stale.get("code"))
    check("stale_change_preserved", values(builder, [target]) == [.5])
    check("ordinary_recovery_after_stale", mcp.ok(builder.call(SINGLE_UNDO, {"expected_audit_seq": perturb["audit_seq"]})))

    exact = [step(data["colors"][0], "alpha", .3), step(data["colors"][1], "colorg", .1)]
    original = values(builder, exact)
    _, applied = group(builder, exact)
    check("nonbinary_fraction_values", applied.get("status") == "ok" and values(builder, exact) == [.3, .1], result=applied)
    if applied.get("status") != "ok":
        raise RuntimeError("The first native group did not complete.")
    sequence = applied["group_audit_seq"]
    foreign = mcp.MCP(mcp.TOKENS["B"]).call(UNDO, {"group_audit_seq": sequence})
    check("foreign_group_recovery_refused", foreign.get("code") == "UNDO_CONFLICT")
    outside = builder.call(SET, {"path": data["colors"][2], "values": {"colorb": .5}})
    blocked = builder.call(UNDO, {"group_audit_seq": sequence})
    check("interleaved_native_edit_blocks_recovery", blocked.get("code") == "UNDO_CONFLICT"
          and values(builder, exact) == [.3, .1])
    check("interleave_cleared", mcp.ok(builder.call(SINGLE_UNDO, {"expected_audit_seq": outside["audit_seq"]})))
    restored = builder.call(UNDO, {"group_audit_seq": sequence})
    check("native_group_restores_all", restored.get("status") == "ok" and values(builder, exact) == original,
          result=restored)
    check("group_cannot_undo_twice", builder.call(UNDO, {"group_audit_seq": sequence}).get("code") == "UNDO_CONFLICT")


def reject_ambient(data, label):
    client = mcp.MCP(mcp.TOKENS["A"])
    target = step(data["colors"][0])
    result = client.call(WRITE, {"steps": [target]})
    check("ambient_" + label + "_refused", result.get("code") == "GROUP_ENVIRONMENT"
          and values(client, [target]) == [1], code=result.get("code"))


def edit(sample, mode, root, steps):
    if mode == "grouped":
        args = {"steps": steps}
        approval(args, sample.call(WRITE, args))
        sample.approvals += 1
        applied = sample.call(WRITE, args)
        if applied.get("status") != "ok":
            raise RuntimeError("Native benchmark group failed: " + str(applied.get("error_code") or applied.get("code")))
        return applied["group_audit_seq"]
    by_path = {}
    for item in steps:
        by_path.setdefault(item["path"], {})[item["name"]] = item["value"]
    if mode in ("code", "code_per_operator"):
        operations = list(by_path.items()) if mode == "code_per_operator" else [
            (item["path"], {item["name"]: item["value"]}) for item in steps]
        lines = ["result = []"]
        for path, params in operations:
            lines.append(f"r = tdflow.set_parameters(path={path!r}, values={params!r})")
            lines.append("result.append(r['audit_seq'])")
        args = {"scope": root, "code": "\n".join(lines)}
        approval(args, sample.call(SCRIPT, args))
        sample.approvals += 1
        applied = sample.call(SCRIPT, args)
        if not mcp.ok(applied) or applied.get("calls") != len(operations):
            raise RuntimeError("Native Code Mode scalar edits failed.")
        return applied["result"]
    if mode == "per_operator":
        return [sample.call(SET, {"path": path, "values": params})["audit_seq"] for path, params in by_path.items()]
    return [sample.call(SET, {"path": item["path"], "values": {item["name"]: item["value"]}})["audit_seq"]
            for item in steps]


def recover(sample, mode, receipt):
    if mode == "grouped":
        return sample.call(UNDO, {"group_audit_seq": receipt}).get("status") == "ok"
    return all(sample.call(SINGLE_UNDO, {"expected_audit_seq": seq}).get("verified") is True
               for seq in reversed(receipt))


def benchmark(data, candidate):
    agent = mcp.MCP(mcp.TOKENS["E"])
    agent_id = agent.call("tdflow_whoami")["agent_id"]
    if mcp.admin("POST", "/api/settings", {"code_mode": True})["status"] != 200:
        raise RuntimeError("Could not enable the existing Code Mode in this fixture.")
    operations = [step(path, name, value) for path in data["colors"]
                  for name, value in zip(("colorr", "colorg", "colorb", "alpha"), (.125, .25, .375, .5))]
    initial = values(agent, operations)
    modes = ("individual", "per_operator", "code", "code_per_operator")
    if candidate:
        modes += ("grouped",)
    EVIDENCE["trials"] = {}
    for count in (4, 8, 12):
        steps = operations[:count]
        report = EVIDENCE["trials"][str(count)] = {mode: [] for mode in modes}
        for trial in range(3):
            offset = trial % len(modes)
            for mode in modes[offset:] + modes[:offset]:
                receipt, apply = efficiency.Sample(agent, agent_id).run(
                    lambda sample: edit(sample, mode, data["root"], steps),
                    duration_tool={"code": SCRIPT, "code_per_operator": SCRIPT, "grouped": WRITE}.get(mode))
                exact = values(agent, steps) == [item["value"] for item in steps]
                restored, undo = efficiency.Sample(agent, agent_id).run(
                    lambda sample: recover(sample, mode, receipt), duration_tool=UNDO if mode == "grouped" else None)
                check(f"benchmark_{count}_{mode}_{trial}", exact and restored and values(agent, steps) == initial[:count])
                report[mode].append({"write": apply, "undo": undo})


def partial(data):
    client = mcp.MCP(mcp.TOKENS["A"])
    steps = [step(data["colors"][0], value=.375), *(step(path) for path in data["colors"][1:])]
    _, result = group(client, steps)
    check("partial_prefix_exact", result.get("status") == "partial" and result.get("failed_step") == 2
          and result.get("remaining") == 1 and len(result.get("completed_audit_sequences", [])) == 1
          and values(client, steps) == [.375, 1, 1], result=result)
    undone = client.call(UNDO, {"group_audit_seq": result["group_audit_seq"]})
    check("partial_prefix_recovered", undone.get("status") == "ok" and values(client, steps) == [1, 1, 1], result=undone)


def live(data, work):
    path = data["colors"][0]
    steps = [step(path, "colorr", .25), step(path, "colorg", .5)]
    args = {"steps": steps}
    EVIDENCE["clients"] = {}
    for label in ("claude", "codex"):
        response = mcp.admin("POST", "/setup/api/tokens", {
            "display_name": f"Disposable group {label}", "role": "builder", "scope": path, "actions": ["read", "update"]})
        token = (mcp.base.jbody(response) or {}).get("token")
        if response["status"] != 200 or not token:
            raise RuntimeError("The scoped disposable token could not be created.")
        client = mcp.MCP(token)
        agent = client.call("tdflow_whoami")["agent_id"]
        folder = work / label
        folder.mkdir()
        request = json.dumps(args)
        answer, first = clients.query_client(
            folder, label, token, f"Use tdflow_set_parameter_group once with exactly {request}. "
            "This is an isolated TouchDesigner evaluation. Return a JSON object with code and approval_id from the "
            "tool. Stop at pending approval. Do not call any other tool.", (WRITE,))
        approval(args, answer)
        audit = efficiency.Sample(client, agent)
        answer, second = clients.query_client(
            folder, label, token, f"The exact disposable group {request} is now reviewed. "
            "Repeat it with tdflow_set_parameter_group. Then use tdflow_read_group to verify both color values. "
            "Then use tdflow_undo_group with the group's audit sequence and use tdflow_read_group to confirm both "
            "original values again. Return one JSON object with this exact shape: "
            '{"applied": [number, number], "restored": [number, number], "group_audit_seq": integer}. '
            "Use arrays in colorr then colorg order, with values from your reads. Use only these tools.",
            (WRITE, GROUP_READ, UNDO))
        report = audit.audit(after=audit.after, limit=100)["events"]
        outcomes = [row for row in report if row["kind"] == "outcome" and row["tool"] in (WRITE, UNDO, GROUP_READ)]
        EVIDENCE["clients"][label] = {"request": first, "execution_and_recovery": second,
                                      "mcp_duration_ms": sum(row["duration_ms"] for row in outcomes),
                                      "group_outcomes": [[row["tool"], row["outcome"]] for row in outcomes]}
        assertions = {"review_request": first["client_ok"] and first["calls"] == 1,
                      "tool_order": second["client_ok"] and [call["tool"] for call in second["tools"]]
                      == [WRITE, GROUP_READ, UNDO, GROUP_READ],
                      "reported_values": answer.get("applied") == [.25, .5] and answer.get("restored") == [1, 1],
                      "native_restored": values(client, steps) == [1, 1],
                      "durable_audit": len(outcomes) == 4 and all(row["outcome"] == "ok" for row in outcomes)}
        check("live_" + label, all(assertions.values()), **assertions)


def crash_check(tox, work, enrolled):
    project, run, restart = (work / name for name in ("crash-project", "crash-run", "crash-restart"))
    for folder in (project, run, restart):
        folder.mkdir()
    runner = Path(__file__).with_name("td_runner_grouped_mutation.py")
    for folder in (run, restart):
        shutil.copyfile(runner, folder / runner.name)
    barrier = work / "group-child-before-outcome"
    env = {"TDFLOW_GROUP_EVALUATION": enrolled, "TDFLOW_PRIVATE_ROOT": str(work / "crash-private"),
           "TDFLOW_GROUP_BARRIER": str(barrier)}
    check_input = {}

    def interrupt(data, pid):
        client = mcp.MCP(mcp.TOKENS["A"])
        args = {"steps": [step(path) for path in data["colors"][:2]]}
        approval(args, client.call(WRITE, args))
        check_input.update(token=mcp.TOKENS["A"], args=args)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(client.call, WRITE, args)
            deadline = time.monotonic() + 9
            while not barrier.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            reached = barrier.exists()
            check("crash_reached_native_before_durable_outcome", reached)
            if reached:
                r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
                if not r.returncode:
                    gate.STATE["killed_pid"] = pid

    def after_restart(data, _pid):
        client = mcp.MCP(check_input["token"])
        args = check_input["args"]
        result = client.call(WRITE, args)
        check("restart_holds_unmatched_write", result.get("code") == "GROUP_OUTCOME_UNKNOWN"
              and values(client, args["steps"]) == [1, 1])
        check("restart_blocks_recovery_without_evidence",
              client.call(UNDO, {"group_audit_seq": 1}).get("code") == "GROUP_OUTCOME_UNKNOWN")

    mcp.STATE["cookies"], mcp.STATE["csrf"] = {}, None
    gate.launch("grouped_mutation", str(tox), str(run), str(project), dict(env, TDFLOW_GROUP_CRASH="prepare"),
                {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved, "grouped_crash": interrupt},
                expect_kill=True, deadline_s=90)
    return gate.launch("grouped_mutation", str(tox), str(restart), str(project), dict(env, TDFLOW_GROUP_CRASH="restart"),
                       {"grouped_restart": after_restart}, deadline_s=90)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tox", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--candidate", action="store_true")
    ap.add_argument("--live-clients", action="store_true")
    ap.add_argument("--live-only", action="store_true")
    ap.add_argument("--crash", action="store_true")
    args = ap.parse_args()
    if args.live_only and (not args.candidate or args.crash):
        ap.error("Use --live-only with --candidate and without --crash.")
    tox = args.tox.resolve(strict=True)
    sha = hashlib.sha256(tox.read_bytes()).hexdigest()
    if not args.candidate and sha != efficiency.BASELINE_SHA:
        ap.error("Baseline mode requires the published v1.8.0 binary.")
    if any(gate.oslisteners.other_listeners(port, 0) for port in gate.base.PORTS):
        raise SystemExit("A TouchDesigner fixture port is in use.")
    work = Path(tempfile.mkdtemp(prefix="td-grouped-mutation-", dir=Path(gate.ROOT) / ".tmp"))
    run, project = work / "run", work / "project"
    run.mkdir()
    project.mkdir()
    runner = "td_runner_grouped_mutation.py"
    shutil.copyfile(Path(__file__).with_name(runner), run / runner)
    names = "/project1/fx/"
    enrolled = ",".join(names + name for name in ("palette1", "palette2", "palette3", "unmarked", "linked", "dynamic"))
    result = gate.launch("grouped_mutation", str(tox), str(run), str(project),
                         {"TDFLOW_GROUP_CANDIDATE": "1" if args.candidate else "0",
                          "TDFLOW_GROUP_LIVE_ONLY": "1" if args.live_only else "0",
                          "TDFLOW_GROUP_EVALUATION": enrolled if args.candidate else ""},
                         {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved,
                          "grouped_smoke": lambda data, _pid: smoke(data),
                          "grouped_ambient_project": lambda data, _pid: reject_ambient(data, "project_callback"),
                          "grouped_ambient_external": lambda data, _pid: reject_ambient(data, "external_callback"),
                          "grouped_ambient_local_system": lambda data, _pid: reject_ambient(data, "local_system_callback"),
                          "grouped_ambient_component": lambda data, _pid: reject_ambient(data, "component_callback"),
                          "grouped_altered_system_callback": lambda data, _pid: reject_ambient(data, "altered_system_callback"),
                          "grouped_dynamic_observer": lambda data, _pid: reject_ambient(data, "expression"),
                          "grouped_benchmark": lambda data, _pid: benchmark(data, args.candidate),
                          "grouped_partial": lambda data, _pid: partial(data),
                          "grouped_live": lambda data, _pid: live(data, work) if args.live_clients or args.live_only else None},
                         deadline_s=1500)
    crash = crash_check(tox, work, enrolled) if args.candidate and args.crash else {}
    checks = result.get("tests", []) + crash.get("tests", []) + gate.H["tests"]
    failed = [record["name"] for record in checks if not record["ok"]]
    receipt = {"sha256": sha, "version": result.get("component_version"), "td_build": result.get("td_build"),
               "checks": checks, "errors": result.get("errors", []) + crash.get("errors", []), "evidence": EVIDENCE}
    args.out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"checks": len(checks), "failed": failed, "errors": receipt["errors"]}))
    return 0 if checks and not failed and not receipt["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
