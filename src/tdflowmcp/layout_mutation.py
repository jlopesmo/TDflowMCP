"""Exact, approval-gated layout changes using one native history entry."""
from tdflowmcp.engine import ToolFailure
from tdflowmcp.grouped_mutation import APPLY_LAYOUT, DISPATCH_S, PLAN_MS, _Group
from tdflowmcp.policy import Target
from tdflowmcp.store import AuditUnavailable


class LayoutGroup(_Group):
    write_tool = APPLY_LAYOUT
    verify_recovery = True

    def _layout_targets(self, reads, moves=()):
        targets = []
        for action, paths in (("read", reads), ("update", moves)):
            for path in paths:
                protected, ancestor = self.adapter.path_facts(path)
                targets.append(Target(action, path, protected=protected, ancestor_of=ancestor,
                                      change="position" if action == "update" else ""))
        return targets

    def _readable(self, targets):
        return self.engine.policy.filter_readable(self._current(), targets)[0]

    def _preview(self, args):
        deadline = self.clock() + PLAN_MS / 1000
        parent = args["path"]
        requested = sorted(set(args.get("nodes", ())) | set(args.get("anchors", ())))
        self._authorize(self._layout_targets([parent, *requested]))
        reads = self.adapter.layout_scope(parent, self._readable)
        plan = self.adapter.layout_view(args, self._readable)
        if plan["preview_sha256"] != args["expected_sha256"]:
            raise ToolFailure("PRECONDITION_CHANGED", "The visible layout changed. Request a new preview.")
        rows = plan["nodes"]
        moves = [row for row in rows if row["before"] != row["after"]]
        if not moves:
            raise ToolFailure("LAYOUT_NO_CHANGE", "The plan has no position changes.")
        targets = self._layout_targets(reads, [row["path"] for row in moves])
        self._authorize(targets)
        native = self.adapter.layout.snapshot(parent)
        stack = self.adapter.group_stack()
        if len(stack) >= 50:
            raise ToolFailure("UNDO_CONFLICT", "The bounded native history has insufficient room for this layout.")
        self._check_deadline(deadline)
        return plan, moves, reads, targets, stack, native

    def write(self, tool, args, meta):
        if not self.engine.policy.approvals:
            raise ToolFailure("APPROVAL_UNAVAILABLE", "Layout changes require an owner approval.")
        plan, moves, reads, targets, stack, _ = self.main(lambda: self._preview(args))
        stop, sha = self._approve(tool, args, meta, targets, stack, plan,
                                  "review the exact network positions before and after this change")
        if stop is not None:
            return stop
        started = self.clock()
        intent = self._intent({"runtime": self.engine._runtime_id, "review_sha256": sha, "steps": 1})
        step = {"layout_path": args["path"], "preview_sha256": plan["preview_sha256"]}
        child = dict(self.base, targets=[[t.action, t.path] for t in targets if t.action == "update"],
                     args_hmac=self.store.args_hmac(step), args_redacted=step)
        link = {"group_intent_seq": intent, "step": 1, "group_step": step}
        try:
            seq = self.store.append("intent", decision="ALLOW", rule_id="GROUP", detail=link, **child)
        except AuditUnavailable:
            return self._finish(intent, started, [], 1, "AUDIT_UNAVAILABLE", False)
        label = f"tdflow:{seq}"

        def apply():
            current, _, _, current_targets, history, native = self._preview(args)
            if current != plan or current_targets != targets or history != stack:
                raise ToolFailure("PRECONDITION_CHANGED", "The reviewed positions, scope or native history changed.")
            self._check_deadline(started + DISPATCH_S)
            self._authorize(targets)
            detail = self.adapter.layout.apply(native, moves, label, stack)
            return dict(detail, layout_read_paths=reads, undo_runtime=self.engine._runtime_id,
                        reversible="td_undo", group_before_stack=stack)

        outcome, _, error, unknown = self._record_step(seq, label, child, link, stack, apply)
        return self._finish(intent, started, [] if error else [outcome], 1, error, unknown, verified=True)

    def _child_tool(self, step):
        return APPLY_LAYOUT

    def _check_recovery(self, records):
        detail = records[0]["detail"]
        reads, moves = detail.get("layout_read_paths"), detail.get("layout_moved_paths")
        parent = detail.get("layout_path")
        history, prior = detail.get("stack"), detail.get("group_before_stack")
        digests = [detail.get(key) for key in ("layout_before", "layout_after")]
        if (not isinstance(reads, list) or not reads or not isinstance(parent, str) or reads[0] != parent
                or not isinstance(moves, list) or not moves or any(not isinstance(path, str) for path in reads + moves)
                or not set(moves) <= set(reads) - {parent}
                or not isinstance(history, list) or not history or history[1:] != prior
                or any(not isinstance(digest, str) or len(digest) != 64 for digest in digests)):
            raise ToolFailure("UNDO_CONFLICT", "The exact layout recovery record is incomplete.")
        targets = self._layout_targets(reads, moves)
        self._authorize(targets)
        if self.adapter.layout_scope(parent, self._readable) != reads:
            raise ToolFailure("UNDO_CONFLICT", "The enrolled layout membership changed.")
        if not self.adapter.layout.matches(parent, detail["layout_after"], history):
            raise ToolFailure("UNDO_CONFLICT", "The exact layout or native history changed.")
        return targets
