# Trigger & Condition Mapping: HA YAML → Pyscript

## Stubs & Method Syntax

If `modules/stubs/pyscript_generated.py` exists (generated via `pyscript.generate_stubs`),
prefer **method syntax** for single-entity service calls. The stubs also provide entity
names for IDE autocomplete and type checking.

```python
# Service syntax (always valid)
light.turn_on(entity_id="light.kitchen_front", brightness_pct=100)

# Method syntax (preferred when entity is in stubs, single entity only)
light.kitchen_front.turn_on(brightness_pct=100)

# Lists always use service syntax
light.turn_on(
    entity_id=["light.kitchen_front", "light.kitchen_rear"], brightness_pct=100
)
```

Add to the top of each pyscript file to enable IDE support:
```python
from stubs.pyscript_builtins import state_trigger, task
from stubs.pyscript_generated import light
```
(These imports are ignored at runtime by pyscript.)

---

## Trigger Types

### `trigger: state`
```yaml
# YAML
trigger: state
entity_id: binary_sensor.motion
to: 'on'
```
```python
# Pyscript
@state_trigger("binary_sensor.motion == 'on'")
```

Multiple entities → multiple expressions OR'd together:
```yaml
entity_id:
  - binary_sensor.motion_a
  - binary_sensor.motion_b
to: 'on'
```
```python
@state_trigger("binary_sensor.motion_a == 'on'", "binary_sensor.motion_b == 'on'")
# or equivalently two separate decorators
```

State value change only. For YAML with no filters, also consider attribute changes using `domain.entity.*`.
```python
@state_trigger("binary_sensor.motion")  # any state change
```

With `from` value:
```python
@state_trigger("binary_sensor.motion.old == 'off' and binary_sensor.motion == 'on'")
```

### `trigger: numeric_state`
```yaml
trigger: numeric_state
entity_id: input_number.light_level
above: 0.9
below: 1.1
```
```python
@state_trigger("float(input_number.light_level) > 0.9 and float(input_number.light_level) < 1.1", state_hold_false=0)
```

### `trigger: time`
```yaml
trigger: time
at: '07:00:00'
```
```python
@time_trigger("once(7:00)")
```

### `trigger: time_pattern`
```yaml
trigger: time_pattern
hours: '*'
minutes: '22'
```
```python
@time_trigger("cron(22 * * * *)")  # minute hour dom month dow
```

Every 30 seconds:
```yaml
trigger: time_pattern
seconds: '/30'
```
```python
@time_trigger("period(0:00, 30 sec)")
```

### `trigger: sun`
```yaml
trigger: sun
event: sunset
offset: 0
```
```python
@time_trigger("once(sunset)")
```

With offset:
```yaml
event: sunrise
offset: '-01:00:00'
```
```python
@time_trigger("once(sunrise - 1 hour)")
```

### `trigger: event` (timer.finished)
```yaml
trigger: event
event_type: timer.finished
event_data:
  entity_id: timer.my_timer
```
```python
@event_trigger("timer.finished", "entity_id == 'timer.my_timer'")
```

### `trigger: event` (zha_event)
```yaml
trigger: event
event_type: zha_event
event_data:
  device_id: abc123
  command: toggle
```
```python
@event_trigger("zha_event", "device_id == 'abc123' and command == 'toggle'")
```

### `trigger: device` (ZHA remote buttons)
ZHA device triggers in YAML use `type`/`subtype` but pyscript needs the actual
ZHA event `command` string. **Verify commands in Dev Tools → Events → zha_event.**

Common IKEA/Tuya remote mappings (check per device):

| YAML type | YAML subtype | ZHA command |
|-----------|-------------|-------------|
| `remote_button_short_press` | `button_1` | `toggle` or `1_short_release` |
| `remote_button_double_press` | `button_1` | `1_double_press` |
| `remote_button_short_press` | `button_2` | `move_with_on_off` |
| `device_rotated_slow` | `left` | `move_to_level` |
| `device_rotated_slow` | `right` | `move_to_level` |

```yaml
trigger: device
domain: zha
type: remote_button_short_press
subtype: button_1
device_id: abc123
```
```python
# Start with broad filter, then narrow by checking actual events:
@event_trigger("zha_event", "device_id == 'abc123' and command == 'toggle'")
# TODO: verify exact command string via Dev Tools > Events
```

Multiple ZHA devices with same action → multiple `@event_trigger` decorators on one function:
```python
@event_trigger("zha_event", "device_id == 'device_a' and command == 'toggle'")
@event_trigger("zha_event", "device_id == 'device_b' and command == 'toggle'")
def handle_button_press(**kwargs): ...
```

### `trigger: device` (binary_sensor no_motion / turned_on / turned_off)
```yaml
trigger: device
domain: binary_sensor
type: no_motion
entity_id: binary_sensor.presence_sensor
```
```python
@state_trigger("binary_sensor.presence_sensor == 'off'")
```

```yaml
type: turned_on
```
```python
@state_trigger("binary_sensor.presence_sensor == 'on'", state_hold_false=0)
```

### `trigger: device` (light turned_on / turned_off)
```yaml
trigger: device
domain: light
type: turned_on
entity_id: light.my_light
```
```python
@state_trigger("light.my_light == 'on'", state_hold_false=0)
```

---

## Condition Types

Conditions become `if not (...): return` guards at the top of the function body.

### `condition: state`
```yaml
condition: state
entity_id: input_select.lighting_mode
state:
  - evening
  - night
```
```python
if input_select.lighting_mode not in ["evening", "night"]:
    return
```

### `condition: numeric_state`
```yaml
condition: numeric_state
entity_id: sensor.luminance
below: 15
```
```python
if not (float(sensor.luminance) < 15):
    return
```

With `above` and entity threshold (referenced entity):
```yaml
below: input_number.dim_light_threshold
```
```python
if not (float(sensor.luminance) < float(input_number.dim_light_threshold)):
    return
```

### `condition: device` (is_on / is_off)
In YAML, `condition: device, type: is_on` with a UUID `entity_id`. The UUID
must be resolved to a human-readable `entity_id` (check HA States tab).

```yaml
condition: device
type: is_on
entity_id: c56635843d480e0eb5a17293151588da  # UUID - resolve to entity name
domain: light
```
```python
if light.mb_bathroom_lamp != "on":
    return  # after resolving UUID
```

### `condition: or` / `condition: and` / `condition: not`
```yaml
condition: or
conditions:
  - condition: state
    entity_id: input_boolean.motion_flag
    state: 'on'
  - condition: numeric_state
    entity_id: sensor.luminance
    below: 15
```
```python
if not (input_boolean.motion_flag == "on" or float(sensor.luminance) < 15):
    return
```

### `condition: template`
Convert Jinja2 templates to Python:
```yaml
condition: template
value_template: >
  {{ states | selectattr('entity_id', 'match', 'input_text.error_*')
     | map(attribute="state") | reject('equalto', '') | list | count > 0 }}
```
```python
# Use state.names() and a list comprehension:
error_states = [
    state.get(e) for e in state.names("input_text") if e.startswith("input_text.error_")
]
if not any(s != "" for s in error_states):
    return
```

---

## Action Types

### Service calls
```yaml
action: light.turn_on
target:
  entity_id: light.kitchen_front
data:
  brightness_pct: 100
  kelvin: 5400
```
```python
light.turn_on(
    entity_id="light.kitchen_front", brightness_pct=100, color_temp_kelvin=5400
)
```

Multiple entities:
```python
light.turn_on(
    entity_id=["light.kitchen_front", "light.kitchen_rear"], brightness_pct=100
)
```

### Shorthand `type:` form
```yaml
type: turn_on
device_id: abc123
entity_id: def456  # UUID - must resolve to entity name
domain: light
```
```python
light.turn_on(entity_id="light.my_light")  # resolve UUID first
```

### `delay:`
```yaml
delay:
  hours: 0
  minutes: 0
  seconds: 30
  milliseconds: 100
```
```python
task.sleep(30.1)
```

### `action: automation.trigger`
When a YAML automation triggers another automation (common anti-pattern):
```yaml
action: automation.trigger
target:
  entity_id: automation.my_helper
data:
  skip_condition: true
```
```python
# Convert the target automation to a pyscript function, then call it directly:
my_helper_func()  # call the converted function directly
```

### `choose:` / `if:/then:/else:`
```yaml
choose:
  - conditions:
      - condition: state
        entity_id: input_select.lighting_mode
        state: night
    sequence:
      - action: input_number.set_value
        target:
          entity_id: input_number.x
        data:
          value: 1
  default:
    - action: input_number.set_value
      target:
        entity_id: input_number.x
      data:
        value: 3
```
```python
if input_select.lighting_mode == "night":
    input_number.x.set_value(1)
else:
    input_number.x.set_value(3)
```

### `repeat:`
```yaml
repeat:
  count: 5
  sequence:
    - action: light.turn_on
      target:
        entity_id: light.alert
    - delay:
        seconds: 1
    - action: light.turn_off
      target:
        entity_id: light.alert
    - delay:
        seconds: 1
```
```python
for _i in range(5):
    light.turn_on(entity_id="light.alert")
    task.sleep(1)
    light.turn_off(entity_id="light.alert")
    task.sleep(1)
```

---

## Device ID vs Entity ID

HA YAML automations often reference devices by UUID (e.g., `device_id: abc123` or
`entity_id: abc123` which is actually a UUID). Pyscript uses human-readable entity IDs.

**Resolution steps:**
1. In HA UI: Settings → Devices & Services → [device] → click device
2. Or: Developer Tools → States → find entity by friendly name
3. Or: Developer Tools → Template → `{{ device_entities('ABC123') }}`

When the entity UUID appears as `entity_id` in a `type: turn_on` shorthand action,
resolve it to the actual entity_id (e.g., `light.kitchen_front`).

---

## Overlapping runs

| YAML mode | PyScript behavior |
|---|---|
| single (default) | `task.unique("handler", kill_me=True)` drops a new run while the first is active |
| restart | Check guards then use `task.unique("handler")` to cancel the earlier run |
| parallel | Separate tasks can overlap. Enforce any concurrency limit explicitly. |
| queued | Implement FIFO processing and bounds or retain the original YAML. |

Use distinct names for independent work and share a name only for intentional cancellation within a module.
