"""Offline checks against generated scripts and deliberately broken variants."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1] / ".agent/skills"
for skill in ("ha-pyscript", "ha-pyscript-converter"):
    sys.path.insert(0, str(ROOT / skill / "scripts"))

import analyze_automations as converter
import inventory
import lint_pyscript as lint
import scenarios


def snapshot():
    ssh = Mock(
        side_effect=[
            '[["light.disabled",true],["light.missing",false]]',
            '[["abc",["a:b"]]]',
        ]
    )
    states = [
        {
            "entity_id": eid,
            "state": "personal",
            "attributes": {"private": "hidden", **attrs},
        }
        for eid, attrs in [
            ("light.lamp", {}),
            ("binary_sensor.door", {}),
            ("timer.auto", {"duration": "0:00:00"}),
            ("input_number.level", {"min": 0, "max": 4, "step": 2}),
            ("input_select.mode", {"options": ["night"]}),
        ]
    ]
    services = [
        {
            "domain": domain,
            "services": {
                name: {"fields": {"value": {}, "option": {}}} for name in names
            },
        }
        for domain, names in [
            ("light", ["turn_on", "turn_off"]),
            ("timer", ["start"]),
            ("input_number", ["set_value"]),
            ("input_select", ["select_option"]),
        ]
    ]
    return inventory.collect("fake", Mock(side_effect=[states, services]), ssh)


class Scripts(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.file = Path(d.name) / "test.py"

    def check(self, source, stale=False):
        self.file.write_text(source)
        c = lint.Check(snapshot(), stale)
        c.scan(self.file)
        return {code for _, _, code, _ in c.finish()}

    def test_snapshot(self):
        data = snapshot()
        self.assertNotIn("personal", json.dumps(data))
        self.assertNotIn("hidden", json.dumps(data))
        self.assertEqual(data["entities"]["light.disabled"]["status"], "disabled")
        self.assertEqual(data["entities"]["light.missing"]["status"], "registry-only")
        inventory.save(self.file, data)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(TypeError):
            inventory.save(self.file, object())
        self.assertEqual(json.loads(self.file.read_text()), data)

    def test_trigger_and_target(self):
        self.assertEqual(
            self.check("""
ROOM="typo"
@state_trigger(f"binary_sensor.{ROOM} == 'on'")
def handler(**kwargs):
    state.get("sensor.other")
    light.turn_on(entity_id=["light.lamp","bad id"])
    light.lamp.turn_off()
    light.lamp.nonexistent()
"""),
            {"E102", "E101", "E201"},
        )

    def test_status_and_age(self):
        self.assertEqual(self.check('state.get("light.absent")', True), {"W102"})
        self.assertEqual(self.check('state.get("light.disabled")'), {"W103"})
        self.assertEqual(self.check("state.get(eid)"), {"W101"})

    def test_invalid_expression_duplicate_handler(self):
        self.assertEqual(
            self.check("""
@state_trigger("x ==", hold=20)
def f(): pass
def f(): pass
"""),
            {"E003", "E004", "E002"},
        )

    def test_device_and_overlap(self):
        block = """@event_trigger("zha_event", "device_id == 'abc' and command == 'on'")\n"""
        self.assertEqual(
            self.check(block + "def a(): pass\n" + block + "def b(): pass"), {"W308"}
        )
        self.assertEqual(
            self.check(block.replace("abc", "typo") + "def a(): pass"), {"E106"}
        )

    def test_ranges(self):
        self.assertEqual(
            self.check("""
input_number.level.set_value(value=5)
input_number.level.set_value(value=1)
input_select.mode.select_option(option="invalid")
"""),
            {"E204", "W205", "E206"},
        )

    def test_pairing(self):
        start = "light.lamp.turn_on()\ntimer.auto.start()\n"
        self.assertEqual(self.check(start), {"W302", "W306", "W307"})
        self.assertEqual(
            self.check(
                start
                + """
@event_trigger("timer.finished", "entity_id == 'timer.auto'")
def stop(**kwargs):
    light.turn_off(entity_id=["light.lamp"])
"""
            ),
            {"W302"},
        )

    def test_generated_hold(self):
        source = converter.render_group(
            [
                {
                    "alias": "Auto",
                    "triggers": [
                        {
                            "trigger": "state",
                            "entity_id": "binary_sensor.door",
                            "to": "on",
                            "for": {"seconds": 5},
                        }
                    ],
                    "actions": [
                        {
                            "action": "light.turn_on",
                            "target": {"entity_id": "light.lamp"},
                        },
                        {"delay": 10},
                        {
                            "action": "light.turn_off",
                            "target": {"entity_id": "light.lamp"},
                        },
                    ],
                }
            ],
            "test.py",
        )
        self.assertEqual(self.check(source), set())
        case = {
            "initial": {"binary_sensor.door": "off", "light.lamp": "off"},
            "steps": [
                {"set": {"binary_sensor.door": "on"}},
                {"advance": 4},
                {"set": {"binary_sensor.door": "off"}},
                {"advance": 2},
                {"calls": []},
                {"set": {"binary_sensor.door": "on"}},
                {"advance": 5},
                {"expect": {"light.lamp": "on"}},
                {"advance": 10},
                {"expect": {"light.lamp": "off"}},
            ],
            "off_within": {"light.lamp": 10},
        }
        for order in ("immediate", "queued"):
            scenarios.play(self.file, case, order)
            with self.assertRaises(AssertionError):
                scenarios.play(
                    self.file, dict(case, off_within={"light.lamp": 9}), order
                )

    def test_virtual_timer_and_same_value(self):
        self.file.write_text("""
@state_trigger("input_number.level")
def changed(**kwargs):
    timer.auto.start(duration=10)
@event_trigger("timer.finished", "entity_id == 'timer.auto'")
def expired(**kwargs):
    light.lamp.turn_off()
""")
        for order in ("immediate", "queued"):
            scenarios.play(
                self.file,
                {
                    "initial": {"input_number.level": 0},
                    "steps": [
                        {"set": {"input_number.level": 1}},
                        {"advance": 8},
                        {"set": {"input_number.level": 2}},
                        {"advance": 3},
                        {"set": {"input_number.level": 2}},
                        {"advance": 7},
                        {
                            "trace": [
                                [0, "timer.auto", "start", {"duration": 10}],
                                [8, "timer.auto", "start", {"duration": 10}],
                                [18, "light.lamp", "turn_off", {}],
                            ]
                        },
                    ],
                },
                order,
            )

    def test_cancellation_and_reload(self):
        self.file.write_text("""
def sleep_then_off():
    task.sleep(5)
    light.lamp.turn_off()
def start():
    task.unique("a")
    light.lamp.turn_on()
    sleep_then_off()
def stop():
    task.unique("a")
    light.lamp.turn_off()
""")
        case = {
            "initial": {},
            "steps": [
                {"call": "start"},
                {"advance": 2},
                {"call": "stop"},
                {"call": "start"},
                {"advance": 3},
                {"expect": {"light.lamp": "on"}},
                {"advance": 2},
            ],
            "off_within": {"light.lamp": 5},
        }
        scenarios.play(self.file, case, "queued")
        for steps in ([], [{"call": "start"}, {"reload": True}, {"advance": 5}]):
            with self.assertRaises(AssertionError):
                scenarios.play(self.file, dict(case, steps=steps), "queued")

    def test_toggle_activation(self):
        self.file.write_text("def start(): light.lamp.toggle()")
        with self.assertRaisesRegex(AssertionError, "no off observed"):
            scenarios.play(
                self.file,
                {
                    "initial": {"light.lamp": "off"},
                    "steps": [{"call": "start"}],
                    "off_within": {"light.lamp": 10},
                },
                "queued",
            )

    def test_unique_single(self):
        self.file.write_text("""
def pulse():
    task.unique("pulse",kill_me=True)
    light.lamp.turn_on()
    task.sleep(5)
    light.lamp.turn_off()
""")
        scenarios.play(
            self.file,
            {
                "initial": {},
                "steps": [
                    {"call": "pulse"},
                    {"advance": 2},
                    {"call": "pulse"},
                    {"advance": 3},
                    {"calls": ["light.lamp.turn_on", "light.lamp.turn_off"]},
                ],
                "off_within": {"light.lamp": 5},
            },
            "queued",
        )

    def test_guards_and_truthiness(self):
        self.assertEqual(
            self.check("""
def check():
    if state.get("light.lamp"):
        return float(sensor.value)
"""),
            {"W310", "W304", "E102"},
        )
        self.assertEqual(
            self.check("""
@state_trigger("input_number.level not in ('unknown','unavailable') and float(input_number.level) > 1")
def check():
    input_number.level.set_value(value=0)
"""),
            {"W301"},
        )

    def test_reload_hold_and_wrong_event(self):
        self.file.write_text("""
@state_trigger("binary_sensor.door == 'on'", state_hold=5, state_check_now=True)
def fire(**kwargs):
    light.lamp.turn_on()
@event_trigger("timer.finished", "entity_id == 'timer.auto'")
def stop(**kwargs):
    light.lamp.turn_off()
""")
        for order in ("immediate", "queued"):
            scenarios.play(
                self.file,
                {
                    "initial": {"binary_sensor.door": "on"},
                    "steps": [
                        {"advance": 4},
                        {"reload": True},
                        {"advance": 4},
                        {"calls": []},
                        {"advance": 1},
                        {
                            "event": {
                                "type": "timer.finished",
                                "data": {"entity_id": "timer.other"},
                            }
                        },
                        {"expect": {"light.lamp": "on"}},
                        {
                            "event": {
                                "type": "timer.finished",
                                "data": {"entity_id": "timer.auto"},
                            }
                        },
                        {"expect": {"light.lamp": "off"}},
                    ],
                    "off_within": {"light.lamp": 2},
                },
                order,
            )
