import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import yaml

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parent / ".agent" / "skills"
for folder in SKILLS.glob("ha-pyscript*"):
    sys.path.insert(0, str(folder / "scripts"))

import analyze_automations as converter
import ha


def render(auto, **kwargs):
    code = converter.render_group([auto], "example.py", **kwargs)
    ast.parse(code)
    return code


class Conversion(unittest.TestCase):
    def setUp(self):
        self.hall, self.tv, self.button = yaml.load(
            (HERE / "examples.yaml").read_text(), Loader=converter.AutomationLoader
        )

    def test_restart_and_hold(self):
        trigger = Mock(side_effect=lambda *a, **kw: lambda f: f)
        outputs = Mock()
        env = {
            "state_trigger": trigger,
            "task": outputs.task,
            "light": outputs.light,
            "input_boolean": SimpleNamespace(auto="off"),
        }
        exec(render(self.hall), env)  # noqa: S102 - trusted synthetic fixture with mocked services
        trigger.assert_called_once_with(
            "binary_sensor.hall.old == 'on' and binary_sensor.hall == 'off'",
            state_hold=120,
        )
        env["hall_off"]()
        self.assertEqual(outputs.mock_calls, [])
        env["input_boolean"].auto = "on"
        env["hall_off"]()
        self.assertEqual(
            outputs.mock_calls,
            [call.task.unique("hall_off"), call.light.turn_off(entity_id="light.hall")],
        )

    def test_attribute_hold(self):
        handler = ast.parse(render(self.tv)).body[0]
        deco = handler.decorator_list[0]
        self.assertEqual(deco.keywords[0].value.value, 1800)
        self.assertEqual(
            deco.args[0].value,
            "remote.lounge.current_activity == 'com.google.android.apps.tv.dreamx'",
        )
        self.assertTrue(handler.body[0].value.keywords[0].value.value)

    def test_disabled_and_event(self):
        self.button["triggers"].append(
            {"trigger": "state", "entity_id": ["light.x", "light.y"], "enabled": False}
        )
        code = render(self.button)
        node = ast.parse(code).body[0]
        self.assertEqual(len(node.decorator_list), 1)
        expr = node.decorator_list[0].args[1].value
        event = self.button["triggers"][0]["event_data"]
        self.assertTrue(eval(expr, dict(event)))
        self.assertFalse(eval(expr, dict(event, endpoint_id=1)))
        self.assertNotIn("light.turn_off", ast.unparse(node))

    def test_state_words_and_time(self):
        item = yaml.load(
            "at: 20:30:00\nstate: off\nenabled: false",
            Loader=converter.AutomationLoader,
        )
        self.assertEqual(item, {"at": "20:30:00", "state": "off", "enabled": False})

    def test_numeric_edges_per_entity(self):
        self.hall["trigger"] = {
            "trigger": "numeric_state",
            "entity_id": ["sensor.a", "sensor.b"],
            "above": 5,
        }
        decorators = ast.parse(render(self.hall)).body[0].decorator_list
        self.assertEqual(len(decorators), 2)
        for d in decorators:
            self.assertEqual(d.keywords[0].arg, "state_hold_false")
            self.assertEqual(d.keywords[0].value.value, 0)
            self.assertFalse(
                eval(
                    d.args[0].value,
                    {"sensor": SimpleNamespace(a="unknown", b="unavailable")},
                )
            )

    def test_incomplete_drafts_are_inert(self):
        for change in [
            {"mode": "queued"},
            {"condition": {"condition": "template", "value_template": "{{ x }}"}},
            {"action": {"delay": "{{ duration }}"}},
            {"action": {"action": "light.turn_off", "target": {"area_id": "room"}}},
        ]:
            draft = render(dict(self.hall, **change))
            self.assertIn("TODO", draft)
            self.assertEqual(ast.parse(draft).body, [])

    def test_exact_registry_and_ambiguous_device(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "lookup.csv"
            path.write_text(
                f"light.a,{'a' * 32},{'b' * 32}\nlight.b,{'a' * 32},{'c' * 32}\n"
            )
            lookup = converter.load_uuid_lookup(path)
        for key, expected in [("a", "TODO"), ("b", "light.a"), ("c", "light.b")]:
            self.hall["action"]["target"]["entity_id"] = key * 32
            self.assertIn(expected, render(self.hall, uuid_lookup=lookup))
        self.assertEqual(
            converter._resolve_entity_id("b" * 32, lookup, domain="switch")[0], "b" * 32
        )

    def test_grouping(self):
        batch = [
            self.button,
            self.hall,
            dict(self.hall, alias="third", trigger={}),
            self.tv,
        ]
        self.assertEqual(sorted(map(len, converter.cluster_automations(batch))), [1, 3])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "source.yaml"
            for content, count in [("", 0), ((HERE / "examples.yaml").read_text(), 2)]:
                src.write_text(content)
                subprocess.run(
                    [sys.executable, converter.__file__, str(src), "--output-dir", d],
                    check=True,
                    capture_output=True,
                )
                self.assertEqual(len(list(Path(d).glob("*.py"))), count)
                for path in Path(d).glob("*.py"):
                    ast.parse(path.read_text())


class Control(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(
            host="ha",
            target="light.hall",
            service="light.turn_off",
            data="{}",
            apply=False,
            expect="on",
            expect_attrs="{}",
            attr=[],
        )

    @patch.object(ha, "api")
    def test_offline_preview(self, api):
        self.assertEqual(
            ha.call(self.args)["preview"]["data"], {"entity_id": "light.hall"}
        )
        api.assert_not_called()

    @patch.object(ha, "api")
    def test_scope(self, api):
        for change in [
            {"target": "light.all"},
            {"target": "remote.tv"},
            {"data": '{"entity_id":"light.other"}'},
            {"data": '{"area_id":"elsewhere"}'},
            {"expect": None},
            {"service": "light.toggle"},
        ]:
            with self.assertRaises(ValueError):
                ha.call(SimpleNamespace(**{**vars(self.args), **change, "apply": True}))
        api.assert_not_called()

    @patch.object(ha, "api")
    def test_stale(self, api):
        self.args.apply = True
        api.return_value = {"state": "off"}
        with self.assertRaises(ValueError):
            ha.call(self.args)
        api.assert_called_once_with("ha", "states/light.hall")

    @patch.object(ha, "api")
    def test_changed_activity(self, api):
        self.args.apply = True
        self.args.service = "remote.turn_off"
        self.args.target = "remote.lounge"
        self.args.expect_attrs = '{"current_activity":"screensaver"}'
        api.return_value = {"state": "on", "attributes": {"current_activity": "player"}}
        with self.assertRaises(ValueError):
            ha.call(self.args)
        api.assert_called_once_with("ha", "states/remote.lounge")

    @patch.object(ha, "api")
    def test_read_write_read(self, api):
        self.args.apply = True
        api.side_effect = [
            {"state": "on"},
            [],
            {"state": "off", "attributes": {"private": "hidden"}},
        ]
        self.assertEqual(
            ha.call(self.args)["after"], {"state": "off", "attributes": {}}
        )
        self.assertEqual(
            api.mock_calls,
            [
                call("ha", "states/light.hall"),
                call("ha", "services/light/turn_off", {"entity_id": "light.hall"}),
                call("ha", "states/light.hall"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
