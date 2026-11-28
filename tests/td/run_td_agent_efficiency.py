"""Compare read workflows on disposable native projects using existing tools and grouped reads."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_td_gate_tests as gate
import run_td_mcp_tests as mcp
import run_td_network_intelligence as intelligence


GROUP = "tdflow_read_group"
GET = "tdflow_get_operator"
PARAMS = "tdflow_get_parameters"
SCRIPT = "tdflow_execute_script"
BASELINE_SHA = "33d57421c37eab9e1451b25604c057b6f7f5a33f29ccfaf92571618deeba8ff1"
EVIDENCE = {}


class Sample:
    def __init__(self, client, agent):
        self.client = client
        self.agent = agent
        self.calls = []
        self.approvals = 0
        self.after = self.audit(limit=1)["last_seq"]

    def audit(self, **options):
        reply = mcp.admin("POST", "/api/audit/search", {"agent": self.agent, **options})
        result = mcp.base.jbody(reply)
        if reply["status"] != 200 or not isinstance(result, dict):
            raise RuntimeError("Benchmark audit data unavailable")
        return result

    def call(self, name, args):
        status, reply, raw = self.client.rpc("tools/call", {"name": name, "arguments": args})
        result = (reply or {}).get("result", {})
        self.calls.append({"name": name, "status": status, "bytes": len(raw.get("body", b"")), "ms": raw["ms"]})
        return dict(result.get("structuredContent", {}), _isError=result.get("isError"))

    def run(self, workflow, *, script=False, duration_tool=None):
        started = time.perf_counter()
        result = workflow(self)
        elapsed = (time.perf_counter() - started) * 1000
        audit = self.audit(after=self.after, limit=150)
        if audit["more"]:
            raise RuntimeError("The benchmark exceeded its audit evidence window")
        events = audit["events"]
        outcomes = [event for event in events if event["kind"] == "outcome"]
        outer = SCRIPT if script else duration_tool
        durations = [event["duration_ms"] for event in outcomes if (outer is None or event["tool"] == outer)
                     and isinstance(event.get("duration_ms"), (int, float))]
        return result, {"calls": len(self.calls), "response_bytes": sum(call["bytes"] for call in self.calls),
                        "rpc_ms": round(sum(call["ms"] for call in self.calls), 2),
                        "server_ms": sum(durations), "elapsed_ms": round(elapsed, 2),
                        "owner_approvals": self.approvals, "audited_outcomes": len(outcomes),
                        "audit_denials": sum(event["kind"] == "deny" for event in events)}


def read_entries(data):
    return [{"path": data[key]} for key in ("plate", "level", "output", "motion", "oscillator", "picture")] + [
        {"path": data["level"], "names": ["opacity"]}, {"path": data["rack"], "names": ["Fade"]},
        {"path": data["group"]}, {"path": data["signals"]}, {"path": data["root"]},
        {"path": data["plate"], "names": ["colorr"]}]


def individual(sample, entries):
    results = []
    for entry in entries:
        param = "names" in entry
        reply = sample.call(PARAMS if param else GET, entry)
        if not mcp.ok(reply):
            raise RuntimeError("An individual benchmark read failed")
        keys = ("path", "parameters") if param else ("path", "type", "family")
        results.append({key: reply[key] for key in keys})
    return results


def code_mode(sample, root, entries):
    lines = ["result = []"]
    for entry in entries:
        if "names" in entry:
            # Project the same number of facts to stay inside the existing Code Mode result limit.
            lines.append(f"row = tdflow.get_parameters(path={entry['path']!r}, names={entry['names']!r})")
            lines.append("result.append(row['parameters'][0]['mode'])")
        else:
            lines.append(f"row = tdflow.get_operator(path={entry['path']!r})")
            lines.append("result.append(row['type'])")
    args = {"scope": root, "code": "\n".join(lines)}
    pending = sample.call(SCRIPT, args)
    if pending.get("code") != "APPROVAL_REQUIRED" or mcp.approve_request(pending["approval_id"])["status"] != 200:
        raise RuntimeError("The disposable owner's exact script approval failed")
    sample.approvals += 1
    reply = sample.call(SCRIPT, args)
    if not mcp.ok(reply) or reply.get("calls") != len(entries):
        raise RuntimeError("The approved benchmark script did not complete")
    return reply["result"]


def read_trials(data, client, agent, candidate):
    if mcp.admin("POST", "/api/settings", {"code_mode": True})["status"] != 200:
        raise RuntimeError("Could not enable the existing Code Mode in the disposable fixture")
    entries = read_entries(data)
    report = {}
    for count in (4, 8, 12):
        group = entries[:count]
        samples = {"individual": [], "code_mode": []}
        if candidate:
            samples["grouped"] = []
        for _ in range(3):
            expected, metrics = Sample(client, agent).run(lambda sample: individual(sample, group))
            facts = [row["parameters"][0]["mode"] if "parameters" in row else row["type"] for row in expected]
            samples["individual"].append(metrics)
            result, metrics = Sample(client, agent).run(lambda sample: code_mode(sample, data["root"], group), script=True)
            gate.T(f"efficiency.code_mode_facts_{count}", result == facts)
            samples["code_mode"].append(metrics)
            if candidate:
                reply, metrics = Sample(client, agent).run(lambda sample: sample.call(GROUP, {"reads": group}))
                gate.T(f"efficiency.group_exact_rows_{count}", mcp.ok(reply) and reply.get("results") == expected
                       and metrics["audited_outcomes"] == 1 and metrics["audit_denials"] == 0)
                samples["grouped"].append(metrics)
        report[str(count)] = samples
    EVIDENCE["read_trials"] = report


def unchanged_workflows(data, client, agent, candidate):
    root = data["root"]
    network = root + "/grade_delivery"
    source, grade, display = (network + "/" + name for name in ("plate", "grade", "display"))
    nodes = ((source, "constantTOP"), (grade, "levelTOP"), (display, "nullTOP"))
    wires = ((source, grade), (grade, display))

    def graph_state(sample, path, *, complete=False):
        graph = sample.call("tdflow_describe_network", {"path": path})
        if not mcp.ok(graph) or graph["truncated"] or (complete and graph["filtered"]):
            return None
        return {(row["path"], row["type"]) for row in graph["operators"]}, set(map(tuple, graph["edges"]))

    def graph_matches(sample, expected_nodes, expected_wires):
        return graph_state(sample, network, complete=True) == (set(expected_nodes), set(expected_wires))

    def wire_matches(sample, src, dst):
        op = sample.call(GET, {"path": dst, "connectors": True})
        if not mcp.ok(op):
            return False
        inputs = op["connectors"]["inputs"]
        peers = [(row["index"], link["path"], link["index"]) for row in inputs["rows"] for link in row["peers"]]
        return not inputs["truncated"] and all(row["complete"] for row in inputs["rows"]) and peers == [(0, src, 0)]

    def construct(sample):
        actions = [(network, "tdflow_create_operator", {"parent": root, "name": "grade_delivery", "type": "baseCOMP"})]
        actions.extend((path, "tdflow_create_operator", {"parent": network, "name": path.rsplit("/", 1)[1], "type": kind})
                       for path, kind in nodes)
        actions.extend(((a, b), "tdflow_connect", {"src": a, "dst": b, "src_index": 0, "dst_index": 0}) for a, b in wires)
        sequences = {}
        for target, tool, args in actions:
            reply = sample.call(tool, args)
            valid = mcp.ok(reply) and type(reply.get("audit_seq")) is int
            gate.T("efficiency.topology_construct_step", valid, tool=tool, target=target,
                   code=reply.get("code"), audit_seq=reply.get("audit_seq"))
            if not valid:
                return sequences, False
            sequences[target] = reply["audit_seq"]
        paths = [path for path, _ in nodes]
        if candidate:
            result = sample.call(GROUP, {"reads": [{"path": path} for path in paths]})
            types = [row["type"] for row in result.get("results", [])]
        else:
            types = [sample.call(GET, {"path": path}).get("type") for path in paths]
        return sequences, (types == [kind for _, kind in nodes] and graph_matches(sample, nodes, wires)
                           and all(wire_matches(sample, *wire) for wire in wires))

    def edit(sample):
        reply = sample.call("tdflow_set_parameters", {"path": grade, "values": {"opacity": .375}})
        read = sample.call(PARAMS, {"path": grade, "names": ["opacity"]})
        return reply.get("audit_seq") if mcp.ok(reply) and read["parameters"][0]["value"] == .375 else None

    def restore(sample, audit_seq):
        reply = sample.call("tdflow_undo", {"expected_audit_seq": audit_seq})
        read = sample.call(PARAMS, {"path": grade, "names": ["opacity"]})
        return (mcp.ok(reply) and reply.get("verified") is True and reply.get("undoes") == audit_seq
                and read["parameters"][0]["value"] == 1)

    def restore_topology(sample, sequences, before):
        def undo(target, tool):
            seq = sequences[target]
            reply = sample.call("tdflow_undo", {"expected_audit_seq": seq})
            verified = (mcp.ok(reply) and reply.get("verified") is True and reply.get("undoes") == seq
                        and reply.get("undone_tool") == tool)
            gate.T("efficiency.topology_inverse_receipt", verified, tool=tool, target=target,
                   code=reply.get("code"), expected_seq=seq, audit_seq=reply.get("audit_seq"))
            return verified

        conflict = sample.call("tdflow_undo", {"expected_audit_seq": sequences[wires[0]]})
        unchanged = conflict.get("code") == "UNDO_CONFLICT" and graph_matches(sample, nodes, wires)
        gate.T("efficiency.topology_stale_inverse_refused", unchanged)
        if not unchanged:
            return False
        for index, wire in reversed(list(enumerate(wires))):
            if not (undo(wire, "tdflow_connect") and graph_matches(sample, nodes, wires[:index])):
                return False
        for index, (path, _) in reversed(list(enumerate(nodes))):
            if not (undo(path, "tdflow_create_operator") and graph_matches(sample, nodes[:index], ())):
                return False
        restored = (undo(network, "tdflow_create_operator") and sample.call(GET, {"path": network}).get("code") == "NOT_FOUND"
                    and before is not None and graph_state(sample, root) == before)
        audit = sample.audit(after=sample.after, limit=100)
        recovery = sorted((event for event in audit["events"] if event["tool"] == "tdflow_undo"),
                          key=lambda event: event["seq"])
        refused = [event for event in recovery if event["kind"] == "deny" and event["error_code"] == "UNDO_CONFLICT"]
        undone = [event["detail"]["undoes"] for event in recovery if event["kind"] == "outcome" and event["outcome"] == "ok"]
        linked = not audit["more"] and len(refused) == 1 and undone == list(reversed(sequences.values()))
        gate.T("efficiency.topology_inverse_audit", linked)
        return restored and linked

    before = graph_state(Sample(client, agent), root)
    (sequences, built), construction = Sample(client, agent).run(construct)
    sequence, edit_metrics = Sample(client, agent).run(edit) if built else (None, {})
    restored, restore_metrics = Sample(client, agent).run(lambda sample: restore(sample, sequence)) if sequence else (False, {})
    gate.T("efficiency.construction", built)
    gate.T("efficiency.edit", bool(sequence))
    gate.T("efficiency.recovery", restored)
    topology_restored = restore_topology(Sample(client, agent), sequences, before) if restored else None
    gate.T("efficiency.topology_recovery", topology_restored is True,
           status={None: "prerequisite_failed", False: "failed", True: "verified"}[topology_restored])
    EVIDENCE["workflows"] = {"construction": construction, "edit": edit_metrics, "recovery": restore_metrics}


def scripted(data, candidate):
    client = mcp.MCP(mcp.TOKENS["E"])
    agent = client.call("tdflow_whoami")["agent_id"]
    read_trials(data, client, agent, candidate)
    unchanged_workflows(data, client, agent, candidate)
    if candidate:
        token, observer_id = intelligence.token_for("Benchmark exclusions", data["root"])
        observer = mcp.MCP(token)
        cases = ((data["private"], "DENIED"), (data["private"] + "/missing", "DENIED"),
                 (data["root"] + "/missing", "NOT_FOUND"), ("/project1/tdflowProject", "DENIED"))
        for path, code in cases:
            args = {"reads": [{"path": data["plate"]}, {"path": path}]}
            reply = observer.call(GROUP, args)
            gate.T(f"efficiency.group_atomic_{code}", reply.get("code") == code and "results" not in reply)
        malformed = observer.call(GROUP, {"reads": [{"path": data["plate"], "values": {"colorr": 1}}]})
        gate.T("efficiency.no_mutation_payload", malformed.get("code") == "INVALID_ARGS")
        missing = observer.call(GROUP, {"reads": [{"path": data["rack"], "names": ["NoSuchParameter"]}]})
        gate.T("efficiency.missing_parameter_is_omitted", mcp.ok(missing) and missing.get("results") == [
            {"path": data["rack"], "parameters": []}])
        large = {"path": data["rack"], "names": ["Payload"]}
        direct = observer.call(PARAMS, large)
        probe = Sample(observer, observer_id)
        limited = probe.call(GROUP, {"reads": [{"path": data["plate"]}, large]})
        outcomes = [event for event in probe.audit(after=probe.after, limit=10)["events"] if event["kind"] == "outcome"]
        gate.T("efficiency.group_size_limit_is_atomic", mcp.ok(direct) and len(direct["parameters"][0]["value"]) == 40000
               and limited.get("code") == "READ_GROUP_LIMIT" and "results" not in limited and len(outcomes) == 1
               and outcomes[0]["detail"].get("group_reads_completed") == 1)
    return {"security_checks": False}


def live(data, work, candidate):
    entries = read_entries(data)[:8]
    keys = ("source_type", "grade_type", "display_type", "motion_type", "oscillator_type", "picture_type",
            "opacity_mode", "fade")
    expected = dict(zip(keys, ("constantTOP", "levelTOP", "nullTOP", "mathCHOP", "noiseCHOP", "baseCOMP", "EXPRESSION", 0)))
    prompt = ("Perform only the following eight reads in the disposable TouchDesigner project. "
              "Return just a JSON object with the exact keys and values. Read the type for entries without names, "
              "the opacity mode, and the current numeric Fade value. Use known operator paths. Prefer a single "
              "tdflow_read_group call if available. Work: " + json.dumps(dict(zip(keys, entries))))
    inputs = {label: intelligence.token_for(f"Efficiency {label}", data["root"]) for label in ("claude", "codex")}
    methods = (GET, PARAMS, GROUP) if candidate else (GET, PARAMS)
    EVIDENCE["clients"] = {}
    for label, (token, agent) in inputs.items():
        folder = work / label
        folder.mkdir()
        answer, report = intelligence.query_client(folder, label, token, prompt, methods)
        verdict = sum(answer.get(key) == value for key, value in expected.items())
        audit = Sample(mcp.MCP(token), agent).audit(limit=100)
        durations = [e["duration_ms"] for e in audit["events"] if e["kind"] == "outcome" and e.get("tool") in methods
                     and isinstance(e.get("duration_ms"), (int, float))]
        grouped = sum(call["tool"] == GROUP for call in report["tools"])
        report.update(correct=verdict, total=len(expected), server_ms=sum(durations), grouped_calls=grouped)
        EVIDENCE["clients"][label] = report
        gate.T("efficiency.live_" + label, report["client_ok"] and verdict == len(expected) and (not candidate or grouped > 0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tox", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--candidate", action="store_true")
    parser.add_argument("--live-clients", action="store_true")
    args = parser.parse_args()
    tox = args.tox.resolve(strict=True)
    digest = hashlib.sha256(tox.read_bytes()).hexdigest()
    if not args.candidate and digest != BASELINE_SHA:
        parser.error("baseline mode requires the published v1.8.0 binary")
    if any(gate.oslisteners.other_listeners(port, 0) for port in gate.base.PORTS):
        raise SystemExit("A TouchDesigner fixture port is in use.")
    work = Path(tempfile.mkdtemp(prefix="td-agent-efficiency-", dir=Path(gate.ROOT) / ".tmp"))
    run, project = work / "run", work / "project"
    run.mkdir()
    project.mkdir()
    runner = "td_runner_network_intelligence.py"
    shutil.copyfile(Path(__file__).with_name(runner), run / runner)
    result = gate.launch("network_intelligence", str(tox), str(run), str(project),
                         {"TDFLOW_PRIVATE_ROOT": str(work / "private"), "TDFLOW_INTELLIGENCE_SIZE": "medium",
                          "TDFLOW_EFFICIENCY_FIXTURE": "1"},
                         {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved,
                          "intelligence_seed": lambda _data, _pid: None,
                          "intelligence_benchmark": lambda data, _pid: scripted(data, args.candidate),
                          "intelligence_clients": lambda data, _pid: live(data, work, args.candidate) if args.live_clients else None},
                         deadline_s=800)
    checks = result.get("tests", []) + gate.H["tests"]
    report = {"sha256": digest, "version": result.get("component_version"), "td_build": result.get("td_build"),
              "checks": checks, "errors": result.get("errors", []), "evidence": EVIDENCE}
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    failures = [check["name"] for check in checks if not check["ok"]]
    print(json.dumps({"checks": len(checks), "failed": failures, "errors": report["errors"]}))
    return 0 if result.get("tests") and not failures and not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
