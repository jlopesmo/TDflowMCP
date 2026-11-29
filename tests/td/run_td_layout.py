"""Evaluate preview, review and exact restoration against one packaged layout build."""
import argparse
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
from run_td_templates import Evaluation

PREVIEW = "tdflow_preview_layout"
APPLY = "tdflow_apply_layout"
UNDO = "tdflow_undo_layout"


def check(name, value, **detail):
    gate.T("layout." + name, value, **detail)


class LayoutEvaluation:
    def __init__(self, work, live):
        self.work, self.live = work, live
        self.client = None
        self.args = None
        self.plan = None
        self.applied = None
        self.pending = None
        self.gated = False
        self.evidence = {"layouts": {}, "clients": {}}

    def launch(self, tox, enabled):
        profile = "enabled" if enabled else "preview-only"
        work = self.work / profile
        work.mkdir()
        run, project = work / "run", work / "project"
        run.mkdir()
        project.mkdir()
        shutil.copyfile(Path(__file__).with_name("td_runner_layout.py"), run / "td_runner_layout.py")
        self.client = None
        handlers = {"setup_ready": mcp.cp_setup_ready, "pair_approved": mcp.cp_pair_approved,
                    "layout_preview": self.preview, "layout_hidden_changed": self.hidden,
                    "layout_apply": self.apply, "layout_recovery_drift": self.drift,
                    "layout_undo": self.undo, "layout_review_before_drift": self.review,
                    "layout_review_after_drift": self.stale, "layout_rollback": self.rollback,
                    "layout_live": self.live_clients}
        env = {"TDFLOW_PRIVATE_ROOT": str(work / "private"), "TDFLOW_LAYOUT_EVALUATION": "/project1/layout" if enabled else ""}
        return gate.launch("layout", str(tox), str(run), str(project), env, handlers, deadline_s=850)

    @staticmethod
    def enroll(path, label, role="builder", actions=None, *, limited=True):
        token = Evaluation.enroll(path, role, actions or ["read", "update"], label)
        client = mcp.MCP(token)
        if limited:
            agent = client.call("tdflow_whoami")["agent_id"]
            denied = mcp.admin("POST", "/api/grants/add", {"agent_id": agent, "scope": path + "/scope_hidden",
                              "effect": "deny", "actions": ["read", "update"]})
            check("hidden_grant_saved", denied["status"] == 200)
        return token, client

    def preview(self, data, _pid):
        path = data["path"]
        _, self.client = self.enroll(path, "Layout fixture builder")
        _, listed, _ = self.client.rpc("tools/list")
        active = {row["name"] for row in listed["result"]["tools"]}
        self.gated = APPLY in active
        check("preview_advertised", PREVIEW in active)
        self.args = {"path": path, "direction": "horizontal", "anchors": [path + "/source"]}
        horizontal = self.client.call(PREVIEW, self.args)
        self.plan = horizontal
        positions = {row["path"]: row for row in horizontal["nodes"]}
        check("component_projection_has_exact_visible_paths", set(positions) == set(data["original"]) -
              {data["protected"], path + "/scope_hidden"})
        check("fixed_source", positions[path + "/source"]["before"] == positions[path + "/source"]["after"]
              and positions[path + "/source"]["fixed"])
        check("merged_input_ports", {edge["input_index"] for edge in horizontal["edges"]
              if edge["target"] == path + "/merge"} == {0, 1})
        check("branch_metrics", horizontal["before"]["wire_crossings"] > horizontal["after"]["wire_crossings"] == 0
              and horizontal["before"]["overlap_pairs"] > horizontal["after"]["overlap_pairs"] == 0
              and horizontal["before"]["area"] > horizontal["after"]["area"])
        vertical = self.client.call(PREVIEW, dict(self.args, direction="vertical"))
        selected_paths = [path + "/first", path + "/first_tail"]
        selected = self.client.call(PREVIEW, dict(self.args, direction="vertical", nodes=selected_paths))
        selected_nodes = {row["path"]: row["after"] for row in selected["nodes"]}
        check("selected_vertical_chain_and_anchor", set(selected_nodes) == set([*selected_paths, path + "/source"])
              and len({p[0] for p in selected_nodes.values()}) == 1
              and selected_nodes[path + "/source"][1] > selected_nodes[selected_paths[0]][1] > selected_nodes[selected_paths[1]][1])
        check("reordered_selection_is_stable", self.client.call(PREVIEW, dict(self.args, direction="vertical",
              nodes=list(reversed(selected_paths)))) == selected)
        check("unreadable_node_is_denied_before_native_resolution", self.client.call(PREVIEW, dict(self.args,
              nodes=[path + "/scope_hidden"])).get("code") == "DENIED")
        check("protected_anchor_is_denied", self.client.call(PREVIEW, dict(self.args,
              anchors=[data["protected"]])).get("code") == "DENIED")
        if APPLY not in active:
            check("apply_and_undo_hidden_without_optin", UNDO not in active and self.client.call(APPLY,
                  dict(self.args, expected_sha256=horizontal["preview_sha256"])).get("_error", {}).get("code") == -32602)
        self.evidence["layouts"] = {name: {key: result[key] for key in ("before", "after", "moved", "displacement")}
                                    for name, result in (("horizontal", horizontal), ("vertical", vertical), ("selected", selected))}

    def hidden(self, _data, _pid):
        check("hidden_geometry_and_wire_leave_preview_identical", self.client.call(PREVIEW, self.args) == self.plan)
        if self.gated:
            result = self.client.call(APPLY, dict(self.args, expected_sha256=self.plan["preview_sha256"]))
            check("hidden_eligibility_state_cannot_change_scope_refusal", result.get("code") == "DENIED"
                  and "scope_hidden" not in json.dumps(result))

    def apply(self, data, _pid):
        limited = dict(self.args, expected_sha256=self.plan["preview_sha256"])
        check("incomplete_read_scope_cannot_apply", self.client.call(APPLY, limited).get("code") == "DENIED")
        _, self.client = self.enroll(data["path"], "Layout fixture writer", limited=False)
        self.args = dict(self.args, nodes=[row["path"] for row in self.plan["nodes"]])
        self.plan = self.client.call(PREVIEW, self.args)
        args = dict(self.args, expected_sha256=self.plan["preview_sha256"])
        _, observer = self.enroll(data["path"], "Layout observer", "observer", ["read"], limited=False)
        check("read_only_agent_cannot_apply", observer.call(APPLY, args).get("code") == "DENIED")
        row = scalars.approval(args, self.client.call(APPLY, args))
        public_plan = {key: value for key, value in self.plan.items() if key != "_isError"}
        check("owner_review_matches_preview", row["review"] == public_plan and self.client.call(PREVIEW, self.args) == self.plan)
        self.applied = self.client.call(APPLY, args)
        check("verified_apply", self.applied.get("verified") is True, result=self.applied)
        if self.applied.get("verified") is not True:
            return {}
        check("second_preview_has_zero_displacement", self.client.call(PREVIEW, self.args).get("displacement") == 0)
        check("stale_apply_cannot_replay", self.client.call(APPLY, args).get("code") == "PRECONDITION_CHANGED")
        return {"positions": {row["path"]: row["after"] for row in self.plan["nodes"]}}

    def drift(self, _data, _pid):
        if self.applied.get("verified"):
            check("coordinate_drift_refuses_recovery", self.client.call(UNDO,
                  {"group_audit_seq": self.applied["group_audit_seq"]}).get("code") == "UNDO_CONFLICT")

    def undo(self, data, _pid):
        if not self.applied.get("verified"):
            return
        seq = self.applied["group_audit_seq"]
        child = self.applied["completed_audit_sequences"][-1]
        check("ordinary_undo_cannot_bypass_layout_recovery", self.client.call("tdflow_undo", {"expected_audit_seq": child})
              .get("code") == "UNDO_CONFLICT")
        agent = self.client.call("tdflow_whoami")["agent_id"]
        denied = mcp.base.jbody(mcp.admin("POST", "/api/grants/add", {"agent_id": agent, "scope": data["path"] + "/first",
                              "effect": "deny", "actions": ["update"]}))
        check("current_inverse_grant_required", self.client.call(UNDO, {"group_audit_seq": seq}).get("code") == "DENIED")
        removed = mcp.admin("POST", "/api/grants/remove", {"agent_id": agent, "grant_id": denied["grant_id"],
                            "confirm_escalation": True})
        check("owner_reopens_inverse_grant", removed["status"] == 200)
        read_denial = mcp.base.jbody(mcp.admin("POST", "/api/grants/add", {"agent_id": agent,
                                   "scope": data["path"] + "/scope_hidden", "effect": "deny", "actions": ["read"]}))
        check("exact_inverse_requires_read_scope", self.client.call(UNDO, {"group_audit_seq": seq}).get("code") == "DENIED")
        mcp.admin("POST", "/api/grants/remove", {"agent_id": agent, "grant_id": read_denial["grant_id"],
                  "confirm_escalation": True})
        recovered = self.client.call(UNDO, {"group_audit_seq": seq})
        check("verified_inverse", recovered.get("verified") is True, result=recovered)
        check("same_original_preview_after_undo", self.client.call(PREVIEW, self.args) == self.plan)

    def review(self, _data, _pid):
        args = dict(self.args, direction="vertical")
        self.pending = dict(args, expected_sha256=self.client.call(PREVIEW, args)["preview_sha256"])
        scalars.approval(self.pending, self.client.call(APPLY, self.pending))

    def stale(self, _data, _pid):
        check("drift_refuses_approved_plan", self.client.call(APPLY, self.pending).get("code") == "PRECONDITION_CHANGED")

    def rollback(self, _data, _pid):
        args = self.client.call(PREVIEW, dict(self.args, direction="vertical"))
        # Use a new reviewed selection so the earlier approved request remains an independent stale-plan case.
        selected = dict(self.args, direction="vertical", nodes=[row["path"] for row in reversed(args["nodes"])])
        write = dict(selected, expected_sha256=self.client.call(PREVIEW, selected)["preview_sha256"])
        scalars.approval(write, self.client.call(APPLY, write))
        outcome = self.client.call(APPLY, write)
        check("partial_position_write_rolled_back", outcome.get("status") == "stopped"
              and outcome.get("error_code") == "LAYOUT_RESTORED" and not outcome.get("completed_audit_sequences")
              and self.client.call(PREVIEW, self.args) == self.plan, outcome=outcome)

    def live_clients(self, data, _pid):
        if not self.live:
            return
        for label, direction in (("claude", "horizontal"), ("codex", "vertical")):
            token, _ = self.enroll(data["path"], "Layout " + label, limited=False)
            folder = self.work / label
            folder.mkdir()
            arg = dict(self.args, direction=direction)
            if label == "codex":
                arg = {"path": data["path"], "direction": direction,
                       "anchors": [data["path"] + "/source", data["path"] + "/scope_hidden"]}
            prompt = (f"Call {PREVIEW} with exactly {json.dumps(arg)}. Then call {APPLY} with those same arguments "
                      "and expected_sha256 equal to the preview_sha256 from the tool. Stop for owner approval. "
                      "Return JSON with code, approval_id and preview_sha256.")
            answer, first = clients.query_client(folder, label, token, prompt, (PREVIEW, APPLY))
            approved_args = dict(arg, expected_sha256=answer.get("preview_sha256"))
            scalars.approval(approved_args, answer)
            prompt = (f"The owner approved {APPLY}. Repeat it with exactly {json.dumps(approved_args)}. "
                      f"Verify placement with {PREVIEW}, then restore the original coordinates with {UNDO} using the exact "
                      "group_audit_seq. Return JSON with verified, stable, restored booleans from the tool results.")
            answer, second = clients.query_client(folder, label, token, prompt, (APPLY, PREVIEW, UNDO))
            check("live_" + label, answer == {"verified": True, "stable": True, "restored": True}
                  and first["client_ok"] and second["client_ok"] and self.client.call(PREVIEW, self.args) == self.plan,
                  answer=answer)
            self.evidence["clients"][label] = {"result": answer, "before_review": first, "after_review": second}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tox", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--live-clients", action="store_true")
    args = parser.parse_args()
    tox = args.tox.resolve(strict=True)
    if any(gate.oslisteners.other_listeners(port, 0) for port in gate.base.PORTS):
        raise SystemExit("A TouchDesigner fixture port is in use.")
    work = Path(tempfile.mkdtemp(prefix="td-layout-", dir=Path(gate.ROOT) / ".tmp"))
    evaluation = LayoutEvaluation(work, args.live_clients)
    disabled = evaluation.launch(tox, False)
    enabled = evaluation.launch(tox, True)
    check("both_projects_produced_native_checks", bool(disabled.get("tests") and enabled.get("tests")))
    checks = disabled.get("tests", []) + enabled.get("tests", []) + gate.H["tests"]
    errors = disabled.get("errors", []) + enabled.get("errors", [])
    result = {"sha256": hashlib.sha256(tox.read_bytes()).hexdigest(), "version": enabled.get("component_version"),
              "td_build": enabled.get("td_build"), "checks": checks, "errors": errors, "evidence": evaluation.evidence}
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    failures = [row for row in checks if not row["ok"]]
    print(json.dumps({"checks": len(checks), "failed": failures, "errors": errors}))
    return 1 if failures or errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
