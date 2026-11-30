"""TouchDesigner main-thread snapshots and exact inverses for disposable groups."""
from hashlib import sha256

import td

from tdflowmcp.approvals import canonical_args
from tdflowmcp.engine import ToolFailure
from tdflowmcp.interfaces import INTERFACE_DEFAULTS, INTERFACE_INPUT_COUNTS, INTERFACE_PORT_TYPES
from tdflowmcp.network_layout import MAX_EDGES, MAX_NODES
from tdflowmcp.patterns import PATTERN_DEFAULTS, PATTERN_INPUT_COUNTS, PATTERN_MAX_NODES, PATTERN_MAX_WIRES, PATTERN_SIZE
from tdflowmcp.templates import TEMPLATE_DEFAULTS, TEMPLATE_INPUT_COUNTS
from tdflowmcp.topology import CHILD_TOOLS, CONFIG_DEFAULTS, FACTORY_FLAGS, INPUT_COUNTS
from tdflowmcp_td import custompars

# Observed factory expressions on the supported Windows build. The pilot never
# writes, evaluates or authorizes edits to these fields, and keeps export off.
FACTORY_EXPRESSIONS = {"constantCHOP": {"rate": "me.time.rate", "autoexportroot": "parent()"},
                       "mathCHOP": {"autoexportroot": "parent()"},
                       "nullCHOP": {"autoexportroot": "parent()"}}
PORT_FACTORY_EXPRESSIONS = {kind: ({"label": "me.name", "autoexportroot": "parent()"} if kind.endswith("CHOP")
                                    else {"label": "me.name"}) for kind in INTERFACE_PORT_TYPES}


def _ineligible():
    return ToolFailure("GROUP_INELIGIBLE", "The enrolled topology network contains state outside the disposable pilot.")


def _flags(op):
    return {name: bool(getattr(op, name)) for name in FACTORY_FLAGS if hasattr(op, name)}


def _constant_parameters(op, names, *, allow_custom=False, port_factory=False):
    values = {}
    factory = (PORT_FACTORY_EXPRESSIONS if port_factory else FACTORY_EXPRESSIONS).get(op.OPType, {})
    for par in op.pars():
        if par.isCustom:
            if allow_custom:
                continue
            raise _ineligible()
        mode = str(par.mode).split(".")[-1]
        if par.name in factory:
            if mode != "EXPRESSION" or not par.isDefault or par.expr != factory[par.name]:
                raise _ineligible()
            continue
        if mode != "CONSTANT":
            raise _ineligible()
        if par.name in names:
            value = par.val
            styles = ("XYZW",) if (op.OPType, par.name) == ("transformSOP", "tx") else ("Float", "RGB", "RGBA")
            if par.style not in styles or type(value) not in (int, float) or not 0 <= value <= 1:
                raise _ineligible()
            values[par.name] = float(value)
        elif op.OPType == "transformSOP" and par.name in ("ty", "tz"):
            # TouchDesigner clears isDefault on the entire Translate tuple when X changes.
            if par.style != "XYZW" or par.val != 0.0 or par.default != 0.0:
                raise _ineligible()
        elif port_factory and op.OPType == "inCHOP" and par.name == "timeslice":
            # Creation enables Time Slice even though the native Reset default is Off on this build.
            if par.style != "Toggle" or not par.val or par.default:
                raise _ineligible()
        elif not par.isDefault:
            raise _ineligible()
    if set(values) != set(names):
        raise _ineligible()
    return values


class NativeTopology:
    tag = "tdflowtopology"
    input_counts = INPUT_COUNTS
    defaults = CONFIG_DEFAULTS
    max_wires = 6

    def __init__(self, adapter, root):
        self.adapter = adapter
        self.root = root
        parent = td.op(root) if root else None
        self.parent_id = (int(parent.id) if parent is not None and parent.OPType == "baseCOMP"
                          and self.tag in parent.tags else None)

    @staticmethod
    def _ports(op, direction):
        for name in (direction + "Connectors", direction + "COMPConnectors"):
            for connector in getattr(op, name, ()):
                yield connector, name.endswith("COMPConnectors")

    def _root(self, parent):
        if parent != self.root or self.parent_id is None:
            raise _ineligible()
        self.adapter.group_environment(topology_root=parent)
        root = self.adapter._op(parent, "evaluation network")
        flags, comment = _flags(root), root.comment or ""
        if (root.path != parent or root.OPType != "baseCOMP" or int(root.id) != self.parent_id
                or set(root.tags) != {self.tag} or root.storage or flags != FACTORY_FLAGS or comment
                or any(port.connections for direction in ("input", "output") for port, _ in self._ports(root, direction))):
            raise _ineligible()
        _constant_parameters(root, ())
        return root, flags, comment

    def snapshot(self, parent):
        root, flags, comment = self._root(parent)
        children = root.children
        if len(children) > 6:
            raise _ineligible()
        return dict(parent=parent, parent_id=self.parent_id, parent_flags=flags, parent_comment=comment,
                    **self._network(children))

    def _network(self, children, *, nested=False):
        nodes = {}
        for op in children:
            kind = op.OPType
            if (kind not in self.input_counts or op.tags or op.storage or (op.isCHOP and op.export)
                    or (not nested and op.isCOMP and op.children)):
                raise _ineligible()
            values = self._values(op)
            if kind == "tableDAT" and op.text != "\r\n":
                raise _ineligible()
            nodes[op.path] = {"id": int(op.id), "type": kind, "values": values,
                              "position": [int(op.nodeX), int(op.nodeY)], "comment": op.comment or "",
                              "flags": _flags(op)}
        observed = {"input": set(), "output": set()}
        for op in children:
            for direction, edges in observed.items():
                for port, component in self._ports(op, direction):
                    peers = port.connections
                    if len(peers) > self.max_wires or (direction == "input" and len(peers) > 1):
                        raise _ineligible()
                    for peer in peers:
                        other = peer.owner
                        if (component or other.path not in nodes or int(other.id) != nodes[other.path]["id"]
                                or op.family not in ("TOP", "CHOP", "SOP") or other.family != op.family):
                            raise _ineligible()
                        endpoints = ((other.path, int(peer.index), op.path, int(port.index)) if direction == "input" else
                                     (op.path, int(port.index), other.path, int(peer.index)))
                        edges.add(endpoints)
        if observed["input"] != observed["output"] or len(observed["input"]) > self.max_wires:
            raise _ineligible()
        return {"nodes": nodes, "wires": [list(wire) for wire in sorted(observed["input"])]}

    def _values(self, op):
        return _constant_parameters(op, self.defaults.get(op.OPType, {}))

    def matches(self, expected, stack):
        try:
            return self.adapter.group_stack() == stack and self.snapshot(expected["parent"]) == expected
        except Exception:
            return False

    def resolve(self, step):
        kind = step["kind"]
        if kind == "create":
            args = {"parent": step["parent"], "name": step["path"].rsplit("/", 1)[1],
                    "type": step["type"], "x": step["x"], "y": step["y"]}
        elif kind == "configure":
            args = {"path": step["path"], "values": step["values"]}
        else:
            args = {key: step[key] for key in ("src", "dst", "src_index", "dst_index")}
        tool = self.adapter.topology_tools.get(CHILD_TOOLS[kind])
        resolution = self._resolve_step(tool, args, step)
        if (resolution.context.get("validation_failure") or any(t.action == "execute" for t in resolution.targets)
                or (kind == "wire" and resolution.context["dst"].inputConnectors[step["dst_index"]].connections)):
            raise _ineligible()
        return tool, args, resolution

    def _resolve_step(self, tool, args, step):
        return self.adapter.resolve(tool, args)

    def undo(self, detail):
        if not self.matches(detail["topology_after"], detail["stack"]):
            raise ToolFailure("UNDO_CONFLICT", "The exact topology or native undo history changed.")
        try:
            td.ui.undo.undo()
            return {"undone": True, "verified": self.matches(detail["topology_before"], detail["group_before_stack"])}
        except Exception as exc:
            raise ToolFailure("OUTCOME_UNKNOWN", "TouchDesigner could not confirm topology recovery.") from exc


class NativeTemplate(NativeTopology):
    tag = "tdflowtemplate"
    input_counts = TEMPLATE_INPUT_COUNTS
    defaults = TEMPLATE_DEFAULTS
    profile = "template"
    max_nested = 3

    def snapshot(self, parent, paths=()):
        root, flags, comment = self._root(parent)
        direct = root.children
        allowed = set(paths)
        if len(direct) > 1 or any(op.path not in allowed or op.OPType != "baseCOMP" for op in direct):
            raise _ineligible()
        nested = direct[0].children if direct else []
        if len(nested) > self.max_nested or any(op.path not in allowed or op.isCOMP for op in nested):
            raise _ineligible()
        if any(len(op.outputConnectors) != 1 for op in nested):
            raise _ineligible()
        state = dict(parent=parent, parent_id=self.parent_id, parent_flags=flags, parent_comment=comment,
                     template=True, **self._network([*direct, *nested], nested=True))
        if self.profile != "template":
            state[self.profile] = True
        return state

    def matches(self, expected, stack):
        try:
            return self.adapter.group_stack() == stack and self.snapshot(expected["parent"], expected["nodes"]) == expected
        except Exception:
            return False


class NativePattern(NativeTemplate):
    tag = "tdflowpattern"
    input_counts = PATTERN_INPUT_COUNTS
    defaults = PATTERN_DEFAULTS
    profile = "pattern"
    max_nested = PATTERN_MAX_NODES
    max_wires = PATTERN_MAX_WIRES

    def _network(self, children, *, nested=False):
        result = super()._network(children, nested=nested)
        if any((int(op.nodeWidth), int(op.nodeHeight)) != PATTERN_SIZE for op in children if not op.isCOMP):
            raise _ineligible()
        return result


class NativeInterface(NativeTemplate):
    tag = "tdflowinterface"
    input_counts = {"baseCOMP": 0, **INTERFACE_INPUT_COUNTS}
    defaults = INTERFACE_DEFAULTS
    profile = "interface"
    max_wires = 2

    def _values(self, op):
        return _constant_parameters(op, self.defaults.get(op.OPType, {}), allow_custom=op.isCOMP,
                                    port_factory=op.OPType in INTERFACE_PORT_TYPES)

    def _network(self, children, *, nested=False):
        result = super()._network(children, nested=nested)
        result.update(definition=None, control_state=None, inputs=[], outputs=[])
        instance = next((op for op in children if op.isCOMP), None)
        if instance is None:
            return result
        pages = instance.customPages
        if len(pages) != 1 or len(pages[0].pars) != 1:
            raise _ineligible()
        page = pages[0]
        control = page.pars[0]
        result["definition"] = dict(custompars.snapshot(instance, page.name, [control.name]), page=page.name)
        if control.defaultExpr or control.defaultBindExpr:
            raise _ineligible()
        result["control_state"] = {"enabled": bool(control.enable), "start_section": bool(control.startSection),
                                   "clamp_min": bool(control.clampMin), "clamp_max": bool(control.clampMax),
                                   "hard_range": [float(control.min), float(control.max)]}
        for direction, connectors, attribute in (("inputs", instance.inputConnectors, "inOP"),
                                                  ("outputs", instance.outputConnectors, "outOP")):
            if len(connectors) > 1:
                raise _ineligible()
            for connector in connectors:
                port = getattr(connector, attribute)
                if (connector.connections or port is None or port.path not in result["nodes"]
                        or int(port.id) != result["nodes"][port.path]["id"] or port.OPType not in INTERFACE_PORT_TYPES):
                    raise _ineligible()
                result[direction].append({"index": int(connector.index), "path": port.path, "type": port.OPType})
        if any((int(op.nodeWidth), int(op.nodeHeight)) != PATTERN_SIZE for op in children if not op.isCOMP):
            raise _ineligible()
        return result

    def _resolve_step(self, tool, args, step):
        if step["kind"] == "create":
            if step["type"] in INTERFACE_PORT_TYPES:
                return self.adapter._resolve_create(args, managed_port=True)
            if step.get("definition"):
                resolution = self.adapter.resolve(tool, args)
                resolution.context["stock_definition"] = step["definition"]
                return resolution
        return self.adapter.resolve(tool, args)


class NativeLayout(NativeTopology):
    tag = "tdflowlayout"
    input_counts = INPUT_COUNTS | TEMPLATE_INPUT_COUNTS
    defaults = TEMPLATE_DEFAULTS
    max_wires = MAX_EDGES

    def snapshot(self, parent):
        self.adapter.refresh_protected(strict=True)
        root, flags, comment = self._root(parent)
        children = root.children
        if len(children) > MAX_NODES:
            raise _ineligible()
        network = self._network(children)
        for op in children:
            network["nodes"][op.path]["size"] = [int(op.nodeWidth), int(op.nodeHeight)]
        return dict(parent=parent, parent_id=self.parent_id, parent_flags=flags, parent_comment=comment, **network)

    @staticmethod
    def _digest(snapshot):
        return sha256(canonical_args(snapshot).encode("utf-8")).hexdigest()

    def matches(self, parent, digest, stack):
        try:
            return self.adapter.group_stack() == stack and self._digest(self.snapshot(parent)) == digest
        except Exception:
            return False

    def apply(self, before, moves, label, stack):
        parent = before["parent"]
        nodes = before["nodes"]
        changes = {row["path"]: row["after"] for row in moves}
        if any(nodes.get(row["path"], {}).get("position") != row["before"] for row in moves):
            raise ToolFailure("PRECONDITION_CHANGED", "The reviewed coordinates changed.")
        after = dict(before, nodes={path: dict(node, position=changes.get(path, node["position"]))
                                    for path, node in nodes.items()})
        before_hash, after_hash = self._digest(before), self._digest(after)
        wanted_history = [label, *stack]

        def change_positions():
            for path, (x, y) in changes.items():
                op = self.adapter._op(path)
                op.nodeX, op.nodeY = x, y

        try:
            self.adapter._mutate(label, change_positions)
            if self.matches(parent, after_hash, wanted_history):
                return {"layout_path": parent, "layout_before": before_hash, "layout_after": after_hash,
                        "layout_moved_paths": list(changes), "stack": wanted_history}
        except Exception:
            pass         # The exact state and history below decide whether a dispatch can be accounted for.
        try:
            if self.adapter.group_stack() == wanted_history:
                td.ui.undo.undo()
        except Exception:
            pass
        if self.matches(parent, before_hash, stack):
            raise ToolFailure("LAYOUT_RESTORED", "The position change did not verify. Original state was verified.")
        raise ToolFailure("OUTCOME_UNKNOWN", "TouchDesigner could not verify the position change or restore it.")

    def undo(self, detail):
        parent = detail["layout_path"]
        before = detail["layout_before"]
        prior = detail["group_before_stack"]
        if not self.matches(parent, detail["layout_after"], detail["stack"]):
            raise ToolFailure("UNDO_CONFLICT", "The exact layout or native history changed.")
        td.ui.undo.undo()
        return {"undone": True, "verified": self.matches(parent, before, prior)}
