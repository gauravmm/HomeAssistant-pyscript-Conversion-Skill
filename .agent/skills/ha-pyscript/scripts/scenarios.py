"""Run trusted PyScript scenarios with fake entities and a virtual clock, never a live HA client."""

import argparse
import ast
import heapq
import itertools
import json
import re
from pathlib import Path
from types import SimpleNamespace

EID = re.compile(r"\b([a-z][a-z0-9_]*)\.([a-z0-9_]+)")
DOMAINS = [
    "light",
    "switch",
    "remote",
    "media_player",
    "binary_sensor",
    "sensor",
    "input_boolean",
    "input_number",
    "input_text",
    "input_select",
    "timer",
    "fan",
    "automation",
]


def seconds(value):
    if value is None:
        raise ValueError("Supply the timer's default duration in initial attributes")
    parts = str(value).split(":")
    if len(parts) not in (1, 3):
        raise ValueError("Expected seconds or HH:MM:SS")
    return sum(float(x) * 60**i for i, x in enumerate(reversed(parts)))


class Entity(str):
    def __new__(cls, world, eid):
        obj = str.__new__(cls, world.states.get(eid, "unknown"))
        obj.eid = eid
        obj.world = world
        return obj

    def __getattr__(self, key):
        if key == "old":
            return self.world.old.get(self.eid)
        if key == "as_bool":
            return lambda default=False: (
                self == "on" if self in ("on", "off") else default
            )
        if key in (
            "turn_on",
            "turn_off",
            "toggle",
            "set_value",
            "select_option",
            "start",
            "cancel",
        ):
            return lambda **kw: self.world.action(self.eid, key, kw)
        return self.world.attrs.get(self.eid, {}).get(key)


class Domain:
    def __init__(self, world, name):
        self.world = world
        self.name = name

    def __getattr__(self, key):
        return Entity(self.world, self.name + "." + key)


class Rewrite(ast.NodeTransformer):
    """Make task.sleep suspend the whole local call chain."""

    def __init__(self, names):
        self.names = names

    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        node.body.extend(ast.parse("if False: yield None").body)
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        name = ast.unparse(node.func)
        if name == "task.sleep":
            return ast.copy_location(ast.Yield(node.args[0]), node)
        if name in self.names:
            return ast.copy_location(ast.YieldFrom(node), node)
        return node


class Cancelled(Exception):
    pass


class World:
    def __init__(self, source, initial, order="queued"):
        self.order = order
        self.now = 0
        self.states = {}
        self.attrs = {}
        self.old = {}
        self.queue = []
        self.seq = itertools.count()
        self.trace = []
        self.tasks = {}
        self.timers = {}
        self.handlers = {}
        self.rules = []
        self.events = []
        self.power = []
        self.current = None
        self.budget = 10000
        for eid, data in initial.items():
            self.store(eid, data)
        self.source = Path(source)
        self.load()

    def load(self):
        self.handlers.clear()
        self.rules.clear()
        self.events.clear()
        self.tasks.clear()
        # Reload drops sleeping tasks and holds. HA timers are external.
        self.queue = [item for item in self.queue if item[2] == "timer"]
        heapq.heapify(self.queue)
        self.env = {
            "state_trigger": self.state_trigger,
            "event_trigger": self.event_trigger,
            "time_trigger": lambda *a, **kw: lambda fn: fn,
            "task": SimpleNamespace(unique=self.unique),
            "state": SimpleNamespace(
                get=self.states.get, exist=self.states.__contains__
            ),
        }
        for name in DOMAINS:
            domain = Domain(self, name)
            for method in (
                "turn_on",
                "turn_off",
                "toggle",
                "set_value",
                "select_option",
                "start",
                "cancel",
            ):

                def service(*, entity_id, _method=method, **kw):
                    for eid in [entity_id] if isinstance(entity_id, str) else entity_id:
                        self.action(eid, _method, kw)

                setattr(domain, method, service)
            self.env[name] = domain
        tree = ast.parse(self.source.read_text())
        tree.body = [
            n
            for n in tree.body
            if not (
                isinstance(n, ast.ImportFrom) and (n.module or "").startswith("stubs.")
            )
        ]
        names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        tree = Rewrite(names).visit(tree)
        exec(  # noqa: S102 - explicitly supplied, trusted local scripts only
            compile(ast.fix_missing_locations(tree), str(self.source), "exec"), self.env
        )
        self.handlers = {n: self.env[n] for n in names}
        for rule in self.rules:
            self.check(rule, None)
        self.advance(0)

    def state_trigger(
        self, expr, *, state_hold=0, state_check_now=False, state_hold_false=None
    ):
        if state_hold_false not in (None, 0):
            raise ValueError("Only edge (zero) state_hold_false is modeled")

        def register(fn):
            self.rules.append(
                SimpleNamespace(
                    expr=expr,
                    fn=fn,
                    hold=state_hold,
                    initial=state_check_now,
                    edge=state_hold_false == 0,
                    active=False,
                    token=None,
                )
            )
            return fn

        return register

    def event_trigger(self, name, expr="True"):
        def register(fn):
            self.events.append((name, expr, fn))
            return fn

        return register

    def schedule(self, delay, kind, callback):
        delay = float(delay)
        if delay < 0:
            raise ValueError("Negative interval")
        heapq.heappush(self.queue, (self.now + delay, next(self.seq), kind, callback))

    def advance(self, delay):
        end = self.now + float(delay)
        if end < self.now:
            raise ValueError("Time cannot run backwards")
        while self.queue and self.queue[0][0] <= end:
            self.now, _, _, fn = heapq.heappop(self.queue)
            self.tick()
            fn()
        self.now = end

    def tick(self):
        self.budget -= 1
        if self.budget < 0:
            raise ValueError("Scenario exceeded event budget, check feedback loops")

    def unique(self, name, kill_me=False):
        old = self.tasks.get(name)
        if old and old.alive and old is not self.current:
            if kill_me:
                raise Cancelled()
            old.alive = False
        self.tasks[name] = self.current

    def run(self, fn, **kw):
        job = SimpleNamespace(gen=fn(**kw), alive=True)

        def resume():
            if not job.alive:
                return
            self.tick()
            parent = self.current
            self.current = job
            try:
                self.schedule(next(job.gen), "sleep", resume)
            except (StopIteration, Cancelled):
                job.alive = False
            finally:
                self.current = parent

        resume()

    def store(self, eid, data):
        if isinstance(data, dict):
            self.attrs[eid] = data.get("attributes", {})
            data = data["state"]
        self.states[eid] = str(data)

    def change(self, eid, data):
        previous = self.states.get(eid)
        attrs = self.attrs.get(eid, {})
        self.store(eid, data)
        changed = {
            k
            for k in attrs.keys() | self.attrs.get(eid, {}).keys()
            if attrs.get(k) != self.attrs.get(eid, {}).get(k)
        }
        if previous == self.states[eid] and not changed:
            return
        self.old[eid] = previous
        for rule in self.rules:
            refs = set(
                re.findall(
                    r"\b" + re.escape(eid) + r"\b(?:\.([a-zA-Z_0-9]+))?", rule.expr
                )
            )
            if refs and (previous != self.states[eid] or changed & refs):
                self.check(rule, eid)

    def check(self, rule, eid):
        raw = EID.fullmatch(rule.expr)
        if raw and (eid is None or rule.hold):
            if rule.hold:
                raise ValueError("Bare change with hold requires manual modeling")
            return
        active = bool(raw or eval(rule.expr, self.env))
        was = rule.active
        rule.active = active
        if not active:
            rule.token = None
        elif (
            not (eid is None and not rule.initial)
            and not (rule.edge and was)
            and rule.token is None
        ):
            token = rule.token = object()

            def fire():
                if rule.token is token:
                    rule.token = None
                    self.run(
                        rule.fn,
                        var_name=eid,
                        trigger_type="state",
                        value=self.states.get(eid),
                        old_value=self.old.get(eid),
                    )

            if rule.hold or self.order == "queued" or eid is None:
                self.schedule(rule.hold, "hold", fire)
            else:
                fire()

    def emit(self, name, **data):
        for event, expr, fn in self.events:
            if event == name and eval(expr, self.env, data):
                self.run(fn, trigger_type="event", event_type=name, **data)

    def action(self, eid, method, data):
        self.trace.append((self.now, eid, method, data))
        if method in ("start", "cancel") and eid.startswith("timer."):
            token = self.timers[eid] = object()
            self.change(eid, "active" if method == "start" else "idle")
            if method == "start":

                def expire():
                    if self.timers[eid] is token:
                        self.change(eid, "idle")
                        self.emit("timer.finished", entity_id=eid)

                self.schedule(
                    seconds(
                        data.get("duration", self.attrs.get(eid, {}).get("duration"))
                    ),
                    "timer",
                    expire,
                )
        elif method in ("turn_on", "turn_off", "toggle"):
            on = method == "turn_on" or (
                method == "toggle" and self.states.get(eid) != "on"
            )
            self.power.append((self.now, eid, on))
            self.change(eid, "on" if on else "off")
        elif method in ("set_value", "select_option"):
            self.change(eid, data["value" if method == "set_value" else "option"])
        else:
            raise ValueError(f"Unsupported action {eid}.{method}")


def play(source, case, order):
    w = World(source, case["initial"], order)
    assertions = 0
    for step in case["steps"]:
        if len(step) != 1:
            raise ValueError("Use one operation per step")
        op, arg = next(iter(step.items()))
        if op == "set":
            for eid, data in arg.items():
                w.change(eid, data)
        elif op == "call":
            w.run(w.handlers[arg])
        elif op == "event":
            w.emit(arg["type"], **arg.get("data", {}))
        elif op == "advance":
            w.advance(arg)
        elif op == "reload":
            w.load()
        elif op == "expect":
            if not arg:
                raise ValueError("Empty expectation")
            assertions += 1
            for eid, value in arg.items():
                if w.states.get(eid) != str(value):
                    raise AssertionError(
                        f"t={w.now} {eid} expected {value}, got {w.states.get(eid)}"
                    )
        elif op == "trace":
            assertions += 1
            actual = [list(entry) for entry in w.trace]
            if actual != arg:
                raise AssertionError(f"expected trace {arg}, got {actual}")
        elif op == "calls":
            assertions += 1
            actual = [f"{eid}.{method}" for _, eid, method, _ in w.trace]
            if actual != arg:
                raise AssertionError(f"t={w.now} expected {arg}, got {actual}")
        else:
            raise ValueError(f"Unknown operation {op}")
        w.advance(0)
    for eid, limit in case.get("off_within", {}).items():
        assertions += 1
        seen = False
        deadline = None
        for t, target, on in w.power:
            if target != eid:
                continue
            if deadline is not None and t > deadline:
                raise AssertionError(f"{eid} missed shutoff at {deadline}")
            if on:
                seen = True
                if deadline is None:
                    deadline = t + limit
            else:
                deadline = None
        if not seen:
            raise AssertionError(f"{eid} never turned on")
        if deadline is not None:
            raise AssertionError(
                f"{eid} no off observed, deadline {deadline}, ran to {w.now}"
            )
    if not assertions:
        raise ValueError("Scenario has no assertions")
    return w


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("cases", type=Path)
    a = p.parse_args()
    cases = json.loads(a.cases.read_text())
    if not cases:
        p.error("No cases")
    failed = False
    for case in cases:
        for order in ("queued", "immediate"):
            label = f"{case['name']} ({order})"
            try:
                play(a.source, case, order)
            except Exception as exc:  # noqa: BLE001 - report each independent case
                print(f"FAIL {label}: {exc}")
                failed = True
            else:
                print(f"PASS {label}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
