# Pyscript Conversion Patterns

## Table of Contents
1. [Grouping Strategy](#grouping-strategy)
2. [Merging Related Automations](#merging-related-automations)
3. [Timer Patterns](#timer-patterns)
4. [Light Level / Mode Patterns](#light-level--mode-patterns)
5. [ZHA Button Patterns](#zha-button-patterns)
6. [Motion-Activated Lighting](#motion-activated-lighting)
7. [Inter-Automation Calls](#inter-automation-calls)
8. [Disabled Triggers](#disabled-triggers)

---

## Grouping Strategy

Organize converted files by the physical/logical system they control. Target one file
per room/system, not one file per automation.

**Recommended groupings:**
- One file per room's lighting system (e.g., `kitchen.py`, `dining.py`, `loft.py`)
- One file for global state (e.g., `lighting_mode.py`)
- One file per independent device cluster (e.g., `water_heater.py`, `monitoring.py`)

**When to merge automations into one function:**
- Same trigger entity + complementary conditions (on/off toggle pairs)
- Same physical button with different press types (short vs double)
- Same device controlled by multiple related triggers

**When to keep separate functions:**
- Different trigger types (state vs event vs time)
- Significantly different action sequences
- Independent systems that happen to share an entity reference

---

## Merging Related Automations

### Toggle pair (on/off with conditions)

**YAML: Two automations for same button**
```yaml
# Automation 1: turn ON when level is 0
- alias: Light Button On
  triggers:
    - trigger: device
      domain: zha
      type: remote_button_short_press
      device_id: abc123
  conditions:
    - condition: numeric_state
      entity_id: input_number.light_level
      below: 0.1
  actions:
    - action: input_number.set_value
      target: {entity_id: input_number.light_level}
      data: {value: 1}

# Automation 2: turn OFF when level is > 0
- alias: Light Button Off
  triggers:
    - trigger: device
      domain: zha
      type: remote_button_short_press
      device_id: abc123
  conditions:
    - condition: numeric_state
      entity_id: input_number.light_level
      above: 0.9
  actions:
    - action: input_number.set_value
      target: {entity_id: input_number.light_level}
      data: {value: 0}
```

**Pyscript: One function, conditions as if/else**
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

### Door sensor on/off

**YAML: Two automations for same binary sensor**
```yaml
- alias: Storeroom Light On
  triggers: [{trigger: state, entity_id: binary_sensor.door, to: 'on'}]
  actions: [{action: light.turn_on, target: {device_id: abc}}]

- alias: Storeroom Light Off
  triggers: [{trigger: state, entity_id: binary_sensor.door, to: 'off'}]
  actions: [{action: light.turn_off, target: {device_id: abc}}]
```

**Pyscript: One function, check current state**
```python
@state_trigger("binary_sensor.door")  # any state change
def storeroom_light(**kwargs):
    task.unique('storeroom_light', kill_me=True)
    if binary_sensor.door == 'on':
        light.turn_on(entity_id="light.storeroom")
    else:
        light.turn_off(entity_id="light.storeroom")
```

### Multiple ZHA buttons with same action

**YAML: Same automation triggers from different devices**
```yaml
triggers:
  - trigger: device
    domain: zha
    type: remote_button_short_press
    subtype: button_1
    device_id: device_a
  - trigger: device
    domain: zha
    type: remote_button_short_press
    subtype: button_1
    device_id: device_b
```

**Pyscript: Multiple `@event_trigger` decorators**
```python
@event_trigger("zha_event", "device_id == 'device_a' and command == 'toggle'")
@event_trigger("zha_event", "device_id == 'device_b' and command == 'toggle'")
def handle_buttons(**kwargs):
    ...
```

---

## Timer Patterns

### HA timer entity approach (keep existing timers)
When the YAML uses `timer.start` / `timer.cancel` with HA timer entities, keep them:
```python
@event_trigger("timer.finished", "entity_id == 'timer.my_timer'")
def on_timer_done(**kwargs):
    light.turn_off(entity_id="light.kitchen")

# Elsewhere, start the timer:
timer.start(entity_id="timer.my_timer", duration='900')
```

### Inline task.sleep approach (simpler, no timer entity needed)
For simple "turn off after N seconds" patterns, use `task.sleep` directly:
```python
@state_trigger("binary_sensor.motion == 'on'")
def motion_light(**kwargs):
    task.unique('motion_light', kill_me=True)
    light.turn_on(entity_id="light.hall")
    task.sleep(30)
    if binary_sensor.motion == 'off':  # check still clear
        light.turn_off(entity_id="light.hall")
```

### task.wait_until approach (wait for cancellation)
For motion-activated lights that should cancel when motion clears:
```python
@state_trigger("binary_sensor.motion == 'on'")
def motion_light(**kwargs):
    task.unique('motion_light', kill_me=True)
    light.turn_on(entity_id="light.hall")
    # Wait for motion to clear or timeout
    result = task.wait_until(
        state_trigger="binary_sensor.motion == 'off'",
        timeout=900
    )
    task.sleep(15)  # grace period
    if binary_sensor.motion == 'off':
        light.turn_off(entity_id="light.hall")
```

---

## Light Level / Mode Patterns

Many automations use a numeric `input_number` as a "level" variable with separate
automations for each level. These can be combined into one function:

**YAML: 4 separate automations for light levels 0-3**
```yaml
- alias: Light Set 0
  triggers: [{trigger: numeric_state, entity_id: input_number.level, below: 0.1}]
  actions: [{action: light.turn_off, ...}]

- alias: Light Set 1
  triggers: [{trigger: numeric_state, entity_id: input_number.level, above: 0.9, below: 1.1}]
  actions: [{action: light.turn_on, data: {brightness_pct: 30}, ...}]
```

**Pyscript: One function dispatching on level value**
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

---

## ZHA Button Patterns

### Identifying correct command strings
The `analyze_automations.py` script marks ZHA device triggers with `# TODO: narrow command`.
To find the correct command string:
1. In HA: Developer Tools → Events → Listen to `zha_event`
2. Press the button on the device
3. Note the `command` field in the event data

Common patterns by device type:
- **IKEA On/Off switch**: `toggle` (short), `move_with_on_off` (hold), `stop` (release)
- **IKEA 5-button**: button_1=`toggle`, button_2/4=`step`/`move`, button_3=`step`/`move`
- **Tuya rotary knob**: `toggle` (click), `move_to_level` (rotate)
- **IKEA Styrbar**: `on`, `off`, `move_to_level_with_on_off`, `stop_with_on_off`

### Rotary knob brightness control
```yaml
- alias: Knob Light Up
  triggers:
    - trigger: device
      domain: zha
      type: device_rotated_slow
      subtype: right
      device_id: abc123
  actions:
    - action: input_number.increment
      target:
        entity_id: input_number.light_level
```
```python
@event_trigger("zha_event", "device_id == 'abc123' and command == 'move_to_level'")
def knob_rotate(**kwargs):
    # Check direction from event params
    # kwargs contains event data including 'args' or 'params'
    # The exact field depends on the device firmware
    direction = kwargs.get("args", {}).get("move_mode", 0)
    if direction == 0:  # up
        input_number.light_level.increment()
    else:  # down
        input_number.light_level.decrement()
```

---

## Motion-Activated Lighting

This is a common pattern with multiple related automations. Convert to a single
coordinated function:

**YAML pattern (4 automations):**
1. Motion on → turn on light, start timer, set flag
2. Motion off → restart timer with shorter duration
3. Timer finished → if flag set, turn off light
4. Button press → toggle light, clear flag

**Pyscript pattern (2 functions):**
```python
motion_flag = False  # module-level variable replaces input_boolean

@state_trigger("binary_sensor.kitchen_presence == 'on'")
def kitchen_motion_on(**kwargs):
    global motion_flag
    task.unique('kitchen_motion', kill_me=True)
    if not (input_select.lighting_mode in ['evening', 'night']): return
    input_number.kitchen_light_level.set_value(1)
    motion_flag = True
    timer.start(entity_id="timer.kitchen_motion_off", duration='900')

@event_trigger("timer.finished", "entity_id == 'timer.kitchen_motion_off'")
def kitchen_motion_timer(**kwargs):
    global motion_flag
    if not motion_flag: return
    input_number.kitchen_light_level.set_value(0)
    motion_flag = False
```

Note: Using `input_boolean` HA entities still works if other automations read them.
Use module-level Python variables only when the flag is purely internal to pyscript.

---

## Inter-Automation Calls

When YAML automations call each other with `automation.trigger`, convert to direct
function calls. The called automation should become a plain helper function (no
trigger decorators), callable from anywhere:

**YAML:**
```yaml
- alias: MB Bathroom Entered
  actions:
    - action: automation.trigger
      target:
        entity_id: automation.mb_bathroom_light_dim
      data:
        skip_condition: true  # bypass conditions

- alias: MB Bathroom Light Dim  # the called automation
  triggers: []  # no triggers - only called by other automations
  actions:
    - action: light.turn_on
      data:
        brightness_pct: 2
      target:
        entity_id: light.mb_bathroom_lamp
```

**Pyscript:**
```python
def mb_bathroom_light_dim():
    """Helper - turn bathroom light to dim. Called directly, no triggers."""
    light.turn_on(entity_id="light.mb_bathroom_lamp", brightness_pct=2)


@state_trigger("binary_sensor.presence_mb_bathroom == 'on'")
def mb_bathroom_entered(**kwargs):
    task.unique('mb_bathroom_entered', kill_me=True)
    if not (float(sensor.luminance) < float(input_number.dim_light_threshold)): return
    if not (input_select.lighting_mode in ['night', 'evening']): return
    mb_bathroom_light_dim()  # direct call replaces automation.trigger
    task.sleep(0.2)
    input_boolean.motion_activated_mb_bathroom_light.turn_on()
```

---

## Disabled Triggers

YAML automations can have individual triggers disabled with `enabled: false`.
In pyscript, simply omit disabled triggers (or comment them out):

**YAML:**
```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.old_sensor
    to: 'on'
    enabled: false  # disabled
  - trigger: state
    entity_id: binary_sensor.new_sensor
    to: 'on'
```

**Pyscript:**
```python
# @state_trigger("binary_sensor.old_sensor == 'on'")  # disabled in original
@state_trigger("binary_sensor.new_sensor == 'on'")
def my_function(**kwargs):
    ...
```

---

## Template Condition Conversion

Jinja2 templates need to be rewritten as Python. Key equivalents:

| Jinja2 | Python |
|--------|--------|
| `states('entity.id')` | `entity.id` (direct access) |
| `is_state('entity.id', 'on')` | `entity.id == 'on'` |
| `state_attr('entity.id', 'brightness')` | `entity.id.brightness` |
| `states \| selectattr('entity_id', 'match', 'input_text.error_*')` | `[e for e in state.names('input_text') if e.startswith('input_text.error_')]` |
| `\| map(attribute='state')` | `[state.get(e) for e in ...]` |
| `\| reject('equalto', '')` | `[s for s in ... if s != '']` |
| `now()` | `from datetime import datetime; datetime.now()` |
| `int(states(...))` | `int(entity.id)` |
