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

## One owner per state

Ask “who decides this value?” before adding another write. A button, dashboard and motion sensor can all request a kitchen level. Their requests need a single rule for which one wins. Trace the entire chain, including the event raised by a helper write.

| State | Decision owner | Handoff rule |
|---|---|---|
| Requested kitchen level | Kitchen control handlers | Manual input wins. Motion may claim an off light or renew its own night light. |
| Motion flag and countdown | Motion control and its release helper | Claim before requesting level 1. Manual input releases the claim and cancels the countdown. |
| Physical lights | Level dispatcher | Apply brightness and on/off commands. Leave the flag and timer alone. |

A level change can run its dispatcher before or after the requesting handler finishes. If the dispatcher clears the motion flag, whichever handler runs last wins. Keep these decisions separate. Use an explicit button event for a same-level takeover because a dashboard rewriting an unchanged value may produce no state event.

For a temporary handoff, define how control returns. A delayed action must still own the target and belong to the current interval. Recheck vacancy for a vacancy timer. For a hard maximum duration, occupancy alone need not prevent expiry. If old and new callbacks can look identical, cancel the previous task or compare a saved generation with the current one.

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
