"""Inspect HA through the SSH add-on. Control requires an explicit --apply."""

import argparse
import csv
import json
import re
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import inventory

ENTITY = re.compile(r"[a-z][a-z0-9_]*\.[a-z0-9_]+")
# Limit writes to one entity. No arbitrary services or additional targets.
FIELDS = {
    "light.turn_on": {"brightness_pct", "color_temp_kelvin", "transition"},
    "light.turn_off": {"transition"},
    "remote.turn_off": set(),
    "input_number.set_value": {"value"},
    "input_select.select_option": {"option"},
    "input_boolean.turn_on": set(),
    "input_boolean.turn_off": set(),
    "timer.start": {"duration"},
    "timer.cancel": set(),
    "automation.turn_off": {"stop_actions"},
    "automation.turn_on": set(),
}


def ssh(host, command):
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "--", host, command],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        text=True,
    ).stdout


def api(host, path, payload=None):
    # Keep the credential off both local and remote command lines.
    command = (
        'set -eu; printf "Authorization: Bearer %s\\n" "${SUPERVISOR_TOKEN:?}" | '
        'curl -fsS -H @- -H "Content-Type: application/json" '
    )
    if payload is not None:
        command += (
            "--data-binary " + shlex.quote(json.dumps(payload, allow_nan=False)) + " "
        )
    return json.loads(
        ssh(host, command + shlex.quote("http://supervisor/core/api/" + path))
    )


def entity(value):
    if not ENTITY.fullmatch(value) or value.endswith(".all"):
        raise ValueError("Expected one domain.entity_id")
    return value


def brief(row, attrs):
    result = {
        k: row[k]
        for k in ("entity_id", "state", "last_changed", "last_updated")
        if k in row
    }
    data = row.get("attributes", {})
    result["attributes"] = {k: data[k] for k in ["friendly_name", *attrs] if k in data}
    return result


def call(args):
    target = entity(args.target)
    service = args.service
    data = json.loads(args.data)
    expected_attrs = json.loads(args.expect_attrs)
    if not isinstance(expected_attrs, dict):
        raise TypeError("--expect-attrs needs a JSON object")
    if service not in FIELDS or service.split(".")[0] != target.split(".")[0]:
        raise ValueError("Unsupported action or target domain")
    if (
        not isinstance(data, dict)
        or data.keys() - FIELDS[service]
        or any(type(v) not in (str, int, float, bool) for v in data.values())
    ):
        raise ValueError(f"Only scalar fields allowed from {sorted(FIELDS[service])}")
    payload = {"entity_id": target, **data}
    plan = {
        "host": args.host,
        "service": service,
        "data": payload,
        "expected": args.expect,
        "expected_attributes": expected_attrs,
    }
    if not args.apply:
        return {"preview": plan}
    if args.expect is None:
        raise ValueError("--apply requires --expect CURRENT_STATE")
    path = "states/" + target
    before = api(args.host, path)
    if before["state"] != args.expect or before["state"] in ("unknown", "unavailable"):
        raise ValueError("State unavailable or changed. Inspect again before acting.")
    attrs = before.get("attributes", {})
    if any(k not in attrs or attrs[k] != v for k, v in expected_attrs.items()):
        raise ValueError("Attribute changed or missing. Inspect again before acting.")
    api(args.host, "services/" + service.replace(".", "/"), payload)
    return {"sent": plan, "after": brief(api(args.host, path), args.attr)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="ha", help="SSH alias")
    p.add_argument(
        "--attr",
        action="append",
        default=[],
        help="additional attribute to show (repeatable)",
    )
    sub = p.add_subparsers(dest="op", required=True)
    cache = sub.add_parser("cache", help="Refresh private metadata for offline linting")
    cache.add_argument("--cache", type=Path, default=inventory.DEFAULT_CACHE)
    sub.add_parser("find").add_argument("text")
    sub.add_parser("get").add_argument("target")
    sub.add_parser("service").add_argument("service")
    history = sub.add_parser("history")
    history.add_argument("target")
    history.add_argument("--hours", type=int, default=1, choices=range(1, 25))
    sub.add_parser("lookup", help="CSV of entity_id, device_id, entity registry ID")
    write = sub.add_parser("call", allow_abbrev=False)
    write.add_argument("service", choices=sorted(FIELDS))
    write.add_argument("target")
    write.add_argument("--data", default="{}")
    write.add_argument("--expect")
    write.add_argument(
        "--expect-attrs",
        default="{}",
        help="JSON object of required current attribute values",
    )
    write.add_argument("--apply", action="store_true")
    a = p.parse_args()
    if a.op == "cache":
        snapshot = inventory.collect(a.host, api, ssh)
        inventory.save(a.cache, snapshot)
        print(
            f"{a.cache}: {len(snapshot['entities'])} entities, {len(snapshot['devices'])} devices, {len(snapshot['services'])} services"
        )
        return
    if a.op == "lookup":
        rows = json.loads(
            ssh(
                a.host,
                """jq -c '[.data.entities[] | select(.disabled_by == null) | [.entity_id,.device_id,.id]]' /root/config/.storage/core.entity_registry""",
            )
        )
        csv.writer(sys.stdout).writerows(rows)
        return
    if a.op == "find":
        result = [
            brief(r, a.attr)
            for r in api(a.host, "states")
            if a.text.casefold()
            in (
                r["entity_id"] + " " + str(r["attributes"].get("friendly_name", ""))
            ).casefold()
        ]
    elif a.op == "get":
        result = brief(api(a.host, "states/" + entity(a.target)), a.attr)
    elif a.op == "service":
        domain, name = entity(a.service).split(".")
        result = next(
            (
                r["services"][name]
                for r in api(a.host, "services")
                if r["domain"] == domain and name in r["services"]
            ),
            None,
        )
        if result is None:
            raise ValueError("No matching service")
    elif a.op == "history":
        start = (datetime.now(timezone.utc) - timedelta(hours=a.hours)).isoformat(
            timespec="seconds"
        )
        rows = api(
            a.host,
            "history/period/"
            + start
            + "?"
            + urlencode({"filter_entity_id": entity(a.target)}),
        )
        result = [brief(r, a.attr) for group in rows for r in group]
    else:
        result = call(a)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(
            f"SSH or HA request failed ({exc.returncode}). Check alias, add-on, API and target. For writes re-read before retrying."
        )
    except (ValueError, TypeError, OSError) as exc:
        sys.exit(str(exc))
