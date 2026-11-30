"""TD operations for the Phase 1B tools (TD adapter; main thread only).

Implements ``tdflowmcp.engine.Adapter``:
- ``resolve``: arguments → concrete operators → policy ``Target``s with the classification of
  security-model §3.3 (expressions, Python-style parameters, executable op types and code-bearing
  DAT text need ``execute``). Paths must be absolute and canonical (``op(path).path == path``).
- ``execute``: re-checks preconditions, applies the change inside a named ``ui.undo`` block, rolls
  back on partial failure, and records what undo will need (undo-stack names, previous values).
- ``undo``: reverses only if TouchDesigner's undo stack is exactly as it was right after the change
  (S4b: interleaved edits, reloads and other agents change it → ``UNDO_CONFLICT``), then verifies the
  restoration by path and state (S4b: restored operators get new ids). DAT text is restored from a
  TDflowMCP snapshot (S4: TD's undo does not cover DAT text) after checking nothing changed since.
"""
import ast
import difflib
import hashlib
import json
import math
import os
import posixpath
import re
import secrets
import sys
import time
from collections import deque

import td

from tdflowmcp import approvals as APR
from tdflowmcp import network_layout as NETWORK_LAYOUT
from tdflowmcp import insights as INS
from tdflowmcp import layout as LAYOUT
from tdflowmcp import memory as MEM
from tdflowmcp import network_diagram as DIAGRAM
from tdflowmcp import opguides as GUIDES
from tdflowmcp.engine import Adapter, Resolution, ToolFailure
from tdflowmcp.interfaces import definition_state, port_effect
from tdflowmcp.policy import ACTIVATION_PARAMS, APPROVABLE_CREATE_TYPES, EXECUTABLE_TYPES, PARAM_DENYLIST, SAFE_CREATE_TYPES, Target
from tdflowmcp.policy import INTERFACE_PORT_TYPES, _name_denied
from tdflowmcp.store import _TOKENISH
from tdflowmcp_td import custompars, topology

DATA_TAG = "tdflowdata"
GROUP_SCALAR_STYLES = {"colorr": "RGBA", "colorg": "RGBA", "colorb": "RGBA", "alpha": "Float"}
GROUP_ROOT_LAYOUT = frozenset({"w", "h", "cursor", "topsmoothness", "borderover"})
# Sorted (path, type) pairs under /local in the fresh Windows 2025.32440 fixture.
GROUP_STOCK_LOCAL = "0da4efd380de9ffb318b781ec66fdd23379a46de91c05bf96382366d19e47808"
# Source and settings of the local Replicator and its Text DAT, and local Execute DATs in that fixture.
GROUP_STOCK_LOCAL_CALLBACKS = "a6a32c0ed197783174d873669eed7ee4513d9b92f454e35ce39c75f5351f2c39"
DAT_SOURCE_TYPES = frozenset({"tableDAT", "textDAT"}) | APPROVABLE_CREATE_TYPES
EXPERIMENT_TAG = "tdflowexperiment"     # set by TDflowMCP only (agents cannot set tags, H7)
EXPERIMENT_KEY = "tdflow_experiment_of"
EXPERIMENT_LINEAGE = "tdflow_experiment_lineage"
INERT_KEY = "tdflow_snapshot"
CHECKPOINT_STATE = "tdflow_checkpoint_sha256"
RESERVED_TAGS = {"TDflowMCP", "tdflowProject"}
MAX_CAPTURE_PIXELS = 1920 * 1080
MAX_CAPTURE_BYTES = 8 * 1024 * 1024
MAX_COMPARE_PIXELS = 512 * 512
VERIFIED_TOP_READ_BUILD = "2025.32440"
MAX_COPY = 500                         # operators inspected for a copy (the policy limit per call is lower)
# Parameter styles whose value names another operator or a file: setting them can read or wire things
# outside the agent's scope (review 6, H2), so they are classified as execute (denied in Phase 1).
REFERENCE_STYLES = {"OP", "COMP", "OBJ", "Object", "PanelCOMP", "TOP", "CHOP", "SOP", "DAT", "MAT", "POP", "File",
                    "Folder", "FileSave", "Python"}
MAX_TEXT = 200000
LITERAL_OP_PATH = re.compile(r"/?(?:[A-Za-z0-9_]+|\.{1,2})(?:/(?:[A-Za-z0-9_]+|\.{1,2}))*\Z")
MAX_WALK = 1000                    # operators visited per memory fingerprint (main-thread bound; review 10)
MAX_LIST = 200
MAX_CONNECTOR_ROWS = 24
MAX_DIAGRAM_CHILDREN = 1024
MAX_DIAGRAM_CONNECTOR_WORK = 2048
MAX_COMPACT_OPERATORS = INS.MAX_ROWS
READ_GROUP_SECONDS = .075
READ_GROUP_BYTES = 32768
CHECKPOINT_TOPS = frozenset({"constantTOP", "levelTOP", "noiseTOP", "nullTOP", "outTOP"})
MAX_CHECKPOINT_TOPS = 24
README_EMBEDDED = ("Project memory for this TouchDesigner project (TDflowMCP, embedded authority).\n"
                   "Agents add task checkpoints and handoffs here through TDflowMCP's memory tools only.\n"
                   "Each record is one Text DAT; its hash is in the TDflowMCP audit log. If you edit, delete or\n"
                   "copy records, TDflowMCP makes memory read-only until you pulse Claim Project Memory.\n"
                   "Save the project to keep new records.\n")
README_REPO = ("Project memory for this TouchDesigner project (TDflowMCP, repository authority).\n"
               "The records are files in the linked folder (Repository Folder parameter), under tdflow/memory/.\n"
               "This component holds only the link, the Project ID and 'derived_index', a DERIVED cache with\n"
               "counts. Nothing here is authoritative. If the files are edited, removed or replaced (for example\n"
               "by a Git checkout or pull), TDflowMCP makes memory read-only until you pulse Claim Project Memory.\n"
               "To move memory back into this component, use Project memory on the TDflowMCP Setup page.\n")


def _norm(text):
    return str(text).replace("\r\n", "\n").rstrip("\n")


def _denied_par(name):
    return _name_denied(name, PARAM_DENYLIST)


def _cooks(o):
    try:
        return int(o.totalCooks)
    except Exception:
        return None


def _cook_frame(o):
    try:
        value = float(o.cookAbsFrame)
        return value if math.isfinite(value) else None
    except Exception:
        return None


def _pos(o, attr):
    try:
        return int(getattr(o, attr))
    except Exception:
        return None


def _sha(text):
    """Hash of DAT text as TouchDesigner stores it (line endings and trailing newlines normalised)."""
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()


def _source_sha(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _read_group_limit(message, completed):
    return ToolFailure("READ_GROUP_LIMIT", message, _audit={"group_reads_completed": completed})


def _check_read_group_deadline(deadline, completed=0):
    if time.monotonic() > deadline:
        raise _read_group_limit("The read group exceeded its work limit. Use a smaller group.", completed)


def _check_python(source, mode, description):
    """Compile without evaluating code, including syntax checked after AST parsing."""
    try:
        tree = ast.parse(source, mode=mode)
        compile(tree, "<TDflowMCP>", mode, dont_inherit=True)
    except SyntaxError as e:
        where = f" at line {e.lineno}" if e.lineno else ""
        if e.offset:
            where += f", column {e.offset}"
        raise ToolFailure("PYTHON_SYNTAX", f"{description}{where}: {e.msg}") from None
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ToolFailure("PYTHON_SYNTAX", f"{description} could not be parsed as Python.") from None
    return tree


def _par_state(par):
    mode = str(par.mode).split(".")[-1]
    state = {"mode": mode, "value": _jsonable(par.val) if mode == "CONSTANT" else None}
    if mode == "EXPRESSION":
        state["expr"] = str(par.expr)
    elif mode == "BIND":
        state["expr"] = str(par.bindExpr)
    elif mode == "EXPORT":
        source = getattr(par, "exportOP", None)
        state["export_id"] = int(source.id) if source is not None else None
    return state


def _state_sha(state):
    return _source_sha(json.dumps(state, sort_keys=True, ensure_ascii=True))


def _has_dat_source(o):
    # Reading .text on computed DATs can cook the DAT or a Python-producing upstream operator.
    if o.OPType not in DAT_SOURCE_TYPES or o.inputs:
        return False
    file_par = getattr(o.par, "file", None)
    return file_par is None or (str(file_par.mode).split(".")[-1] == "CONSTANT" and not file_par.val)


def _top_reads_verified():
    return sys.platform == "win32" and str(td.app.build) == VERIFIED_TOP_READ_BUILD


def _has_locked_top_output(o):
    if not o.lock:
        return False
    while o is not None:
        if getattr(o, "bypass", True):
            return False
        if o.path == "/":
            return True
        o = o.parent()
    return False


def _jsonable(v):
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    p = getattr(v, "path", None)
    return p if isinstance(p, str) else str(v)


class TDAdapter(Adapter):
    def __init__(self, comp, root_fn, store_fn, group_paths=(), group_manifest=None, topology_root="", topology_tools=None,
                 template_root="", layout_root="", pattern_root="", interface_root=""):
        self.comp = comp
        self._custom_runtime = secrets.token_hex(16)
        self.root_fn = root_fn                   # current Projectroot (main thread)
        self.store_fn = store_fn                 # current Store (for DAT snapshots)
        self.protected = {}                      # op path -> "instance" | "tdflowproject"
        self._last_capture = 0.0
        self._last_diagram = float("-inf")
        self.memory_changed = False              # Phase 2A: a record was written (Tell Your Coding Agent refresh)
        self._mem_cache = {}                     # (record name, text sha) -> parsed entry (review 9, F5b)
        self._group_targets = {path: int(o.id) for path in group_paths if (o := td.op(path)) is not None
                               and o.OPType == "constantTOP" and "tdflowgroup" in o.tags}
        enrolled = group_paths or topology_root or template_root or layout_root or pattern_root or interface_root
        self._group_manifest = group_manifest if enrolled else None
        self.topology_tools = topology_tools
        self.topology = topology.NativeTopology(self, topology_root)
        self.templates = topology.NativeTemplate(self, template_root)
        self.patterns = topology.NativePattern(self, pattern_root)
        self.interfaces = topology.NativeInterface(self, interface_root)
        self.layout = topology.NativeLayout(self, layout_root)
        self.refresh_protected()

    def template_native(self, parent):
        if parent == self.interfaces.root:
            return self.interfaces
        return self.patterns if parent == self.patterns.root else self.templates

    # ---- protection registry (§3.4: registration, tags for discovery only) --------------------
    def _fresh(self):
        """Recompute protection at most once per frame, so renames/moves/new instances apply at once."""
        f = td.absTime.frame
        if getattr(self, "_prot_frame", None) != f:
            self.refresh_protected()
            self._prot_frame = f

    def path_facts(self, path):
        self._fresh()
        prot = next((k for pp, k in self.protected.items() if path == pp or path.startswith(pp + "/")), "")
        anc = next((k for pp, k in self.protected.items() if pp.startswith(path.rstrip("/") + "/")), "")
        return prot, anc

    def refresh_protected(self, strict=False):
        prot = {self.comp.path: "instance"}
        try:
            for c in td.op("/").findChildren(tags=["TDflowMCP"]):
                prot[c.path] = "instance"
            for c in td.op("/").findChildren(tags=["tdflowProject"]):
                prot.setdefault(c.path, "tdflowproject")
        except Exception:
            if strict:
                raise RuntimeError("Protected scopes unavailable.") from None
        self.protected = prot

    def draft_protection(self):
        self.refresh_protected(strict=True)
        return dict(self.protected)

    def _facts(self, o, action, **kw):
        given = kw.pop("path", None)
        p = o.path if o is not None else given
        protected = next((kind for pp, kind in self.protected.items() if p == pp or p.startswith(pp + "/")), "")
        ancestor = next((kind for pp, kind in self.protected.items() if pp.startswith(p.rstrip("/") + "/")), "")
        return Target(action=action, path=p, exists=o is not None, op_type=kw.pop("op_type", o.OPType if o else ""),
                      protected=protected, ancestor_of=ancestor, **kw)

    @staticmethod
    def _op(path, what="operator"):
        o = td.op(path) if isinstance(path, str) and path.startswith("/") else None
        if o is None or o.path != path:
            raise ToolFailure("NOT_FOUND", f"No {what} at {path} (paths must be absolute and exact).")
        return o

    # ---- resolve -------------------------------------------------------------------------------
    def resolve(self, tool, args):
        self._fresh()
        k = tool.resolver
        if k == "undo":
            return Resolution([])
        if k == "project":
            return Resolution([Target("read", self.root_fn())])
        if k == "read_group":
            deadline = time.monotonic() + READ_GROUP_SECONDS
            targets, operators = [], []
            for entry in args["reads"]:
                operator = self._op(entry["path"])
                operators.append(operator)
                targets.append(self._facts(operator, "read"))
                _check_read_group_deadline(deadline)
            return Resolution(targets, {"operators": operators, "deadline": deadline,
                                        "read_identity": tuple(int(op.id) for op in operators)})
        if k == "compare_tops":
            tops = tuple(self._op(args[key], "operator") for key in ("left", "right"))
            return Resolution([self._facts(top, "read") for top in tops],
                              {"tops": tops, "read_identity": tuple(int(top.id) for top in tops)})
        if k in ("read_path", "read_children", "read_tree"):
            o = self._op(args["path"])
            if k == "read_children" and not o.isCOMP:
                raise ToolFailure("INVALID_ARGS", f"{o.path} is not a component.")
            if tool.name == "tdflow_get_dat_text":
                if not o.isDAT:
                    raise ToolFailure("INVALID_ARGS", f"{o.path} is not a DAT.")
                if not _has_dat_source(o):
                    raise ToolFailure("DAT_SOURCE_UNAVAILABLE", "Read the authored Text DAT or Execute DAT source. "
                                      "Computed, wired and file-linked DATs can trigger external reads or code.")
            context = {"op": o}
            if (tool.handler in ("capture_network", "preview_layout")
                    or (tool.handler == "describe_network" and ("compact" in args or "diagnosis" in args))
                    or (tool.name == "tdflow_get_operator" and args.get("connectors"))):
                context["read_identity"] = int(o.id)
            return Resolution([self._facts(o, "read")], context)
        if k == "set_params":
            return self._resolve_params(args)
        if k == "custom_params":
            return self._resolve_custom_params(args)
        if k == "create":
            return self._resolve_create(args)
        if k == "copy":
            return self._resolve_copy(args)
        if k in ("promote", "discard"):
            e = self._op(args["path"], "experiment")
            if EXPERIMENT_TAG not in e.tags:
                raise ToolFailure("INVALID_ARGS", f"{e.path} is not an experiment made by tdflow_experiment_create")
            n = 1 + (len(e.findChildren()) if e.isCOMP else 0)
            if k == "discard":
                return Resolution([self._facts(e, "delete", change="delete", count=n)], {"op": e, "count": n})
            origin = self._experiment_origin(e)
            m = 1 + len(origin.findChildren())
            ins = [[(c.owner, c.index) for c in conn.connections] for conn in origin.inputConnectors]
            outs = [[(c.owner, c.index) for c in conn.connections] for conn in origin.outputConnectors]
            ts = [self._facts(origin, "delete", change="delete", count=m), self._facts(e, "update", change="rename")]
            for owner, _ in (x for srcs in ins for x in srcs):
                ts.append(self._facts(owner, "read"))
            for owner, _ in (x for dsts in outs for x in dsts):       # review 16: rewired downstream operators
                ts.append(self._facts(owner, "update", change="wire"))
                if owner.family == "DAT" or owner.OPType in EXECUTABLE_TYPES:
                    ts.append(self._facts(owner, "execute", change="wire"))
            involved = [e, origin, origin.parent()]
            involved.extend(owner for groups in (ins, outs) for group in groups for owner, _ in group)
            topology = [[[(int(owner.id), port) for owner, port in group] for group in groups]
                        for groups in (ins, outs)]
            identity = _state_sha([[int(op.id) for op in involved], topology])
            ctx = {"op": e, "origin": origin, "count": m, "ins": ins, "outs": outs,
                   "mutation_identity": identity, "approval_facts": [["experiment_topology", identity]]}
            if e.fetch(INERT_KEY, False, search=False):
                ts.extend(self._facts(op, "read") for root in (e, origin)
                          for op in [root, *root.children[:MAX_CHECKPOINT_TOPS]])
                stored = e.fetch(CHECKPOINT_STATE, None, search=False)
                current, staged = self._checkpoint_state(origin), self._checkpoint_state(e)
                if (e.allowCooking or not stored or current is None or staged is None
                        or _state_sha(staged) != stored or [row[:2] for row in current] != [row[:2] for row in staged]):
                    ctx["validation_failure"] = ToolFailure(
                        "CHECKPOINT_UNSAFE", "Restore requires an unchanged inert copy and matching constant TOP tree. "
                        "Inspect the component and recover it in TouchDesigner.")
                else:
                    current_digest = _state_sha(current)
                    ctx["mutation_identity"] = [identity, current_digest, stored]
                    ctx["approval_facts"].append(["checkpoint_state", current_digest, stored])
                    # Promoting replaces each node, even when only one parameter or wire differs.
                    for before, after in zip(current, staged):
                        relative, _, old_params, old_links = before
                        op = origin.op(relative[1:]) if relative else origin
                        if relative:
                            ts.append(self._facts(op, "delete", change="checkpoint_restore"))
                        for name in sorted(old_params.keys() | after[2].keys()):
                            if name not in old_params or name not in after[2] or old_params[name] != after[2][name]:
                                ts.append(self._facts(op, "update", change="param", param=name))
                        if old_links != after[3]:
                            ts.append(self._facts(op, "update", change="wire"))
            return Resolution(ts, ctx)
        if k == "save":
            return Resolution([self._facts(None, "execute", path=self.root_fn(), change="save")], {})
        if k == "delete":
            o = self._op(args["path"])
            n = 1 + (len(o.findChildren()) if o.isCOMP else 0)
            targets = [self._facts(o, "delete", change="delete", count=n)]
            context = {"op": o, "count": n}
            self._port_change(o, targets, context)
            return Resolution(targets, context)
        if k == "wire":
            src, dst = self._op(args["src"]), self._op(args["dst"])
            si, di = int(args.get("src_index", 0)), int(args.get("dst_index", 0))
            if si >= len(src.outputConnectors) or di >= len(dst.inputConnectors):
                raise ToolFailure("INVALID_ARGS", "connector index out of range")
            if src.family != dst.family:
                raise ToolFailure("INVALID_ARGS", "src and dst must be the same operator family")
            ts = [self._facts(dst, "update", change="wire"), self._facts(src, "read")]
            context = {"src": src, "dst": dst, "si": si, "di": di, "output_parent": None}
            self._port_change(dst, ts, context)
            if dst.family == "DAT" or dst.OPType in EXECUTABLE_TYPES:
                # Data wired into a DAT can be evaluated as Python downstream (review 6, H1): execute.
                ts.append(self._facts(dst, "execute", change="wire"))
            return Resolution(ts, context)
        if k == "dat_text":
            o = self._op(args["path"], "DAT")
            if not o.isDAT:
                raise ToolFailure("INVALID_ARGS", f"{o.path} is not a DAT.")
            if not _has_dat_source(o):
                raise ToolFailure("INVALID_ARGS", "Only authored Table, Text and supported Execute DATs without inputs or file links can be edited.")
            ts = [self._facts(o, "update", change="text")]
            # Only DATs the user explicitly tagged as data; even tables can be evaluated downstream (review 6).
            data = o.OPType in ("tableDAT", "textDAT") and DATA_TAG in o.tags
            if not data:                       # TD may execute it (module, callbacks, script, eval): execute
                ts.append(self._facts(o, "execute", change="text"))
            before = o.text
            if len(before) > MAX_TEXT:
                raise ToolFailure("INVALID_ARGS", "the current text is too large to snapshot safely")
            if args.get("language") == "python" and data:
                raise ToolFailure("INVALID_ARGS", "Use a code DAT without the user's tdflowdata tag for Python.")
            validation = None
            if o.OPType in APPROVABLE_CREATE_TYPES or args.get("language") == "python":
                try:
                    _check_python(args["text"], "exec", "DAT source")
                    if o.OPType in APPROVABLE_CREATE_TYPES and not self._callback_inactive(o):
                        raise ToolFailure("CALLBACK_ACTIVE", "Approve setting active to false before editing this callback.")
                except ToolFailure as e:
                    validation = e
            if args.get("expected_sha256", _source_sha(before)) != _source_sha(before):
                validation = ToolFailure("DAT_TEXT_CHANGED", "Read the current DAT text and compare your proposed change again.")
            # Plain-data snapshot; the engine persists it durably (audit worker) before execution.
            snap = (o.path, int(o.id), before, _sha(before), _sha(args["text"]))
            context = {"op": o, "snapshot": snap, "validation_failure": validation}
            if not data:
                context["approval_facts"] = [["dat_source_sha256", _source_sha(before)]]
            if o.OPType in APPROVABLE_CREATE_TYPES:
                context["approval_facts"].append(["callback_state_sha256", _state_sha(self._callback_state(o))])
            return Resolution(ts, context)
        raise ToolFailure("INVALID_ARGS", "unsupported tool")

    @staticmethod
    def _output_in_use(parent):
        if any(conn.connections for conn in parent.outputConnectors):
            return ToolFailure("COMP_OUTPUT_IN_USE", "The owner must disconnect the enclosing component's output before changing it.")
        return None

    @staticmethod
    def _input_in_use(parent):
        if any(conn.connections for conn in parent.inputConnectors):
            return ToolFailure("COMP_INPUT_IN_USE", "The owner must disconnect the enclosing component's input before changing it.")
        return None

    def _is_enrolled_port(self, op):
        if op.OPType not in INTERFACE_PORT_TYPES or not self.interfaces.root:
            return False
        outer = op.parent().parent()
        return outer is not None and outer.path == self.interfaces.root

    def _port_change(self, op, targets, context):
        if op.OPType != "outTOP" and not self._is_enrolled_port(op):
            return
        parent = op.parent()
        effect = port_effect(op.OPType)
        target = "input_parent" if effect == "component_input" else "output_parent"
        targets.append(self._facts(parent, "update", change=effect))
        context[target] = parent.path
        context["validation_failure"] = (self._input_in_use(parent) if target == "input_parent"
                                         else self._output_in_use(parent))

    def _resolve_custom_params(self, args):
        o = self._op(args["path"], "component")
        targets = [self._facts(o, a, change="custom_parameters") for a in ("read", "update", "execute")]
        context = {"op": o}
        try:
            if o.OPType not in ("baseCOMP", "containerCOMP"):
                raise ToolFailure("INVALID_ARGS", "Use custom definition editing on a Base or Container COMP.")
            before, after, affected = custompars.plan(o, args)
            targets.extend(self._facts(o, "update", change="custom_parameters", param=name) for name in affected)
            before_sha, after_sha = _state_sha(before), _state_sha(after)
            text = json.dumps(before, ensure_ascii=True)
            if len(text) > 32000:
                raise ToolFailure("INVALID_ARGS", "The current definitions are too large to snapshot safely.")
            if any(_TOKENISH.search(value) for value in APR._strings((before, after))):
                raise ToolFailure("APPROVAL_REFUSED", "The definitions contain credential-shaped text. Review them in TouchDesigner.")
            context.update(before=before, after=after, snapshot=(o.path, int(o.id), text, before_sha, after_sha),
                           approval_facts=[["custom_definition_state", before_sha], ["op_id", int(o.id)]])
        except ToolFailure as failure:
            context["validation_failure"] = failure
        return Resolution(targets, context)

    def _resolve_params(self, args):
        o = self._op(args["path"])
        values, exprs = args.get("values", {}), args.get("expressions", {}) or {}
        if not values and not exprs:
            raise ToolFailure("INVALID_ARGS", "nothing to set")
        if values.keys() & exprs.keys():
            raise ToolFailure("INVALID_ARGS", "Use either values or expressions for each parameter.")
        ts, pars, validation = [], {}, None
        callback = o.OPType in APPROVABLE_CREATE_TYPES
        for name in list(values) + list(exprs):
            par = getattr(o.par, name, None)
            if par is None or not hasattr(par, "style"):
                raise ToolFailure("INVALID_ARGS", f"{o.path} has no parameter {name}")
            if par.name != name:                                  # policy always sees the real name
                raise ToolFailure("INVALID_ARGS", f"use the exact parameter name {par.name}")
            if par.readOnly:
                raise ToolFailure("INVALID_ARGS", f"parameter {name} is read-only")
            if getattr(par, "isPulse", False) or par.style in ("Pulse", "Momentary"):
                raise ToolFailure("INVALID_ARGS", f"pulse parameters are not supported ({name})")
            if callback and name in ACTIVATION_PARAMS and name in values and values[name] not in (True, False):
                raise ToolFailure("INVALID_ARGS", "Set active to true or false for an Execute DAT.")
            if (name in values and getattr(par, "isMenu", False) and not getattr(par, "menuSource", "")
                    and str(values[name]) not in par.menuNames):
                raise ToolFailure("INVALID_ARGS", f"{name} must be one of {list(par.menuNames)[:20]}")
            pars[name] = par
            ext = name.startswith(("extension", "promoteextension")) or (name[:3] == "ext" and name[3:4].isdigit())
            change = "expression" if name in exprs else ("extension" if ext else "param")
            ts.append(self._facts(o, "update", change=change, param=name))
            if o.OPType in EXECUTABLE_TYPES and name in ACTIVATION_PARAMS:
                # D20: switching an executable operator on (or off) is a code-running change: approval-gated.
                ts.append(self._facts(o, "execute", change="activation", param=name))
            elif callback:
                # Review 14: on Execute DATs every parameter decides *when* (or whether) code runs - callback
                # toggles, watched operators and parameters. No parameter there is treated as inert.
                ts.append(self._facts(o, "execute", change="trigger", param=name))
            if name in exprs or par.style in REFERENCE_STYLES:
                ts.append(self._facts(o, "execute", change="expression" if name in exprs else "reference",
                                      param=name))
            elif str(par.mode).split(".")[-1] != "CONSTANT":
                # Undo can restore the previous expression, bind or export. Approve that possibility first.
                ts.append(self._facts(o, "execute", change="restore_dynamic", param=name))
        facts, references = [], {}
        for name, source in sorted(exprs.items()):
            try:
                tree = _check_python(source, "eval", f"Expression for {name}")
                if callback and name in ACTIVATION_PARAMS:
                    raise ToolFailure("INVALID_ARGS", "Set active to a constant boolean for an Execute DAT.")
            except ToolFailure as e:
                validation = validation or e
                continue
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "op"
                        and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Constant)):
                    literal = node.args[0].value
                    if isinstance(literal, str) and LITERAL_OP_PATH.fullmatch(literal):
                        path = posixpath.normpath(posixpath.join(o.parent().path, literal))
                        ref = td.op(path)
                        if ref is None or ref.path != path:
                            ref = None
                            validation = validation or ToolFailure("REFERENCE_NOT_FOUND", f"No operator at {path} for {name}.")
                        references[path] = ref
        for path, ref in sorted(references.items()):
            ts.append(self._facts(ref, "read", path=path))
            facts.append(["expression_reference", path, int(ref.id) if ref is not None else "missing"])
        context = {"op": o, "pars": pars, "validation_failure": validation, "references": sorted(references)}
        if {"label", "connectorder"}.intersection(pars) and self._is_enrolled_port(o):
            self._port_change(o, ts, context)
            context["validation_failure"] = validation or context["validation_failure"]
        if any(t.action == "execute" for t in ts):
            facts += [["op_id", int(o.id)], ["parameter_state_sha256", _state_sha({n: _par_state(p) for n, p in pars.items()})]]
            if callback and not _has_dat_source(o):
                context["validation_failure"] = ToolFailure("DAT_SOURCE_UNAVAILABLE", "The callback is wired or file-linked. "
                                                           "Review it in TouchDesigner.")
            elif callback:
                source = o.text
                state = self._callback_state(o, source)
                facts.append(["callback_state_sha256", _state_sha(state)])
                if len(source) > MAX_TEXT:
                    context["validation_failure"] = ToolFailure("APPROVAL_TOO_LARGE", "The callback source is too large to review.")
                else:
                    context["approval_review"] = {"callback_source": source, "active": state["parameters"]["active"],
                                                  "settings": state["parameters"], "bypass": state["bypass"]}
            context["approval_facts"] = facts
        return Resolution(ts, context)

    @staticmethod
    def _callback_inactive(o):
        return str(o.par.active.mode).split(".")[-1] == "CONSTANT" and not bool(o.par.active.val)

    @staticmethod
    def _callback_state(o, source=None):
        return {"id": int(o.id), "source": o.text if source is None else source,
                "parameters": {p.name: _par_state(p) for p in o.pars() if not getattr(p, "isPulse", False)},
                "inputs": [(p.path, int(p.id)) for p in o.inputs if p is not None],
                "bypass": bool(o.bypass)}

    def _resolve_create(self, args, *, managed_port=False):
        parent = self._op(args["parent"], "component")
        if not parent.isCOMP:
            raise ToolFailure("INVALID_ARGS", f"{parent.path} is not a component.")
        cls = getattr(td, args["type"], None)
        if not isinstance(cls, type) or not args["type"].endswith(("TOP", "CHOP", "SOP", "DAT", "MAT", "COMP", "POP")):
            raise ToolFailure("INVALID_ARGS", f"unknown operator type {args['type']}")
        if parent.op(args["name"]) is not None:
            raise ToolFailure("INVALID_ARGS", f"{parent.path}/{args['name']} already exists")
        path = parent.path.rstrip("/") + "/" + args["name"]
        kind = args["type"]
        change = port_effect(kind) if managed_port else ""
        t = [self._facts(None, "create", path=path, op_type=kind, change=change)]
        context = {"parent": parent, "cls": cls, "path": path, "approval_facts": [["parent_op_id", int(parent.id)]]}
        if kind == "outTOP" or managed_port:
            input_port = change == "component_input"
            connectors = parent.inputConnectors if input_port else parent.outputConnectors
            if (parent.OPType != "baseCOMP" or connectors or (managed_port and
                    (kind not in INTERFACE_PORT_TYPES or parent.parent().path != self.interfaces.root))):
                context["validation_failure"] = ToolFailure("INVALID_ARGS", "A managed port must be the first in its direction on an eligible Base COMP.")
            t.append(self._facts(parent, "update", change=change or "component_output"))
        if args["type"] in EXECUTABLE_TYPES:
            t.append(self._facts(None, "execute", path=path, op_type=args["type"]))
        return Resolution(t, context)

    # ---- execute -------------------------------------------------------------------------------
    def _stack(self):
        try:
            return [str(e) for e in list(td.ui.undo.undoStack)][:50]
        except Exception:
            return None

    def _mutate(self, label, fn):
        """Run fn inside one named undo block. Returns (result, stack, recorded): ``recorded`` is True only if
        exactly one new entry landed on top of an unchanged stack (review 6), the precondition for undo."""
        u = td.ui.undo
        before = self._stack()
        u.startBlock(label)
        err = None
        try:
            out = fn()
        except Exception as e:
            err = e
        finally:
            u.endBlock()
        if err is not None:
            rolled = False
            st = self._stack()
            if st is not None and before is not None and st != before:
                u.undo()                        # roll back the partial change (our block is on top)
                rolled = True
            if isinstance(err, ToolFailure):
                err.extra["rolled_back"] = rolled
                raise err
            raise ToolFailure("EXECUTION_FAILED", "TouchDesigner rejected the change.", rolled_back=rolled,
                              _audit={"exc": type(err).__name__, "rolled_back": rolled})
        after = self._stack()
        # Exactly one new entry on top within this main-thread call is ours (its name may be the block label
        # or TD's own, e.g. "Delete Node", S4b). Stack lists are capped at 50 names.
        recorded = bool(after is not None and before is not None and len(after) >= 1
                        and after[1:] == before[:len(after) - 1]
                        and (len(after) == len(before) + 1 or len(after) == len(before) == 50))
        return out, (after if recorded else None)

    def execute(self, tool, args, res, label, readable):
        h = getattr(self, "_t_" + tool.handler)
        return h(args, res, label, readable)

    # -- reads --
    def _t_project_info(self, args, res, label, readable):
        root = td.op(self.root_fn())
        kids = [self._facts(c, "read") for c in (root.children if root is not None else [])]
        vis = readable(kids)
        return {"td_build": str(td.app.build), "td_version": str(td.app.version), "project_name": td.project.name,
                "project_root": self.root_fn(), "cook_rate": td.project.cookRate,
                "top_level": sorted(t.path.rsplit("/", 1)[1] for t in vis), "filtered": len(kids) - len(vis)}

    def _t_list_operators(self, args, res, label, readable):
        o = res.context["op"]
        kids = sorted(o.children, key=lambda c: c.name)
        facts = [self._facts(c, "read") for c in kids]
        vis = {t.path for t in readable(facts)}
        # Dogfood 1: inputs and node position per child, so agents need not call get_operator per child.
        # Review 8 (L2): the extra fields are built only for the requested page (main-thread cost).
        shown = [c for c in kids if c.path in vis]
        off, lim = int(args.get("offset", 0)), int(args.get("limit", 100))
        rows = [{"name": c.name, "path": c.path, "type": c.OPType, "family": c.family,
                 "inputs": self._conn_paths(list(c.inputs), readable), "x": _pos(c, "nodeX"), "y": _pos(c, "nodeY")}
                for c in shown[off:off + lim]]
        return {"path": o.path, "operators": rows, "total": len(shown),
                "next_offset": off + lim if off + lim < len(shown) else None, "filtered": len(kids) - len(shown)}

    def _t_list_operator_types(self, args, res, label, readable):
        purpose = {"baseCOMP": "Group a reusable operator network", "constantTOP": "Generate a solid color texture",
                   "noiseTOP": "Generate procedural noise textures", "levelTOP": "Adjust image brightness and opacity",
                   "outTOP": "Expose the first texture output from a Base COMP",
                   "nullTOP": "Name a texture output inside a network", "multiplyTOP": "Multiply image and color values",
                   "noiseCHOP": "Generate procedural channels", "textDAT": "Hold authored Python or text",
                   "parameterexecuteDAT": "Respond to parameter changes with an approved callback",
                   "executeDAT": "Run an approved frame or project callback"}
        query = args.get("query", "").casefold().split()
        wanted_family = args.get("family")
        build = str(td.app.build)
        guidance_available = args.get("guidance") and sys.platform == "win32" and build == GUIDES.VERIFIED_BUILD
        rows = []
        for name in sorted(SAFE_CREATE_TYPES | APPROVABLE_CREATE_TYPES):
            family = re.search(r"[A-Z]+$", name).group()
            summary = purpose.get(name, "")
            search = name + " " + summary
            if query and guidance_available:
                search += " " + GUIDES.search_text(name)
            if ((wanted_family and wanted_family != family) or not isinstance(getattr(td, name, None), type)
                    or not all(term in search.casefold() for term in query)):
                continue
            rows.append({"type": name, "family": family, "purpose": summary,
                         "creation": "approval_required" if name in APPROVABLE_CREATE_TYPES else "scoped"})
        off, limit = args.get("offset", 0), args.get("limit", 30)
        page = rows[off:off + limit]
        result = {"path": res.context["op"].path, "td_build": build, "types": page,
                  "total": len(rows), "next_offset": off + limit if off + limit < len(rows) else None,
                  "note": "Catalog types are present in this runtime. Creation checks your role, scope and destination."}
        if args.get("guidance"):
            available = guidance_available
            covered = sorted(GUIDES.GUIDED_TYPES & {row["type"] for row in rows}) if available else []
            result["guidance_coverage"] = {"available": available, "verified_platform": "Windows",
                                           "verified_build": GUIDES.VERIFIED_BUILD, "matching_types": covered,
                                           "source": "Disposable runtime parameter metadata and curated usage guidance"}
            for row in page:
                if row["type"] in covered:
                    row["guidance"] = GUIDES.guidance_for(row["type"])
        return result

    def _conn_paths(self, ops, readable):
        facts = [self._facts(x, "read") for x in ops if x is not None]
        vis = {t.path for t in readable(facts)}
        return [x.path for x in ops if x is not None and x.path in vis]

    def _t_get_operator(self, args, res, label, readable):
        o = res.context["op"]
        flags = {}
        for f in ("bypass", "lock", "display", "render", "viewer", "allowCooking", "expose"):
            if hasattr(o, f):
                try:
                    flags[f] = bool(getattr(o, f))
                except Exception:
                    pass
        result = {"path": o.path, "name": o.name, "type": o.OPType, "family": o.family, "flags": flags,
                  "inputs": self._conn_paths(list(o.inputs), readable),
                  "outputs": self._conn_paths(list(o.outputs), readable),
                  "errors": (o.errors() or "")[:4000], "warnings": (o.warnings() or "")[:4000],
                  "comment": (o.comment or "")[:1000], "num_children": len(o.children) if o.isCOMP else 0,
                  "x": _pos(o, "nodeX"), "y": _pos(o, "nodeY"), "cook_count": _cooks(o)}
        if args.get("connectors"):
            result["connectors"] = {
                "inputs": self._connector_rows(o.inputConnectors, readable),
                "outputs": self._connector_rows(o.outputConnectors, readable, exposed=o.isCOMP),
            }
        if args.get("interface"):
            if not o.isCOMP:
                raise ToolFailure("INVALID_ARGS", "Interface inspection requires a component.")
            result["interface"] = self._component_interface(o, readable)
        return result

    def _component_interface(self, comp, readable):
        result = {"inputs": [], "outputs": [], "pages": [], "truncated": False}
        for direction, ports, attr in (("inputs", comp.inputConnectors, "inOP"),
                                        ("outputs", comp.outputConnectors, "outOP")):
            result["truncated"] |= len(ports) > MAX_CONNECTOR_ROWS
            hits = [(port, getattr(port, attr, None)) for port in ports[:MAX_CONNECTOR_ROWS]]
            visible = {fact.path for fact in readable([self._facts(op, "read") for _, op in hits if op is not None])}
            for port, op in hits:
                if op is None or op.path not in visible:
                    continue
                row = {"index": int(port.index), "path": op.path, "family": op.family, "type": op.OPType}
                label = getattr(op.par, "label", None)
                if label is not None:
                    mode = str(label.mode).split(".")[-1]
                    if mode == "CONSTANT":
                        row["name"] = self._interface_text(label.val, 96)
                    elif mode == "EXPRESSION" and label.isDefault and label.expr == "me.name":
                        row["name"] = op.name
                result[direction].append(row)
        controls = {}
        for page in comp.customPages[:16]:
            pars = page.pars
            room = max(0, 32 - len(controls))
            result["truncated"] |= len(pars) > room
            if not room:
                result["truncated"] = True
                break
            rows = []
            for par in pars[:room]:
                row = {"name": par.name, "label": self._interface_text(par.label, 96), "style": par.style,
                       "mode": str(par.mode).split(".")[-1], "read_only": bool(par.readOnly), "links": []}
                if par.help:
                    row["description"] = self._interface_text(par.help, 256)
                if row["mode"] == "CONSTANT" and par.style in ("Float", "Int", "Toggle"):
                    row["value"] = _jsonable(par.val)
                    if not par.defaultExpr and not par.defaultBindExpr:
                        row["default"] = _jsonable(par.default)
                    if par.style in ("Float", "Int"):
                        row["slider_range"] = [par.normMin, par.normMax]
                controls[par.name] = row
                rows.append(row)
            result["pages"].append({"name": self._interface_text(page.name, 64), "controls": rows})
        result["truncated"] |= len(comp.customPages) > 16
        children = comp.children
        result["truncated"] |= len(children) > 32
        children = children[:32]
        visible = {fact.path for fact in readable([self._facts(child, "read") for child in children])}
        for child in children:
            if child.path not in visible or not controls:
                continue
            pars = child.pars()
            result["truncated"] |= len(pars) > 128
            for par in pars[:128]:
                if str(par.mode).split(".")[-1] != "EXPRESSION":
                    continue
                expr = par.expr
                prefix = "parent().par."
                control = controls.get(expr[len(prefix):]) if expr.startswith(prefix) else None
                if control is not None:
                    if len(control["links"]) < 8:
                        control["links"].append({"path": child.path, "parameter": par.name, "kind": "parent_parameter"})
                    else:
                        result["truncated"] = True
        return result

    @staticmethod
    def _interface_text(value, limit):
        return _TOKENISH.sub("<redacted>", str(value))[:limit]

    def _connector_rows(self, connectors, readable, *, exposed=False):
        """Read connector metadata without evaluating parameters or requesting any operator output."""
        rows = []
        for connector in connectors[:MAX_CONNECTOR_ROWS]:
            links = connector.connections
            shown = links[:MAX_CONNECTOR_ROWS]
            out_op = connector.outOP if exposed else None
            targets = [self._facts(link.owner, "read") for link in shown]
            if out_op is not None:
                targets.append(self._facts(out_op, "read"))
            visible = {target.path for target in readable(targets)}
            peers = [{"path": link.owner.path, "index": int(link.index)} for link in shown
                     if link.owner.path in visible]
            row = {"index": int(connector.index), "peers": peers, "complete": len(peers) == len(links)}
            if out_op is not None and out_op.path in visible:
                row["exposed_output"] = {"path": out_op.path, "type": out_op.OPType, "family": out_op.family}
            rows.append(row)
        return {"rows": rows, "truncated": len(connectors) > MAX_CONNECTOR_ROWS}

    def _t_get_parameters(self, args, res, label, readable):
        o = res.context["op"]
        page = args.get("page")
        names = set(args.get("names") or ())

        def page_name(p):                       # dogfood 1: some parameters have no page object
            try:
                return p.page.name if p.page is not None else ""
            except Exception:
                return ""
        rows = [self._parameter_row(p) for p in o.pars()
                if (not page or page_name(p) == page) and (not names or p.name in names)]
        off, lim = int(args.get("offset", 0)), int(args.get("limit", 100))
        return {"path": o.path, "parameters": rows[off:off + lim], "total": len(rows),
                "value_note": "Expression, bind and export values are not evaluated by this tool.",
                "next_offset": off + lim if off + lim < len(rows) else None}

    @staticmethod
    def _parameter_row(par):
        def g(attr, default=None, fn=lambda x: x):
            try:
                return fn(getattr(par, attr))
            except Exception:
                return default
        page = g("page")
        row = {"name": par.name, "label": g("label", par.name), "page": getattr(page, "name", "") if page else "",
               "style": g("style", ""), "mode": g("mode", "", lambda m: str(m).split(".")[-1]),
               "custom": bool(g("isCustom", False)), "read_only": bool(g("readOnly", False))}
        row.update(_par_state(par))
        row.pop("export_id", None)             # internal approval/undo identity, not a parameter value
        row["default"] = _jsonable(g("default"))
        if g("isMenu", False) and not g("menuSource", ""):
            row["menu"] = list(g("menuNames", []) or [])[:50]
            if row["custom"]:
                row["menu_labels"] = list(g("menuLabels", []) or [])[:50]
        if row["custom"] and row["style"] in ("Float", "Int"):
            row["slider_range"] = [g("normMin"), g("normMax")]
        return row

    def _t_read_group(self, args, res, label, readable):
        results = []
        remaining = READ_GROUP_BYTES
        deadline = res.context["deadline"]
        for entry, operator in zip(args["reads"], res.context["operators"]):
            completed = len(results)
            _check_read_group_deadline(deadline, completed)
            try:
                if "names" in entry:
                    parameters = []
                    for name in dict.fromkeys(entry["names"]):
                        par = getattr(operator.par, name, None)
                        if isinstance(par, td.Par) and par.name == name:
                            parameters.append(self._parameter_row(par))
                        _check_read_group_deadline(deadline, completed)
                    row = {"path": operator.path, "parameters": parameters}
                else:
                    row = {"path": operator.path, "type": operator.OPType, "family": operator.family}
                remaining -= len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8")) + 2
            except ToolFailure:
                raise
            except Exception as error:
                raise ToolFailure("INTERNAL_ERROR", "The operation failed inside TouchDesigner.",
                                  _audit={"exc": type(error).__name__, "group_reads_completed": completed}) from error
            if remaining < 0:
                raise _read_group_limit("The read group exceeded its result size limit. Use a smaller group or read a large "
                                        "parameter individually.", completed)
            results.append(row)
        _check_read_group_deadline(deadline, len(results))
        return {"results": results, "_audit": {"group_reads_completed": len(results)}}

    def _t_get_dat_text(self, args, res, label, readable):
        o = res.context["op"]
        text = o.text
        cap = int(args.get("max_chars", 20000))
        out = {"path": o.path, "type": o.OPType, "text": text[:cap], "length": len(text), "truncated": len(text) > cap,
               "sha256": _sha(text), "source_sha256": _source_sha(text)}
        if o.OPType in APPROVABLE_CREATE_TYPES:
            out["active"] = _par_state(o.par.active)
        if "proposed_text" in args:
            proposed = args["proposed_text"]
            validation = {"ok": True}
            try:
                _check_python(proposed, "exec", "DAT source")
            except ToolFailure as e:
                validation = {"ok": False, "code": e.code, "message": e.message}
            out["python_validation"] = validation
            out["proposed_sha256"] = _source_sha(proposed)
            old_lines = text.splitlines(keepends=True)
            new_lines = proposed.splitlines(keepends=True)
            bounded = max(len(text), len(proposed)) <= 16000 and max(len(old_lines), len(new_lines)) <= 500
            out["diff_omitted"] = not bounded
            if bounded:
                out["diff"] = list(difflib.unified_diff(old_lines, new_lines, "current", "proposed"))
        return out

    def _t_get_errors(self, args, res, label, readable):
        o = res.context["op"]
        cands = [o] + (list(o.findChildren()) if o.isCOMP else [])
        vis = {t.path for t in readable([self._facts(c, "read") for c in cands])}
        out, uncooked = [], []
        for c in cands:
            if c.path not in vis:
                continue
            e, w = c.errors() or "", c.warnings() or ""
            if e or w:
                out.append({"path": c.path, "errors": e[:2000], "warnings": w[:2000]})
            elif _cooks(c) == 0:
                uncooked.append(c.path)               # dogfood 1: errors exist only after a cook
            if len(out) >= int(args.get("limit", 100)):
                break
        r = {"path": o.path, "problems": out, "filtered": len(cands) - len(vis), "never_cooked": uncooked[:200],
             "never_cooked_total": len(uncooked), "never_cooked_truncated": len(uncooked) > 200,
             "complete": len(out) < int(args.get("limit", 100))}
        if uncooked:
            r["note"] = ("TouchDesigner reports errors only after an operator cooks. The operators in never_cooked "
                         "have not cooked yet, so their errors are unknown, not absent. This tool does not cook "
                         "anything to find out.")
        return r

    @staticmethod
    def _require_locked_top(o):
        if o.family != "TOP":
            raise ToolFailure("INVALID_ARGS", f"{o.path} is not a TOP.")
        if not _top_reads_verified():
            raise ToolFailure("TOP_READ_UNVERIFIED", f"Passive TOP reads are verified only on Windows with "
                              f"TouchDesigner {VERIFIED_TOP_READ_BUILD}.")
        if not _has_locked_top_output(o):
            raise ToolFailure("TOP_LOCK_REQUIRED", "Ask the owner to lock the output TOP in TouchDesigner. "
                              "The TOP and its enclosing components must have bypass off.")

    def _limit_top_read(self):
        now = time.monotonic()
        if now - self._last_capture < 1.0:
            raise ToolFailure("RATE_LIMITED", "Capture and comparison share one call per second.")
        self._last_capture = now

    def _t_capture_top(self, args, res, label, readable):
        """Read the owner's locked texture without asking TouchDesigner to cook the network."""
        o = res.context["op"]
        self._require_locked_top(o)
        w, h = int(o.width), int(o.height)
        if w * h > MAX_CAPTURE_PIXELS:
            raise ToolFailure("INVALID_ARGS", f"{o.path} is {w}x{h}; capture works up to {MAX_CAPTURE_PIXELS} pixels. "
                                              "Capture a smaller locked output TOP.")
        self._limit_top_read()
        fmt = args.get("format", "png")
        data = bytes(o.saveByteArray("." + fmt))
        if not data or len(data) > MAX_CAPTURE_BYTES:
            raise ToolFailure("EXECUTION_FAILED", "the image could not be captured within the size limit")
        return {"path": o.path, "width": w, "height": h, "format": fmt, "bytes": len(data),
                "cook_count": _cooks(o), "note": "The locked image is attached. A TOP can show content from "
                "outside your scope (for example a Select or Render TOP).",
                "_image": {"bytes": data, "mimeType": "image/png" if fmt == "png" else "image/jpeg"}}

    def _t_compare_tops(self, args, res, label, readable):
        tops = res.context["tops"]
        for top in tops:
            self._require_locked_top(top)
        dimensions = [(int(top.width), int(top.height)) for top in tops]
        if any(w <= 0 or h <= 0 or w * h > MAX_COMPARE_PIXELS for w, h in dimensions):
            raise ToolFailure("TOP_COMPARE_SIZE", f"Comparison requires two locked textures of at most {MAX_COMPARE_PIXELS} pixels each.")
        result = {side: {"path": top.path, "dimensions": list(size), "cook_count": _cooks(top)}
                  for side, top, size in zip(("left", "right"), tops, dimensions)}
        if dimensions[0] != dimensions[1]:
            return dict(result, status="different_dimensions")
        self._limit_top_read()
        start = time.perf_counter()
        samples = []
        for top, (width, height) in zip(tops, dimensions):
            pixels = top.numpyArray(delayed=False)
            if pixels is None or len(pixels.shape) != 3 or pixels.shape[:2] != (height, width) or pixels.shape[2] < 3:
                raise ToolFailure("TOP_PIXELS_UNAVAILABLE", "The locked texture did not return a matching RGB sample.")
            rgb = pixels[:, :, :3].astype("float64")
            if not math.isfinite(float(rgb.min())) or not math.isfinite(float(rgb.max())):
                raise ToolFailure("TOP_PIXELS_UNAVAILABLE", "The locked texture contains non-finite RGB samples.")
            samples.append(rgb)
        threshold = 1 / 255
        for side, rgb in zip(("left", "right"), samples):
            result[side].update(mean_rgb=[round(float(v), 6) for v in rgb.mean(axis=(0, 1))],
                                near_black_fraction=round(float((abs(rgb).max(axis=2) <= threshold).mean()), 6))
        delta = abs(samples[0] - samples[1])
        return dict(result, status="compared", rgb_threshold=threshold,
                    mean_absolute_rgb_delta=round(float(delta.mean()), 6),
                    changed_pixel_fraction=round(float((delta.max(axis=2) > threshold).mean()), 6),
                    sample_ms=round(1000 * (time.perf_counter() - start), 3),
                    note="Aligned cached RGB samples. Alpha, color-space conversion and upstream causes are outside this measurement.")

    def _t_describe_network(self, args, res, label, readable):
        """Report one network level and derive hints from facts available to the caller."""
        o = res.context["op"]
        if not o.isCOMP:
            raise ToolFailure("INVALID_ARGS", f"{o.path} is not a component.")
        if "diagnosis" in args:
            if "compact" in args or args.get("diagnostics"):
                raise ToolFailure("INVALID_ARGS", "Choose one network inspection form per request.")
            return self._network_diagnosis(o, args["diagnosis"]["targets"], readable)
        if "compact" in args:
            if args.get("diagnostics"):
                raise ToolFailure("INVALID_ARGS", "Choose compact or detailed diagnostics for this request.")
            return self._compact_network(o, args["compact"], readable)
        kids = sorted(o.children, key=lambda c: c.name)
        vis = {t.path for t in readable([self._facts(c, "read") for c in kids])}
        rows, input_notes = [], {}
        include_diagnostics = args.get("diagnostics", False)
        for c in kids:
            if c.path not in vis:
                continue
            if len(rows) >= INS.MAX_ROWS:
                break
            inputs = list(c.inputs)
            r = {"path": c.path, "type": c.OPType, "family": c.family,
                 "inputs": self._conn_paths(inputs, readable), "cook_count": _cooks(c)}
            for k in ("bypass", "display", "render"):
                v = getattr(c, k, None)
                if isinstance(v, bool):
                    r[k] = v
            try:
                cook_ms = float(c.cpuCookTime)
                if math.isfinite(cook_ms):
                    r["cook_ms"] = round(cook_ms, 4)
            except Exception:
                pass
            if include_diagnostics:
                minimum = getattr(c, "minInputs", None)
                if isinstance(minimum, int) and len(r["inputs"]) == len(inputs) < minimum:
                    input_notes[c.path] = {"minimum_inputs": minimum, "connected_inputs": len(inputs)}
                if c.isCOMP:
                    r["allow_cooking"] = c.allowCooking
                if r["cook_count"]:
                    cook_frame = _cook_frame(c)
                    if cook_frame is not None:
                        r["cook_abs_frame"] = cook_frame
            try:
                r["errors"], r["warnings"] = (c.errors() or "")[:500], (c.warnings() or "")[:500]
            except Exception:
                pass
            if c.family == "TOP" and _top_reads_verified() and _has_locked_top_output(c):
                try:
                    r["resolution"] = [int(c.width), int(c.height)]
                except Exception:
                    pass
            rows.append(r)
        out = INS.summarize(rows, total=len(vis), filtered=len(kids) - len(vis))
        out["path"] = o.path
        out["hints"] = INS.hints(rows)
        if include_diagnostics:
            out["diagnostics"] = INS.diagnostics(rows, bool(out["truncated"] or out["filtered"]), input_notes)
        out["note"] = ("Cook times are TouchDesigner's own measurements of each operator's last cook; operators that "
                       "did not cook recently show stale or zero times. Hints are heuristics that point at where to "
                       "look, not findings.")
        return out

    def _network_diagnosis(self, root, targets, readable):
        deadline = time.monotonic() + 0.075
        limited = "This diagnosis exceeds its work limit. Use fewer exact targets or expected inputs."

        def check_budget():
            if time.monotonic() > deadline:
                raise ToolFailure("NETWORK_INSPECTION_LIMIT", limited)

        prefix = root.path.rstrip("/") + "/"

        def scoped_readable(facts):
            return readable([fact for fact in facts if fact.path.startswith(prefix)
                             and "/" not in fact.path[len(prefix):]])

        paths = [target["path"] for target in targets]
        if len(set(paths)) != len(targets) or any(
                len({entry["input"] for entry in target.get("expected_inputs", ())})
                != len(target.get("expected_inputs", ())) for target in targets):
            raise ToolFailure("INVALID_ARGS", "Use each target and each of its expected input indexes once.")
        visible = self._compact_known_paths(root.path, paths, 1, scoped_readable, check_budget)
        # Negative wiring facts need whole-component visibility. A target's response must not distinguish
        # an unreadable connected peer from an empty input when both are outside the visible projection.
        child_count = getattr(root, "numChildren", None) if visible else None
        network_readable = False
        if type(child_count) is int and 0 <= child_count <= INS.MAX_DIAGNOSIS_SIBLINGS:
            siblings = root.children
            check_budget()
            network_readable = len(siblings) == child_count
            for start in range(0, child_count, 8):
                check_budget()
                batch = siblings[start:start + 8]
                if len(scoped_readable([self._facts(child, "read") for child in batch])) != len(batch):
                    network_readable = False
                    break
        check_budget()
        source_paths = [entry["source"] for target in targets if target["path"] in visible
                        for entry in target.get("expected_inputs", ())]
        sources = self._compact_known_paths(root.path, source_paths, 1, scoped_readable, check_budget)
        output_indexes = {path: {int(port.index) for port in op.outputConnectors[:MAX_CONNECTOR_ROWS]}
                          for path, op in sources.items()}
        use_guides = sys.platform == "win32" and str(td.app.build) == GUIDES.VERIFIED_BUILD
        samples = {}
        for target in targets:
            check_budget()
            path = target["path"]
            op = visible.get(path)
            if op is None:
                continue
            wiring = self._connector_rows(op.inputConnectors, scoped_readable)
            minimum = getattr(op, "minInputs", None)
            cook_count = _cooks(op)
            # Local errors may contain paths or user text. Return their presence only.
            try:
                error, warning = bool(op.errors(recurse=False)), bool(op.warnings(recurse=False))
            except Exception:
                error, warning = None, None
            guide = GUIDES.guidance_for(op.OPType) if use_guides else None
            samples[path] = {
                "type": op.OPType, "family": op.family, "wiring": wiring,
                "network_readable": network_readable,
                "inputs": [peer["path"] for row in wiring["rows"] for peer in row["peers"]],
                "expected_sources": [entry["output"] in output_indexes.get(entry["source"], ())
                                     for entry in target.get("expected_inputs", ())],
                "minimum_inputs": minimum if type(minimum) is int and minimum >= 0 else None,
                "cook_count": cook_count, "cook_frame": _cook_frame(op) if cook_count else None,
                "operator_fingerprint": _source_sha(f"diagnosis:{self._custom_runtime}:{int(op.id)}:{path}"),
                "error": error, "warning": warning, "operator_use": guide["use"] if guide else None,
            }
        out = {"path": root.path, "diagnosis": INS.diagnose(targets, samples)}
        if len(json.dumps(out, separators=(",", ":")).encode("utf-8")) > INS.MAX_DIAGNOSIS_BYTES:
            raise ToolFailure("NETWORK_INSPECTION_LIMIT", "This diagnosis exceeds its result limit. Use fewer targets.")
        check_budget()
        return out

    def _compact_network(self, root, options, readable):
        deadline = time.monotonic() + 0.075
        limited = "This inspection exceeds the work limit. Use a smaller component or a shallower depth."
        depth = options.get("depth", 1)
        def check_budget():
            if time.monotonic() > deadline:
                raise ToolFailure("NETWORK_INSPECTION_LIMIT", limited)

        if "paths" in options:
            visible = self._compact_known_paths(root.path, options["paths"], depth, readable, check_budget)
        else:
            visible = {}
            pending = deque([(root, 0)])
            while pending:
                parent, level = pending.popleft()
                check_budget()
                children = parent.children
                check_budget()
                for start in range(0, len(children), 32):
                    check_budget()
                    batch = [(self._facts(child, "read"), child) for child in children[start:start + 32]]
                    allowed = {target.path for target in readable([target for target, _ in batch])}
                    if len(visible) + len(allowed) > MAX_COMPACT_OPERATORS:
                        raise ToolFailure("NETWORK_INSPECTION_LIMIT", limited)
                    for target, child in batch:
                        if target.path in allowed:
                            visible[target.path] = child
                            if level + 1 < depth and child.isCOMP:
                                pending.append((child, level + 1))

        query = options.get("query", "").casefold().split()
        state = options.get("state")
        guide_available = sys.platform == "win32" and str(td.app.build) == GUIDES.VERIFIED_BUILD
        guidance = {}
        rows = []
        for path, child in sorted(visible.items()):
            check_budget()
            op_type = child.OPType
            if query:
                fields = f"{child.name} {op_type}".casefold()
                if guide_available:
                    if op_type not in guidance:
                        guidance[op_type] = GUIDES.search_text(op_type).casefold()
                    fields += " " + guidance[op_type]
                if any(term not in fields for term in query):
                    continue
            row = {"path": path, "type": op_type}
            if state:
                if child.isCOMP:
                    continue
                status = child.errors if state == "error" else child.warnings
                if not status(recurse=False):
                    continue
                row[state] = True
            rows.append(row)

        offset, limit = options.get("offset", 0), options.get("limit", 40)
        page = rows[offset:offset + limit]
        for row in page:
            check_budget()
            child = visible[row["path"]]
            if not child.isCOMP:
                if state != "error" and child.errors(recurse=False):
                    row["error"] = True
                if state != "warning" and child.warnings(recurse=False):
                    row["warning"] = True
        out = {"path": root.path, "depth": depth, "operators": page, "total": len(rows),
               "next_offset": offset + limit if offset + limit < len(rows) else None}
        if query:
            out["purpose_search"] = guide_available
        shown = {row["path"]: row["path"] for row in page}
        if options.get("dependencies"):
            wires, partial = self._native_wires(shown, visible, deadline, limited, "NETWORK_INSPECTION_LIMIT")
            out["edges"] = [[wire["source"], wire["target"], wire["output_index"], wire["input_index"]] for wire in wires]
            out["edges_truncated"] = partial
        if "parameters" in options:
            targets = {(entry["path"], name) for entry in options["parameters"] if entry["path"] in shown
                       for name in entry["names"]}
            references = []
            for path, name in sorted(targets):
                check_budget()
                ref = self._compact_reference(visible[path], name, readable)
                if ref is not None:
                    references.append(ref)
            out["parameter_references"] = references
        check_budget()
        return out

    def _compact_known_paths(self, root, paths, depth, readable, check_budget):
        """Check the full path chain before any native lookup. Omit unavailable paths uniformly."""
        prefix = root.rstrip("/") + "/"
        visible = {}
        for path in sorted(set(paths)):
            check_budget()
            if not path.startswith(prefix):
                continue
            names = path[len(prefix):].split("/")
            if len(names) > depth or any(not re.fullmatch(r"[A-Za-z0-9_]+", name) for name in names):
                continue
            chain = [prefix + "/".join(names[:i]) for i in range(1, len(names) + 1)]
            targets = [self._facts(None, "read", path=ancestor) for ancestor in chain]
            if len(readable(targets)) != len(chain):
                continue
            child = td.op(path)
            check_budget()
            if child is not None and child.path == path and readable([self._facts(child, "read")]):
                visible[path] = child
        return visible

    def _compact_reference(self, child, name, readable):
        par = self._compact_parameter(child, name)
        if par is None:
            return None
        mode = str(par.mode).split(".")[-1]
        if mode not in ("EXPRESSION", "BIND", "EXPORT"):
            return None
        candidate = None
        if mode != "EXPORT":
            candidate = INS.literal_reference(par.expr if mode == "EXPRESSION" else par.bindExpr)
        matches = []
        if candidate is not None:
            literal, kind, name_in_peer = candidate
            if LITERAL_OP_PATH.fullmatch(literal):
                path = posixpath.normpath(posixpath.join(child.parent().path, literal))
                peer = td.op(path) if readable([self._facts(None, "read", path=path)]) else None
                if peer is not None and peer.path == path and readable([self._facts(peer, "read")]):
                    if kind == "channel" and peer.family == "CHOP":
                        matches.append({"operator": path, kind: name_in_peer})
                    elif kind == "parameter" and self._compact_parameter(peer, name_in_peer) is not None:
                        matches.append({"operator": path, kind: name_in_peer})
        return {"operator": child.path, "parameter": name, "mode": mode, "candidates": matches,
                "unresolved": not matches}

    @staticmethod
    def _compact_parameter(child, name):
        if _denied_par(name) or child.OPType in EXECUTABLE_TYPES:
            return None
        par = getattr(child.par, name, None)
        if (par is not None and getattr(par, "name", None) == name
                and par.style not in REFERENCE_STYLES and not getattr(par, "password", False)):
            return par
        return None

    def _t_capture_network(self, args, res, label, readable):
        """Snapshot native wiring and positions. The handler renders this plain data."""
        if sys.platform != "win32" or str(td.app.build) != DIAGRAM.VERIFIED_BUILD:
            raise ToolFailure("NETWORK_VISUAL_UNVERIFIED", "Network diagrams are verified on Windows with TouchDesigner 2025.32440.")
        now = time.monotonic()
        if now - self._last_diagram < 1.0:
            raise ToolFailure("RATE_LIMITED", "Network diagrams are limited to one request per second per component.")
        self._last_diagram = now
        deadline = now + 0.05
        op = res.context["op"]
        children = op.children
        limited = "This network exceeds the inspection work limit. Inspect a smaller component."
        if len(children) > MAX_DIAGRAM_CHILDREN:
            raise ToolFailure("NETWORK_VISUAL_LIMIT", limited)
        visible = sorted(readable([self._facts(child, "read") for child in children]), key=lambda t: t.path)
        allowed = {target.path: index for index, target in enumerate(visible[:DIAGRAM.MAX_NODES], 1)}
        by_path = {child.path: child for child in children if child.path in allowed}
        nodes = [{"id": ident, "path": path, "name": by_path[path].name, "type": by_path[path].OPType,
                  "family": by_path[path].family, "x": _pos(by_path[path], "nodeX"),
                  "y": _pos(by_path[path], "nodeY")} for path, ident in allowed.items()]
        if time.monotonic() > deadline:
            raise ToolFailure("NETWORK_VISUAL_LIMIT", limited)
        edges, partial_edges = self._native_wires(allowed, by_path, deadline, limited, "NETWORK_VISUAL_LIMIT",
                                                MAX_DIAGRAM_CONNECTOR_WORK)
        locations = {}
        for node in nodes:
            locations.setdefault((node["x"], node["y"]), []).append(node["id"])
        overlaps = [ids for ids in locations.values() if len(ids) > 1][:8]
        return {"path": op.path, "representation": "rendered_network_diagram", "nodes": nodes, "edges": edges,
                "partial": len(nodes) < len(visible) or partial_edges, "overlapping_nodes": overlaps,
                "note": "Solid arrows show native wires between shown nodes. Dotted lines lead from a displaced "
                        "label to its actual position. IDs match the structured node rows. An omitted wire does "
                        "not establish that a port is unconnected. Confirm state with structured tools."}

    def _layout_snapshot(self, args, parent, readable):
        if sys.platform != "win32" or str(td.app.build) != DIAGRAM.VERIFIED_BUILD:
            raise ToolFailure("LAYOUT_UNVERIFIED", "Layout is verified on Windows with TouchDesigner 2025.32440.")
        deadline = time.monotonic() + 0.075
        limited = "This layout exceeds the inspection work limit. Select a smaller network."
        anchors = set(args.get("anchors", ()))
        paths = None
        if "nodes" in args:
            paths = set(args["nodes"]) | anchors
            if len(paths) > NETWORK_LAYOUT.MAX_NODES:
                raise ToolFailure("LAYOUT_LIMIT", limited)
            children = [self._op(path) for path in sorted(paths)]
            if any(child.parent() != parent for child in children):
                raise ToolFailure("LAYOUT_SELECTION", "Select exact direct children of the component.")
        else:
            children = parent.children
            if len(children) > MAX_DIAGRAM_CHILDREN:
                raise ToolFailure("LAYOUT_LIMIT", limited)
        allowed = sorted(t.path for t in readable([self._facts(None, "read", path=child.path) for child in children]))
        if paths is not None and len(allowed) != len(paths):
            raise ToolFailure("DENIED", "Every selected node must be readable.")
        if not anchors.issubset(allowed):
            raise ToolFailure("LAYOUT_SELECTION", "Select anchors among the readable direct children.")
        if len(allowed) > NETWORK_LAYOUT.MAX_NODES or time.monotonic() > deadline:
            raise ToolFailure("LAYOUT_LIMIT", limited)
        visible = set(allowed)
        by_path = {child.path: child for child in children if child.path in visible}
        nodes = {}
        for path in allowed:
            op = by_path[path]
            row = {"id": int(op.id), "type": op.OPType, "x": int(op.nodeX), "y": int(op.nodeY),
                   "width": int(op.nodeWidth), "height": int(op.nodeHeight)}
            if (max(abs(row["x"]), abs(row["y"])) > NETWORK_LAYOUT.MAX_COORDINATE
                    or not 1 <= row["width"] <= NETWORK_LAYOUT.MAX_SIZE
                    or not 1 <= row["height"] <= NETWORK_LAYOUT.MAX_SIZE):
                raise ToolFailure("LAYOUT_LIMIT", limited)
            nodes[path] = row
        edges, partial = self._native_wires({path: path for path in allowed}, by_path, deadline, limited,
                                           "LAYOUT_LIMIT", MAX_DIAGRAM_CONNECTOR_WORK)
        if partial or len(edges) > NETWORK_LAYOUT.MAX_EDGES or time.monotonic() > deadline:
            raise ToolFailure("LAYOUT_LIMIT", limited)
        edges.sort(key=lambda row: (row["source"], row["target"], row["output_index"], row["input_index"]))
        return {"path": parent.path, "parent_id": int(parent.id), "nodes": nodes, "edges": edges}

    @staticmethod
    def _layout_preview(args, snapshot):
        direction = args["direction"]
        scope = "selection" if "nodes" in args else "component"
        anchors = set(args.get("anchors", ()))
        edges = snapshot["edges"]
        plan = NETWORK_LAYOUT.propose(snapshot["nodes"], [(edge["source"], edge["target"]) for edge in edges], direction, anchors)
        if any(max(map(abs, row["after"])) > NETWORK_LAYOUT.MAX_COORDINATE for row in plan["nodes"]):
            raise ToolFailure("LAYOUT_LIMIT", "The proposed coordinates exceed the layout limit.")
        return dict(plan, path=snapshot["path"], direction=direction, measurement_scope=scope, edges=edges,
                    preview_sha256=_state_sha([snapshot, direction, scope, sorted(anchors), plan["nodes"]]))

    def _t_preview_layout(self, args, res, label, readable):
        snapshot = self._layout_snapshot(args, res.context["op"], readable)
        return self._layout_preview(args, snapshot)

    def layout_view(self, args, readable):
        parent = self._op(args["path"], "component")
        if not parent.isCOMP:
            raise ToolFailure("INVALID_ARGS", "A layout requires a component.")
        return self._layout_preview(args, self._layout_snapshot(args, parent, readable))

    def layout_scope(self, path, readable):
        # Authorize membership before the native eligibility check touches any child data.
        if path != self.layout.root or self.layout.parent_id is None:
            raise ToolFailure("GROUP_INELIGIBLE", "Use the enrolled disposable layout component.")
        self.refresh_protected(strict=True)
        parent = self._op(path, "component")
        if int(parent.id) != self.layout.parent_id or parent.OPType != "baseCOMP":
            raise ToolFailure("GROUP_INELIGIBLE", "Use the enrolled disposable layout component.")
        children = parent.children
        targets = [self._facts(None, "read", path=node.path) for node in children]
        if len(targets) > NETWORK_LAYOUT.MAX_NODES or len(readable(targets)) != len(targets):
            raise ToolFailure("DENIED", "Reviewed layout changes need read access to the entire bounded component.")
        return [path, *sorted(target.path for target in targets)]

    @staticmethod
    def _native_wires(allowed, by_path, deadline, limited, limit_code, work=None):
        edges = []
        for path, target in allowed.items():
            connectors = by_path[path].inputConnectors
            if work is not None:
                work -= len(connectors)
            if (work is not None and work < 0) or time.monotonic() > deadline:
                raise ToolFailure(limit_code, limited)
            for connector in connectors:
                links = connector.connections
                if work is not None:
                    work -= len(links)
                if (work is not None and work < 0) or time.monotonic() > deadline:
                    raise ToolFailure(limit_code, limited)
                for link in links:
                    if work is None and time.monotonic() > deadline:
                        raise ToolFailure(limit_code, limited)
                    source = allowed.get(link.owner.path)
                    if source is not None:
                        if len(edges) == DIAGRAM.MAX_EDGES:
                            return edges, True
                        edges.append({"source": source, "target": target, "output_index": int(link.index),
                                      "input_index": int(connector.index)})
        return edges, False

    # -- mutations --
    def _t_set_parameters(self, args, res, label, readable):
        o, pars = res.context["op"], res.context["pars"]
        values, exprs = args.get("values", {}), args.get("expressions", {}) or {}
        prev = {name: _par_state(par) for name, par in pars.items()}
        callback = o.OPType in APPROVABLE_CREATE_TYPES

        def do():
            if callback and "active" in values and not bool(values["active"]):
                pars["active"].val = False
            for name, value in values.items():
                if not (callback and name == "active"):
                    pars[name].val = value
            for name, text in exprs.items():
                pars[name].expr = text
            if callback and values.get("active"):
                pars["active"].val = True
            for name in values:
                if _par_state(pars[name])["mode"] != "CONSTANT":
                    raise ToolFailure("EXECUTION_FAILED", f"TouchDesigner did not set {name} to constant mode.")
            for name, text in exprs.items():
                state = _par_state(pars[name])
                if state["mode"] != "EXPRESSION" or state["expr"] != text:
                    raise ToolFailure("EXECUTION_FAILED", f"TouchDesigner did not set the expression for {name}.")
        _, stack = self._mutate(label, do)
        now = {n: _par_state(pars[n])["value"] for n in values}
        out = {"path": o.path, "previous": {n: prev[n]["value"] for n in values}, "now": now,
               "previous_modes": {n: state["mode"] for n, state in prev.items()},
               "_audit": {"kind": "set_params", "path": o.path, "stack": stack, "prev": prev, "op_id": int(o.id),
                          "reversible": "td_undo" if stack else "no"}}
        for key in ("input_parent", "output_parent"):
            if key in res.context:
                out["_audit"][key] = res.context[key]
        if callback:
            out["_audit"]["callback_state_sha256"] = _state_sha(self._callback_state(o))
        if exprs:
            out["expressions_set"] = {n: str(pars[n].expr) for n in exprs}
            out["validated_operator_references"] = res.context["references"]
        return out

    def group_stack(self):
        stack = self._stack()
        if stack is None:
            raise ToolFailure("UNDO_CONFLICT", "The native undo history is unavailable.")
        return stack

    def group_environment(self, *, topology_root=""):
        """Require a small disposable graph of plain operators outside this TDflowMCP instance."""
        roots = {o.path: o for o in td.op("/").children}
        if set(roots) != {"/project1", "/ui", "/sys", "/local"}:
            raise ToolFailure("GROUP_ENVIRONMENT", "The disposable project must have no other user networks.")
        local_nodes = roots["/local"].findChildren()
        if len(local_nodes) != 54 or _state_sha(sorted((o.path, o.OPType) for o in local_nodes)) != GROUP_STOCK_LOCAL:
            raise ToolFailure("GROUP_ENVIRONMENT", "The disposable project's local system network changed.")
        self._check_group_local_callbacks(local_nodes)
        self._check_group_component()
        pending = [roots["/project1"]]
        checked = 0
        while pending:
            o = pending.pop()
            if o == self.comp:
                continue
            if topology_root and o.path == topology_root:
                continue  # the topology adapter verifies this exact enrolled subtree separately
            checked += 1
            kinds = ("baseCOMP", "containerCOMP") if checked == 1 else ("baseCOMP", "constantTOP", "nullTOP")
            if o is None or checked > 64 or o.OPType not in kinds:
                raise ToolFailure("GROUP_ENVIRONMENT", "Use a disposable project with only Base COMPs and Constant or Null TOPs.")
            for par in o.pars():
                if par.isCustom:
                    raise ToolFailure("GROUP_ENVIRONMENT", "Disposable projects must have no custom controls.")
                if par.isDefault:
                    continue
                if str(par.mode).split(".")[-1] == "CONSTANT":
                    if o.OPType == "constantTOP" and GROUP_SCALAR_STYLES.get(par.name) == par.style:
                        continue
                    if checked == 1 and o.OPType == "containerCOMP":
                        if par.name in GROUP_ROOT_LAYOUT or (par.name in ("resizecomp", "repocomp")
                                                             and par.val in (None, "")):
                            continue
                raise ToolFailure("GROUP_ENVIRONMENT", "The disposable graph has a setting outside scalar eligibility.")
            if o.isCOMP:
                children = o.children
                if len(children) + checked + len(pending) > 65:
                    raise ToolFailure("GROUP_ENVIRONMENT", "The disposable evaluation network exceeds the operator limit.")
                pending.extend(children)

    def _check_group_local_callbacks(self, nodes):
        facts = []
        for o in nodes:
            if o.OPType not in APPROVABLE_CREATE_TYPES and o.OPType not in ("textDAT", "replicatorCOMP"):
                continue
            authored = o.OPType != "replicatorCOMP"
            if authored and not _has_dat_source(o):
                raise ToolFailure("GROUP_ENVIRONMENT", "A local system callback source cannot be verified.")
            state = self._callback_state(o, o.text if authored else "")
            del state["id"]
            state["inputs"] = [path for path, _ in state["inputs"]]
            facts.append((o.path, True, state))
        if _state_sha(sorted(facts)) != GROUP_STOCK_LOCAL_CALLBACKS:
            raise ToolFailure("GROUP_ENVIRONMENT", "The disposable project's local system callbacks changed.")

    def _check_group_component(self):
        manifest = self._group_manifest
        comp = self.comp
        src, local = comp.op("src"), comp.op("local")
        if not manifest or src is None or local is None:
            raise ToolFailure("GROUP_ENVIRONMENT", "The disposable project needs the stock TDflowMCP component.")
        expected = {name: "textDAT" for name in (*manifest["dats"], "manifest")}
        expected.update(src="baseCOMP", local="baseCOMP", frame_exec="executeDAT", par_exec="parameterexecuteDAT")
        if ({o.name: o.OPType for o in comp.children} != expected
                or {o.name: o.OPType for o in src.children} != {m["dat"]: "textDAT" for m in manifest["modules"].values()}
                or {o.name: o.OPType for o in local.children} != {"time": "timeCOMP"}):
            raise ToolFailure("GROUP_ENVIRONMENT", "The disposable project needs the stock TDflowMCP component.")
        sources = dict(manifest["callbacks"])
        sources.update({name: manifest["dats"][name] for name in ("loader", "TDflowMCPExt")})
        for name, entry in sources.items():
            dat = comp.op(name)
            if not _has_dat_source(dat) or _source_sha(dat.text.replace("\r\n", "\n")) != entry["sha256"]:
                raise ToolFailure("GROUP_ENVIRONMENT", "A stock TDflowMCP execution source changed.")
        watch = comp.op("par_exec").par.op
        if str(watch.mode).split(".")[-1] != "CONSTANT" or watch.val != "..":
            raise ToolFailure("GROUP_ENVIRONMENT", "The TDflowMCP parameter callback target changed.")

    def group_scalar(self, step):
        """Only owner-marked built-in constants qualify. Never evaluate a dynamic parameter for a preview."""
        o = self._op(step["path"])
        name = step["name"]
        if (self._group_targets.get(o.path) != int(o.id) or o.OPType != "constantTOP"
                or name not in GROUP_SCALAR_STYLES or "tdflowgroup" not in o.tags or o.inputs or o.outputs):
            raise ToolFailure("GROUP_INELIGIBLE", "Use only owner-marked, unwired Constant TOP color and alpha controls.")
        par = getattr(o.par, name, None)
        if (par is None or par.name != name or par.style != GROUP_SCALAR_STYLES[name] or par.isCustom
                or str(par.mode).split(".")[-1] != "CONSTANT"):
            raise ToolFailure("GROUP_INELIGIBLE", "Only built-in constant-mode color and alpha controls qualify.")
        args = {"path": o.path, "values": {name: step["value"]}}
        res = self._resolve_params(args)
        if res.context.get("validation_failure") or any(t.action != "update" for t in res.targets):
            raise ToolFailure("GROUP_INELIGIBLE", "This change is outside the scalar evaluation contract.")
        state = _par_state(par)
        value = state["value"]
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise ToolFailure("GROUP_INELIGIBLE", "The current scalar is outside the supported 0–1 recovery range.")
        return res, {"op_id": int(o.id), "type": o.OPType, "mode": state["mode"], "value": float(value)}

    def apply_group_scalar(self, step, res, label):
        args = {"path": step["path"], "values": {step["name"]: step["value"]}}
        out = self._t_set_parameters(args, res, label, None)
        return out["_audit"]

    def _t_create_operator(self, args, res, label, readable):
        parent, cls, path = res.context["parent"], res.context["cls"], res.context["path"]
        if parent.op(args["name"]) is not None:
            raise ToolFailure("INVALID_ARGS", "the operator already exists")
        # Dogfood finding (2A): without a position the node used to land at 0,0 on top of the network. Now it
        # goes to the right of the rightmost node (bounded read of the siblings' boxes; nothing is cooked).
        auto = None
        if "x" not in args and "y" not in args:
            boxes, kids = [], list(parent.children[:500])
            # Only siblings the caller can read: the answer returns the position, which must not reveal where
            # a hidden or protected node (the TDflowMCP component, for example) sits (review 11).
            vis = {t.path for t in readable([self._facts(c, "read") for c in kids])}
            for c in kids:
                if c.path not in vis:
                    continue
                try:
                    boxes.append((int(c.nodeX), int(c.nodeY), int(c.nodeWidth), int(c.nodeHeight)))
                except Exception:
                    pass
            auto = LAYOUT.default_position(boxes)

        staged = args["type"] in APPROVABLE_CREATE_TYPES

        def do():
            n = parent.create(cls, args["name"])
            definition = res.context.get("stock_definition")
            if definition:
                _, after, names = custompars.plan(n, definition)
                page = definition["page"]
                custompars.apply(n, page, after)
                if dict(custompars.snapshot(n, page, names), page=page) != definition_state(definition):
                    raise ToolFailure("EXECUTION_FAILED", "The new component did not accept its reviewed controls.")
            if staged:
                # D20 staging: an approved executable DAT is created switched off. Its text and its activation are
                # separate, approval-gated changes.
                # Review 14: fail inside the undo block, so a create that cannot be left switched off is rolled back.
                for pn in ACTIVATION_PARAMS:
                    p = getattr(n.par, pn, None)
                    if p is None:
                        raise ToolFailure("EXECUTION_FAILED", f"the operator has no {pn} parameter to stage it off")
                    p.val = False
                    if bool(p.eval()):
                        raise ToolFailure("EXECUTION_FAILED", "the operator could not be created switched off")
            if auto is not None:
                n.nodeX, n.nodeY = auto
            if "x" in args:
                n.nodeX = int(args["x"])
            if "y" in args:
                n.nodeY = int(args["y"])
            return n
        n, stack = self._mutate(label, do)
        out = {"path": n.path, "type": n.OPType, "family": n.family, "x": _pos(n, "nodeX"), "y": _pos(n, "nodeY"),
               "_audit": {"kind": "create", "path": n.path, "type": n.OPType, "stack": stack,
                          "reversible": "td_undo" if stack else "no"}}
        if staged:
            out["staged_inactive"] = True                                  # checked inside do(), rolled back if not
        if args["type"] == "outTOP" or self._is_enrolled_port(n):
            key = "input_parent" if port_effect(args["type"]) == "component_input" else "output_parent"
            out["_audit"][key] = parent.path
        return out

    def _apply_custom(self, o, page, before, after, label):
        names = list(before["parameters"])
        undo = td.ui.undo
        undo.startBlock(label)
        try:
            try:
                custompars.apply(o, page, after)
                if custompars.snapshot(o, page, names) != after:
                    raise ValueError("definition differs from plan")
            except Exception:
                restored = False
                try:
                    custompars.apply(o, page, before)
                    restored = custompars.snapshot(o, page, names) == before
                except Exception:
                    pass
                if restored:
                    raise ToolFailure("EXECUTION_FAILED", "TouchDesigner refused the definition. The prior state was restored.",
                                      restored=True, _audit={"custom_definition_restored": True}) from None
                raise ToolFailure("OUTCOME_UNKNOWN", "Definition recovery could not be verified. Check the component in TouchDesigner.",
                                  restored=False, _audit={"custom_definition_restored": False}) from None
        finally:
            try:
                undo.endBlock()
            except Exception:
                raise ToolFailure("OUTCOME_UNKNOWN", "TouchDesigner did not close the definition edit. Check the component.") from None

    def _t_edit_custom_parameters(self, args, res, label, readable):
        ctx = res.context
        before, after, o = ctx["before"], ctx["after"], ctx["op"]
        snap = ctx.get("planned_snapshot")
        if not ctx.get("snapshot_id") or snap != ctx["snapshot"]:
            raise ToolFailure("PRECONDITION_CHANGED", "The component changed before its recovery snapshot was recorded.")
        page = args["page"]
        self._apply_custom(o, page, before, after, label)
        return {"path": o.path, "page": page, "parameters": after["order"],
                "_audit": {"kind": "custom_parameters", "path": o.path, "op_id": int(o.id), "page": page,
                           "names": list(before["parameters"]),
                           "affected_parameters": [t.param for t in res.targets if t.param],
                           "before_sha": snap[3], "after_sha": snap[4],
                           "runtime": self._custom_runtime, "snapshot": ctx["snapshot_id"], "stack": self._stack(),
                           "reversible": "snapshot"}}

    # ---- Phase 3: experiments and project save -------------------------------------------------
    def _experiment_identity(self, e, origin):
        return [self._custom_runtime, int(e.id), int(origin.id), int(origin.parent().id)]

    def _experiment_origin(self, e):
        origin = td.op(str(e.fetch(EXPERIMENT_KEY, "", search=False) or ""))
        if origin is None or not origin.isCOMP or origin.parent() is None or e.parent() is None or \
                origin.path == e.path or origin.parent().path != e.parent().path or \
                e.fetch(EXPERIMENT_LINEAGE, None, search=False) != self._experiment_identity(e, origin):
            raise ToolFailure("EXPERIMENT_CONFLICT", "The experiment and original no longer have verified lineage "
                              "in this running project. Inspect them in TouchDesigner.")
        return origin

    @staticmethod
    def _checkpoint_state(root):
        if (root.OPType not in ("baseCOMP", "containerCOMP") or root.bypass
                or len(root.children) > MAX_CHECKPOINT_TOPS):
            return None
        if any(port.connections for port in (*root.inputConnectors, *root.outputConnectors,
                                              *root.inputCOMPConnectors, *root.outputCOMPConnectors)):
            return None
        children = tuple(sorted(root.children, key=lambda op: op.name))
        if any(child.OPType not in CHECKPOINT_TOPS or child.bypass or child.lock for child in children):
            return None
        ids = {int(op.id) for op in children}
        facts = []
        for op in (root, *children):
            constants = {}
            for par in op.pars():
                if par.isCustom:
                    return None
                if par.isDefault:
                    continue
                if (str(par.mode).split(".")[-1] != "CONSTANT" or par.style in REFERENCE_STYLES
                        or _denied_par(par.name) or (getattr(par, "isMenu", False) and getattr(par, "menuSource", ""))):
                    return None
                constants[par.name] = _jsonable(par.val)
            links = []
            for port in op.inputConnectors:
                for peer in port.connections:
                    if int(peer.owner.id) not in ids:
                        return None
                    links.append([int(port.index), peer.owner.name, int(peer.index)])
            facts.append([op.path[len(root.path):], op.OPType, constants, links])
        return facts

    def _resolve_copy(self, args):
        """Copying is classified like reading every operator in the source and creating every operator in the copy
        (so read denies, protection and the creation allowlist apply inside the subtree), plus execute for anything
        that would run code once copied: executable types, parameters not in constant mode (expressions, binds,
        exports) and constant parameters that name operators, DATs or files. Set denylisted parameters (an external
        .tox, clone, extension...) make the copy G3-denied in any mode. Parameters still at TouchDesigner's default
        (some COMP parameters default to an expression) are not new code. Anything that cannot be inspected fails
        closed. Review 16: the approval also binds a hash of the code carried by the copy."""
        src = self._op(args["path"], "component")
        if not src.isCOMP or src.parent() is None:
            raise ToolFailure("INVALID_ARGS", f"{src.path} is not a component that can be copied.")
        parent = src.parent()
        if parent.op(args["name"]) is not None:
            raise ToolFailure("INVALID_ARGS", f"{parent.path}/{args['name']} already exists")
        ops = [src] + list(src.findChildren())
        if len(ops) > MAX_COPY:
            raise ToolFailure("INVALID_ARGS", f"the component has {len(ops)} operators; at most {MAX_COPY} can be copied")
        new = parent.path.rstrip("/") + "/" + args["name"]
        ts, code = [], hashlib.sha256()
        for o in ops:
            if RESERVED_TAGS & set(o.tags):
                raise ToolFailure("INVALID_ARGS", f"{o.path} is a TDflowMCP or project-memory component; it cannot be "
                                                  "copied")
            ts.append(self._facts(o, "read"))
            p = new + o.path[len(src.path):]
            ts.append(self._facts(None, "create", path=p, op_type=o.OPType))
            if o.OPType in EXECUTABLE_TYPES:
                ts.append(self._facts(None, "execute", path=p, op_type=o.OPType, change="copy"))
                if o.OPType not in APPROVABLE_CREATE_TYPES:
                    continue                  # policy denies creation; do not inspect code-bearing output
            if _has_dat_source(o) and (o.OPType in EXECUTABLE_TYPES or DATA_TAG not in o.tags):
                try:
                    code.update(f"{o.path}\0{o.text}\0".encode("utf-8", "replace"))
                except Exception:
                    raise ToolFailure("INVALID_ARGS", f"the text of {o.path} cannot be read; nothing was copied")
            for par in o.pars():
                try:
                    if par.isDefault:
                        continue
                    mode = str(par.mode).split(".")[-1]
                    if _denied_par(par.name):
                        ts.append(self._facts(None, "update", path=p, op_type=o.OPType, change="param",
                                              param=par.name))
                    if mode != "CONSTANT":
                        ts.append(self._facts(None, "execute", path=p, op_type=o.OPType, change="copied_expression",
                                              param=par.name))
                        code.update(f"{o.path}\0{par.name}\0{mode}\0{par.expr if mode == 'EXPRESSION' else ''}"
                                    f"\0{getattr(par, 'bindExpr', '')}\0".encode("utf-8", "replace"))
                    elif par.style in REFERENCE_STYLES:
                        ts.append(self._facts(None, "execute", path=p, op_type=o.OPType, change="copied_reference",
                                              param=par.name))
                        code.update(f"{o.path}\0{par.name}\0{par.val}\0".encode("utf-8", "replace"))
                except ToolFailure:
                    raise
                except Exception:
                    raise ToolFailure("INVALID_ARGS", f"parameter {par.name} of {o.path} cannot be inspected; nothing was "
                                                      "copied")
        ctx = {"op": src, "parent": parent, "path": new,
               "content_fact": ["copies_code_sha256", code.hexdigest()],
               "approval_facts": [["experiment_source", str(int(src.id)), str(int(parent.id))]],
               "mutation_identity": [int(src.id), int(parent.id)]}
        if args.get("inert"):
            state = self._checkpoint_state(src)
            if state is None:
                ctx["validation_failure"] = ToolFailure(
                    "CHECKPOINT_UNSAFE", "An inert checkpoint requires an isolated, constant TOP network.")
            digest = _state_sha(state) if state is not None else None
            ctx["mutation_identity"].append(digest)
            ctx["checkpoint_digest"] = digest
        return Resolution(ts, ctx)

    def _t_experiment_create(self, args, res, label, readable):
        src, parent, path = res.context["op"], res.context["parent"], res.context["path"]

        def do():
            n = parent.copy(src, name=args["name"])
            if n.path != path:
                raise ToolFailure("EXECUTION_FAILED", "TouchDesigner named the copy differently")
            # Review 16: copied executable operators are staged switched off, like tdflow_create_operator.
            for c in [n] + list(n.findChildren()):
                if c.OPType in EXECUTABLE_TYPES:
                    for pn in ACTIVATION_PARAMS:
                        q = getattr(c.par, pn, None)
                        if q is not None:
                            if str(q.mode).split(".")[-1] != "CONSTANT":
                                q.mode = type(q.mode).CONSTANT
                            q.val = False
                            if bool(q.eval()):
                                raise ToolFailure("EXECUTION_FAILED", f"{c.path} could not be switched off")
            n.tags.add(EXPERIMENT_TAG)
            n.store(EXPERIMENT_KEY, src.path)
            n.store(EXPERIMENT_LINEAGE, self._experiment_identity(n, src))
            if args.get("inert"):                    # a snapshot: kept, not cooked, until it is promoted
                n.allowCooking = False
                n.store(INERT_KEY, True)
                digest = _state_sha(self._checkpoint_state(n))
                if n.allowCooking or digest != res.context["checkpoint_digest"]:
                    raise ToolFailure("OUTCOME_UNKNOWN", "Could not verify the checkpoint copy and cooking state.")
                n.store(CHECKPOINT_STATE, digest)
            try:
                n.nodeX, n.nodeY = int(src.nodeX) + int(src.nodeWidth) + 40, int(src.nodeY)
            except Exception:
                pass
            return n
        n, stack = self._mutate(label, do)
        out = {"path": n.path, "copied_from": src.path, "operators": 1 + len(n.findChildren()),
               "inert": bool(args.get("inert")),
               "executable_operators_switched_off": sum(1 for c in n.findChildren() if c.OPType in EXECUTABLE_TYPES),
               "_audit": {"kind": "create", "path": n.path, "type": n.OPType, "stack": stack,
                          "reversible": "td_undo" if stack else "no"}}
        if args.get("inert"):
            out["_audit"]["checkpoint_digest"] = res.context["checkpoint_digest"]
        return out

    def _t_experiment_promote(self, args, res, label, readable):
        """Replace the original with the experiment in one undo block: the experiment takes the original's name,
        position and operator wiring; references by path keep working."""
        e, origin = res.context["op"], res.context["origin"]
        name, path, typ = origin.name, origin.path, origin.OPType
        ins, outs = res.context["ins"], res.context["outs"]
        inert = bool(e.fetch(INERT_KEY, False, search=False))
        checkpoint_digest = e.fetch(CHECKPOINT_STATE, None, search=False) if inert else None

        def do():
            x, y = int(origin.nodeX), int(origin.nodeY)
            origin.destroy()
            e.name = name
            if e.path != path:
                raise ToolFailure("EXECUTION_FAILED", "the experiment could not take the original's name")
            e.nodeX, e.nodeY = x, y
            lost = 0
            for i, srcs in enumerate(ins):
                for owner, idx in srcs:
                    try:
                        owner.outputConnectors[idx].connect(e.inputConnectors[i])
                    except Exception:
                        lost += 1
            for j, dsts in enumerate(outs):
                for owner, idx in dsts:
                    try:
                        e.outputConnectors[j].connect(owner.inputConnectors[idx])
                    except Exception:
                        lost += 1
            if inert:
                if lost or _state_sha(self._checkpoint_state(e)) != checkpoint_digest:
                    raise ToolFailure("OUTCOME_UNKNOWN", "The checkpoint replacement could not be verified.")
                e.allowCooking = True                # a restored snapshot cooks again
                if not e.allowCooking:
                    raise ToolFailure("OUTCOME_UNKNOWN", "TouchDesigner did not confirm the restored cooking state.")
            e.tags.remove(EXPERIMENT_TAG)            # last: TD's undo does not revert tags or storage (see undo)
            e.unstore(EXPERIMENT_KEY)
            e.unstore(EXPERIMENT_LINEAGE)
            e.unstore(INERT_KEY)
            e.unstore(CHECKPOINT_STATE)
            return lost
        lost, stack = self._mutate(label, do)
        out = {"promoted": e.path, "replaced": typ, "connections_lost": lost,
               "_audit": {"kind": "promote", "path": path, "type": typ, "experiment": args["path"], "inert": inert,
                          "checkpoint_digest": checkpoint_digest,
                          "experiment_type": e.OPType, "stack": stack, "reversible": "td_undo" if stack else "no"}}
        if inert:
            out["verified"] = True
            out["_audit"]["checkpoint_undo_effects"] = [
                [target.action, target.path, target.change, target.param]
                for target in res.targets if target.action != "read"
            ]
        return out

    def _t_experiment_discard(self, args, res, label, readable):
        return self._t_delete_operator(args, res, label, readable)

    def _t_save_project(self, args, res, label, readable):
        """Approval only (A1). Saves the open project like TouchDesigner's own save (which may add a version number to
        the file name, depending on the user's preferences). Returns the file name TouchDesigner reports."""
        if not td.project.folder or not td.project.name:
            raise ToolFailure("INVALID_ARGS", "the project has never been saved; save it once in TouchDesigner")
        ok = td.project.save()
        if ok is False:
            raise ToolFailure("EXECUTION_FAILED", "TouchDesigner did not save the project")
        return {"saved": td.project.name, "_audit": {"kind": "save", "reversible": "no"}}

    def _t_delete_operator(self, args, res, label, readable):
        o = res.context["op"]
        path, typ = o.path, o.OPType
        _, stack = self._mutate(label, o.destroy)
        if td.op(path) is not None:
            raise ToolFailure("EXECUTION_FAILED", "the operator still exists")
        return {"deleted": path, "count": res.context["count"],
                "_audit": {"kind": "delete", "path": path, "type": typ, "stack": stack,
                           "output_parent": res.context.get("output_parent"), "input_parent": res.context.get("input_parent"),
                           "reversible": "td_undo" if stack else "no"}}

    def _wired(self, src, dst, di):
        conns = dst.inputConnectors[di].connections
        return any(c.owner.path == src.path for c in conns)

    def _t_connect(self, args, res, label, readable):
        c = res.context
        src, dst, si, di = c["src"], c["dst"], c["si"], c["di"]
        before = [x.owner.path for x in dst.inputConnectors[di].connections]
        _, stack = self._mutate(label, lambda: src.outputConnectors[si].connect(dst.inputConnectors[di]))
        if not self._wired(src, dst, di):
            raise ToolFailure("EXECUTION_FAILED", "the wire was not created")
        return {"src": src.path, "dst": dst.path, "src_index": si, "dst_index": di,
                "_audit": {"kind": "connect", "src": src.path, "dst": dst.path, "di": di, "before": before,
                          "stack": stack, "output_parent": c["output_parent"], "input_parent": c.get("input_parent"),
                          "reversible": "td_undo" if stack else "no"}}

    def _t_disconnect(self, args, res, label, readable):
        c = res.context
        src, dst, di = c["src"], c["dst"], c["di"]
        if not self._wired(src, dst, di):
            raise ToolFailure("INVALID_ARGS", "those operators are not wired at that input")
        _, stack = self._mutate(label, lambda: dst.inputConnectors[di].disconnect())
        return {"src": src.path, "dst": dst.path, "dst_index": di,
                "_audit": {"kind": "disconnect", "src": src.path, "dst": dst.path, "di": di, "stack": stack,
                           "output_parent": c["output_parent"], "input_parent": c.get("input_parent"),
                           "reversible": "td_undo" if stack else "no"}}

    def _t_set_dat_text(self, args, res, label, readable):
        o, text = res.context["op"], args["text"]
        snap, planned = res.context.get("snapshot_id"), res.context.get("planned_snapshot")
        before = o.text
        if snap is None or not planned or int(o.id) != planned[1] or before != planned[2]:
            # The durable snapshot must describe exactly the text being replaced.
            raise ToolFailure("PRECONDITION_CHANGED", "the DAT text changed since the request was checked; "
                              "nothing was written. Retry.")
        o.text = text
        if _sha(o.text) != _sha(text):
            o.text = before
            raise ToolFailure("EXECUTION_FAILED", "the DAT did not accept the text", rolled_back=True,
                              _audit={"rolled_back": _sha(o.text) == _sha(before)})
        return {"path": o.path, "length": len(text), "previous_sha256": _sha(before), "sha256": _sha(o.text),
                "source_sha256": _source_sha(o.text),
                "_audit": {"kind": "dat_text", "path": o.path, "snapshot": snap, "after_sha": _sha(o.text),
                           "after_source_sha256": _source_sha(o.text), "before_source_sha256": _source_sha(before),
                           "op_id": int(o.id), "type": o.OPType,
                           "before_sha": planned[3]}}             # anchors the snapshot in the hash chain

    # ---- undo ----------------------------------------------------------------------------------
    def undo(self, record, snapshot=None):
        if record["detail"].get("topology_after") is not None:
            detail = record["detail"]
            state = detail["topology_after"]
            if state.get("interface"):
                return self.interfaces.undo(detail)
            if state.get("pattern"):
                return self.patterns.undo(detail)
            adapter = self.templates if state.get("template") else self.topology
            return adapter.undo(detail)
        d = record["detail"]
        if d.get("layout_after") is not None:
            return self.layout.undo(d)
        kind = d.get("kind")
        if kind == "dat_text":
            return self._undo_text(d, snapshot)
        if kind == "custom_parameters":
            return self._undo_custom(record, snapshot)
        if not d.get("stack") or self._stack() != d.get("stack"):     # None/unrecorded is never 'unchanged'
            raise ToolFailure("UNDO_CONFLICT", "other changes happened since (or TouchDesigner was restarted)")
        if kind == "set_params":
            if d.get("group_step"):
                _, live = self.group_scalar(d["group_step"])
                if live != d["group_after"]:
                    raise ToolFailure("UNDO_CONFLICT", "The grouped scalar changed since the edit.")
            o = td.op(d["path"])
            callback_sha = d.get("callback_state_sha256")
            if (o is None or (d.get("op_id") is not None and int(o.id) != d["op_id"])
                    or (o.OPType in APPROVABLE_CREATE_TYPES and
                        (not _has_dat_source(o) or callback_sha != _state_sha(self._callback_state(o))))
                    or (not record.get("approval_id") and any(p["mode"] != "CONSTANT" for p in d.get("prev", {}).values()))):
                raise ToolFailure("UNDO_CONFLICT", "The parameter target or its callback changed since the edit.")
        for key, in_use in (("input_parent", self._input_in_use), ("output_parent", self._output_in_use)):
            if d.get(key):
                parent = self._op(d[key], "component")
                if self.path_facts(parent.path) != ("", "") or in_use(parent):
                    raise ToolFailure("UNDO_CONFLICT", "The component port is protected or is in use outside its component.")
        td.ui.undo.undo()
        if kind == "promote":
            # TouchDesigner's undo does not revert tags or storage: mark the restored copy as an experiment again.
            e, origin = td.op(d.get("experiment", "")), td.op(d.get("path", ""))
            if e is not None and e.OPType == d.get("experiment_type") and origin is not None and origin.parent():
                try:
                    e.tags.add(EXPERIMENT_TAG)
                    e.store(EXPERIMENT_KEY, d.get("path"))
                    e.store(EXPERIMENT_LINEAGE, self._experiment_identity(e, origin))
                    if d.get("inert"):
                        e.store(INERT_KEY, True)
                        e.allowCooking = False
                        e.store(CHECKPOINT_STATE, d.get("checkpoint_digest"))
                except Exception:
                    pass                                  # _verify below reports it as unverified
        verified = self._verify(d)
        if d.get("group_step"):
            try:
                verified = (verified and self._stack() == d["group_before_stack"]
                            and self.group_scalar(d["group_step"])[1] == d["group_before"])
            except Exception:
                verified = False
        return {"undone": True, "verified": verified}

    def _undo_custom(self, record, snapshot):
        d = record["detail"]
        o = td.op(d["path"])
        if (not record.get("approval_id") or d.get("runtime") != self._custom_runtime or o is None
                or int(o.id) != d.get("op_id") or self.path_facts(o.path) != ("", "")
                or d.get("stack") is None or self._stack() != d["stack"]):
            raise ToolFailure("UNDO_CONFLICT", "The component or project changed since the custom definition edit.")
        if not snapshot or snapshot["restored_at"] or snapshot["path"] != o.path or snapshot["op_id"] != int(o.id):
            raise ToolFailure("UNDO_FAILED", "The custom definition recovery snapshot is unavailable.")
        try:
            before = json.loads(snapshot["before_text"])
            valid = isinstance(before, dict) and _state_sha(before) == snapshot["before_sha"] == d["before_sha"]
        except (KeyError, TypeError, ValueError):
            valid = False
        if not valid:
            raise ToolFailure("UNDO_FAILED", "The recovery snapshot differs from the audited definition.")
        current = custompars.snapshot(o, d["page"], d["names"])
        if not (_state_sha(current) == snapshot["after_sha"] == d["after_sha"]):
            raise ToolFailure("UNDO_CONFLICT", "The custom definitions changed since the edit.")
        self._apply_custom(o, d["page"], current, before, str(record["undo_label"]) + ":restore")
        return {"undone": True, "verified": True}

    def _verify(self, d):
        kind, path = d.get("kind"), d.get("path")
        try:
            if kind == "create":
                return td.op(path) is None
            if kind == "promote":
                o, e = td.op(path), td.op(d.get("experiment", ""))
                return o is not None and o.OPType == d.get("type") and e is not None and \
                    e.OPType == d.get("experiment_type") and EXPERIMENT_TAG in e.tags and \
                    (not d.get("inert") or (not e.allowCooking and d.get("checkpoint_digest") is not None
                                             and _state_sha(self._checkpoint_state(e)) == d["checkpoint_digest"]))
            if kind == "delete":
                o = td.op(path)
                return o is not None and o.OPType == d.get("type")
            if kind == "set_params":
                o = td.op(path)
                return o is not None and all(
                    all(_par_state(getattr(o.par, n)).get(k) == value for k, value in v.items()
                        if k != "value" or v["mode"] == "CONSTANT") for n, v in d.get("prev", {}).items())
            if kind in ("connect", "disconnect"):
                src, dst = td.op(d["src"]), td.op(d["dst"])
                if src is None or dst is None:
                    return False
                wired = self._wired(src, dst, d["di"])
                return (not wired) if kind == "connect" and d["src"] not in d.get("before", []) else wired
        except Exception:
            return False
        return False

    def _undo_text(self, d, snap):
        o = td.op(d["path"])
        expected = d.get("after_sha") or (snap or {}).get("after_sha")   # hash of the text actually written
        if snap is None or snap["restored_at"] or snap["path"] != d["path"] or o is None or not _has_dat_source(o):
            raise ToolFailure("UNDO_CONFLICT", "the DAT text changed since (or was already restored)")
        # Review 14: restore only into the same operator. A DAT replaced at that path (say by an Execute DAT
        # holding the same text) must not receive the old text without its own approval.
        if snap.get("op_id") is None or int(o.id) != int(snap["op_id"]) or \
                ("type" in d and o.OPType != d["type"]) or ("op_id" in d and int(o.id) != int(d["op_id"])):
            raise ToolFailure("UNDO_CONFLICT", "the DAT at this path was replaced since; nothing was restored")
        current = o.text
        if (_sha(current) != expected or (o.OPType in APPROVABLE_CREATE_TYPES and not self._callback_inactive(o))
                or (d.get("after_source_sha256") and _source_sha(current) != d["after_source_sha256"])):
            raise ToolFailure("UNDO_CONFLICT", "The DAT was activated or its exact source changed since the edit.")
        # Review 7: the snapshot row lives in the project folder; only restore text whose hash matches both the
        # row and the value recorded in the (chain-covered) outcome event.
        anchored = d.get("before_sha")
        if (_sha(snap["before_text"]) != snap["before_sha"] or (anchored and anchored != snap["before_sha"])
                or (d.get("before_source_sha256") and _source_sha(snap["before_text"]) != d["before_source_sha256"])):
            raise ToolFailure("UNDO_FAILED", "the recovery snapshot does not match the audit log; nothing was restored")
        o.text = snap["before_text"]
        ok = _sha(o.text) == snap["before_sha"]
        return {"undone": ok, "verified": ok, "code": None if ok else "UNDO_FAILED"}

    # ---- project memory (Phase 2A, ADR-0012/0013) ----------------------------------------------
    def _memory_comps(self):
        root = td.op(self.root_fn())
        if root is None or not root.isCOMP:
            return []
        try:
            return [c for c in root.findChildren(tags=[MEM.MEMORY_TAG]) if c.isCOMP]
        except Exception:
            return []

    def memory_component(self):
        """(status, reason, comp). ``status``: ready | none | ambiguous | uninitialized | repo."""
        comps = self._memory_comps()
        if not comps:
            return "none", ("This project has no project memory yet. Ask the user to pulse Create Project Memory "
                            "on the TDflowMCP component's Advanced page."), None
        if len(comps) > 1:
            return "ambiguous", (f"There are {len(comps)} tdflowProject components; project memory needs exactly "
                                 "one (single authority). Ask the user to keep only one."), None
        c = comps[0]
        if not MEM.MEMORY_ID.match(str(self._memory_constant(c, "Projectid"))):
            return "uninitialized", ("The tdflowProject component has no valid Projectid. Ask the user to create "
                                     "project memory with Create Project Memory."), c
        if any(getattr(c.par, name, None) is not None and self._memory_constant(c, name) is None
               for name in ("Memoryauthority", "Repopath")):
            return "uninitialized", "Project memory settings must be in constant mode. Review them in TouchDesigner.", c
        if not self._valid_memory_sources(c):
            return "uninitialized", "Project memory contains a linked or computed record. Review it in TouchDesigner.", c
        if self._authority(c) == "repo" and not self._repopath(c):
            return "uninitialized", ("Project memory is in repository mode but no folder is linked. Ask the user to "
                                     "link one on the TDflowMCP Setup page (Project memory)."), c
        return "ready", "", c

    @staticmethod
    def _memory_constant(c, name):
        par = getattr(c.par, name, None)
        return par.val if par is not None and str(par.mode).split(".")[-1] == "CONSTANT" else None

    def _authority(self, c):
        return "repo" if self._memory_constant(c, "Memoryauthority") == "repo" else "embedded"

    def _repopath(self, c):
        return str(self._memory_constant(c, "Repopath") or "").strip()

    @staticmethod
    def _valid_memory_sources(c):
        return all(d.OPType == "textDAT" and _has_dat_source(d) for d in c.children
                   if d.name in (MEM.DERIVED_NAME, "README", "MIGRATIONS") or MEM.RECORD_NAME.match(d.name))

    @staticmethod
    def _record_dats(c):
        return [(d.name, d.text if d.OPType == "textDAT" and _has_dat_source(d) else "")
                for d in c.children if MEM.RECORD_NAME.match(d.name)]

    def memory_entries(self):
        """Main thread: (status, comp_path, memory_id, entries) for the Setup page and Tell Your Coding Agent.
        In repository mode the entries are empty here (the records are files; see ``memory_info``)."""
        status, _, c = self.memory_component()
        if status != "ready":
            return status, (c.path if c is not None else None), None, []
        if self._authority(c) == "repo":
            return status, c.path, str(self._memory_constant(c, "Projectid")), []
        return status, c.path, str(self._memory_constant(c, "Projectid")), MEM.read_records(self._record_dats(c), self._mem_cache)

    def memory_info(self, with_dats=True):
        """Main thread, no disk I/O: where project memory lives. Plain data for other threads."""
        status, reason, c = self.memory_component()
        out = {"status": status, "reason": reason, "comp": c.path if c is not None else None, "memory_id": None,
               "authority": "embedded", "repopath": "", "project_folder": str(td.project.folder or ""), "dats": [],
               "derived": "",
               # A never-saved project still reports a folder; "saved" means this file exists (checked off the
               # main thread by the caller; review 11).
               "project_file": os.path.join(str(td.project.folder or ""), str(td.project.name or ""))}
        if c is None or status not in ("ready", "uninitialized"):
            return out
        pid = self._memory_constant(c, "Projectid")
        out.update(memory_id=str(pid) if pid is not None else None, authority=self._authority(c),
                   repopath=self._repopath(c), dats=self._record_dats(c) if with_dats else [])
        d = c.op(MEM.DERIVED_NAME)
        out["derived"] = d.text if d is not None and d.OPType == "textDAT" and _has_dat_source(d) else ""
        return out

    @staticmethod
    def _op_digest(o, detail=False):
        """Type, parameters (constant values, expression/bind text), inputs, flags and authored DAT text.
        Nothing is evaluated (no cooking); node position is not included. ``detail``: also a short digest per
        parameter that is not at its default (increment 3: resume can say which parameter changed)."""
        parts, away = [o.OPType], {}
        try:
            pars = sorted(o.pars(), key=lambda p: p.name)
        except Exception:
            pars = []
        for p in pars:
            try:
                if p.readOnly or p.isPulse or getattr(p, "isMomentary", False):
                    continue
                mode = str(p.mode).split(".")[-1]
                if mode == "EXPRESSION":
                    v = "e:" + str(p.expr)
                elif mode == "BIND":
                    v = "b:" + str(p.bindExpr)
                elif mode == "EXPORT":
                    v = "x"
                else:
                    v = "c:" + repr(_jsonable(p.val))
            except Exception:
                v = "?"
            parts.append(p.name + "=" + v)
            if detail:
                try:
                    default = v.startswith("c:") and p.val == p.default
                except Exception:
                    default = False
                if not default:
                    away[p.name] = hashlib.sha256(v.encode("utf-8")).hexdigest()[:6]
        try:
            ins = [x.path for x in o.inputs if x is not None]
        except Exception:
            ins = []
        parts.append("in=" + ",".join(ins))
        for f in ("bypass", "display", "render"):
            try:
                parts.append(f + "=" + str(bool(getattr(o, f))))
            except Exception:
                pass
        if o.OPType in ("textDAT", "tableDAT") and _has_dat_source(o):
            parts.append("t=" + _sha(o.text))
        digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]
        return [digest, away] if detail else digest

    def memory_snapshot(self, task_id, scopes, claims, fingerprint, readable):
        self._fresh()
        out = {"status": "", "reason": "", "comp": None, "memory_id": None, "dats": [], "scopes": None,
               "scope_targets": [], "fingerprint": None, "fp_paths": [], "fp_total": 0, "live": {},
               "protected": dict(self.protected), "td_build": str(td.app.build), "authority": "embedded",
               "repopath": "", "project_folder": str(td.project.folder or ""), "needs_scopes": False}
        status, reason, c = self.memory_component()
        out.update(status=status, reason=reason)
        if status != "ready":
            return out
        repo = self._authority(c) == "repo"
        out.update(comp=c.path, memory_id=str(self._memory_constant(c, "Projectid")), authority="repo" if repo else "embedded",
                   repopath=self._repopath(c), dats=[] if repo else self._record_dats(c))
        if scopes is None and task_id and repo:
            # The task's recorded scopes are in the record files, which are never read on the main thread: the
            # engine reads them on its handler thread and asks again with the scopes.
            out["needs_scopes"] = bool(fingerprint)
            return out
        if scopes is None and task_id:
            last = MEM.latest(MEM.task_records(MEM.read_records(out["dats"], self._mem_cache), task_id))
            scopes = list(last["body"].get("scopes") or []) if last else None
        out["scopes"] = list(scopes) if scopes else None
        if not fingerprint or not scopes:
            return out
        found = []
        for s in scopes:
            o = td.op(s)
            o = o if o is not None and o.path == s else None
            found.append(o)
            out["scope_targets"].append(self._facts(o, "read", path=s))
        # Bounded breadth-first walk (review 9, F5): never more than MAX_WALK operators on the main thread.
        seen, ops, queue = set(), [], [o for o in found if o is not None]
        while queue and len(ops) < MAX_WALK:
            x = queue.pop(0)
            if x.path in seen:
                continue
            seen.add(x.path)
            ops.append(x)
            if x.isCOMP:
                queue.extend(x.children[:MAX_WALK])
        vis = {t.path for t in readable([self._facts(x, "read") for x in ops])}
        shown = sorted((x for x in ops if x.path in vis), key=lambda x: x.path)
        out["fp_total"] = len(shown)
        out["fp_paths"] = [x.path for x in shown[:MEM.MAX_FP_OPS]]     # digested in chunks by the engine (D18)
        claims = list(claims)[:50]
        for cl in claims:
            p = cl.get("path")
            if cl.get("kind") not in MEM.LIVE_CLAIMS or not isinstance(p, str) or p in out["live"]:
                continue
            o = td.op(p)
            o = o if o is not None and o.path == p else None
            ok = bool(readable([self._facts(o, "read", path=p)]))
            f = {"readable": ok, "exists": (o is not None) if ok else None, "values": {}}
            if ok and o is not None and any(c2.get("path") == p and c2.get("kind") == "input" for c2 in claims):
                ins = [x for x in o.inputs if x is not None]
                vis = {t.path for t in readable([self._facts(x, "read") for x in ins])}
                f["inputs"] = [x.path for x in ins if x.path in vis]
                srcs = [c2.get("value") for c2 in claims if c2.get("path") == p and c2.get("kind") == "input"
                        and isinstance(c2.get("value"), str)]
                f["sources"] = {sp: bool(readable([self._facts(None, "read", path=sp)])) for sp in srcs[:20]}
            if ok and o is not None:
                for c2 in claims:
                    if c2.get("path") == p and c2.get("kind") == "value" and c2.get("param"):
                        par = getattr(o.par, str(c2["param"]), None)
                        try:
                            if par is not None and str(par.mode).split(".")[-1] == "CONSTANT" and not par.readOnly:
                                f["values"][str(c2["param"])] = _jsonable(par.val)
                        except Exception:
                            pass
            out["live"][p] = f
        return out

    def memory_digests(self, paths):
        out = {}
        for p in list(paths)[:MEM.MAX_FP_OPS]:
            o = td.op(p)
            if o is not None and o.path == p:
                out[p] = self._op_digest(o, True)          # [digest, {parameter: digest}]
        return out

    # -- repository mode (increment 3): the component holds only the pointer and a derived index --
    def memory_check(self, comp, memory_id, authority, repopath):
        status, _, c = self.memory_component()
        if (status != "ready" or c.path != comp or str(self._memory_constant(c, "Projectid")) != memory_id
                or self._authority(c) != authority or self._repopath(c) != repopath):
            raise ToolFailure("MEMORY_CONFLICT", "project memory changed since the request was checked; nothing "
                              "was recorded. Retry.")
        return {"ok": True}

    def memory_derived(self, comp, memory_id, text):
        status, _, c = self.memory_component()
        if status != "ready" or c.path != comp or str(self._memory_constant(c, "Projectid")) != memory_id or self._authority(c) != "repo":
            return {"written": False}
        d = c.op(MEM.DERIVED_NAME)
        if d is None:
            d = c.create(td.textDAT, MEM.DERIVED_NAME)
            d.nodeX, d.nodeY = 200, 0
        if d.text != text:
            d.text = text
        self.memory_changed = True
        return {"written": True}

    @staticmethod
    def _set_ro(par, value):
        par.readOnly = False
        par.val = value
        par.readOnly = True

    def _memory_pars(self, c):
        """The Project page's parameters, added to components created before repository mode existed."""
        auth = c.par.Memoryauthority
        auth.menuLabels = ["Embedded (this component)", "Repository folder (linked on the Setup page)"]
        if getattr(c.par, "Repopath", None) is None:
            pg = next((p for p in c.customPages if p.name == "Project"), None) or c.appendCustomPage("Project")
            rp = pg.appendStr("Repopath", label="Repository Folder")[0]
            rp.val = ""
            rp.readOnly = True
        return auth, c.par.Repopath

    def memory_to_repo(self, comp, memory_id, repopath, index_text, expect_digest, stamp):
        """User-confirmed migration, last step (main thread): the folder already holds verified copies of
        exactly these records. The component becomes a pointer: record DATs are removed, the derived index and
        a migration note stay. Refused if the records changed since they were copied."""
        status, _, c = self.memory_component()
        if status != "ready" or c.path != comp or str(self._memory_constant(c, "Projectid")) != memory_id or self._authority(c) != "embedded":
            raise ValueError("project memory changed during the migration; nothing was switched")
        if MEM.dats_digest(self._record_dats(c)) != expect_digest:
            raise ValueError("a record changed during the migration; nothing was switched")
        # Nothing was changed up to here (a ValueError above means "refused, nothing changed"). From here on the
        # link is set first and the record DATs go last: if anything fails in between, the component already
        # points at the verified files and merely keeps stale copies, which repository mode never reads.
        auth, rp = self._memory_pars(c)
        self._set_ro(rp, repopath)
        self._set_ro(auth, "repo")
        self._note(c, MEM.DERIVED_NAME, index_text, 200, 0)
        self._note(c, "MIGRATIONS", ((c.op("MIGRATIONS").text.rstrip("\n") + "\n") if c.op("MIGRATIONS") else "") + stamp + "\n",
                   400, 0)
        self._note(c, "README", README_REPO, 0, 0)
        for d in [x for x in c.children if x.OPType == "textDAT" and MEM.RECORD_NAME.match(x.name)]:
            d.destroy()
        self._mem_cache.clear()
        self.memory_changed = True
        return {"switched": True, "authority": "repo"}

    def memory_relink(self, comp, memory_id, repopath, index_text, stamp):
        """User-confirmed re-link (main thread): a component already in repository mode points at ``repopath``
        again (the .toe was not saved after a migration, the project was saved elsewhere, or the folder's
        project file was lost). Only the link and the derived index change; the records stay subject to the
        audit ledger."""
        comps = self._memory_comps()
        c = comps[0] if len(comps) == 1 else None
        if (c is None or c.path != comp or str(self._memory_constant(c, "Projectid")) != memory_id
                or self._authority(c) != "repo" or not self._valid_memory_sources(c)):
            raise ValueError("project memory changed during the request; nothing was re-linked")
        auth, rp = self._memory_pars(c)
        self._set_ro(rp, repopath)
        self._note(c, MEM.DERIVED_NAME, index_text, 200, 0)
        self._note(c, "MIGRATIONS", ((c.op("MIGRATIONS").text.rstrip("\n") + "\n") if c.op("MIGRATIONS") else "") + stamp + "\n",
                   400, 0)
        self._note(c, "README", README_REPO, 0, 0)
        self._mem_cache.clear()
        self.memory_changed = True
        return {"relinked": True, "authority": "repo"}

    def memory_to_embedded(self, comp, memory_id, records, stamp):
        """User-confirmed migration back (main thread): the component's record DATs become exactly ``records``
        ((name, text) read and link-checked from the folder)."""
        status, _, c = self.memory_component()
        if status != "ready" or c.path != comp or str(self._memory_constant(c, "Projectid")) != memory_id or self._authority(c) != "repo":
            raise ValueError("project memory changed during the migration; nothing was switched")
        want = dict(records)
        for d in [x for x in c.children if x.OPType == "textDAT" and MEM.RECORD_NAME.match(x.name)]:
            if d.name not in want or MEM.text_sha(d.text) != MEM.text_sha(want[d.name]):
                d.destroy()
        for i, (name, text) in enumerate(sorted(want.items())):
            if c.op(name) is None:
                d = c.create(td.textDAT, name)
                d.nodeX, d.nodeY = (i % 8) * 160, -160 - (i // 8) * 130
                d.text = text
        if MEM.dats_digest(self._record_dats(c)) != MEM.dats_digest(list(want.items())):
            # Not a ValueError: record DATs were already changed, so this is not "refused, nothing changed".
            raise RuntimeError("the component did not accept the records; the authority was not switched")
        auth, rp = self._memory_pars(c)
        self._set_ro(auth, "embedded")
        self._set_ro(rp, "")
        idx = c.op(MEM.DERIVED_NAME)
        if idx is not None:
            idx.destroy()
        self._note(c, "MIGRATIONS", ((c.op("MIGRATIONS").text.rstrip("\n") + "\n") if c.op("MIGRATIONS") else "") + stamp + "\n",
                   400, 0)
        self._note(c, "README", README_EMBEDDED, 0, 0)
        self._mem_cache.clear()
        self.memory_changed = True
        return {"switched": True, "authority": "embedded", "records": len(want)}

    @staticmethod
    def _note(c, name, text, x, y):
        d = c.op(name)
        if d is None:
            d = c.create(td.textDAT, name)
            d.nodeX, d.nodeY = x, y
        d.text = text
        return d

    def memory_write(self, comp, memory_id, name, text, expect_digest):
        status, _, c = self.memory_component()
        if (status != "ready" or c.path != comp or str(self._memory_constant(c, "Projectid")) != memory_id
                or self._authority(c) != "embedded"):
            raise ToolFailure("MEMORY_CONFLICT", "project memory changed since the request was checked; nothing "
                              "was recorded. Retry.")
        if MEM.dats_digest(self._record_dats(c)) != expect_digest or c.op(name) is not None:
            raise ToolFailure("MEMORY_CONFLICT", "another record was written since the request was checked; nothing "
                              "was recorded. Resume the task and retry with its latest revision.")
        n = len(c.children)
        d = c.create(td.textDAT, name)
        d.nodeX, d.nodeY = (n % 8) * 160, -160 - (n // 8) * 130
        d.text = text
        if MEM.text_sha(d.text) != MEM.text_sha(text):
            d.destroy()
            raise ToolFailure("EXECUTION_FAILED", "the record DAT did not accept the text; nothing was recorded")
        self.memory_changed = True
        return {"written": True, "path": d.path}

    def create_memory(self, near=None):
        """User action (Create Project Memory pulse): a tagged Base COMP with a new Projectid."""
        root = td.op(self.root_fn())
        if root is None or not root.isCOMP:
            raise ValueError("Project Root is not an existing component.")
        existing = self._memory_comps()
        if existing:
            raise ValueError("Project memory already exists: " + existing[0].path + ".")
        name, i = "tdflowProject", 1
        while root.op(name) is not None:
            name, i = f"tdflowProject{i}", i + 1
        c = root.create(td.baseCOMP, name)
        c.tags.add(MEM.MEMORY_TAG)
        pg = c.appendCustomPage("Project")
        pid = pg.appendStr("Projectid", label="Project ID")[0]
        pid.val = MEM.new_memory_id()
        pid.readOnly = True
        auth = pg.appendMenu("Memoryauthority", label="Memory Authority")[0]
        auth.menuNames = ["embedded", "repo"]
        auth.menuLabels = ["Embedded (this component)", "Repository folder (linked on the Setup page)"]
        auth.val = "embedded"
        auth.readOnly = True
        rp = pg.appendStr("Repopath", label="Repository Folder")[0]
        rp.val = ""
        rp.readOnly = True
        readme = c.create(td.textDAT, "README")
        readme.text = README_EMBEDDED
        readme.nodeX, readme.nodeY = 0, 0
        if near is not None:
            c.nodeX, c.nodeY = near.nodeX, near.nodeY - 200
        self.refresh_protected()
        self.memory_changed = True
        return c.path, str(pid.eval())
