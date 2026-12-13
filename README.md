# Home Assistant PyScript skills

Use the two sibling skill directories together. Point your agent at the relevant SKILL.md or copy both folders from `.agent/skills/` into its skill search directory. Run tools from your automation project using absolute paths to the scripts.

- [ha-pyscript](.agent/skills/ha-pyscript/SKILL.md) covers new automations, diagnosis and [live inspection and service previews](.agent/skills/ha-pyscript/references/live.md).
- [ha-pyscript-converter](.agent/skills/ha-pyscript-converter/SKILL.md) turns YAML lists or JSON arrays into grouped review drafts, then guides parity checks and cutover.

## Try it offline

From this checkout use Python 3.10+ with PyYAML installed. The HA tool itself uses only the standard library.

```sh
python3 -m unittest discover -s tests -v
python3 .agent/skills/ha-pyscript/scripts/ha.py call light.turn_off light.hall --expect on
python3 .agent/skills/ha-pyscript-converter/scripts/analyze_automations.py tests/examples.yaml --output-dir tmp/drafts
```

The preview makes no connection. Live reads require an authenticated SSH alias for the HA add-on. See the inspection guide for setup and control limits. Keep real YAML, entity exports and generated drafts out of Git and outside the watched PyScript tree. Review every draft against its source before deployment.
