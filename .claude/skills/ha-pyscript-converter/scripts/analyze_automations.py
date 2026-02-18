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
Claude should review the groups, merge where appropriate, and fill in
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

import sys
import re
import argparse
from pathlib import Path
from collections import defaultdict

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
        line = line.strip()
        if not line:
            continue
        parts = line.split(",", 1)
        if len(parts) != 2:
            continue
        entity_id = parts[0].strip()
        device_uuid = parts[1].strip().replace("-", "").lower()
        if device_uuid and is_uuid(device_uuid) and "." in entity_id:
            device_map[device_uuid].append(entity_id)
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
        if domain_matches:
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
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    # Ensure it doesn't start with a digit
    if text and text[0].isdigit():
        text = "fn_" + text
    return text or "unnamed"


def delay_to_seconds(delay: dict) -> float:
    """Convert a YAML delay dict to seconds."""
    h = delay.get("hours", 0) or 0
    m = delay.get("minutes", 0) or 0
    s = delay.get("seconds", 0) or 0
    ms = delay.get("milliseconds", 0) or 0
    return h * 3600 + m * 60 + s + ms / 1000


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
        for v in obj.values():
            extract_entity_ids(v, result)
    return result


def extract_trigger_entities(automation: dict) -> set:
    """Extract entity_ids mentioned in triggers."""
    return extract_entity_ids(automation.get("triggers", []) or [])


def extract_target_entities(automation: dict) -> set:
    """Extract entity_ids mentioned in actions and conditions."""
    return extract_entity_ids(automation.get("actions", []) or []) | extract_entity_ids(
        automation.get("conditions", []) or []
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
        if len(indices) > 1:
            union(indices[0], indices[1])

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
        words = re.findall(r"[A-Za-z]+", alias)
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

    if ttype == "state":
        entities = trig.get("entity_id", [])
        if isinstance(entities, str):
            entities = [entities]
        to_val = trig.get("to")
        from_val = trig.get("from")
        for raw_eid in entities:
            resolved, candidates = _resolve_entity_id(raw_eid, uuid_lookup)
            eid = resolved
            todo = _uuid_todo(raw_eid, eid, candidates)
            if to_val is not None:
                expr = f"\"{eid} == '{to_val}'\""
            elif from_val is not None:
                expr = f"\"{eid}.old == '{from_val}'\""
            else:
                expr = f'"{eid}"'
            lines.append(f"{indent}@state_trigger({expr}){todo}")

    elif ttype == "numeric_state":
        entities = trig.get("entity_id", [])
        if isinstance(entities, str):
            entities = [entities]
        above = trig.get("above")
        below = trig.get("below")
        all_parts = []
        for raw_eid in entities:
            resolved, candidates = _resolve_entity_id(raw_eid, uuid_lookup)
            eid = resolved
            todo = _uuid_todo(raw_eid, eid, candidates)
            conds = []
            if below is not None:
                conds.append(f"float({eid}) < {below}")
            if above is not None:
                conds.append(f"float({eid}) > {above}")
            if conds:
                all_parts.append((" and ".join(conds), todo))
        if all_parts:
            expr = " or ".join(f"({p})" for p, _ in all_parts)
            todo_comments = "".join(t for _, t in all_parts if t)
            lines.append(f'{indent}@state_trigger("{expr}"){todo_comments}')

    elif ttype == "time":
        at = trig.get("at", "00:00:00")
        lines.append(f'{indent}@time_trigger("once({at})")')

    elif ttype == "time_pattern":
        h = trig.get("hours", "*")
        m = trig.get("minutes", "*")
        s = trig.get("seconds", "0")
        # Convert /N notation
        if isinstance(s, str) and s.startswith("/"):
            # pyscript cron doesn't support /N for seconds; use period instead
            interval = s[1:]
            lines.append(
                f'{indent}@time_trigger("period(0:00, {interval} sec)")  # TODO: verify period spec'
            )
        else:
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
        if event_type == "timer.finished":
            timer_eid = event_data.get("entity_id", "")
            lines.append(
                f'{indent}@event_trigger("timer.finished", "entity_id == \'{timer_eid}\'")'
            )
        elif event_type == "zha_event":
            device_id = event_data.get("device_id", "")
            command = event_data.get("command", "")
            lines.append(
                f'{indent}@event_trigger("zha_event", '
                f"\"device_id == '{device_id}' and command == '{command}'\")"
            )
        else:
            lines.append(
                f'{indent}@event_trigger("{event_type}")  # TODO: add event_data filter if needed'
            )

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

    if ctype == "state":
        raw_eid = cond.get("entity_id", "")
        resolved, _candidates = _resolve_entity_id(raw_eid, uuid_lookup)
        eid = resolved
        state = cond.get("state")
        if isinstance(state, list):
            states_str = ", ".join(f"'{s}'" for s in state)
            return f"{eid} in [{states_str}]"
        return f"{eid} == '{state}'"

    elif ctype == "numeric_state":
        raw_eid = cond.get("entity_id", "")
        resolved, _candidates = _resolve_entity_id(raw_eid, uuid_lookup)
        eid = resolved
        above = cond.get("above")
        below = cond.get("below")
        parts = []
        if above is not None:
            parts.append(f"float({eid}) > {above}")
        if below is not None:
            parts.append(f"float({eid}) < {below}")
        return " and ".join(parts) if parts else "True"

    elif ctype == "device":
        dev_type = cond.get("type", "")
        raw_eid = cond.get("entity_id", "")
        resolved, _candidates = _resolve_entity_id(raw_eid, uuid_lookup)
        eid = resolved
        if "is_on" in dev_type:
            return f"{eid} == 'on'"
        elif "is_off" in dev_type:
            return f"{eid} == 'off'"
        return f"True  # TODO: device condition type={dev_type!r} entity={eid!r}"

    elif ctype == "template":
        tmpl = cond.get("value_template", "")
        return f"True  # TODO: convert template: {tmpl!r}"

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
        inner = " and ".join(parts) if parts else "True"
        return f"not ({inner})"

    else:
        return f"True  # TODO: condition type={ctype!r}"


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
    args = []
    for k, v in (data or {}).items():
        if isinstance(v, str):
            args.append(f"{k}='{v}'")
        else:
            args.append(f"{k}={v!r}")
    return args


def entity_candidates(domain: str, stubs: dict) -> str:
    """Return a short hint string listing known entities in domain."""
    names = stubs.get(domain, [])
    if not names:
        return ""
    sample = names[:5]
    more = f" (+{len(names) - 5} more)" if len(names) > 5 else ""
    return f"{domain}." + f", {domain}.".join(sample) + more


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
        count = repeat.get("count", 1)
        seq = repeat.get("sequence", [])
        lines.append(f"{indent}for _i in range({count}):")
        for act in seq:
            lines.append(render_action(act, indent + "    ", stubs, uuid_lookup))
        return "\n".join(lines)

    # Standard action / service call
    svc = action.get("action") or action.get("service")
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

    # Case 2: entity_id is a list
    if entity_id and isinstance(entity_id, list):
        uuids_in_list = [e for e in entity_id if is_uuid(e)]
        if not uuids_in_list:
            eid_str = "[" + ", ".join(f'"{e}"' for e in entity_id) + "]"
            lines.append(
                f"{indent}{svc}(entity_id={eid_str}{', ' + ', '.join(extra_args) if extra_args else ''})"
            )
        else:
            # Try to resolve each UUID in the list
            resolved_list = []
            still_unresolved = []
            for e in entity_id:
                if is_uuid(e):
                    r, cands = _resolve_entity_id(
                        e, uuid_lookup, domain=svc_domain, stubs=stubs
                    )
                    if r != e:
                        resolved_list.append(r)
                    else:
                        still_unresolved.append((e, cands))
                else:
                    resolved_list.append(e)
            if still_unresolved:
                unresolved_hints = "; ".join(
                    f"{e[:8]}... → try: {', '.join(c[:3])}" if c else f"UUID {e[:8]}..."
                    for e, c in still_unresolved
                )
                hint = f"  # TODO: resolve UUID(s): {unresolved_hints}"
                eid_str = "[" + ", ".join(f'"{e}"' for e in resolved_list) + ", ...]"
                args_str = (", " + ", ".join(extra_args)) if extra_args else ""
                lines.append(f"{indent}{svc}(entity_id={eid_str}{args_str},{hint}")
                lines[-1] = lines[-1].rstrip(",") + ")"
            else:
                eid_str = "[" + ", ".join(f'"{e}"' for e in resolved_list) + "]"
                lines.append(
                    f"{indent}{svc}(entity_id={eid_str}{', ' + ', '.join(extra_args) if extra_args else ''})"
                )
        return "\n".join(lines)

    # Case 3: entity_id is a UUID string - try to resolve it
    if entity_id and isinstance(entity_id, str) and is_uuid(entity_id):
        resolved, candidates = _resolve_entity_id(
            entity_id, uuid_lookup, domain=svc_domain, stubs=stubs
        )
        if resolved != entity_id:
            # Successfully resolved to a single entity
            eid_domain2, eid_name2 = (
                resolved.split(".", 1) if "." in resolved else ("", resolved)
            )
            if (
                eid_domain2 == svc_domain
                and stubs.get(eid_domain2)
                and eid_name2 in stubs[eid_domain2]
            ):
                call = f"{resolved}.{svc_method}({', '.join(extra_args)})"
                lines.append(f"{indent}{call}")
            else:
                args_str = (", " + ", ".join(extra_args)) if extra_args else ""
                lines.append(f'{indent}{svc}(entity_id="{resolved}"{args_str})')
        else:
            # Could not resolve
            if candidates:
                sample = ", ".join(candidates[:5])
                more = f" (+{len(candidates) - 5} more)" if len(candidates) > 5 else ""
                hint = f"  # TODO: resolve UUID entity_id={entity_id!r} → try: {sample}{more}"
            else:
                hint = f"  # TODO: resolve UUID entity_id={entity_id!r}"
            lines.append(f"{indent}{svc}(entity_id=???,{hint}")
            if extra_args:
                lines.append(f"{indent}    {', '.join(extra_args)})")
            else:
                lines[-1] = lines[-1].rstrip(",") + ")"
        return "\n".join(lines)

    # Case 4: device_id (always a UUID in HA)
    if device_id:
        resolved, candidates = _resolve_entity_id(
            device_id, uuid_lookup, domain=svc_domain, stubs=stubs
        )
        if candidates:
            sample = ", ".join(candidates[:5])
            more = f" (+{len(candidates) - 5} more)" if len(candidates) > 5 else ""
            hint = f"  # TODO: resolve device_id={device_id!r} → try: {sample}{more}"
        else:
            hint = f"  # TODO: resolve device_id={device_id!r}"
        lines.append(
            f"{indent}{svc}(entity_id=???{', ' + ', '.join(extra_args) if extra_args else ''},{hint}"
        )
        lines[-1] = lines[-1].rstrip(",") + ")"
        return "\n".join(lines)

    # Case 5: no target - just a plain service call with data
    lines.append(f"{indent}{svc}({', '.join(extra_args)})")
    return "\n".join(lines)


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
    active_triggers = [t for t in triggers if t.get("enabled")]
    disabled_triggers = [t for t in triggers if not t.get("enabled")]

    for trig in active_triggers:
        lines.append(render_trigger(trig, extra_indent, stubs, uuid_lookup))
    for trig in disabled_triggers:
        lines.append(
            f"{extra_indent}# DISABLED: "
            + render_trigger(trig, "", stubs, uuid_lookup).strip()
        )

    lines.append(f"{extra_indent}def {fn_name}(**kwargs):")

    body_indent = extra_indent + "    "

    # Mode: single → task.unique
    mode = auto.get("mode", "single")
    if mode == "single":
        lines.append(f"{body_indent}task.unique('{fn_name}', kill_me=True)")

    # Conditions → early returns
    for cond in conditions:
        if cond.get("enabled"):
            lines.append(render_condition(cond, body_indent, stubs, uuid_lookup))
        else:
            lines.append(f"{body_indent}# DISABLED condition: {cond!r}")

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
    stub_note = " (with stubs)" if stubs else " (no stubs; resolve UUIDs manually)"
    uuid_note = ", with UUID lookup" if uuid_lookup else ""
    lines = [
        f"# Pyscript conversion: {filename}",
        f"# {len(group)} automation(s){stub_note}{uuid_note}",
        "# Generated by analyze_automations.py - review and edit before use",
        "#",
        "# IDE support (ignored at runtime):",
        "# from stubs.pyscript_builtins import *",
        "# from stubs.pyscript_generated import *",
        "",
    ]

    for auto in group:
        lines.append(render_function(auto, stubs=stubs, uuid_lookup=uuid_lookup))
        lines.append("")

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
        automations = yaml.safe_load(f)

    if not isinstance(automations, list):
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
            "No stubs found - UUIDs will need manual resolution. "
            "Run pyscript.generate_stubs in HA to create modules/stubs/pyscript_generated.py"
        )

    # Auto-detect uuid_lookup.csv relative to yaml file location
    uuid_lookup_path = None
    if args.uuid_lookup:
        uuid_lookup_path = Path(args.uuid_lookup)
    else:
        candidate = yaml_path.parent
        for _ in range(4):
            # Check for originals/uuid_lookup.csv from project root
            probe = candidate / "originals" / "uuid_lookup.csv"
            if probe.exists():
                uuid_lookup_path = probe
                break
            # Also check in the same directory as the YAML file
            probe2 = candidate / "uuid_lookup.csv"
            if probe2.exists():
                uuid_lookup_path = probe2
                break
            candidate = candidate.parent

    uuid_lookup: dict = {}
    if uuid_lookup_path and uuid_lookup_path.exists():
        uuid_lookup = load_uuid_lookup(uuid_lookup_path)
        total_mappings = sum(len(v) for v in uuid_lookup.values())
        print(
            f"Loaded UUID lookup from {uuid_lookup_path} "
            f"({len(uuid_lookup)} device UUIDs, {total_mappings} entity mappings)"
        )
    else:
        print(
            "No uuid_lookup.csv found - device/entity UUIDs will not be auto-resolved. "
            "See SKILL.md Step 0 for instructions."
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
            out_path.write_text(render_group(group, out_path.name, stubs, uuid_lookup))
            print(f"  → wrote {out_path}")
            print()

    if not output_dir:
        print("(Use --output-dir <path> to write skeleton .py files)")


if __name__ == "__main__":
    main()
