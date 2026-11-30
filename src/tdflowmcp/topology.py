"""Reviewed topology plans for one empty, owner-enrolled disposable network."""
from dataclasses import replace
import re
from tdflowmcp.engine import ToolFailure
from tdflowmcp.grouped_mutation import BUILD, DISPATCH_S, PLAN_MS, _Group
from tdflowmcp.policy import Target
from tdflowmcp.store import AuditUnavailable

# Fixed input counts and positive constant configuration rules for the stock recipes.
# DAT and COMP recipes have no wiring or editable parameters in this pilot.
INPUT_COUNTS = {"constantTOP": 0, "levelTOP": 1, "nullTOP": 1, "overTOP": 2,
                "constantCHOP": 0, "nullCHOP": 1, "gridSOP": 0, "nullSOP": 1,
                "tableDAT": 0, "baseCOMP": 0}
CONFIG_DEFAULTS = {"constantTOP": {"colorr": 1.0, "colorg": 1.0, "colorb": 1.0, "alpha": 1.0},
                   "levelTOP": {"opacity": 1.0}}
CHILD_TOOLS = {"create": "tdflow_create_operator", "configure": "tdflow_set_parameters", "wire": "tdflow_connect"}
FACTORY_FLAGS = {"allowCooking": True, "bypass": False, "lock": False, "display": False, "render": False, "viewer": False}


def compile_plan(args, *, input_counts=INPUT_COUNTS, config_defaults=CONFIG_DEFAULTS, max_operations=12):
    parent = args["parent"]
    kinds = {}
    creates, configurations, wires = [], [], []
    for index, node in enumerate(args["nodes"]):
        name, kind = node["name"], node["type"]
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", name) or name in kinds or kind not in input_counts:
            raise ToolFailure("GROUP_INELIGIBLE", "Use distinct node names and the listed stock topology types.")
        kinds[name] = (kind, index)
        path = parent + "/" + name
        creates.append({"kind": "create", "parent": parent, "path": path, "type": kind, "x": index * 220, "y": 0})
        defaults = config_defaults.get(kind, {})
        values = node.get("values", {})
        if any(key not in defaults or not 0 <= value <= 1 or value == defaults[key] for key, value in values.items()):
            raise ToolFailure("GROUP_INELIGIBLE", "Use changed values from 0 to 1 for eligible built-in constants.")
        if values:
            configurations.append({"kind": "configure", "parent": parent, "path": path,
                                   "before": {key: defaults[key] for key in sorted(values)},
                                   "values": {key: float(values[key]) for key in sorted(values)}})

    occupied = set()
    for wire in args.get("wires", ()):
        src, dst = wire["src"], wire["dst"]
        si, di = wire["src_index"], wire["dst_index"]
        src_type, src_order = kinds.get(src, ("", 0))
        dst_type, dst_order = kinds.get(dst, ("", 0))
        family = next((family for family in ("TOP", "CHOP", "SOP") if dst_type.endswith(family)), None)
        if (not family or not src_type.endswith(family) or src_order >= dst_order or si != 0
                or not 0 <= di < input_counts[dst_type] or (dst, di) in occupied):
            raise ToolFailure("GROUP_INELIGIBLE", "Wires need compatible planned nodes in upstream-first order and an exact empty input index.")
        occupied.add((dst, di))
        wires.append({"kind": "wire", "parent": parent, "src": parent + "/" + src, "dst": parent + "/" + dst,
                      "src_index": si, "dst_index": di})
    steps = creates + configurations + wires
    if len(steps) > max_operations:
        raise ToolFailure("GROUP_LIMIT", f"A topology plan supports at most {max_operations} operations.")
    return steps


def expected_after(before, observed, step, defaults=CONFIG_DEFAULTS):
    nodes = dict(before["nodes"])
    wires = list(before["wires"])
    kind = step["kind"]
    if kind == "create":
        path = step["path"]
        created = observed["nodes"][path]
        if (path in nodes or created["type"] != step["type"] or created["comment"] or created["flags"] != FACTORY_FLAGS
                or created["values"] != defaults.get(step["type"], {})
                or created["position"] != [step["x"], step["y"]]
                or any(node["id"] == created["id"] for node in nodes.values())):
            raise ValueError("Unexpected created operator")
        nodes[path] = created
    elif kind == "configure":
        path = step["path"]
        values = nodes[path]["values"]
        if any(values[key] != value for key, value in step["before"].items()):
            raise ValueError("Unexpected parameter precondition")
        nodes[path] = dict(nodes[path], values=dict(values, **step["values"]))
    else:
        wires.append([step[key] for key in ("src", "src_index", "dst", "dst_index")])
    return dict(before, nodes=nodes, wires=sorted(wires))


class TopologyGroup(_Group):
    write_tool = BUILD
    verify_recovery = True
    defaults = CONFIG_DEFAULTS
    approval_reason = "disposable topology evaluation requires one review of the complete ordered plan"

    def _native_for(self, parent):
        return self.adapter.topology

    def _snapshot(self, parent, paths=()):
        return self._native_for(parent).snapshot(parent)

    def _child_tool(self, step):
        return CHILD_TOOLS.get(step.get("kind")) if isinstance(step, dict) else None

    def _authorize(self, targets):
        # Called only inside a main-thread step. Child audit arguments are built from pure targets.
        live = []
        for target in targets:
            protected, ancestor = self.adapter.path_facts(target.path)
            live.append(replace(target, protected=protected, ancestor_of=ancestor))
        super()._authorize(live)

    def _effects(self, step, *, inverse=False):
        kind = step["kind"]
        if kind == "create":
            path = step["path"]
            effect = Target("delete", path, change="delete") if inverse else self._create_effect(step)
            return [Target("read", path), effect]
        if kind == "configure":
            path = step["path"]
            return [Target("read", path), *(Target("update", path, change="param", param=name)
                                                   for name in step["values"])]
        return [Target("read", step["src"]), Target("read", step["dst"]), Target("update", step["dst"], change="wire")]

    def _create_effect(self, step):
        return Target("create", step["path"], op_type=step["type"], exists=False)

    def _plan_topology(self, parent, steps):
        deadline = self.clock() + PLAN_MS / 1000
        forward = [Target("read", parent), *(target for step in steps for target in self._effects(step))]
        inverses = [target for step in steps for target in self._effects(step, inverse=True)]
        self._authorize(forward)
        self._authorize(inverses)
        before = self._snapshot(parent)
        if before["nodes"] or before["wires"]:
            raise ToolFailure("GROUP_INELIGIBLE", "The enrolled evaluation network must be empty before construction.")
        stack = self.adapter.group_stack()
        if len(stack) + len(steps) > 50:
            raise ToolFailure("UNDO_CONFLICT", "The bounded native history has insufficient room for this group.")
        self._check_deadline(deadline)
        self._current()
        return before, stack, forward + inverses

    def _compile(self, args):
        return compile_plan(args), {"scope": "empty disposable evaluation network"}

    def write(self, tool, args, meta):
        if not self.engine.policy.approvals:
            raise ToolFailure("APPROVAL_UNAVAILABLE", "Disposable topology groups require an owner approval.")
        steps, preview = self._compile(args)
        parent = args["parent"]
        state, stack, targets = self.main(lambda: self._plan_topology(parent, steps))
        preview = dict(preview, steps=steps, parent=parent, parent_id=state["parent_id"], factory_flags=FACTORY_FLAGS,
                       parent_flags=state["parent_flags"], parent_comment=state["parent_comment"])
        stop, sha = self._approve(tool, args, meta, targets, stack, preview, self.approval_reason)
        if stop is not None:
            return stop
        started = self.clock()
        intent = self._intent({"runtime": self.engine._runtime_id, "review_sha256": sha, "steps": len(steps)})
        done, error, unknown = [], None, False
        for index, step in enumerate(steps, 1):
            try:
                self._current()
                self._check_deadline(started + DISPATCH_S)
                seq, stack, state, error, unknown = self._dispatch(
                    intent, index, step, state, stack, started + DISPATCH_S, steps if index == 1 else None)
            except (ToolFailure, AuditUnavailable) as exc:
                error = exc.code if isinstance(exc, ToolFailure) else "AUDIT_UNAVAILABLE"
            except Exception:
                error, unknown = "OUTCOME_UNKNOWN", True
            if error:
                break
            done.append(seq)
        verification = None
        if error is None:
            try:
                verification = self._verification(preview, state)
            except Exception:
                error, unknown = "OUTCOME_UNKNOWN", True
        return self._finish(intent, started, done, len(steps), error, unknown, verified=True, verification=verification)

    def _verification(self, _preview, _state):
        return None

    def _dispatch(self, intent, index, step, before, stack, deadline, full):
        parent = before["parent"]
        topology = self._native_for(parent)
        effects = self._effects(step)
        child = dict(self.base, tool=self._child_tool(step), targets=[[t.action, t.path] for t in effects],
                     args_hmac=self.store.args_hmac(step), args_redacted=step)
        link = {"group_intent_seq": intent, "step": index, "group_step": step}
        seq = self.store.append("intent", decision="ALLOW", rule_id="GROUP", detail=link, **child)
        label = f"tdflow:{seq}"
        verified_state = None

        def apply():
            nonlocal verified_state
            try:
                self._authorize([Target("read", parent),
                                 *(Target("read", path) for path in before["nodes"]), *self._effects(step)])
                self._authorize(self._effects(step, inverse=True))
                if full:
                    live, history, _ = self._plan_topology(parent, full)
                else:
                    live, history = self._snapshot(parent, before["nodes"]), self.adapter.group_stack()
                if live != before or history != stack:
                    raise ToolFailure("PRECONDITION_CHANGED", "The verified topology or native history changed.")
                tool, args, resolution = topology.resolve(step)
                self._authorize(resolution.targets)
                self._check_deadline(deadline)
                self._current()
            except ToolFailure:
                raise
            except Exception as exc:
                raise ToolFailure("PRECONDITION_CHANGED", "The topology preconditions could not be verified.") from exc
            try:
                detail = self.adapter.execute(tool, args, resolution, label, None)["_audit"]
                paths = set(before["nodes"])
                if step["kind"] == "create":
                    paths.add(step["path"])
                after = self._snapshot(parent, paths)
                if (after != self._expected_after(before, after, step) or detail.get("stack") != [label, *stack]
                        or self.adapter.group_stack() != [label, *stack]):
                    raise ValueError("Unverified topology or native history")
            except ToolFailure as exc:
                if exc.extra.get("rolled_back") and topology.matches(before, stack):
                    raise ToolFailure(exc.code, "TouchDesigner rejected and restored the topology step.",
                                      _audit={"rollback_verified": True}) from exc
                raise ToolFailure("OUTCOME_UNKNOWN", "A dispatched topology change could not be verified.") from exc
            except Exception as exc:
                raise ToolFailure("OUTCOME_UNKNOWN", "A dispatched topology change could not be verified.") from exc
            verified_state = after
            return dict(detail, topology_before=before, topology_after=after, group_before_stack=stack,
                        undo_runtime=self.engine._runtime_id)

        seq, next_stack, error, unknown = self._record_step(seq, label, child, link, stack, apply)
        return seq, next_stack, verified_state, error, unknown

    def _expected_after(self, before, after, step):
        return expected_after(before, after, step, self.defaults)

    def _check_recovery(self, records):
        deadline = self.clock() + PLAN_MS / 1000
        latest = records[0]["detail"]
        state, stack = latest["topology_after"], latest["stack"]
        targets = [Target("read", state["parent"]), *(Target("read", path) for path in state["nodes"])]
        for record in records:
            targets.extend(self._effects(record["detail"]["group_step"], inverse=True))
        self._authorize(targets)
        for later, earlier in zip(records, records[1:]):
            if later["detail"]["topology_before"] != earlier["detail"]["topology_after"]:
                raise ToolFailure("UNDO_CONFLICT", "The recorded topology states are not consecutive.")
        if not self._native_for(state["parent"]).matches(state, stack):
            raise ToolFailure("UNDO_CONFLICT", "The verified topology or native history changed.")
        self._check_deadline(deadline)
        self._current()
        return targets
