# HomeAssistant PyScript Converter

## Prerequisites

Before running the skill, you should consider generating and syncing stubs. Go [to the HA dev tools Action page](http://homeassistant.local:8123/config/developer-tools/action) and run `pyscript.generate_stubs`. Copy it to your machine with:

```sh
rsync -rv ha:config/pyscript/modules/stubs/ modules/stubs
```

You should also generate a list of UUIDs [using the templating system](http://homeassistant.local:8123/config/developer-tools/template) and save it in `originals/uuid_lookup.csv`. Use this template:

```jinja2
{% for entity in states %} 
{{ entity.entity_id }}, {{ device_id(entity.entity_id) }}  
{%- endfor %}
```

Copy the current automations config into this repository with:

```sh
rsync -rv ha:/root/config/automations.yaml ./originals/
```

## Afterwards

Go through the TODOs and manually resolve Zigbee Home Automation (ZHA) ids. You can see the ZHA event ids from [the event logger](http://homeassistant.local:8123/config/developer-tools/event) with `zha_event`. If you get this error, that means something isn't right in the event trigger and you should look at the exact event type:

```
[custom_components.pyscript.trigger] trigger file.gaurav.gaurav_light_button_alt got event trigger, but not active
[custom_components.pyscript.trigger] trigger file.gaurav.gaurav_light_button_alt waiting for state change or event
```

Sync translated scripts with:

```sh
rsync -rv ./pyscript/ "ha:/root/config/pyscript"
```

Reload the scripts with the [HomeAssistant action](http://homeassistant.local:8123/config/developer-tools/action) `pyscript.reload`. You need to do this if you add a new file.

You can clear away the automations by deleting the `automations.yaml` file.

## How it works

Workflow: run analyzer → plan groupings → convert → resolve TODOs
Quick-reference conversion rules for triggers, conditions, actions, and mode
Grouping strategy (one file per room/system)
Important caveats (device UUIDs, ZHA command strings, timer patterns)

It uses `scripts/analyze_automations.py`, which:

1. Parses originals/automations.yaml
2. Clusters automations by shared trigger/target entities using union-find
3. Generates pyscript skeleton code for each group (with decorators, conditions as guards, actions, task.sleep for delays, if/elif/else for choose, etc.)
4. Marks device UUIDs and ZHA commands with `# TODO` where human verification is needed
5. Writes one .py skeleton file per cluster into the output directory

To help the AI, we provide reference files:

- `references/patterns.md` provides complex pattern examples
  - Merging toggle pairs, door sensors, and multi-device buttons
  - Timer patterns (HA timers vs task.sleep vs task.wait_until)
  - Light level dispatch (consolidating Set 0/1/2/3 automations into one function)
  - ZHA button command identification workflow
  - Motion-activated lighting architecture
  - Converting automation.trigger to direct function calls
  - Disabled triggers and template condition conversion

- `references/trigger-mapping.md`
  - Exhaustive mapping tables covering every trigger type (state, numeric_state, time, time_pattern, sun, event, device/ZHA), condition type (state, numeric_state, device, or/and/not, template), and action type with before/after code examples.
