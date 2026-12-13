"""Offline HA-aware checks. Parse source and trigger strings without importing them."""

import argparse
import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

from inventory import DEFAULT_CACHE

ID = re.compile(r"[a-z][a-z0-9_]*\.[a-z0-9_]+")
HELPERS = {
    "state",
    "service",
    "task",
    "log",
    "event",
    "pyscript",
    "time",
    "mqtt",
    "webhook",
}
STATE_METHODS = {
    "as_bool",
    "as_int",
    "as_float",
    "lower",
    "upper",
    "startswith",
    "endswith",
    "split",
    "strip",
}
TRIGGER_ARGS = {"state_hold", "state_hold_false", "state_check_now", "kwargs", "watch"}


def literal(node, constants):
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [literal(x, constants) for x in node.elts]
    if isinstance(node, ast.JoinedStr):
        parts = []
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                if part.format_spec or part.conversion != -1:
                    return None
                part = part.value
            value = literal(part, constants)
            if not isinstance(value, (int, float, str)):
                return None
            parts.append(str(value))
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = literal(node.left, constants), literal(node.right, constants)
        if isinstance(a, str) and isinstance(b, str) and len(a) + len(b) < 8192:
            return a + b
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def items(value):
    return value if isinstance(value, list) else [value]


class Check(ast.NodeVisitor):
    def __init__(self, cache, stale=False):
        self.cache = cache
        self.entities = cache["entities"]
        self.services = cache["services"]
        self.domains = {s.split(".")[0] for s in (*self.entities, *self.services)}
        self.missing = "W" if stale else "E"
        self.messages = set()
        self.started = {}
        self.finished = set()
        self.filters = {}
        self.on = {}
        self.off = set()
        self.references = set()
        self.event = None
        self.line = None
        self.expr = False

    def report(self, node, code, msg):
        self.messages.add((str(self.path), self.line or node.lineno, code, msg))

    def scan(self, path):
        self.path = path
        self.constants = {}
        self.ignored = set(HELPERS)
        self.locals = set()
        self.watched = set()
        self.guards = set()
        text = path.read_text()
        try:
            tree = ast.parse(text)
            compile(tree, str(path), "exec")
        except SyntaxError as exc:
            self.messages.add((str(path), exc.lineno or 1, "E001", exc.msg))
            return
        for n, line in enumerate(text.splitlines(), 1):
            if "TODO" in line:
                self.messages.add(
                    (str(path), n, "W001", "Unresolved TODO, verify before deployment")
                )
        seen = set()
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                self.constants[node.targets[0].id] = self.value(node.value)
            if isinstance(node, (ast.Import, ast.ImportFrom)) and not (
                getattr(node, "module", "") or ""
            ).startswith("stubs"):
                self.ignored.update(
                    a.asname or a.name.split(".")[0] for a in node.names
                )
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in seen:
                    self.report(node, "E002", "Duplicate handler " + node.name)
                seen.add(node.name)
            self.visit(node)

    def value(self, node):
        return literal(node, self.constants)

    def visit_FunctionDef(self, node):
        self.locals = {a.arg for a in ast.walk(node) if isinstance(a, ast.arg)} | {
            n.id
            for n in ast.walk(node)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        }
        self.watched = set()
        self.guards = set()
        if (
            node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Call)
        ):
            first = node.body[0].value
            if (
                ast.unparse(first.func) == "task.unique"
                and not any(k.arg == "kill_me" for k in first.keywords)
                and len(node.body) > 1
                and isinstance(node.body[1], ast.If)
                and any(isinstance(n, ast.Return) for n in ast.walk(node.body[1]))
            ):
                self.report(first, "W309", "Restart before guard may cancel valid work")
        for d in node.decorator_list:
            self.visit(d)
        for stmt in node.body:
            self.visit(stmt)
        self.watched = set()
        self.guards = set()

    visit_AsyncFunctionDef = visit_FunctionDef

    def entity(self, node, eid, attr=None):
        if eid is None:
            self.report(node, "W101", "Dynamic entity, check at runtime")
            return
        if not isinstance(eid, str) or not ID.fullmatch(eid):
            self.report(node, "E101", f"Invalid entity {eid!r}")
            return
        self.references.add(eid)
        if self.expr:
            self.watched.add(eid)
        info = self.entities.get(eid)
        if info is None:
            self.report(node, self.missing + "102", f"{eid} absent from inventory")
        elif info["status"] != "present":
            self.report(node, "W103", f"{eid} is {info['status']}")
        elif (
            attr
            and attr not in ("old", "last_changed", "last_updated", "context", "*")
            and attr not in info.get("attributes", [])
        ):
            self.report(
                node, "W104", f"{eid}.{attr} not observed, may be state-dependent"
            )

    def visit_Attribute(self, node):
        name = ast.unparse(node)
        parts = name.split(".")
        if isinstance(node.value, ast.Name):
            if (
                parts[0] in self.domains
                or parts[0] not in self.ignored
                and parts[0] not in self.locals
            ):
                self.entity(node, name)
        elif len(parts) == 3 and parts[0] in self.domains:
            self.entity(node, ".".join(parts[:2]), parts[2])
        else:
            self.generic_visit(node)

    def expression(self, node, value, event=None):
        if not isinstance(value, str):
            self.report(node, "W105", "Dynamic expression, check manually")
            return
        if value.endswith(".*") and ID.fullmatch(value[:-2]):
            self.entity(node, value[:-2])
            return
        try:
            tree = ast.parse(value, mode="eval")
        except SyntaxError as exc:
            self.report(
                node, "E003", f"Invalid trigger expression {value!r}: {exc.msg}"
            )
            return
        if event == "zha_event":
            key = ast.dump(tree)
            if key in self.filters:
                self.report(node, "W308", f"Same ZHA filter as {self.filters[key]}")
            self.filters[key] = f"{self.path}:{node.lineno}"
        previous = self.line, self.event, self.expr, self.guards
        self.line, self.event, self.expr, self.guards = (
            node.lineno,
            event,
            event is None,
            set(),
        )
        self.visit(tree)
        self.line, self.event, self.expr, self.guards = previous

    def visit_If(self, node):
        for term in (
            node.test.values if isinstance(node.test, ast.BoolOp) else [node.test]
        ):
            if (
                isinstance(term, ast.Attribute)
                and ast.unparse(term).split(".")[0] in self.domains
            ) or (isinstance(term, ast.Call) and ast.unparse(term.func) == "state.get"):
                self.report(
                    term,
                    "W310",
                    "String state truthiness includes off/unknown/unavailable",
                )
        self.generic_visit(node)

    def visit_Compare(self, node):
        left = ast.unparse(node.left)
        if len(node.ops) == 1:
            val = self.value(node.comparators[0])
            if left in ("entity_id", "device_id", "device_ieee") and self.event:
                for target in items(val):
                    if left == "entity_id":
                        self.entity(node, target)
                        if (
                            self.event == "timer.finished"
                            and isinstance(node.ops[0], (ast.Eq, ast.In))
                            and isinstance(target, str)
                        ):
                            self.finished.add(target)
                    elif isinstance(target, str):
                        devices = self.cache["devices"]
                        known = (
                            devices
                            if left == "device_id"
                            else {v for row in devices.values() for v in row}
                        )
                        if target not in known:
                            self.report(
                                node, self.missing + "106", f"Unknown {left} {target}"
                            )
            if isinstance(val, list) and "unknown" in val and "unavailable" in val:
                self.guards.add(left)
        self.generic_visit(node)

    def action(self, node, svc, targets, kw):
        if svc not in self.services:
            self.report(node, self.missing + "201", f"Unknown service {svc}")
        else:
            fields = self.services[svc]
            for key in (
                kw.keys()
                - set(fields)
                - {
                    "entity_id",
                    "area_id",
                    "device_id",
                    "blocking",
                    "return_response",
                    "limit",
                    "context",
                    None,
                }
            ):
                if "additional_fields" not in fields:
                    self.report(node, "W202", f"{svc} does not advertise {key}")
        domain, action = svc.split(".", 1)
        if (
            targets == []
            and domain
            in (
                "light",
                "switch",
                "timer",
                "remote",
                "input_boolean",
                "input_number",
                "input_select",
            )
            and action
            in (
                "turn_on",
                "turn_off",
                "toggle",
                "set_value",
                "start",
                "select_option",
                "cancel",
            )
        ):
            self.report(
                node, "W209", "No explicit entity target, check scope of " + svc
            )
        for eid in items(targets):
            self.entity(node, eid)
            if not isinstance(eid, str) or not ID.fullmatch(eid):
                continue
            if domain in {
                "light",
                "switch",
                "timer",
                "remote",
                "input_boolean",
                "input_select",
                "input_number",
            } and not eid.startswith(domain + "."):
                self.report(node, "W203", f"{svc} targets {eid}")
            info = self.entities.get(eid, {})
            if eid in self.watched and action in (
                "set_value",
                "select_option",
                "turn_on",
                "turn_off",
                "toggle",
                "increment",
                "decrement",
            ):
                self.report(
                    node, "W301", f"Writes watched entity {eid}, check convergence"
                )
            if action == "turn_on":
                self.on.setdefault(eid, (str(self.path), node.lineno))
            if action == "turn_off":
                self.off.add(eid)
            if svc == "timer.start":
                self.started.setdefault(eid, (str(self.path), node.lineno))
                if "duration" not in kw and info.get("duration") in (
                    0,
                    "0:00:00",
                    "00:00:00",
                ):
                    self.report(node, "W302", f"{eid} has zero default duration")
            val = kw.get("value")
            if (
                svc == "input_number.set_value"
                and isinstance(val, (int, float))
                and "min" in info
                and "max" in info
            ):
                if not info["min"] <= val <= info["max"]:
                    self.report(
                        node, self.missing + "204", f"{eid} value {val} outside limits"
                    )
                elif info.get("step"):
                    steps = (val - info["min"]) / info["step"]
                    if abs(steps - round(steps)) > 1e-6:
                        self.report(node, "W205", f"{eid} value {val} off step")
            if (
                svc == "input_select.select_option"
                and isinstance(kw.get("option"), str)
                and "options" in info
                and kw["option"] not in info["options"]
            ):
                self.report(
                    node, self.missing + "206", f"{eid} has no option {kw['option']!r}"
                )
            for key, lo, hi in [
                ("brightness_pct", 0, 100),
                (
                    "color_temp_kelvin",
                    info.get("min_color_temp_kelvin"),
                    info.get("max_color_temp_kelvin"),
                ),
            ]:
                v = kw.get(key)
                if (
                    isinstance(v, (float, int))
                    and lo is not None
                    and hi is not None
                    and not lo <= v <= hi
                ):
                    self.report(node, "W207", f"{eid} {key} outside {lo}..{hi}")

    def visit_Call(self, node):
        name = ast.unparse(node.func)
        parts = name.split(".")
        args = [self.value(a) for a in node.args]
        kw = {k.arg: self.value(k.value) for k in node.keywords}
        if name in (
            "state_trigger",
            "state_active",
            "event_trigger",
            "task.wait_until",
        ):
            if name == "state_trigger":
                for key in kw.keys() - TRIGGER_ARGS - {None}:
                    self.report(node, "E004", f"Unknown state_trigger keyword {key}")
            if name == "event_trigger" and args:
                if (
                    args[0] == "timer.finished"
                    and len(args) == 1
                    and "str_expr" not in kw
                ):
                    self.report(node, "W303", "Unfiltered timer.finished")
                for v in args[1:] + ([kw["str_expr"]] if "str_expr" in kw else []):
                    self.expression(node, v, args[0])
            else:
                for v in (
                    args
                    + ([kw["state_trigger"]] if "state_trigger" in kw else [])
                    + items(kw.get("watch", []))
                ):
                    for expr in items(v):
                        self.expression(node, expr)
            return
        if name in (
            "state.get",
            "state.exist",
            "state.getattr",
            "state.set",
            "state.setattr",
        ):
            value = args[0] if args else kw.get("var_name")
            if isinstance(value, str) and value.count(".") == 2:
                self.entity(node, value.rsplit(".", 1)[0], value.split(".")[-1])
            else:
                self.entity(node, value)
        elif name in ("float", "int") and node.args:
            source = ast.unparse(node.args[0])
            if (
                source.startswith(("sensor.", "input_number.", "state.get("))
                and source not in self.guards
            ):
                self.report(
                    node, "W304", f"Check unknown/unavailable before {name}({source})"
                )
        elif (
            name == "task.sleep"
            and args
            and isinstance(args[0], (float, int))
            and args[0] >= 300
        ):
            self.report(
                node, "W305", "Long sleep lost on reload, test restart recovery"
            )
        elif name == "service.call":
            if len(args) >= 2 and all(isinstance(x, str) for x in args[:2]):
                self.action(node, ".".join(args[:2]), kw.get("entity_id", []), kw)
            else:
                self.report(node, "W208", "Dynamic service")
        elif (
            len(parts) in (2, 3)
            and parts[0] not in self.ignored | self.locals
            and all(p.isidentifier() for p in parts)
        ):
            if len(parts) == 3 and parts[2] in STATE_METHODS:
                self.visit(node.func.value)
            else:
                svc = parts[0] + "." + parts[-1]
                targets = (
                    ".".join(parts[:2]) if len(parts) == 3 else kw.get("entity_id", [])
                )
                if (
                    args
                    and len(parts) == 3
                    and parts[-1] in ("set_value", "select_option")
                ):
                    kw["value" if parts[-1] == "set_value" else "option"] = args[0]
                self.action(node, svc, targets, kw)
        else:
            self.visit(node.func)
        for child in [*node.args, *node.keywords]:
            self.visit(child)

    def finish(self):
        for group, paired, code, msg in [
            (self.on, self.off, "W306", "turn_on without matching turn_off"),
            (
                self.started,
                self.finished,
                "W307",
                "start without filtered timer.finished",
            ),
        ]:
            for eid in group.keys() - paired:
                self.messages.add((*group[eid], code, f"{eid} {msg} in scanned files"))
        return sorted(self.messages)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("paths", nargs="*", type=Path, default=[Path("pyscript")])
    p.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    p.add_argument("--max-age", type=float, default=24, help="hours")
    p.add_argument("--strict", action="store_true", help="fail on warnings too")
    a = p.parse_args()
    try:
        cache = json.loads(a.cache.read_text())
        if cache["version"] != 2 or not cache["entities"] or not cache["services"]:
            raise ValueError("invalid inventory")
        age = (
            datetime.now(timezone.utc) - datetime.fromisoformat(cache["captured"])
        ).total_seconds() / 3600
        paths = sorted(
            {
                f
                for path in a.paths
                for f in (path.rglob("*.py") if path.is_dir() else [path])
            }
        )
        if not paths:
            p.error("no scripts found")
        stale = age < 0 or age > a.max_age
        check = Check(cache, stale)
        if stale:
            check.messages.add(
                (str(a.cache), 0, "W000", "Stale inventory, refresh with ha.py cache")
            )
        for path in paths:
            check.scan(path)
        results = check.finish()
        for path, line, code, msg in results:
            print(f"{path}:{line}: {code} {msg}")
        errors = sum(code.startswith("E") for _, _, code, _ in results)
        print(
            f"{cache['host']} {cache['captured']} | {len(paths)} files, {len(check.references)} entities, {errors} errors, {len(results) - errors} warnings"
        )
        return int(errors > 0 or (a.strict and bool(results)))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        p.error(f"{exc}. Check paths and run ha.py cache")


if __name__ == "__main__":
    sys.exit(main())
