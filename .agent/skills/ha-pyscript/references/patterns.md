# Pyscript Patterns

## Table of Contents

1. [File Organization](#file-organization)
2. [Toggle Button (on/off)](#toggle-button-onoff)
3. [Door Sensor](#door-sensor)
4. [Multiple ZHA Buttons, Same Action](#multiple-zha-buttons-same-action)
5. [Timer Patterns](#timer-patterns)
6. [Light Level Dispatch](#light-level-dispatch)
7. [ZHA Button Patterns](#zha-button-patterns)
8. [Motion-Activated Lighting](#motion-activated-lighting)
9. [Helper Functions](#helper-functions)
10. [Disabled Triggers](#disabled-triggers)
11. [State Access](#state-access)

---

## File Organization

One file per physical/logical system. Put new automations in the existing file for the
relevant room or system.

### Merge into one function

- Same trigger entity with complementary conditions (on/off toggle pairs)
- Same physical button with different press types (short vs double)
- Same device controlled by multiple related triggers (e.g., all motion functions for a room)

### Keep separate functions

- Different trigger types (state vs event vs time)
- Significantly different action sequences
- Independent systems that happen to share an entity reference

---

## Toggle Button (on/off)

For a button that should toggle a level between 0 and non-zero, use a single function with
`if/elif` on the current state:

```python
@event_trigger("zha_event", "device_id == 'abc123' and command == 'toggle'")
def light_button(**kwargs):
    task.unique('light_button', kill_me=True)
    task.sleep(0.1)
    if float(input_number.light_level) < 0.1:
        input_number.light_level.set_value(1)
    elif float(input_number.light_level) > 0.9:
        input_number.light_level.set_value(0)
```

Note `task.sleep(0.1)` debounces accidental double-fires.

---

## Door Sensor

Trigger on any state change and branch on the new value:

```python
@state_trigger("binary_sensor.door")  # any state change
def storeroom_light(**kwargs):
    task.unique('storeroom_light', kill_me=True)
    if binary_sensor.door == 'on':
        light.turn_on(entity_id="light.storeroom")
    else:
        light.turn_off(entity_id="light.storeroom")
```

---

## Multiple ZHA Buttons, Same Action

Use multiple `@event_trigger` decorators on the same function:

```python
@event_trigger("zha_event", "device_id == 'device_a' and command == 'toggle'")
@event_trigger("zha_event", "device_id == 'device_b' and command == 'toggle'")
def handle_buttons(**kwargs):
    ...
```

---

## Timer Patterns

### HA Timer Entity

Keep when the timer is shared across functions or visible in the HA UI:

```python
@event_trigger("timer.finished", "entity_id == 'timer.my_timer'")
def on_timer_done(**kwargs):
    light.turn_off(entity_id="light.kitchen")

# Elsewhere, start the timer:
timer.my_timer.start(duration="900")     # seconds as string
timer.my_timer.start(duration="0:15:0")  # H:M:S
timer.my_timer.cancel()
```

### Inline task.sleep

For simple "turn off after N seconds" patterns with no shared timer entity:

```python
@state_trigger("binary_sensor.motion == 'on'")
def motion_light(**kwargs):
    task.unique('motion_light', kill_me=True)
    light.turn_on(entity_id="light.hall")
    task.sleep(30)
    if binary_sensor.motion == 'off':  # check still clear
        light.turn_off(entity_id="light.hall")
```

### task.wait_until

For motion-activated lights that should cancel when motion clears:

```python
@state_trigger("binary_sensor.motion == 'on'")
def motion_light(**kwargs):
    task.unique('motion_light', kill_me=True)
    light.turn_on(entity_id="light.hall")
    task.wait_until(
        state_trigger="binary_sensor.motion == 'off'",
        timeout=900
    )
    task.sleep(15)  # grace period
    if binary_sensor.motion == 'off':
        light.turn_off(entity_id="light.hall")
```

---

## Light Level Dispatch

Use a numeric `input_number` as a scene selector. One function handles all levels:

```python
@state_trigger("input_number.level")  # any change
def light_level_changed(**kwargs):
    task.unique('light_level_changed')  # latest requested level wins
    level = float(input_number.level)
    if level < 0.1:
        light.turn_off(entity_id=["light.a", "light.b"])
    elif 0.9 < level < 1.1:
        light.turn_on(entity_id="light.a", brightness_pct=30)
    elif 1.9 < level < 2.1:
        light.turn_on(entity_id=["light.a", "light.b"], brightness_pct=60)
    elif level > 2.9:
        light.turn_on(entity_id=["light.a", "light.b"], brightness_pct=100)
```

Use `0.9 < level < 1.1` (±0.1 band) rather than `level == 1.0` to handle float precision.

---

## ZHA Button Patterns

### Finding Command Strings

1. HA: Developer Tools → Events → Listen to `zha_event`
2. Press the button on the device
3. Note the `command` field in the event data

Common patterns by device type:

| Device | Action | Command |
|--------|--------|---------|
| IKEA On/Off switch | short press | `toggle` |
| IKEA On/Off switch | hold | `move_with_on_off` |
| IKEA On/Off switch | release | `stop` |
| IKEA 5-button remote | button 1 short | `toggle` |
| IKEA 5-button remote | button 2/4 | `step` or `move` |
| Tuya rotary knob | click | `toggle` |
| Tuya rotary knob | rotate | `move_to_level` |
| IKEA Styrbar | on button | `on` |
| IKEA Styrbar | off button | `off` |

Some devices also use `endpoint_id` to distinguish buttons on the same physical device:

```python
DEV_kitchen_button = "c78a05169458313c93f330fe16f1f943"

@event_trigger(
    "zha_event",
    f"device_id == '{DEV_kitchen_button}' and endpoint_id == 1 and command == 'remote_button_short_press'",
)
def kitchen_button_1(**kwargs):
    input_number.kitchen_light_level.set_value(value=2)
```

Store device IDs as module-level constants to avoid repeating the UUID in every decorator.

### Rotary Knob Brightness Control

```python
@event_trigger("zha_event", "device_id == 'abc123' and command == 'move_to_level'")
def knob_rotate(**kwargs):
    direction = kwargs.get("args", {}).get("move_mode", 0)
    if direction == 0:  # rotate right / up
        input_number.light_level.increment()
    else:               # rotate left / down
        input_number.light_level.decrement()
```

---

## Motion-Activated Lighting

Three coordinated functions: motion on, motion cleared, timer finished.

```python
@state_trigger("binary_sensor.kitchen_presence_occupancy == 'on'")
def kitchen_light_motion_activated(**kwargs):
    task.unique("kitchen_light_motion_activated")
    if not (
        (input_boolean.motion_activated_kitchen_light == "on")
        or (
            (float(sensor.luminance_kitchen) < 15)
            and (float(input_number.kitchen_light_level) < 0.1)
        )
    ):
        return
    if input_select.lighting_mode not in ["evening", "night"]:
        return
    input_number.kitchen_light_level.set_value(value=1)
    timer.motion_activated_kitchen_light_off.start(duration="900")
    input_boolean.motion_activated_kitchen_light.turn_on()


@state_trigger("binary_sensor.kitchen_presence_occupancy == 'off'")
def kitchen_light_motion_cleared(**kwargs):
    task.unique("kitchen_light_motion_cleared")
    if not (input_boolean.motion_activated_kitchen_light == "on"):
        return
    timer.motion_activated_kitchen_light_off.start(duration="15")


@event_trigger(
    "timer.finished", "entity_id == 'timer.motion_activated_kitchen_light_off'"
)
def kitchen_light_motion_off(**kwargs):
    task.unique("kitchen_light_motion_off")
    if not (input_boolean.motion_activated_kitchen_light == "on"):
        return
    input_number.kitchen_light_level.set_value(value=0)
```

Use `input_boolean` HA entities (not Python module-level variables) when the flag needs
to survive a pyscript reload or be read by other systems.

---

## Helper Functions

When multiple triggers share complex action logic, extract it into a plain Python function
(no trigger decorators). Call it directly from the trigger functions:

```python
def set_bathroom_dim():
    """Turn bathroom light to dim. Called directly from multiple places."""
    light.turn_on(entity_id="light.mb_bathroom_lamp", brightness_pct=2)


@state_trigger("binary_sensor.presence_mb_bathroom == 'on'")
def mb_bathroom_entered(**kwargs):
    task.unique('mb_bathroom_entered', kill_me=True)
    if not (float(sensor.luminance) < float(input_number.dim_light_threshold)): return
    if not (input_select.lighting_mode in ['night', 'evening']): return
    set_bathroom_dim()
    task.sleep(0.2)
    input_boolean.motion_activated_mb_bathroom_light.turn_on()
```

---

## Disabled Triggers

Comment out triggers that should be temporarily inactive:

```python
# @state_trigger("binary_sensor.old_sensor == 'on'")  # disabled
@state_trigger("binary_sensor.new_sensor == 'on'")
def my_function(**kwargs):
    ...
```

---

## State Access

All HA state values are strings. Cast explicitly for numeric comparisons:

| Expression | Notes |
|------------|-------|
| `entity.domain` | Direct state access (string) |
| `float(input_number.x)` | Numeric state |
| `int(sensor.count)` | Integer state |
| `entity.domain.attribute` | State attribute |
| `state.get("domain.entity")` | Dynamic entity name |
| `state.names("input_text")` | All entity IDs in a domain |

```python
# Access state attributes
sun.sun.elevation                         # float attribute (no cast needed)
light.kitchen_front.brightness            # brightness attribute

# Dynamic entity name
all_errors = [state.get(e) for e in state.names("input_text")
              if e.startswith("input_text.error_")]
active_errors = [s for s in all_errors if s != '']
```
