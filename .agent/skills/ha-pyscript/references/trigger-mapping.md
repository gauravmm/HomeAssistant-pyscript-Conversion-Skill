# Pyscript Trigger, Condition & Action Reference

## Triggers

### State trigger

```python
@state_trigger("binary_sensor.motion == 'on'")
@state_trigger("entity.old == 'off' and entity == 'on'")  # from/to
@state_trigger("binary_sensor.motion")                    # any change
@state_trigger("float(input_number.x) > 0.9 and float(input_number.x) < 1.1")

# Multiple entities — any one fires the trigger:
@state_trigger("binary_sensor.motion_a == 'on'", "binary_sensor.motion_b == 'on'")

# With hold: require state to hold for N seconds before firing:
@state_trigger("binary_sensor.presence == 'on'", state_hold=5)

# Suppress hold on false (fire immediately on 'on', hold on 'off'):
@state_trigger("binary_sensor.presence == 'on'", state_hold_false=0)
```

### Time trigger

```python
@time_trigger("once(7:00:00)")
@time_trigger("once(sunset)")
@time_trigger("once(sunrise - 1 hour)")
@time_trigger("once(sunset + 30 min)")
@time_trigger("cron(30 22 * * *)")    # 22:30 daily — cron(min hour dom month dow)
@time_trigger("period(0:00, 30 sec)") # every 30 seconds
```

### Event trigger

```python
@event_trigger("timer.finished", "entity_id == 'timer.my_timer'")
@event_trigger("zha_event", "device_id == 'abc123' and command == 'toggle'")
@event_trigger("zha_event",
    f"device_id == '{DEV_id}' and endpoint_id == 1 and command == 'remote_button_short_press'")
```

### Startup trigger

```python
@time_trigger("startup")   # run once on pyscript startup/reload
```

---

## Conditions

Conditions become early-return guards at the top of the function:

```python
def my_func(**kwargs):
    # State checks
    if input_select.lighting_mode not in ['evening', 'night']: return
    if light.kitchen_front != 'on': return

    # Numeric checks — cast to float/int explicitly
    if not (float(sensor.luminance) < 15): return
    if not (float(sensor.luminance) < float(input_number.dim_threshold)): return

    # Combined
    if not (input_boolean.flag == 'on' or float(sensor.luminance) < 15): return
```

---

## Actions

### Service calls

```python
# Single entity — method syntax (preferred when entity is in stubs)
light.kitchen_front.turn_on(brightness_pct=100)
light.kitchen_front.turn_off()
input_number.kitchen_light_level.set_value(value=2)
input_boolean.motion_flag.turn_on()
timer.my_timer.start(duration="900")      # seconds
timer.my_timer.start(duration="0:15:0")  # H:M:S
timer.my_timer.cancel()

# Single entity — service syntax (always valid)
light.turn_on(entity_id="light.kitchen_front", brightness_pct=100, color_temp_kelvin=5400)
light.turn_off(entity_id="light.kitchen_front")

# Multiple entities — always use service syntax
light.turn_on(entity_id=["light.a", "light.b"], brightness_pct=50)
light.turn_off(entity_id=["light.a", "light.b"])
```

### Delays

```python
task.sleep(30)       # sleep N seconds (float OK)
task.sleep(0.1)      # debounce
```

### Branching

```python
level = float(input_number.level)
if level < 0.1:
    light.turn_off(entity_id=["light.a", "light.b"])
elif 0.9 < level < 1.1:
    light.turn_on(entity_id="light.a", brightness_pct=30)
else:
    light.turn_on(entity_id=["light.a", "light.b"], brightness_pct=100)
```

### Loops

```python
for _i in range(5):
    light.turn_on(entity_id="light.alert")
    task.sleep(1)
    light.turn_off(entity_id="light.alert")
    task.sleep(1)
```

---

## Mode → task.unique

```python
def my_func(**kwargs):
    task.unique('my_func', kill_me=True)  # mode: single — new call kills old instance
    task.unique('my_func')                # mode: restart — old kills new
    # omit for mode: parallel or queued
```

---

## task.wait_until

Wait for a condition or timeout (returns `{'trigger_type': ...}` or `None` on timeout):

```python
result = task.wait_until(
    state_trigger="binary_sensor.motion == 'off'",
    timeout=900
)
# result is None if timed out
```

---

## Stubs import

Add to every pyscript file for IDE support (ignored at runtime):

```python
from stubs.pyscript_builtins import event_trigger, state_trigger, task, time_trigger
from stubs.pyscript_generated import light, timer, input_number, input_select, input_boolean
```
