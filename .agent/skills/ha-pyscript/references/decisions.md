# Worked decisions

## Foreground app for 30 continuous minutes

The remote state stays on during playback and Ambient Mode. Track both fields. Use the foreground package observed on the target TV.

```python
from stubs.pyscript_builtins import state_trigger
from stubs.pyscript_generated import remote

@state_trigger(
    "remote.prismplus_p4ka == 'on' and "
    "remote.prismplus_p4ka.current_activity == 'com.google.android.apps.tv.dreamx'",
    state_hold=30 * 60,
    state_check_now=True,
)
def tv_screensaver_auto_off(**kwargs):
    remote.prismplus_p4ka.turn_off()
```

| Sequence | Expected |
|---|---|
| Already active at load | Fresh 30 minutes |
| Playback at minute 29, Ambient Mode at 31 | First eligible at minute 61 |
| Remote unavailable, off or activity disappears | Cancel |
| Unrelated volume change | Original deadline |
| True for 30 minutes | One targeted turn_off |

## Vacancy and manual overrides

For a kitchen with a level dispatcher, keep that dispatcher as the sole owner of physical brightness. Set the helper to zero. Include mode, occupancy and level in the same hold so changing to night or a low level cancels the countdown.

```python
@state_trigger(
    "input_select.lighting_mode == 'daytime' and "
    "binary_sensor.kitchen_presence_occupancy == 'off' and "
    "input_number.kitchen_light_level not in (None, 'unknown', 'unavailable') and "
    "float(input_number.kitchen_light_level) >= 2",
    state_hold=900,
    state_check_now=True,
)
def kitchen_daytime_auto_off(**kwargs):
    input_number.kitchen_light_level.set_value(value=0)
```

When motion temporarily owns the light, set an ownership flag. Clear it and cancel the timer on manual takeover. Recheck ownership inside the filtered timer.finished handler to ignore a late event. Test motion → manual adjustment → old expiry.

## Door with a maximum on time

Here the light comes on immediately. Closing the door must cancel the old sleep. Reopening starts a new deadline. Both functions live in the same module.

```python
@state_trigger("binary_sensor.storeroom_door == 'on'")
def opened(**kwargs):
    task.unique("storeroom_door")
    light.storeroom.turn_on()
    task.sleep(1200)
    light.storeroom.turn_off()

@state_trigger("binary_sensor.storeroom_door == 'off'")
def closed(**kwargs):
    task.unique("storeroom_door")
    light.storeroom.turn_off()
```

A sleeping task can be lost on restart. If the deadline must survive, design explicit persistence and startup reconciliation.
