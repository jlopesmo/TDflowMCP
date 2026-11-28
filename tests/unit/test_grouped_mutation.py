import json
import tempfile
import unittest
from pathlib import Path

from tdflowmcp import approvals
from tdflowmcp.engine import Engine, MainNotRun, MainUnknown, Resolution, ToolFailure
from tdflowmcp.grouped_mutation import RECOVER, WRITE
from tdflowmcp.identity import Identity
from tdflowmcp.policy import Policy, Target
from tdflowmcp.store import AuditUnavailable, Store
from tdflowmcp.tools import core_registry


PATH = "/project1/fx/color"
STEPS = {"steps": [{"path": PATH, "name": "colorr", "value": .25},
                   {"path": PATH, "name": "colorg", "value": .5}]}


class Scalars:
    def __init__(self):
        self.stack = []
        self.values = {"colorr": 1.0, "colorg": 1.0}
        self.op_id = 100
        self.lookups = []

    def path_facts(self, path):
        return "", ""

    def group_stack(self):
        return list(self.stack)

    def group_environment(self):
        pass

    def group_scalar(self, step):
        path, name = step["path"], step["name"]
        self.lookups.append((path, name))
        return (Resolution([Target("update", path, op_type="constantTOP", change="param", param=name)]),
                {"op_id": self.op_id, "type": "constantTOP", "mode": "CONSTANT", "value": self.values[name]})

    def apply_group_scalar(self, step, resolution, label):
        name = step["name"]
        previous = self.values[name]
        self.values[name] = step["value"]
        self.stack.insert(0, label)
        return {"kind": "set_params", "reversible": "td_undo", "op_id": self.op_id, "stack": list(self.stack),
                "path": step["path"], "prev": {name: {"value": previous, "mode": "CONSTANT"}}}

    def undo(self, record, snapshot):
        detail = record["detail"]
        assert self.stack == detail["stack"]
        self.stack.pop(0)
        assert self.stack == detail["group_before_stack"]
        for name, state in detail["prev"].items():
            self.values[name] = state["value"]
        return {"undone": True, "verified": True}


class GroupedMutationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name) / "audit")).open()
        self.addCleanup(self.store.close)
        self.identity = Identity(self.store)
        self.agent, token = self.identity.create_agent("Grouped evaluation", "builder", ["/project1/fx/**"])
        self.token = self.identity.authenticate(token)
        self.adapter = Scalars()
        self.suspended = False
        self.engine = self.new_engine()

    def new_engine(self):
        registry = core_registry()
        policy = Policy("/project1")
        policy.approvals = True
        return Engine(self.store, self.identity, policy, registry, self.adapter,
                      [tool.name for tool in registry.all()], lambda: self.suspended)

    def call(self, tool=WRITE, args=STEPS, **opts):
        return self.engine.call(self.token, tool, args, **opts)["structuredContent"]

    def approve(self, args=STEPS):
        response = self.call(args=args)
        self.assertEqual(response["code"], "APPROVAL_REQUIRED")
        row = self.store.approval_get(response["approval_id"])
        review, sha = approvals.checked_review(row)
        self.assertEqual([step["after"]["value"] for step in review["steps"]],
                         [step["value"] for step in args["steps"]])
        self.assertEqual(self.store.approval_decide(row["id"], "approved", shown_review_sha=sha)["ok"], True)
        return row["id"]

    def test_one_review_audits_each_step_and_one_recovery_restores_in_reverse(self):
        approval = self.approve()
        applied = self.call()
        self.assertEqual(applied["status"], "ok")
        self.assertEqual(len(applied["completed_audit_sequences"]), 2)
        self.assertEqual(self.store.approval_get(approval)["state"], "redeemed")
        parent = json.loads(self.store.events("seq=?", (applied["group_audit_seq"],))[0]["detail"])
        for i, seq in enumerate(applied["completed_audit_sequences"], 1):
            event = self.store.events("seq=?", (seq,))[0]
            detail = json.loads(event["detail"])
            self.assertEqual((detail["group_intent_seq"], detail["step"]), (parent["intent_seq"], i))
            self.assertEqual(event["approval_id"], approval)
        recovered = self.call(RECOVER, {"group_audit_seq": applied["group_audit_seq"]})
        self.assertEqual(recovered["status"], "ok")
        attempted = [json.loads(self.store.events("seq=?", (i,))[0]["detail"])["attempted"]
                     for i in recovered["completed_audit_sequences"]]
        self.assertEqual(attempted, list(reversed(applied["completed_audit_sequences"])))
        self.assertEqual(self.adapter.values, {"colorr": 1, "colorg": 1})
        self.assertEqual(self.call(RECOVER, {"group_audit_seq": applied["group_audit_seq"]})["code"], "UNDO_CONFLICT")
        self.assertTrue(self.store.verify()["ok"])

    def test_scope_before_lookup_and_closed_arguments(self):
        for updates, code in (
            (dict(path="/project1/other/protected"), "DENIED"), (dict(name="file"), "DENIED"),
            (dict(value=True), "INVALID_ARGS"), (dict(value=float("nan")), "INVALID_ARGS"),
            (dict(value=2), "INVALID_ARGS"), (dict(expressions={"a": "1"}), "INVALID_ARGS"),
            (dict(name="colorr"), "INVALID_ARGS"),
        ):
            with self.subTest(updates=updates):
                args = {"steps": [STEPS["steps"][0], dict(STEPS["steps"][1], **updates)]}
                self.assertEqual(self.call(args=args)["code"], code)
        self.assertEqual(self.adapter.lookups, [])
        self.assertEqual(self.call(in_script=True)["code"], "DENIED")

    def test_reordered_and_stale_previews_do_not_redeem(self):
        original = self.approve()
        other = self.call(args={"steps": list(reversed(STEPS["steps"]))})
        self.assertEqual(other["code"], "APPROVAL_REQUIRED")
        self.assertNotEqual(other["approval_id"], original)
        self.adapter.op_id += 1
        self.assertEqual(self.call()["code"], "APPROVAL_TARGETS_CHANGED")
        self.assertEqual(self.adapter.stack, [])

    def test_pre_dispatch_change_to_second_step_stops_entire_plan(self):
        self.approve()
        main_calls = []

        def main(fn):
            main_calls.append(fn)
            if len(main_calls) == 2:
                self.adapter.values["colorg"] = .75
            return fn()

        result = self.call(main=main)
        self.assertEqual((result["status"], result["failed_step"], result["remaining"]), ("stopped", 1, 1))
        self.assertEqual(self.adapter.values["colorr"], 1)
        self.assertEqual(self.adapter.stack, [])

    def test_cancel_before_second_dispatch_recovers_known_prefix(self):
        self.approve()
        main_calls = []

        def main(fn):
            main_calls.append(fn)
            if len(main_calls) == 3:
                raise MainNotRun("TDFLOW_NOT_COOKING")
            return fn()

        result = self.call(main=main)
        self.assertEqual((result["status"], result["failed_step"], result["remaining"]), ("partial", 2, 0))
        self.assertEqual(self.adapter.values, {"colorr": .25, "colorg": 1})
        recovered = self.call(RECOVER, {"group_audit_seq": result["group_audit_seq"]})
        self.assertEqual(recovered["status"], "ok")

    def test_recovery_preflight_checks_the_earlier_scalar_before_any_inverse(self):
        self.approve()
        result = self.call()
        self.adapter.values["colorr"] = .625
        restored = self.call(RECOVER, {"group_audit_seq": result["group_audit_seq"]})
        self.assertEqual(restored["code"], "UNDO_CONFLICT")
        self.assertEqual(self.adapter.values["colorg"], .5)
        self.assertEqual(len(self.adapter.stack), 2)

    def test_interrupted_main_dispatch_suspends_and_new_engine_holds_journal(self):
        self.approve()
        main_calls = []

        def main(fn):
            main_calls.append(fn)
            if len(main_calls) == 2:
                fn()
                raise MainUnknown("TIMEOUT")
            return fn()

        self.assertEqual(self.call(main=main)["code"], "OUTCOME_UNKNOWN")
        self.assertTrue(self.engine.suspended())
        self.assertEqual(self.adapter.values["colorr"], .25)
        self.engine = self.new_engine()
        self.assertEqual(self.call()["code"], "GROUP_OUTCOME_UNKNOWN")
        self.assertFalse(self.engine.suspended())

    def test_lost_outcome_never_dispatches_the_next_scalar(self):
        self.approve()
        append = self.store.append

        def fail(kind, **fields):
            if kind == "outcome" and fields.get("tool") == "tdflow_set_parameters":
                raise AuditUnavailable("disposable test failure")
            return append(kind, **fields)

        self.store.append = fail
        self.assertEqual(self.call()["code"], "OUTCOME_UNRECORDED")
        self.assertTrue(self.engine.suspended())
        self.assertEqual(self.adapter.values, {"colorr": .25, "colorg": 1})

    def test_revocation_in_the_durable_gap_withholds_response_and_skips_dispatch(self):
        self.approve()
        append = self.store.append

        def revoke(kind, **fields):
            seq = append(kind, **fields)
            if kind == "intent" and fields.get("tool") == "tdflow_set_parameters":
                self.identity.revoke(self.token)
            return seq

        self.store.append = revoke
        result = self.call()
        self.assertEqual(result["code"], "DENIED")
        self.assertNotIn("completed_audit_sequences", result)
        self.assertEqual(self.adapter.stack, [])
        outcome = self.store.events("tool=? AND kind='outcome'", (WRITE,), 1)[0]
        self.assertEqual((outcome["outcome"], outcome["error_code"]), ("stopped", "DENIED"))

    def test_unfinished_intent_after_process_restart_stops_before_a_preview(self):
        self.store.append("intent", tool=WRITE, decision="ALLOW", rule_id="GROUP", agent_id=self.agent.id)
        self.engine = self.new_engine()
        self.assertEqual(self.call()["code"], "GROUP_OUTCOME_UNKNOWN")
        self.assertEqual(self.adapter.lookups, [])
        self.assertFalse(self.engine.suspended())

    def test_newer_parent_cannot_hide_an_unmatched_child(self):
        self.store.append("intent", tool="tdflow_set_parameters", rule_id="GROUP", decision="ALLOW")
        new = self.store.append("intent", tool=WRITE, rule_id="GROUP", decision="ALLOW")
        self.store.append("outcome", tool=WRITE, rule_id="GROUP", outcome="ok", detail={"intent_seq": new})
        self.assertEqual(self.call()["code"], "GROUP_OUTCOME_UNKNOWN")

    def test_prior_runtime_group_does_not_obscure_ordinary_recovery_candidate(self):
        older = self.store.append("outcome", agent_id=self.agent.id, tool="tdflow_set_parameters",
                                  outcome="ok", undo_label="tdflow:older", detail={"kind": "set_params"})
        self.approve()
        group = self.call()
        self.assertEqual(self.engine.last_undoable(self.agent.id, ordinary=True)["seq"],
                         group["completed_audit_sequences"][-1])
        self.engine = self.new_engine()
        self.assertEqual(self.engine.last_undoable(self.agent.id, ordinary=True)["seq"], older)

    def test_known_interrupted_undo_can_resume_without_repeating_completed_inverses(self):
        self.approve()
        result = self.call()
        args = {"group_audit_seq": result["group_audit_seq"]}
        self.assertEqual(self.call("tdflow_undo", {"expected_audit_seq": result["completed_audit_sequences"][-1]})
                         ["code"], "UNDO_CONFLICT")
        runs = []

        def main(fn):
            runs.append(fn)
            if len(runs) == 3:
                raise MainNotRun("TDFLOW_NOT_COOKING")
            return fn()

        partial = self.call(RECOVER, args, main=main)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["unrestored_edit_sequences"], result["completed_audit_sequences"][:1])
        self.assertEqual(self.adapter.values, {"colorr": .25, "colorg": 1})
        self.assertEqual(self.call(RECOVER, args)["status"], "ok")
        self.assertEqual(self.adapter.values, {"colorr": 1, "colorg": 1})

    def test_non_audit_exception_during_child_outcome_suspends_and_cannot_be_hidden(self):
        self.approve()
        append = self.store.append

        def fail(kind, **fields):
            if kind == "outcome" and fields.get("tool") == "tdflow_set_parameters":
                raise ValueError("disposable test failure")
            return append(kind, **fields)

        self.store.append = fail
        self.assertEqual(self.call()["code"], "OUTCOME_UNRECORDED")
        self.assertTrue(self.engine.suspended())
        self.engine = self.new_engine()
        self.assertEqual(self.call()["code"], "GROUP_OUTCOME_UNKNOWN")

    def test_cooperative_dispatch_deadline_stops_before_second_write(self):
        self.approve()
        now = [0]
        self.engine.clock = lambda: now[0]
        apply = self.adapter.apply_group_scalar

        def use_remaining_time(*args):
            result = apply(*args)
            now[0] += 7
            return result

        self.adapter.apply_group_scalar = use_remaining_time
        result = self.call()
        self.assertEqual((result["status"], result["error_code"]), ("partial", "GROUP_LIMIT"))
        self.assertEqual(self.adapter.values, {"colorr": .25, "colorg": 1})

    def test_suspension_after_durable_first_outcome_stops_next_dispatch(self):
        self.approve()
        append = self.store.append

        def suspend(kind, **fields):
            seq = append(kind, **fields)
            if kind == "outcome" and fields.get("tool") == "tdflow_set_parameters":
                self.suspended = True
            return seq

        self.store.append = suspend
        result = self.call()
        self.assertEqual(result["code"], "SUSPENDED")
        self.assertEqual(self.adapter.values, {"colorr": .25, "colorg": 1})
        row = self.store.events("tool=? AND kind='outcome'", (WRITE,), 1)[0]
        self.assertEqual((row["outcome"], row["error_code"]), ("partial", "SUSPENDED"))

    def test_revocation_after_durable_group_outcome_withholds_the_receipt(self):
        self.approve()
        append = self.store.append

        def revoke(kind, **fields):
            seq = append(kind, **fields)
            if kind == "outcome" and fields.get("tool") == WRITE:
                self.identity.revoke(self.token)
            return seq

        self.store.append = revoke
        result = self.call()
        self.assertEqual(result["code"], "DENIED")
        self.assertNotIn("group_audit_seq", result)
        self.assertEqual(self.adapter.values, {"colorr": .25, "colorg": .5})
        row = self.store.events("tool=? AND kind='outcome'", (WRITE,), 1)[0]
        self.assertEqual(row["outcome"], "ok")

    def test_native_planning_time_over_limit_never_requests_approval(self):
        now = [0]
        self.engine.clock = lambda: now[0]
        inspect = self.adapter.group_scalar

        def spend_budget(step):
            now[0] += .08
            return inspect(step)

        self.adapter.group_scalar = spend_budget
        result = self.call()
        self.assertEqual(result["code"], "GROUP_LIMIT")
        self.assertEqual(len(self.adapter.lookups), 1)
        self.assertEqual(self.adapter.stack, [])

    def test_rollback_that_cannot_be_read_back_is_an_unknown_outcome(self):
        self.approve()

        def fail(*_args):
            def unreadable():
                raise ToolFailure("UNDO_CONFLICT", "native history disappeared")

            self.adapter.group_stack = unreadable
            raise ToolFailure("EXECUTION_FAILED", "roll back", rolled_back=True)

        self.adapter.apply_group_scalar = fail
        self.assertEqual(self.call()["code"], "OUTCOME_UNKNOWN")
        self.assertTrue(self.engine.suspended())
        outcome = self.store.events("kind='outcome' AND tool='tdflow_set_parameters'", (), 1)[0]
        self.assertEqual(outcome["outcome"], "unknown")
        self.assertTrue(json.loads(outcome["detail"])["rollback_attempted"])

    def test_unverified_inverse_cannot_be_counted_as_completed(self):
        self.approve()
        applied = self.call()
        self.adapter.undo = lambda *_: {"undone": True, "verified": False}
        restored = self.call(RECOVER, {"group_audit_seq": applied["group_audit_seq"]})
        self.assertEqual(restored["code"], "UNDO_UNVERIFIED")
        self.assertTrue(self.engine.suspended())
        parent = self.store.events("kind='outcome' AND tool=?", (RECOVER,), 1)[0]
        self.assertEqual(parent["outcome"], "unknown")
        detail = json.loads(parent["detail"])
        self.assertEqual(detail["completed"], [])
        self.assertEqual(detail["unrestored_edit_sequences"], list(reversed(applied["completed_audit_sequences"])))
