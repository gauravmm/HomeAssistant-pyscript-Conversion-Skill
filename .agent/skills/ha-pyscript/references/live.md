# Live inspection and controls

Set H to this skill's absolute script path. From the skills repository root use the following.

```sh
H="$PWD/.agent/skills/ha-pyscript/scripts/ha.py"
python3 "$H" --help
python3 "$H" --attr app_id --attr current_activity find prismplus
python3 "$H" --attr current_activity get remote.prismplus_p4ka
python3 "$H" --attr current_activity history remote.prismplus_p4ka --hours 2
python3 "$H" service remote.turn_off
python3 "$H" --attr restored --attr id find automation.
```

Requires Python 3.10+, OpenSSH and an authenticated HA SSH add-on with curl, Supervisor access and jq for lookup. Override the SSH alias with `--host ALIAS` before the subcommand. Check `ssh -o BatchMode=yes ha 'command -v curl; command -v jq; test -n "$SUPERVISOR_TOKEN"'` if access fails. The token stays on HA. Keep exports private. Avoid dumping full attributes or logs into chat.

- Search matches friendly names and IDs. Read only selected attributes with repeated `--attr` before the subcommand. Missing means absent. Compare timestamps and observations while the device changes. State last_changed can predate the current attribute. Recorder history may be missing, exclude an entity or include only a starting sample. Never infer continuous activity from a single row.
- For a switch or button with no state change, listen for `zha_event` in Developer Tools → Events. Compare device_id, endpoint_id, command and args across presses. Use a confirmed trace or existing working filter. A device ID alone can match several buttons.
- For conversion, save `python3 "$H" lookup` into a private CSV. Only enabled registry entries are exported as entity_id, device_id, registry entry ID. A single device may expose several entities. Verify the chosen entity with get. Restored unavailable automation entries can survive removal from YAML.
- To refresh stale stubs when authorized, run `pyscript.generate_stubs` via Developer Tools → Actions if available. From the project root run `mkdir -p modules/stubs`, then `rsync -rvc ha:/root/config/pyscript/modules/stubs/ modules/stubs/` and `python3 "$(dirname "$H")/patch_stubs.py" modules/stubs/pyscript_generated.py`. Review changes before keeping them.

## Cache metadata

Use `python3 "$H" cache` from the automation project to refresh the private inventory. See [cached linting and scenario tests](testing.md) for offline use.

## Control

Preview is offline. Check the action schema, current target and attached automations first. Even changing a helper can actuate devices. Use a dedicated test helper if available. Direct state injection can trigger listeners without controlling hardware and is deliberately excluded.

```sh
python3 "$H" service input_number.set_value
python3 "$H" --attr min --attr max --attr step get input_number.test_level
python3 "$H" call input_number.set_value input_number.test_level --data '{"value":2}' --expect 1.0
```

For an authorized change only, append `--apply` to the preview command. Use the exact state string. The helper checks it immediately before sending one service request. Use `--expect-attrs` for additional attribute checks. The read and service request are separate operations. A competing change can still occur. Inspect a group target's members. Avoid a power action if an app change could invalidate the request. No automatic retries. Re-read after convergence, including downstream devices. For a temporary test restore the original value only if the test still owns it and doing so is appropriate. Check the resulting state again. A timeout may follow a successful call.

For example, this preview requires the TV to still be on and displaying the same foreground app.

```sh
python3 "$H" call remote.turn_off remote.prismplus_p4ka --expect on --expect-attrs '{"current_activity":"com.google.android.apps.tv.dreamx"}'
```

## Deployment

1. Review the target project's sync script. Preview the same source, destination and exclusions, e.g. `rsync -rvcn --exclude='__pycache__/' ./pyscript/ ha:/root/config/pyscript/`. Compare remote copies before overwriting. Preserve any remote-only changes. Avoid unrelated files and deletion flags.
2. For an approved deployment use the project's `bash sync.sh` if it matches the preview. Otherwise transfer only reviewed files and call `pyscript.reload` from Developer Tools → Actions. Check whether file watching already reloaded the code.
3. Compare local and remote sha256sum. Check fresh entries with `ssh ha 'ha core logs --lines 200' | grep -Ei 'pyscript|your_module.py'`. A load message confirms import. Observe a qualifying and a canceling transition before claiming behavior. A filter mismatch can be ordinary unrelated traffic.
4. On failure restore the saved file or withdraw only the newly introduced module from the watched directory, reload and verify. Restore original automation enablement after confirming the replacement is inactive. Report any unverified side effects or pending timers.
