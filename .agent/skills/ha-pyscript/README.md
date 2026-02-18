# HomeAssistant PyScript

Working with HA pyscript automation files. Pyscript files live in `pyscript/` and are
deployed to the HA instance.

## Stubs Setup

Stubs in `modules/stubs/` enable IDE autocomplete and method syntax (`light.kitchen.turn_on()`).
After syncing fresh stubs from HA, apply patches to fix known defects in the generated file:

```sh
# 1. Regenerate in HA: Developer Tools → Actions → pyscript.generate_stubs
rsync -rv ha:config/pyscript/modules/stubs/ modules/stubs
uv run python .claude/skills/ha-pyscript/scripts/patch_stubs.py modules/stubs/pyscript_generated.py
```

## Deploying

```sh
rsync -rv ./pyscript/ "ha:/root/config/pyscript"
```

Reload in HA after adding new files: Developer Tools → Actions → `pyscript.reload`

## Debugging

If a trigger isn't firing, check HA logs. This error:

```
[custom_components.pyscript.trigger] trigger file.module.func got event trigger, but not active
[custom_components.pyscript.trigger] trigger file.module.func waiting for state change or event
```

means the event trigger expression has an error or the event type doesn't match. Check ZHA
event data via Developer Tools → Events → listen to `zha_event`.

## Jupyter

To use the pyscript Jupyter kernel, edit the kernel config after `uv sync`:

```sh
code .venv/share/jupyter/kernels/pyscript/pyscript.conf
```

Set `hass_token` to a Long Lived Access Token from
[HA profile security](http://homeassistant.local:8123/profile/security).
