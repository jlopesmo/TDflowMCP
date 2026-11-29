"""TouchDesigner main-thread snapshots and exact inverses for the disposable topology pilot."""
import td

from tdflowmcp.engine import ToolFailure
from tdflowmcp.templates import TEMPLATE_DEFAULTS, TEMPLATE_INPUT_COUNTS
from tdflowmcp.topology import CHILD_TOOLS, CONFIG_DEFAULTS, FACTORY_FLAGS, INPUT_COUNTS

# Observed factory expressions on the supported Windows build. The pilot never
# writes, evaluates or authorizes edits to these fields, and keeps export off.
FACTORY_EXPRESSIONS = {"constantCHOP": {"rate": "me.time.rate", "autoexportroot": "parent()"},
                       "mathCHOP": {"autoexportroot": "parent()"},
                       "nullCHOP": {"autoexportroot": "parent()"}}


def _ineligible():
    return ToolFailure("GROUP_INELIGIBLE", "The enrolled topology network contains state outside the disposable pilot.")


def _flags(op):
    return {name: bool(getattr(op, name)) for name in FACTORY_FLAGS if hasattr(op, name)}


def _constant_parameters(op, names):
    values = {}
    factory = FACTORY_EXPRESSIONS.get(op.OPType, {})
    for par in op.pars():
        if par.isCustom:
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
            if par.style not in ("Float", "RGB", "RGBA") or type(value) not in (int, float) or not 0 <= value <= 1:
                raise _ineligible()
            values[par.name] = float(value)
        elif not par.isDefault:
            raise _ineligible()
    if set(values) != set(names):
        raise _ineligible()
    return values


class NativeTopology:
    tag = "tdflowtopology"
    input_counts = INPUT_COUNTS
    defaults = CONFIG_DEFAULTS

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
            values = _constant_parameters(op, self.defaults.get(kind, {}))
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
                    if len(peers) > 6 or (direction == "input" and len(peers) > 1):
                        raise _ineligible()
                    for peer in peers:
                        other = peer.owner
                        if (component or other.path not in nodes or int(other.id) != nodes[other.path]["id"]
                                or op.family not in ("TOP", "CHOP", "SOP") or other.family != op.family):
                            raise _ineligible()
                        endpoints = ((other.path, int(peer.index), op.path, int(port.index)) if direction == "input" else
                                     (op.path, int(port.index), other.path, int(peer.index)))
                        edges.add(endpoints)
        if observed["input"] != observed["output"] or len(observed["input"]) > 6:
            raise _ineligible()
        return {"nodes": nodes, "wires": [list(wire) for wire in sorted(observed["input"])]}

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
        resolution = self.adapter.resolve(tool, args)
        if (resolution.context.get("validation_failure") or any(t.action == "execute" for t in resolution.targets)
                or (kind == "wire" and resolution.context["dst"].inputConnectors[step["dst_index"]].connections)):
            raise _ineligible()
        return tool, args, resolution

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

    def snapshot(self, parent, paths=()):
        root, flags, comment = self._root(parent)
        direct = root.children
        allowed = set(paths)
        if len(direct) > 1 or any(op.path not in allowed or op.OPType != "baseCOMP" for op in direct):
            raise _ineligible()
        nested = direct[0].children if direct else []
        if len(nested) > 3 or any(op.path not in allowed or op.isCOMP for op in nested):
            raise _ineligible()
        if any(len(op.outputConnectors) != 1 for op in nested):
            raise _ineligible()
        return dict(parent=parent, parent_id=self.parent_id, parent_flags=flags, parent_comment=comment,
                    template=True, **self._network([*direct, *nested], nested=True))

    def matches(self, expected, stack):
        try:
            return self.adapter.group_stack() == stack and self.snapshot(expected["parent"], expected["nodes"]) == expected
        except Exception:
            return False
