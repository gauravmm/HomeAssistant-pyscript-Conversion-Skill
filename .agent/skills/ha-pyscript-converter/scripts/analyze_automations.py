#!/usr/bin/env python3
"""
Analyze HA YAML automations and produce a grouping + pyscript skeleton.

Usage:
    python3 analyze_automations.py <automations.yaml> [--output-dir <dir>]
                                   [--stubs <pyscript_generated.py>]
                                   [--uuid-lookup <uuid_lookup.csv>]

Outputs:
    - Console: summary of groups and conversion notes
    - (optional) --output-dir: one .py skeleton file per group

The script clusters automations by shared trigger entities and shared
target entities, then prints suggested file groupings and skeleton code.
The agent should review the groups, merge where appropriate, and fill in
the actual conversion logic.

When --stubs is provided (or modules/stubs/pyscript_generated.py exists),
the generated code uses:
  - method syntax (light.kitchen_front.turn_on()) instead of service syntax
  - entity candidates for UUID device_id / entity_id placeholders

When --uuid-lookup is provided (or originals/uuid_lookup.csv exists),
device/entity UUIDs are resolved to human-readable entity_ids. The CSV
is generated from HA Developer Tools → Template using:
  {% for entity in states %}
  {{ entity.entity_id }}, {{ device_id(entity.entity_id) }}
  {%- endfor %}
"""

import argparse
import keyword
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML required. Run: pip install pyyaml")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Stub loader - parses pyscript_generated.py to get entity registry
# ---------------------------------------------------------------------------

UUID_RE = re.compile(r"^[0-9a-f]{32}$", re.IGNORECASE)


def is_uuid(s: str) -> bool:
    return bool(s) and bool(UUID_RE.match(str(s).replace("-", "")))


def load_stubs(stubs_path: Path) -> dict[str, list[str]]:
    """
    Parse pyscript_generated.py and return {domain: [entity_name, ...]} dict.
    Only collects simple attribute annotations of the form `name: _SomeState`.
    """
    entities: dict[str, list[str]] = defaultdict(list)
    if not stubs_path.exists():
        return entities

    current_class = None
    # Matches entity attributes like:  kitchen_front: _light_state
    # (4-space indent, lowercase name, annotation ending in "_state")
    state_attr_re = re.compile(r"^\s{4}([a-z][a-z0-9_]+)\s*:\s*_\w+_state\b")
    # Matches public domain classes like:  class light:  (not _private_state classes)
    class_re = re.compile(r"^class ([a-z][a-z0-9_]+)\s*[:(]")

    for line in stubs_path.read_text().splitlines():
        m = class_re.match(line)
        if m:
            current_class = m.group(1)
            continue
        if current_class:
            m = state_attr_re.match(line)
            if m:
                entities[current_class].append(m.group(1))

    return dict(entities)


def load_uuid_lookup(csv_path: Path) -> dict[str, list[str]]:
    """
    Parse uuid_lookup.csv (entity_id, device_id rows from HA template).
    Returns {device_uuid: [entity_id, ...]} for resolving device/entity UUIDs.
    UUIDs are stored as 32-char lowercase hex (no dashes).
    """
    device_map: dict[str, list[str]] = defaultdict(list)
    if not csv_path.exists():
        return {}
    for line in csv_path.read_text().splitlines():
        eid, *ids = line.split(",")
        if "." not in eid:
            continue
        # Device ID (possibly many entities), optional exact registry entry ID.
        for raw in ids[:2]:
            key = raw.strip().replace("-", "").lower()
            if is_uuid(key) and eid.strip() not in device_map[key]:
                device_map[key].append(eid.strip())
    return dict(device_map)


def _resolve_entity_id(
    eid: str,
    uuid_lookup: dict,
    domain: str | None = None,
    stubs: dict | None = None,
) -> tuple[str, list[str]]:
    """
    Try to resolve a UUID entity/device id to one or more human-readable entity_ids.
    Returns (resolved_eid, candidates):
      - If eid is not a UUID: (eid, [])
      - If UUID → exactly one match: (entity_id, [entity_id])
      - If UUID → multiple matches: (eid, [e1, e2, ...])
      - If UUID → not found in lookup: (eid, stubs_fallback_list)
    """
    if not is_uuid(eid):
        return eid, []

    uuid_clean = str(eid).replace("-", "").lower()
    matches = list(uuid_lookup.get(uuid_clean, []))

    # Prefer domain-filtered matches when domain is known
    if domain and matches:
        domain_matches = [e for e in matches if e.startswith(domain + ".")]
        matches = domain_matches

    if len(matches) == 1:
        return matches[0], matches  # Auto-resolved to a single entity
    if matches:
        return eid, matches  # Ambiguous - caller shows candidates

    # Not in UUID lookup: fall back to generic stubs candidates for the domain
    if domain and stubs:
        fallback = [f"{domain}.{n}" for n in stubs.get(domain, [])[:10]]
        return eid, fallback

    return eid, []


def _uuid_todo(raw_eid: str, resolved_eid: str, candidates: list[str]) -> str:
    """Build a trailing # TODO comment when a UUID couldn't be fully resolved."""
    if not is_uuid(raw_eid) or resolved_eid != raw_eid:
        return ""  # Not a UUID, or fully resolved - no comment needed
    if candidates:
        sample = candidates[:5]
        more = f" (+{len(candidates) - 5} more)" if len(candidates) > 5 else ""
        hint = ", ".join(sample) + more
        return f"  # TODO: resolve UUID {raw_eid[:8]}... → try: {hint}"
    return f"  # TODO: resolve UUID {raw_eid!r}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def slugify(text: str) -> str:
    """Convert a string to a snake_case Python identifier."""
    text = str(text).lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    # Ensure it doesn't start with a digit
    if keyword.iskeyword(text) or (text and text[0].isdigit()):
        text = "fn_" + text
    return text or "unnamed"


def delay_to_seconds(delay):
    if isinstance(delay, dict):
        scale = {"hours": 3600, "minutes": 60, "seconds": 1, "milliseconds": 0.001}
        seconds = sum(float(v) * scale[k] for k, v in delay.items())
    elif isinstance(delay, str) and ":" in delay:
        parts = delay.split(":")
        if len(parts) not in (2, 3):
            raise ValueError("unsupported duration")
        seconds = sum(float(v) * scale for v, scale in zip(parts, (3600, 60, 1)))
    else:
        seconds = float(delay)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("invalid duration")
    return seconds


class AutomationLoader(yaml.SafeLoader):
    """Keep HA state words like on/off and timestamps like 20:30:00 as strings."""


AutomationLoader.yaml_implicit_resolvers = {
    k: [
        item
        for item in items
        if item[0]
        not in (
            "tag:yaml.org,2002:bool",
            "tag:yaml.org,2002:int",
            "tag:yaml.org,2002:timestamp",
        )
    ]
    for k, items in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
AutomationLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile("^(true|false)$", re.IGNORECASE), list("tTfF")
)
AutomationLoader.add_implicit_resolver(
    "tag:yaml.org,2002:int", re.compile(r"^[-+]?(0|[1-9][0-9]*)$"), list("+-0123456789")
)


def extract_entity_ids(obj, result=None):
    """Recursively extract all entity_id strings from a YAML structure."""
    if result is None:
        result = set()
    if isinstance(obj, str):
        # Match patterns like domain.entity_name (not UUIDs)
        if re.match(r"^[a-z_]+\.[a-z0-9_]+$", obj) and len(obj) < 80:
            result.add(obj)
    elif isinstance(obj, list):
        for item in obj:
            extract_entity_ids(item, result)
    elif isinstance(obj, dict):
        for key, v in obj.items():
            if key not in ("action", "service", "alias", "description"):
                extract_entity_ids(v, result)
    return result


def extract_trigger_entities(automation: dict) -> set:
    """Extract entity_ids mentioned in triggers."""
    return extract_entity_ids(
        automation.get("triggers", automation.get("trigger", [])) or []
    )


def extract_target_entities(automation: dict) -> set:
    """Extract entity_ids mentioned in actions and conditions."""
    return extract_entity_ids(
        automation.get("actions", automation.get("action", [])) or []
    ) | extract_entity_ids(
        automation.get("conditions", automation.get("condition", [])) or []
    )


# ---------------------------------------------------------------------------
# Cluster automations into groups
# ---------------------------------------------------------------------------


def cluster_automations(automations: list) -> list[list[dict]]:
    """
    Group automations that share trigger or target entities using
    union-find clustering. Returns a list of groups (each is a list of
    automation dicts).
    """
    n = len(automations)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # Build entity → automation index maps
    trigger_map: dict[str, list[int]] = defaultdict(list)
    target_map: dict[str, list[int]] = defaultdict(list)

    for i, auto in enumerate(automations):
        for eid in extract_trigger_entities(auto):
            trigger_map[eid].append(i)
        for eid in extract_target_entities(auto):
            target_map[eid].append(i)

    # Union automations that share trigger entities
    for eid, indices in trigger_map.items():
        for j in range(1, len(indices)):
            union(indices[0], indices[j])

    # Union automations that share target entities (lighter connection)
    for eid, indices in target_map.items():
        for index in indices[1:]:
            union(indices[0], index)

    # Collect groups
    groups: dict[int, list[dict]] = defaultdict(list)
    for i, auto in enumerate(automations):
        groups[find(i)].append(auto)

    return list(groups.values())


def suggest_filename(group: list[dict]) -> str:
    """Suggest a snake_case filename for a group based on its aliases."""
    aliases = [a.get("alias", "") for a in group]
    # Find common prefix words
    word_counts: dict[str, int] = defaultdict(int)
    for alias in aliases:
        words = re.findall(r"[A-Za-z]+", str(alias))
        for w in words:
            word_counts[w.lower()] += 1
    # Take words that appear in most automations
    threshold = max(1, len(group) // 2)
    common = [
        w for w, c in sorted(word_counts.items(), key=lambda x: -x[1]) if c >= threshold
    ]
    if common:
        name = "_".join(common[:3])
    else:
        name = slugify(aliases[0]) if aliases else "group"
    return name + ".py"


# ---------------------------------------------------------------------------
# Code generation
# ---------------------------------------------------------------------------


def render_trigger(
    trig: dict,
    indent: str = "",
    stubs: dict | None = None,
    uuid_lookup: dict | None = None,
) -> str:
    """Generate a @decorator line for a single trigger dict."""
    stubs = stubs or {}
    uuid_lookup = uuid_lookup or {}
    ttype = trig.get("trigger", trig.get("platform", ""))
    lines = []

    if any(
        k in trig for k in ("not_from", "not_to", "value_template", "id", "variables")
    ):
        raise ValueError("manual trigger filter or ID")
    if "for" in trig and ttype not in ("state", "numeric_state"):
        raise ValueError("manual trigger duration")
    if ttype in ("state", "numeric_state"):
        entities = trig["entity_id"]
        hold = ""
        if "for" in trig:
            hold = f", state_hold={delay_to_seconds(trig['for']):g}"
        if ttype == "numeric_state":
            hold += ", state_hold_false=0"
        for raw in [entities] if isinstance(entities, str) else entities:
            eid, candidates = _resolve_entity_id(raw, uuid_lookup)
            todo = _uuid_todo(raw, eid, candidates)
            if "attribute" in trig:
                eid += "." + trig["attribute"]
            parts = []
            if ttype == "numeric_state":
                parts.append(f"{eid} not in (None, 'unknown', 'unavailable', '')")
                for key, op in (("above", ">"), ("below", "<")):
                    if key in trig:
                        parts.append(f"float({eid}) {op} {float(trig[key])!r}")
            else:
                for key, name in (("from", eid + ".old"), ("to", eid)):
                    val = trig.get(key)
                    if val is not None:
                        op = "in" if isinstance(val, list) else "=="
                        if "attribute" not in trig:
                            val = (
                                [str(v) for v in val]
                                if isinstance(val, list)
                                else str(val)
                            )
                        parts.append(f"{name} {op} {val!r}")
                if (
                    not parts
                    and "to" not in trig
                    and "from" not in trig
                    and "attribute" not in trig
                ):
                    todo += "  # TODO: check attribute-only changes"
                if not parts and hold:
                    todo += "  # TODO: implement duration for any change"
                if "from" in trig and "attribute" in trig:
                    todo += "  # TODO: verify previous attribute"
            expr = " and ".join(parts) or eid
            lines.append(f"{indent}@state_trigger({expr!r}{hold}){todo}")

    elif ttype == "time":
        at = trig.get("at", "00:00:00")
        lines.append(f'{indent}@time_trigger("once({at})")')

    elif ttype == "time_pattern":
        h = trig.get("hours", "*")
        m = trig.get("minutes", "*")
        s = trig.get("seconds", "0")
        if str(s) != "0" or any(str(x).startswith("/") for x in (h, m)):
            raise ValueError("verify time pattern cadence")
        if "hours" in trig and "minutes" not in trig:
            m = 0
        lines.append(f'{indent}@time_trigger("cron({m} {h} * * *)")')

    elif ttype == "sun":
        event = trig.get("event", "sunset")
        offset = trig.get("offset", 0)
        if offset:
            lines.append(
                f'{indent}@time_trigger("once({event} + {offset})")  # TODO: verify offset format'
            )
        else:
            lines.append(f'{indent}@time_trigger("once({event})")')

    elif ttype == "event":
        event_type = trig.get("event_type", "")
        event_data = trig.get("event_data", {}) or {}
        filters = " and ".join(f"{k} == {v!r}" for k, v in event_data.items())
        args = f", {filters!r}" if filters else ""
        lines.append(f"{indent}@event_trigger({event_type!r}{args})")

    elif ttype == "device":
        domain = trig.get("domain", "")
        dev_type = trig.get("type", "")
        subtype = trig.get("subtype", "")
        device_id = trig.get("device_id", "")
        entity_id = trig.get("entity_id", "")

        if domain == "zha":
            # Resolve device_id to entity candidates for the comment
            _, device_candidates = _resolve_entity_id(device_id, uuid_lookup)
            if device_candidates:
                n_extra = len(device_candidates) - 3
                device_hint = "; device entities: " + ", ".join(device_candidates[:3])
                if n_extra > 0:
                    device_hint += f" (+{n_extra} more)"
            else:
                device_hint = ""
            lines.append(
                f'{indent}@event_trigger("zha_event", "device_id == \'{device_id}\'")'
                f"  # TODO: narrow command; type={dev_type!r} subtype={subtype!r}{device_hint}"
            )
        elif domain == "binary_sensor":
            resolved, candidates = _resolve_entity_id(
                entity_id, uuid_lookup, domain="binary_sensor"
            )
            eid = resolved
            todo = _uuid_todo(entity_id, eid, candidates)
            if dev_type in ("no_motion", "turned_off"):
                lines.append(f"{indent}@state_trigger(\"{eid} == 'off'\"){todo}")
            elif dev_type in ("motion", "turned_on"):
                lines.append(f"{indent}@state_trigger(\"{eid} == 'on'\"){todo}")
            else:
                lines.append(
                    f'{indent}@state_trigger("{eid}")  # TODO: check type={dev_type!r}{todo}'
                )
        elif domain == "light":
            resolved, candidates = _resolve_entity_id(
                entity_id, uuid_lookup, domain="light"
            )
            eid = resolved
            todo = _uuid_todo(entity_id, eid, candidates)
            if dev_type == "turned_on":
                lines.append(
                    f"{indent}@state_trigger(\"{eid} == 'on'\", state_hold_false=0){todo}"
                )
            elif dev_type == "turned_off":
                lines.append(
                    f"{indent}@state_trigger(\"{eid} == 'off'\", state_hold_false=0){todo}"
                )
            else:
                lines.append(
                    f'{indent}@state_trigger("{eid}")  # TODO: check type={dev_type!r}{todo}'
                )
        else:
            lines.append(
                f"{indent}# TODO: device trigger domain={domain!r} type={dev_type!r} "
                f"device={device_id!r}"
            )

    else:
        lines.append(f"{indent}# TODO: unknown trigger type={ttype!r}: {trig!r}")

    return "\n".join(lines)


def condition_expr(
    cond: dict, stubs: dict | None = None, uuid_lookup: dict | None = None
) -> str:
    """Return a positive boolean Python expression for a YAML condition (no indent, no early return)."""
    stubs = stubs or {}
    uuid_lookup = uuid_lookup or {}
    ctype = cond.get("condition", "")

    if cond.get("enabled", True) is not True:
        raise ValueError("nested disabled condition")
    if (
        "value_template" in cond
        or "for" in cond
        or "attribute" in cond
        or isinstance(cond.get("entity_id"), list)
    ):
        raise ValueError("manual condition")
    if ctype == "state":
        raw_eid = cond.get("entity_id", "")
        resolved, _candidates = _resolve_entity_id(raw_eid, uuid_lookup)
        eid = resolved
        if is_uuid(eid):
            raise ValueError(f"unresolved state condition {eid}")
        state = cond["state"]
        if isinstance(state, list):
            return f"{eid} in {[str(s) for s in state]!r}"
        return f"{eid} == {str(state)!r}"

    elif ctype == "numeric_state":
        raw_eid = cond.get("entity_id", "")
        resolved, _candidates = _resolve_entity_id(raw_eid, uuid_lookup)
        eid = resolved
        above = cond.get("above")
        below = cond.get("below")
        if is_uuid(eid):
            raise ValueError(f"unresolved numeric condition {eid}")
        parts = [f"{eid} not in (None, 'unknown', 'unavailable', '')"]
        if above is not None:
            parts.append(f"float({eid}) > {float(above)!r}")
        if below is not None:
            parts.append(f"float({eid}) < {float(below)!r}")
        return " and ".join(parts) if parts else "True"

    elif ctype == "device":
        dev_type = cond.get("type", "")
        raw_eid = cond.get("entity_id", "")
        resolved, _candidates = _resolve_entity_id(raw_eid, uuid_lookup)
        eid = resolved
        if is_uuid(eid):
            raise ValueError(f"unresolved device condition {eid}")
        if dev_type == "is_on":
            return f"{eid} == 'on'"
        elif dev_type == "is_off":
            return f"{eid} == 'off'"
        raise ValueError(f"device condition {dev_type}")

    elif ctype == "template":
        raise ValueError("template condition")

    elif ctype == "or":
        parts = [
            f"({condition_expr(c, stubs, uuid_lookup)})"
            for c in cond.get("conditions", [])
        ]
        return " or ".join(parts) if parts else "True"

    elif ctype == "and":
        parts = [
            f"({condition_expr(c, stubs, uuid_lookup)})"
            for c in cond.get("conditions", [])
        ]
        return " and ".join(parts) if parts else "True"

    elif ctype == "not":
        parts = [
            f"({condition_expr(c, stubs, uuid_lookup)})"
            for c in cond.get("conditions", [])
        ]
        inner = " or ".join(parts) if parts else "True"
        return f"not ({inner})"

    else:
        raise ValueError(f"condition {ctype}")


def render_condition(
    cond: dict,
    indent: str = "    ",
    stubs: dict | None = None,
    uuid_lookup: dict | None = None,
) -> str:
    """Generate a Python early-return guard from a YAML condition dict."""
    stubs = stubs or {}
    uuid_lookup = uuid_lookup or {}
    expr = condition_expr(cond, stubs, uuid_lookup)
    line = f"{indent}if not ({expr}): return"
    # Append TODO if the condition entity_id is an unresolved UUID
    raw_eid = cond.get("entity_id", "")
    if is_uuid(raw_eid):
        resolved, candidates = _resolve_entity_id(raw_eid, uuid_lookup)
        line += _uuid_todo(raw_eid, resolved, candidates)
    return line


def data_args(data: dict) -> list[str]:
    """Format a YAML data dict as keyword argument strings."""
    return [f"{k}={v!r}" for k, v in (data or {}).items()]


def render_action(
    action: dict,
    indent: str = "    ",
    stubs: dict | None = None,
    uuid_lookup: dict | None = None,
) -> str:
    """Generate Python action code from a YAML action dict."""
    stubs = stubs or {}
    uuid_lookup = uuid_lookup or {}
    lines = []

    if action.get("enabled", True) is False:
        return f"{indent}pass  # DISABLED action: {action!r}"

    if any(
        key in action
        for key in ("continue_on_error", "response_variable", "data_template")
    ):
        raise ValueError("manual action options")
    # delay
    if "delay" in action:
        secs = delay_to_seconds(action["delay"])
        if secs > 0:
            lines.append(f"{indent}task.sleep({secs})")
        return "\n".join(lines)

    # choose (conditional branch)
    if "choose" in action:
        choices = action["choose"]
        default = action.get("default", [])
        first = True
        for choice in choices:
            conds = choice.get("conditions", [])
            seq = choice.get("sequence", [])
            kw = "if" if first else "elif"
            first = False
            cond_parts = [f"({condition_expr(c, stubs, uuid_lookup)})" for c in conds]
            cond_str = " and ".join(cond_parts) if cond_parts else "True"
            lines.append(f"{indent}{kw} {cond_str}:")
            for act in seq:
                lines.append(render_action(act, indent + "    ", stubs, uuid_lookup))
        if default:
            lines.append(f"{indent}else:")
            for act in default:
                lines.append(render_action(act, indent + "    ", stubs, uuid_lookup))
        return "\n".join(lines)

    # if/then/else
    if "if" in action:
        cond_list = action.get("if", [])
        then_list = action.get("then", [])
        else_list = action.get("else", [])
        cond_parts = [f"({condition_expr(c, stubs, uuid_lookup)})" for c in cond_list]
        cond_str = " and ".join(cond_parts) if cond_parts else "True"
        lines.append(f"{indent}if {cond_str}:")
        for act in then_list:
            lines.append(render_action(act, indent + "    ", stubs, uuid_lookup))
        if else_list:
            lines.append(f"{indent}else:")
            for act in else_list:
                lines.append(render_action(act, indent + "    ", stubs, uuid_lookup))
        return "\n".join(lines)

    # repeat
    if "repeat" in action:
        repeat = action["repeat"]
        count = int(repeat["count"])
        seq = repeat.get("sequence", [])
        lines.append(f"{indent}for _i in range({count}):")
        for act in seq:
            lines.append(render_action(act, indent + "    ", stubs, uuid_lookup))
        return "\n".join(lines)

    # Standard action / service call
    svc = action.get("action") or action.get("service")
    if svc == "automation.trigger":
        raise ValueError("check target migration and skip_condition")
    target = action.get("target", {}) or {}
    data = action.get("data", {}) or {}

    # Also handle shorthand: type: turn_on, domain: light, entity_id: X
    if not svc and "type" in action and "domain" in action:
        svc = f"{action['domain']}.{action['type']}"

    if not svc:
        lines.append(f"{indent}# TODO: unknown action: {action!r}")
        return "\n".join(lines)

    # Parse service domain and method
    svc_parts = svc.split(".", 1)
    svc_domain = svc_parts[0] if len(svc_parts) == 2 else ""
    svc_method = svc_parts[1] if len(svc_parts) == 2 else svc

    # Collect entity_id and device_id
    entity_id = target.get("entity_id") or action.get("entity_id")
    device_id = target.get("device_id") or action.get("device_id")

    if "target" in action and not (entity_id or device_id):
        raise ValueError("empty or indirect target")
    if set(target) - {"device_id", "entity_id"} or (
        target.get("device_id") and entity_id
    ):
        raise ValueError("manual target selection")
    extra_args = data_args(data)

    # Case 1: entity_id is a single non-UUID known entity → use method syntax
    if (
        entity_id
        and isinstance(entity_id, str)
        and not is_uuid(entity_id)
        and "." in entity_id
    ):
        eid_domain, eid_name = entity_id.split(".", 1)
        # Use method syntax only when service domain matches entity domain
        if (
            eid_domain == svc_domain
            and stubs.get(eid_domain)
            and eid_name in stubs[eid_domain]
        ):
            call = f"{entity_id}.{svc_method}({', '.join(extra_args)})"
            lines.append(f"{indent}{call}")
            return "\n".join(lines)
        # Known entity but no method syntax (cross-domain service or list)
        eid_arg = f'entity_id="{entity_id}"'
        lines.append(f"{indent}{svc}({', '.join([eid_arg] + extra_args)})")
        return "\n".join(lines)

    if entity_id:
        targets = []
        for raw in entity_id if isinstance(entity_id, list) else [entity_id]:
            eid, candidates = _resolve_entity_id(
                raw, uuid_lookup, domain=svc_domain, stubs=stubs
            )
            if is_uuid(eid):
                raise ValueError(f"resolve entity {raw}, candidates {candidates}")
            targets.append(eid)
        target_value = targets if isinstance(entity_id, list) else targets[0]
        extra_args.insert(0, f"entity_id={target_value!r}")
    elif device_id:
        _, candidates = _resolve_entity_id(
            device_id, uuid_lookup, domain=svc_domain, stubs=stubs
        )
        raise ValueError(f"resolve device {device_id}, candidates {candidates}")
    return f"{indent}{svc}({', '.join(extra_args)})"


def render_function(
    auto: dict,
    extra_indent: str = "",
    stubs: dict | None = None,
    uuid_lookup: dict | None = None,
) -> str:
    """Render a single automation as a pyscript function skeleton."""
    stubs = stubs or {}
    uuid_lookup = uuid_lookup or {}
    alias = auto.get("alias", "unnamed")
    fn_name = slugify(alias)
    triggers = auto.get("triggers") or auto.get("trigger") or []
    if isinstance(triggers, dict):
        triggers = [triggers]
    conditions = auto.get("conditions") or auto.get("condition") or []
    if isinstance(conditions, dict):
        conditions = [conditions]
    actions = auto.get("actions") or auto.get("action") or []
    if isinstance(actions, dict):
        actions = [actions]

    lines = []
    lines.append(f"{extra_indent}# {alias}")

    # Filter out disabled triggers
    active_triggers = [t for t in triggers if t.get("enabled", True)]
    disabled_triggers = [t for t in triggers if not t.get("enabled", True)]

    for trig in active_triggers:
        lines.append(render_trigger(trig, extra_indent, stubs, uuid_lookup))
    for trig in disabled_triggers:
        lines.append(f"{extra_indent}# DISABLED trigger: {trig!r}")

    lines.append(f"{extra_indent}def {fn_name}(**kwargs):")

    body_indent = extra_indent + "    "

    # Mode: single → task.unique
    mode = auto.get("mode", "single")
    if mode == "single":
        lines.append(f"{body_indent}task.unique('{fn_name}', kill_me=True)")

    # Conditions → early returns
    for cond in conditions:
        if cond.get("enabled", True):
            lines.append(render_condition(cond, body_indent, stubs, uuid_lookup))
        else:
            lines.append(f"{body_indent}# DISABLED condition: {cond!r}")

    # A failed guard must not cancel an existing restart-mode task.
    if mode == "restart":
        lines.append(f"{body_indent}task.unique({fn_name!r})")
    elif mode not in ("single", "parallel") or "max" in auto:
        raise ValueError("preserve queue or concurrency limit manually")

    # Actions
    if actions:
        for act in actions:
            lines.append(render_action(act, body_indent, stubs, uuid_lookup))
    else:
        lines.append(f"{body_indent}pass")

    return "\n".join(lines)


def render_group(
    group: list[dict],
    filename: str,
    stubs: dict | None = None,
    uuid_lookup: dict | None = None,
) -> str:
    """Render a full pyscript file for a group of automations."""
    stubs = stubs or {}
    uuid_lookup = uuid_lookup or {}
    stub_note = " (with stubs)" if stubs else " (service syntax)"
    uuid_note = ", with UUID lookup" if uuid_lookup else ""
    lines = [
        f"# Pyscript conversion: {filename}",
        f"# {len(group)} automation(s){stub_note}{uuid_note}",
        "# Generated by analyze_automations.py - review and edit before use",
        "#",
        "# IDE support (ignored at runtime):",
        "# from stubs.pyscript_builtins import state_trigger, task",
        "# from stubs.pyscript_generated import light",
        "",
    ]

    names = set()
    for auto in group:
        name = slugify(auto.get("alias", "unnamed"))
        try:
            if auto.get("enabled", True) is not True:
                raise ValueError("automation disabled")
            if "\n" in auto.get("alias", "") or "\r" in auto.get("alias", ""):
                raise ValueError("multiline alias")
            if name in names:
                raise ValueError("duplicate function name")
            names.add(name)
            if any(
                key in auto
                for key in (
                    "use_blueprint",
                    "variables",
                    "trigger_variables",
                    "initial_state",
                )
            ):
                raise ValueError("check blueprint, variables or initial state")
            if not (auto.get("triggers") or auto.get("trigger")):
                raise ValueError("missing trigger")
            draft = render_function(auto, stubs=stubs, uuid_lookup=uuid_lookup)
            if "{{" in draft or "{%" in draft:
                raise ValueError("translate template")
            compile(draft, filename, "exec")
            if "TODO" in draft:
                draft = "\n".join("# " + line for line in draft.splitlines())
        except (ValueError, TypeError, KeyError, AttributeError, SyntaxError) as exc:
            draft = f"# TODO: {name} — {str(exc)!r}\n# Source: {auto!r}"
        lines.extend([f"# Source ID: {auto.get('id')!r}", draft, ""])

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Analyze HA automations YAML → pyscript groups"
    )
    parser.add_argument("yaml_file", help="Path to automations.yaml")
    parser.add_argument("--output-dir", help="Write skeleton .py files here")
    parser.add_argument(
        "--stubs",
        help="Path to pyscript_generated.py for entity resolution (auto-detected if omitted)",
        default=None,
    )
    parser.add_argument(
        "--uuid-lookup",
        help="Path to uuid_lookup.csv for UUID→entity_id resolution (auto-detected if omitted)",
        default=None,
    )
    args = parser.parse_args()

    yaml_path = Path(args.yaml_file)
    if not yaml_path.exists():
        print(f"ERROR: File not found: {yaml_path}")
        sys.exit(1)

    with yaml_path.open() as f:
        try:
            automations = yaml.load(f, Loader=AutomationLoader)
        except yaml.YAMLError as exc:
            sys.exit(f"Invalid or unexpanded YAML, check includes and tags: {exc}")
    if automations is None:
        automations = []

    if not isinstance(automations, list) or not all(
        isinstance(item, dict) for item in automations
    ):
        print("ERROR: Expected a YAML list of automations")
        sys.exit(1)

    # Auto-detect stubs relative to yaml file location (look for modules/stubs/)
    stubs_path = None
    if args.stubs:
        stubs_path = Path(args.stubs)
    else:
        # Walk up from the YAML file to find modules/stubs/pyscript_generated.py
        candidate = yaml_path.parent
        for _ in range(4):
            probe = candidate / "modules" / "stubs" / "pyscript_generated.py"
            if probe.exists():
                stubs_path = probe
                break
            candidate = candidate.parent

    stubs: dict = {}
    if stubs_path and stubs_path.exists():
        stubs = load_stubs(stubs_path)
        print(
            f"Loaded stubs from {stubs_path} ({sum(len(v) for v in stubs.values())} entities across {len(stubs)} domains)"
        )
    else:
        print(
            "No stubs found - using service syntax. "
            "Run pyscript.generate_stubs in HA to create modules/stubs/pyscript_generated.py"
        )

    # Auto-detect uuid_lookup.csv relative to yaml file location
    uuid_lookup_path = None
    if args.uuid_lookup:
        uuid_lookup_path = Path(args.uuid_lookup)
    else:
        candidate = yaml_path.parent
        for _ in range(4):
            # Prefer the CSV beside the supplied source.
            if (candidate / "uuid_lookup.csv").is_file():
                uuid_lookup_path = candidate / "uuid_lookup.csv"
                break
            probe = candidate / "originals" / "uuid_lookup.csv"
            if probe.exists():
                uuid_lookup_path = probe
                break
            candidate = candidate.parent

    uuid_lookup: dict = {}
    if uuid_lookup_path and uuid_lookup_path.exists():
        uuid_lookup = load_uuid_lookup(uuid_lookup_path)
        total_mappings = sum(len(v) for v in uuid_lookup.values())
        print(
            f"Loaded UUID lookup from {uuid_lookup_path} "
            f"({len(uuid_lookup)} registry or device IDs, {total_mappings} entity mappings)"
        )
    elif re.search(r"\b[0-9a-fA-F]{32}\b", str(automations)):
        print(
            "No uuid_lookup.csv found - device/entity UUIDs will not be auto-resolved. "
            "See Inventory and draft in SKILL.md."
        )

    print(f"Loaded {len(automations)} automations from {yaml_path.name}")
    print()

    groups = cluster_automations(automations)
    groups.sort(key=lambda g: -len(g))  # largest groups first

    output_dir = Path(args.output_dir) if args.output_dir else None
    if output_dir:
        output_dir.mkdir(parents=True, exist_ok=True)

    for i, group in enumerate(groups, 1):
        aliases = [a.get("alias", "?") for a in group]
        filename = suggest_filename(group)

        print(f"Group {i}: {filename}  ({len(group)} automation(s))")
        for alias in aliases:
            print(f"  - {alias}")
        print()

        if output_dir:
            out_path = output_dir / filename
            # Avoid collisions
            stem = out_path.stem
            suffix = 0
            while out_path.exists():
                suffix += 1
                out_path = output_dir / f"{stem}_{suffix}.py"
            draft = render_group(group, out_path.name, stubs, uuid_lookup)
            if "TODO" in draft:
                print("  Manual review required (see TODO in draft)")
            out_path.write_text(draft)
            print(f"  → wrote {out_path}")
            print()

    if not output_dir:
        print("(Use --output-dir <path> to write skeleton .py files)")


if __name__ == "__main__":
    main()
