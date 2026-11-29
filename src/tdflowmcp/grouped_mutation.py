"""Reviewed scalar groups. All native work runs on the main thread; every dispatch has a durable intent."""
from tdflowmcp import approvals as APR
from tdflowmcp.engine import MainNotRun, MainUnknown, ToolFailure, _json, _main_code
from tdflowmcp.policy import Target
from tdflowmcp.protocol import tool_error, tool_result
from tdflowmcp.store import AuditUnavailable

WRITE = "tdflow_set_parameter_group"
RECOVER = "tdflow_undo_group"
BUILD = "tdflow_build_topology"
UNDO_TOPOLOGY = "tdflow_undo_topology"
INSTANTIATE = "tdflow_instantiate_template"
UNDO_TEMPLATE = "tdflow_undo_template"
APPLY_LAYOUT = "tdflow_apply_layout"
UNDO_LAYOUT = "tdflow_undo_layout"
GROUP_RESOLVERS = frozenset({"write_group", "undo_group", "build_topology", "undo_topology",
                             "instantiate_template", "undo_template", "apply_layout", "undo_layout"})
PLAN_MS = 75
DISPATCH_S = 6


def check_journal(engine):
    # Check both parents and children. A restarted evaluation cannot infer a missing outcome from another receipt.
    rows = engine.store.events(
        "rule_id IN ('GROUP','GROUP_UNDO') AND ((kind='outcome' AND outcome='unknown') OR "
        "(kind='intent' AND NOT EXISTS (SELECT 1 FROM events ending WHERE ending.seq>events.seq "
        "AND ending.tool=events.tool AND ending.kind='outcome' AND ending.rule_id=events.rule_id "
        "AND CASE WHEN json_valid(ending.detail) THEN json_extract(ending.detail, '$.intent_seq') END=events.seq)))",
        limit=1)
    if rows:
        raise ToolFailure("GROUP_OUTCOME_UNKNOWN", "A previous group has an unresolved outcome. Inspect its audit evidence.")


def run(engine, tool, args, agent, base, main, meta):
    try:
        check_journal(engine)
        group_type = _Group
        if tool.name in (BUILD, UNDO_TOPOLOGY):
            from tdflowmcp.topology import TopologyGroup
            group_type = TopologyGroup
        elif tool.name in (INSTANTIATE, UNDO_TEMPLATE):
            from tdflowmcp.templates import TemplateGroup
            group_type = TemplateGroup
        elif tool.name in (APPLY_LAYOUT, UNDO_LAYOUT):
            from tdflowmcp.layout_mutation import LayoutGroup
            group_type = LayoutGroup
        group = group_type(engine, agent, base, main)
        if tool.name == group.write_tool:
            return group.write(tool, args, meta)
        return group.recover(args["group_audit_seq"])
    except AuditUnavailable:
        return tool_error("AUDIT_UNAVAILABLE", "The group audit history or intent could not be recorded.")
    except ToolFailure as exc:
        return engine._deny(base, exc.code, exc.extra.get("rule_id", "G0"), exc.message, None)
    except (MainNotRun, MainUnknown) as exc:
        return engine._deny(base, _main_code(exc), "M0", "TouchDesigner did not complete group planning.", None)


class _Group:
    write_tool = WRITE
    verify_recovery = False

    def __init__(self, engine, agent, base, main):
        self.engine, self.agent, self.base, self.main = engine, agent, base, main
        self.adapter, self.store, self.clock = engine.adapter, engine.store, engine.clock
        self.policy_version = engine.policy.version(agent)

    def _current(self):
        current = self.engine.identity.agent_for_token(self.base["token_id"])
        if current is None or current.id != self.agent.id:
            raise ToolFailure("DENIED", "The group token is no longer active.")
        if self.engine.suspended():
            raise ToolFailure("SUSPENDED", "All agents are suspended.")
        if self.engine.policy.version(current) != self.policy_version:
            raise ToolFailure("APPROVAL_POLICY_CHANGED", "Group permissions changed. Inspect and make a new request.")
        return current

    def _authorize(self, targets):
        current = self._current()
        verdict = self.engine.policy.evaluate(current, targets)
        if not verdict.allow:
            raise ToolFailure(verdict.code, verdict.reason, rule_id=verdict.rule_id)
        if self.engine._leased(current, targets):
            raise ToolFailure("LEASED", "Another agent holds a lease that overlaps the group.")

    def _targets(self, steps):
        targets = []
        for step in steps:
            path, name = step["path"], step["name"]
            protected, ancestor = self.adapter.path_facts(path)
            targets.extend((Target("read", path, protected=protected, ancestor_of=ancestor),
                            Target("update", path, protected=protected, ancestor_of=ancestor, change="param", param=name)))
        return targets

    def _check_deadline(self, deadline):
        if self.clock() >= deadline:
            raise ToolFailure("GROUP_LIMIT", "The group work limit was reached. Inspect the recorded progress.")

    def _plan(self, steps, *, recovery=False):
        deadline = self.clock() + PLAN_MS / 1000
        targets = self._targets(steps)
        self._authorize(targets)              # all paths and names before any native value is read
        self.adapter.group_environment()
        stack = self.adapter.group_stack()
        if not recovery and len(stack) + len(steps) > 50:
            raise ToolFailure("UNDO_CONFLICT", "The bounded native history has insufficient room for this group.")
        preview = []
        for step in steps:
            self._check_deadline(deadline)
            res, state = self.adapter.group_scalar(step)
            self._authorize(res.targets)
            if not recovery and state["value"] == step["value"]:
                raise ToolFailure("GROUP_NO_CHANGE", "Every grouped change must differ from its current value.")
            preview.append({"path": step["path"], "name": step["name"], "before": state,
                            "after": dict(state, value=float(step["value"])), "effect": "update constant scalar"})
        self._check_deadline(deadline)
        self._current()
        return preview, stack, targets

    def _base_targets(self, targets):
        self.base.update(targets=[[t.action, t.path] for t in targets], policy_version=self.policy_version)

    def _intent(self, detail):
        self._current()
        return self.store.append("intent", decision="ALLOW", rule_id="GROUP", detail=detail, **self.base)

    def _finish(self, intent, started, done, total, error, unknown, inverse_targets=None, *, verified=False,
                verification=None):
        status = (
            "unknown" if unknown else
            "partial" if error and done else
            "stopped" if error else
            "ok"
        )
        failed_step = len(done) + 1 if error and len(done) < total else None
        detail = {"intent_seq": intent, "runtime": self.engine._runtime_id, "status": status,
                  "completed": done, "total": total, "failed_step": failed_step,
                  "remaining": total - len(done) - (failed_step is not None)}
        receipt = {"status": status, "completed_audit_sequences": done, "failed_step": detail["failed_step"],
                   "error_code": error, "remaining": detail["remaining"]}
        if verified and status == "ok":
            detail["verified"] = receipt["verified"] = True
            if verification is not None:
                detail["instance"] = receipt["instance"] = verification
        if inverse_targets is not None:
            remaining = inverse_targets[len(done):]
            detail["unrestored_edit_sequences"] = receipt["unrestored_edit_sequences"] = remaining
        try:
            seq = self.store.append("outcome", decision="ALLOW", outcome=status, error_code=error, rule_id="GROUP",
                                    detail=detail, duration_ms=int((self.clock() - started) * 1000), **self.base)
        except Exception:
            self.engine._audit_failure()
            return tool_error("OUTCOME_UNRECORDED", "Group progress could not be recorded. Agents were suspended.",
                              intent_seq=intent)
        if unknown:
            self.engine._audit_failure()
            return tool_error(error, "Group progress is uncertain. Agents were suspended. Inspect the audit log.",
                              audit_seq=seq)
        result = tool_result(dict(receipt, group_audit_seq=seq))
        try:
            self._current()
        except ToolFailure as exc:
            return tool_error(exc.code, "Authorization changed before group result delivery. Inspect the audit log.")
        return result

    def write(self, tool, args, meta):
        steps = args["steps"]
        if any(not 0 <= step["value"] <= 1 for step in steps):
            raise ToolFailure("INVALID_ARGS", "Every scalar must be a finite number from 0 to 1.")
        if len({(step["path"], step["name"]) for step in steps}) != len(steps):
            raise ToolFailure("INVALID_ARGS", "Each operator and parameter pair must be distinct.")
        if not self.engine.policy.approvals:
            raise ToolFailure("APPROVAL_UNAVAILABLE", "Disposable scalar groups require an owner approval.")
        preview, stack, targets = self.main(lambda: self._plan(steps))
        stop, sha = self._approve(tool, args, meta, targets, stack,
                                  {"steps": preview, "scope": "disposable evaluation"},
                                  "disposable scalar evaluation needs review of the ordered before and after values")
        if stop is not None:
            return stop
        started = self.clock()
        intent = self._intent({"runtime": self.engine._runtime_id, "review_sha256": sha, "steps": len(steps)})
        error, unknown, done = None, False, []
        for index, (step, row) in enumerate(zip(steps, preview), 1):
            try:
                self._current()
                self._check_deadline(started + DISPATCH_S)
                seq, stack, error, unknown = self._write_step(
                    intent, index, step, row, stack, started + DISPATCH_S,
                    (steps, preview) if index == 1 else None)
            except (ToolFailure, AuditUnavailable) as exc:
                error = exc.code if isinstance(exc, ToolFailure) else "AUDIT_UNAVAILABLE"
            except Exception:
                error, unknown = "OUTCOME_UNKNOWN", True
            if error:
                break
            done.append(seq)
        return self._finish(intent, started, done, len(steps), error, unknown)

    def _approve(self, tool, args, meta, targets, stack, review, reason):
        self._base_targets(targets)
        try:
            text, sha = APR.digest("approval review", review)
            stack_sha = APR.digest("group native undo history", stack)[1]
        except APR.ApprovalError as exc:
            raise ToolFailure(exc.code, exc.message) from None
        facts = APR.target_facts(targets) + [["review_sha256", sha], ["runtime_id", self.engine._runtime_id],
                                             ["native_history_sha256", stack_sha]]
        plan = {"policy_version": self.policy_version, "approval": {
            "reason": reason, "reasons": [reason], "rule": "GROUP", "facts": facts, "review": text}}
        supplied = (meta or {}).get("tdflow")
        given = supplied.get("approval_id") if isinstance(supplied, dict) else None
        self._current()
        stop = self.engine._approval_gate(tool, args, self.agent, self.base, plan,
                                          given if isinstance(given, str) else None)
        return stop, sha

    def _write_step(self, intent, index, step, row, stack, deadline, full):
        child = dict(self.base, tool="tdflow_set_parameters", targets=[["update", step["path"]]],
                     args_hmac=self.store.args_hmac(step), args_redacted=step)
        link = {"group_intent_seq": intent, "step": index, "group_step": step}
        seq = self.store.append("intent", decision="ALLOW", rule_id="GROUP", detail=link, **child)
        label = f"tdflow:{seq}"

        def apply():
            self._authorize(self._targets([step]))
            if full:
                steps, preview = full
                live, history, _ = self._plan(steps)
                if live != preview or history != stack:
                    raise ToolFailure("PRECONDITION_CHANGED", "The approved group or native history changed.")
            else:
                self.adapter.group_environment()
            if self.adapter.group_stack() != stack:
                raise ToolFailure("UNDO_CONFLICT", "Native history changed during the group.")
            res, before = self.adapter.group_scalar(step)
            self._authorize(res.targets)
            if before != row["before"]:
                raise ToolFailure("PRECONDITION_CHANGED", "A scalar target or value changed during the group.")
            self._check_deadline(deadline)
            self._current()
            try:
                detail = self.adapter.apply_group_scalar(step, res, label)
                _, after = self.adapter.group_scalar(step)
                expected = detail.get("stack")
                if after != row["after"] or expected != [label, *stack] or self.adapter.group_stack() != expected:
                    raise ValueError("Unverified scalar or history")
            except ToolFailure as exc:
                attempted = bool(exc.extra.get("rolled_back"))
                try:
                    restored = (attempted and self.adapter.group_stack() == stack
                                and self.adapter.group_scalar(step)[1] == before)
                except Exception:
                    restored = False
                if restored:
                    raise ToolFailure(exc.code, "TouchDesigner rejected and restored the scalar.",
                                      _audit={"rollback_verified": True}) from exc
                raise ToolFailure("OUTCOME_UNKNOWN", "A dispatched scalar change could not be verified.",
                                  _audit={"rollback_attempted": attempted}) from exc
            except Exception as exc:
                raise ToolFailure("OUTCOME_UNKNOWN", "A dispatched scalar change could not be verified.") from exc
            return dict(detail, group_before=before, group_after=after, group_before_stack=stack,
                        undo_runtime=self.engine._runtime_id)

        return self._record_step(seq, label, child, link, stack, apply)

    def _record_step(self, seq, label, child, link, stack, apply):
        detail, code, status = {}, None, "ok"
        try:
            detail = self.main(apply)
        except ToolFailure as exc:
            code, status = exc.code, "unknown" if exc.code == "OUTCOME_UNKNOWN" else "error"
            detail = exc.extra.get("_audit", {})
        except MainNotRun as exc:
            code, status = _main_code(exc), "aborted"
        except Exception:
            code, status = "OUTCOME_UNKNOWN", "unknown"
        try:
            oseq = self.store.append("outcome", decision="ALLOW", rule_id="GROUP", outcome=status, error_code=code,
                                     undo_label=label if status == "ok" else None,
                                     detail=dict(detail, **link, intent_seq=seq), **child)
        except Exception:
            return None, stack, "OUTCOME_UNRECORDED", True
        return oseq, detail.get("stack"), code, status == "unknown"

    def _child_tool(self, step):
        return "tdflow_set_parameters"

    def _recovery_records(self, group_seq):
        rows = self.store.events("seq=? AND agent_id=? AND tool=? AND kind='outcome' AND outcome IN ('ok','partial')",
                                 (group_seq, self.agent.id, self.write_tool), 1)
        group = _json(rows[0]["detail"]) if rows else {}
        if group.get("runtime") != self.engine._runtime_id or not group.get("completed"):
            raise ToolFailure("UNDO_CONFLICT", "The group has no recoverable prefix in this runtime.")
        sequences = group["completed"]
        recovered = self.store.events(
            "agent_id=? AND tool='tdflow_undo' AND rule_id='GROUP_UNDO' AND kind='outcome' AND outcome='ok' "
            "AND json_extract(detail, '$.group_audit_seq')=?", (self.agent.id, group_seq), len(sequences))
        undone = {_json(row["detail"])["undoes"] for row in recovered}
        remaining = [seq for seq in sequences if seq not in undone]
        if not remaining or remaining != sequences[:len(remaining)]:
            raise ToolFailure("UNDO_CONFLICT", "No intact completed prefix remains for this group.")
        records = []
        for index, seq in enumerate(reversed(remaining)):
            rows = self.store.events(
                "seq=? AND agent_id=? AND rule_id='GROUP' AND kind='outcome' AND outcome='ok'",
                (seq, self.agent.id), 1)
            detail = _json(rows[0]["detail"]) if rows else {}
            if (detail.get("group_intent_seq") != group["intent_seq"] or not detail.get("stack")
                    or detail.get("step") != len(remaining) - index or detail.get("reversible") != "td_undo"
                    or detail.get("undo_runtime") != self.engine._runtime_id or not detail.get("group_step")
                    or rows[0]["tool"] != self._child_tool(detail["group_step"])
                    or (records and records[-1]["detail"]["stack"][1:] != detail["stack"])):
                raise ToolFailure("UNDO_CONFLICT", "The complete native group recovery evidence is unavailable.")
            records.append(dict(rows[0], detail=detail))
        latest = self.engine.last_undoable(self.agent.id)
        if latest is None or latest["seq"] != records[0]["seq"]:
            raise ToolFailure("UNDO_CONFLICT", "The group's final change is no longer your newest reversible edit.")
        return records

    def _check_recovery(self, records):
        steps = [record["detail"]["group_step"] for record in records]
        preview, stack, targets = self._plan(steps, recovery=True)
        if (stack != records[0]["detail"]["stack"]
                or any(row["before"] != record["detail"]["group_after"] for row, record in zip(preview, records))):
            raise ToolFailure("UNDO_CONFLICT", "A scalar or the exact native history no longer matches the group.")
        return targets

    def recover(self, group_seq):
        records = self._recovery_records(group_seq)
        self._base_targets(self.main(lambda: self._check_recovery(records)))
        started = self.clock()
        intent = self._intent({"group_audit_seq": group_seq, "runtime": self.engine._runtime_id})
        done, error, unknown = [], None, False
        for index, rec in enumerate(records, 1):
            def guard():
                self._check_deadline(started + DISPATCH_S)
                self._check_recovery(records if index == 1 else [rec])
                self._check_deadline(started + DISPATCH_S)
            child = dict(self.base, tool="tdflow_undo")
            link = {"group_intent_seq": intent, "group_audit_seq": group_seq, "step": index}
            try:
                self._current()
                response = self.engine._undo(self.agent, rec["seq"], child, self.clock(), self.main, link, guard)
                result = response["structuredContent"]
                if response.get("isError"):
                    error, unknown = result["code"], result.get("outcome_state") == "unknown"
                    break
                if result.get("verified") is not True:
                    error, unknown = "UNDO_UNVERIFIED", True
                    break
                done.append(result["audit_seq"])
            except (ToolFailure, AuditUnavailable) as exc:
                error = exc.code if isinstance(exc, ToolFailure) else "AUDIT_UNAVAILABLE"
                break
            except Exception:
                error, unknown = "OUTCOME_UNKNOWN", True
                break
        return self._finish(intent, started, done, len(records), error, unknown, [rec["seq"] for rec in records],
                            verified=self.verify_recovery)
