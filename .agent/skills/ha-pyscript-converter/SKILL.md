---
name: ha-pyscript-converter
description: Migrate Home Assistant YAML or JSON automations into reviewed PyScript modules. Use for conversion, grouping, resolving device IDs, checking behavioral parity and planning cutover.
---

# Convert Home Assistant automations

## Inventory and draft

Set C to this skill's absolute directory and H to the companion tool if available. Run from the automation project root. Use a fresh private directory for each batch. Prefer the supplied source when available.

```sh
# From the skills checkout, before changing to the project directory
C="$PWD/.agent/skills/ha-pyscript-converter"
H="$C/../ha-pyscript/scripts/ha.py"
# From the target automation project
umask 077
mkdir -p tmp
D=$(mktemp -d tmp/conversion.XXXXXX)
# When reading the attached instance
rsync -rvc ha:/root/config/automations.yaml "$D/"
python3 "$H" lookup > "$D/uuid_lookup.csv"
python3 "$H" --attr id --attr restored find automation.
python3 "$C/scripts/analyze_automations.py" "$D/automations.yaml" --output-dir "$D/drafts"
```

Requires Python 3.10+ and PyYAML. Offline, supply a YAML list or JSON array, omit SSH and use available stubs or CSV. Add `--stubs modules/stubs/pyscript_generated.py` for a nonstandard layout. A legacy two-column entity_id,device_id CSV only resolves devices. The third column identifies registry entries. Use `--uuid-lookup PATH` for other filenames. Verify exact matches, especially multiple entities on one device. For live instructions see the companion [inspection guide](../ha-pyscript/references/live.md).

An empty include can coexist with restored unavailable entities or automations in packages. Inspect the configured includes and source inventory before deciding scope. Never infer active behavior from an old registry name. Treat source and drafts as private data. Never execute unreviewed drafts.

## Translate one group at a time

1. Record each source ID, alias, enabled status, trigger IDs, guards, ordered actions, mode and target module. Compare counts including disabled and unsupported entries. Clusters are suggestions. Keep related logic in the same file. Merge handlers only when guards, timing, concurrency and side effects agree.
2. Review the YAML beside the draft. Resolve every TODO, disabled block, template, blueprint, device trigger and indirect target. Check nested choose order and default, conditions inside sequences, action errors and waits. A draft that compiles can still miss semantics. Preserve unsupported behavior in the original until resolved.
3. Use [mapping examples](references/trigger-mapping.md) and [room patterns](references/patterns.md). Use the companion [worked decisions](../ha-pyscript/references/decisions.md) for cancellation, timers and ownership. Import only needed stubs. Put reviewed code in the target project's pyscript/ folder.

## Give each state one owner

Before merging handlers, list every writer to a shared helper, timer or actuator, including surviving YAML, dashboards, scenes and delayed actions. Record who decides the value, when control transfers and which pending work the transfer invalidates. Preserve the source priority rules. If they conflict or depend on timing, flag the ambiguity and test both orders before changing behavior. Keep the old and new controllers from running concurrently during cutover.

See [the ownership example](../ha-pyscript/references/decisions.md#one-owner-per-state). Include a same-value manual request and a late timeout in the parity tests.

## Parity checks

- Preserve both from and to, attribute changes, unavailable transitions and duration. YAML without from/to can include attribute-only changes. For numeric crossings use independent triggers with `state_hold_false=0` per entity. Test below → inside → still inside → outside → inside. Keep strict bounds.
- Use `state_hold` for a continuous predicate, `task.sleep` for a sequence delay. Starting a hold on reload with `state_check_now=True` changes behavior and needs a reason. Keep existing timers when external controls depend on them.
- Default single drops the new task with `kill_me=True`. Restart cancels the old run after guards pass. Parallel permits overlap. Preserve queue ordering and max limits explicitly or defer conversion.
- Preserve independent trigger IDs, ZHA endpoint and command filters, automation.trigger skip_condition behavior and any external callers. A helper is appropriate when all callers and reentry semantics are accounted for.
- Check each guard both ways, boundary times, interrupted holds, repeated triggers and manual overrides. Compare ordered service calls and targets against the original. Record unresolved cases.

## Check the generated scripts

With the companion installed, follow [the offline test workflow](../ha-pyscript/references/testing.md). From the automation project, refresh metadata with `python3 "$H" cache` and lint drafts without executing them using `python3 "$(dirname "$H")/lint_pyscript.py" "$D/drafts"`. Review TODOs and warnings, then scan the complete destination tree for cross-file pairings. When offline, reuse a matching private cache and report its age.

For reviewed code, adapt the JSON cases to each activation path and compare the trace with the YAML. Pair each automatic on with a bounded off, explicit handoff or restoration contract. Include one failing input, an interruption and a manual override. Record anything the simulator cannot reproduce.

## Cutover

For approved deployment, save the original and its enabled state. Plan the swap to avoid double firing, including auto-reload on file copy. Disable only mapped originals when authorized, account for running actions and verify the replacement. Follow [deployment and rollback](../ha-pyscript/references/live.md#deployment). Keep unrelated and unconverted YAML intact.
