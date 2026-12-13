# Check generated PyScript

Set P to the absolute path of the ha-pyscript skill. Run from the **automation project** so the inventory stays with that installation.

```sh
# From the skills checkout
P="$PWD/.agent/skills/ha-pyscript"
# Change to the automation project, then pull once
python3 "$P/scripts/ha.py" cache
# Repeat offline as code changes
python3 "$P/scripts/lint_pyscript.py" pyscript/
python3 "$P/scripts/lint_pyscript.py" --strict pyscript/tv.py
```

For a different installation use `ha.py --host second-ha cache --cache tmp/second.json` and `lint_pyscript.py --cache tmp/second.json pyscript/`. Verify the alias and capture time in the summary. See [connection setup](live.md). Use a private, Git-ignored path outside the watched script tree. The default is `tmp/ha-inventory.json`. The inventory includes device IDs, ZHA addresses, entity names, availability categories, attribute names, service fields, helper options and limits, timer defaults and light ranges. It excludes tokens, raw state values, personal media and history. Treat even metadata as private.

The pull reads the registries, states and services separately. They can change between reads. The file is replaced atomically after a successful pull. A failed refresh leaves the old file intact. Refresh after renames or integration changes. Older than 24 hours by default (`--max-age HOURS`), the inventory is marked stale and missing IDs, services and helper bounds become warnings. A clean result with stale data needs a fresh check.

## Interpret the report

The linter parses Python and embedded trigger expressions without running the source. It resolves simple module constants, f-strings, method calls, entity lists, state access, filtered timer events and literal ZHA device references. Lint the entire project for cross-file relationships. Linting just one file can miss an external cleanup path.

| Codes | Review |
|---|---|
| 001–004 | Python or expression syntax, duplicate handler, state trigger keyword, unresolved TODO |
| 101–106 | Malformed or absent entity, disabled, restored or unavailable state, unobserved attribute, dynamic reference, device lookup |
| 201–209 | Service existence, advertised fields, target domain and scope, select options, number range and step, brightness and kelvin |
| 301–305 | Write to watched entity, timer defaults, unfiltered completion, numeric cast without a recognized guard, sleep lost on reload |
| 306–310 | Missing off or timer completion, identical ZHA filters, restart before guard, string truthiness |

Exit 0 means no errors, 1 means findings at the chosen threshold, 2 means the check could not run. Warnings fail only with `--strict`. Triage them individually. Missing attributes can be transient. A dynamic ID needs an explicit test over its possible values. A field list can omit integration-specific fields. Verify ZHA commands and endpoint IDs against events. Resolve deployment-critical TODOs even if syntax passes. Static pairing across scanned files cannot establish reachability, exclusivity, device capabilities or guaranteed cleanup.

## Write a behavioral contract

For each activation path identify what owns the actuator and what ends that ownership. For a timed activation specify a maximum duration. For persistent manual lighting test the explicit off command. For a borrowed device test restoration of its prior state. Add negative assertions so an automation that never ran cannot look correct.

| Principle | Exercise and assert |
|---|---|
| Bounded activation | Run every on path, including toggle, helper changes, startup and schedule. Check just before and at the deadline. Use off_within and check the final state. |
| No stale work | Close, reopen, retrigger or restart a timer before expiry. The old deadline must have no effect. Same-value helper writes must not retrigger. |
| One owner per state | Run the same request with immediate and queued dispatch. Assert the flag, timer, requested level and output agree. Repeat the same level manually, inject an old expiry and verify the next valid expiry still works after a new claim. |
| Manual control wins | Change level, turn off or clear ownership during an active countdown. Inject a late finish event and check the exact calls. |
| Continuous conditions | Interrupt a hold one second early. Re-enter and require a full interval. Try unavailable, missing attributes, and unrelated updates. |
| Correct scope | Send adjacent button presses, wrong endpoints and unrelated timer IDs. Expect zero calls. Verify the exact ordered targets and arguments on a match. |
| Safe guards | Exercise off, unknown, unavailable, missing and malformed sensor values. Test both sides of thresholds and every helper step, including min and max. |
| Overlap and recovery | Test rapid repeats, both helper delivery orders, reload during sleep or hold, and ownership after timer restart. Check for duplicate actions, stale writes and loops. |
| Migration parity | Compare guard results, timing and ordered service calls against the source for each branch, including disabled branches and external callers. |

## Run offline scenarios

**Only run trusted, reviewed Python.** The runner executes the module and its expressions with Python privileges. It substitutes fake HA objects and has no HA client. It is not a security sandbox. Review imports and top-level effects first. Use static lint alone on untrusted drafts.

```sh
python3 "$P/scripts/scenarios.py" pyscript/storeroom.py "$P/assets/storeroom.json"
python3 "$P/scripts/scenarios.py" pyscript/tv.py "$P/assets/tv.json"
python3 "$P/scripts/scenarios.py" pyscript/water_heater.py "$P/assets/water_heater.json"
```

Adapt a JSON array of cases to the project and keep it with its tests. Each run begins with a fresh world. Each step has one operation. Times are in virtual seconds.

```json
[
  {
    "name": "Timed hallway light",
    "initial": {"light.hall": "off", "binary_sensor.door": "off"},
    "steps": [
      {"set": {"binary_sensor.door": "on"}},
      {"advance": 29},
      {"expect": {"light.hall": "on"}},
      {"advance": 1},
      {"expect": {"light.hall": "off"}},
      {"calls": ["light.hall.turn_on", "light.hall.turn_off"]}
    ],
    "off_within": {"light.hall": 30}
  }
]
```

- `initial` and `set` accept state strings or objects like `{"state":"idle","attributes":{"duration":"00:10:00"}}`. Supply timer defaults explicitly. A new attributes object replaces the old attributes. A state string preserves them.
- `{"event":{"type":"zha_event","data":{"command":"toggle","device_id":"example"}}}` sends an event. Use `{"call":"handler_name"}` to invoke a time handler directly. `{"reload":true}` drops sleeping jobs and pending holds, registers handlers again and retains external timers.
- `calls` checks all actions since start. `trace` compares full lists like `[[0,"light.hall","turn_on",{"brightness_pct":5}]]`. Use an empty list for a no-action check. `expect` compares current states.
- `off_within` requires at least one activation and a matching off service on the same entity within the limit. Toggle counts according to its direction. Repeated on calls cannot extend the original deadline. Advance the clock through the deadline. External manual state changes do not count as an automation issuing an off command.
- Both immediate and queued delivery of state handlers must pass. The runner models a subset of decorators, local helper calls, sleeps, unique tasks, holds, timer expiry and cancellation. It does not reproduce HA scheduling, integration latency, time or sun schedules, physical effects, complete attribute updates, cross-module execution or a full HA restart. Unsupported behavior needs targeted mocks or a controlled integration test.

## Diagnostic probes

The following probes intentionally test proposed policies against existing scripts. A failure is a reason to investigate the policy and trace before changing production. Keep them separate from the passing regression suite.

```sh
python3 "$P/scripts/scenarios.py" pyscript/mb_bathroom.py "$P/assets/mb_bathroom.diagnostic.json"
python3 "$P/scripts/scenarios.py" pyscript/kitchen.py "$P/assets/kitchen.diagnostic.json"
```

The bathroom probe requires renewed motion to prevent a previous vacancy timeout from turning off the lamp. The kitchen probe requires a motion-owned light to shut down after vacancy even when helper updates run after the initiating handler. Check flag ownership in both orders. Confirm the intended behavior with real traces before proposing a fix.
