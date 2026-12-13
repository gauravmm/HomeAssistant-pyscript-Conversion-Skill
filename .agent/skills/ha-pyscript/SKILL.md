---
name: ha-pyscript
description: Write, debug and test Home Assistant PyScript automations, inspect live HA entities, history and services, lint generated PyScript, test timed behavior, or sync scripts and stubs. For YAML migration use ha-pyscript-converter.
---

# Home Assistant PyScript

Work in the target automation project. Resolve scripts and references relative to this skill's directory, even when it lives in another checkout.

## Identify the signal

1. Look for an existing owner in `pyscript/`, including helper entities, timers and competing writers. Group by room or system. Read nearby scripts before adding a file.
2. Use [live inspection and controls](references/live.md) to find candidates, compare actual states and attributes across transitions, check service fields and preview a change. With no HA connection use supplied traces and stubs, and identify what still needs live verification.
3. Write down the activating transition, disqualifying states, timing, restart behavior and action target. Distinguish an entity's state from a changing attribute. Android TV can report power on while the foreground app changes. A cast player can be off at the same time.

## Give each state one owner

For every shared helper, timer or actuator, identify which automation decides its value. Route competing requests through that policy. Several handlers can implement the same policy when the handoff is explicit. Keep the physical light dispatcher focused on applying the requested level. A level of 1 alone cannot tell it whether a person or motion requested the light.

On manual takeover, release automatic control and cancel pending work even if the value stays the same. On expiry, recheck ownership and the current conditions. See [the kitchen ownership example](references/decisions.md#one-owner-per-state) and test both event orders.

## Choose the behavior

- For continuous truth use `state_hold` in seconds. Put every cancellation condition in the expression. Add `state_check_now=True` only when an already true expression should start counting at load. A reload starts a fresh interval. Use `state_hold_false=0` for entry into a range.
- For a delayed sequence use `task.sleep`. To cancel a pending shutoff from another handler in the same file, share a unique task name. For an externally visible or adjustable countdown keep the HA timer and filter its finish event.
- For overlapping triggers, `task.unique("name", kill_me=True)` drops the newcomer. Without kill_me the newcomer cancels the previous task. Check qualifying conditions before canceling a valid run. Unrestricted calls overlap. FIFO order requires explicit serialization.
- See [worked examples](references/decisions.md) for TV, vacancy, door and manual overrides, [patterns](references/patterns.md) for buttons and level dispatch and [syntax](references/trigger-mapping.md) for decorator and service forms.

## Implement and verify

Use explicit imports from `stubs.pyscript_builtins` and `stubs.pyscript_generated` where the project supports them. Check method names against `modules/stubs/pyscript_generated.py`. Use domain service calls for multiple targets. Stubs describe names and signatures, not live values. Treat state strings like `unknown` and `unavailable` separately from off or zero. Guard numeric conversions. Pass `**kwargs` to handlers for trigger metadata.

Use [cached lint and scenario tests](references/testing.md) before deployment. Run `python3 "$P/scripts/ha.py" cache` once from the automation project with P set to this skill’s absolute directory. Run `python3 "$P/scripts/lint_pyscript.py" pyscript/` offline and check dynamic IDs manually. For each on path specify its off, handoff or restoration rule. Test every timed activation against its deadline using the scenario runner on reviewed code only.

Test positive, negative, unavailable and interrupted cases. Simulate rapid retriggers and reload during a hold. Check the actual decorator arguments and service target with mocks. Python compilation alone cannot check trigger strings or scheduling. Follow [deployment and rollback](references/live.md#deployment) only when requested. Report what was observed separately from what was simulated.
