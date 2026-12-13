"""Metadata-only snapshots shared by ha.py and lint_pyscript.py."""

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_CACHE = Path("tmp/ha-inventory.json")


def collect(host, api, ssh):
    registry = json.loads(
        ssh(
            host,
            """jq -c '[.data.entities[] | [.entity_id, (.disabled_by != null)]]' /root/config/.storage/core.entity_registry""",
        )
    )
    devices = json.loads(
        ssh(
            host,
            """jq -c '[.data.devices[] | [.id, [.identifiers[]? | select(.[0]=="zha") | .[1]]]]' /root/config/.storage/core.device_registry""",
        )
    )
    entities = {
        eid: {"status": "disabled" if disabled else "registry-only"}
        for eid, disabled in registry
    }
    states = api(host, "states")
    services = api(host, "services")
    if not states or not services or not registry:
        raise ValueError("Incomplete inventory, keeping previous cache")
    for row in states:
        eid = row["entity_id"]
        attrs = row["attributes"]
        status = (
            row["state"] if row["state"] in ("unknown", "unavailable") else "present"
        )
        if attrs.get("restored"):
            status = "restored"
        info = entities.setdefault(eid, {})
        if info.get("status") != "disabled":
            info["status"] = status
        info["attributes"] = sorted(attrs)
        if eid.startswith("input_number."):
            info.update({k: attrs[k] for k in ("min", "max", "step") if k in attrs})
        if eid.startswith("input_select.") and "options" in attrs:
            info["options"] = attrs["options"]
        if eid.startswith(("timer.", "light.")):
            info.update(
                {
                    k: attrs[k]
                    for k in (
                        "duration",
                        "restore",
                        "min_color_temp_kelvin",
                        "max_color_temp_kelvin",
                    )
                    if k in attrs
                }
            )
    fields = {
        group["domain"] + "." + name: sorted(schema.get("fields", {}))
        for group in services
        for name, schema in group["services"].items()
    }
    if not fields:
        raise ValueError("No services found")
    return {
        "version": 2,
        "host": host,
        "captured": datetime.now(timezone.utc).isoformat(),
        "entities": entities,
        "devices": dict(devices),
        "services": fields,
    }


def save(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        try:
            json.dump(data, f, sort_keys=True)
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
