#!/usr/bin/env python3
"""Apply known patches to pyscript_generated.py stubs.

Idempotent: safe to re-run. Reports what was changed and what was already applied.

Usage:
    uv run python .claude/skills/ha-pyscript/scripts/patch_stubs.py modules/stubs/pyscript_generated.py
"""

import sys
from pathlib import Path

# Each entry: (description, old_text, new_text)
# Replacements are applied globally (all occurrences).
PATCHES = [
    (
        "_input_number_state inherits float so numeric comparisons work without casting",
        "class _input_number_state(StateVal):",
        "class _input_number_state(StateVal, float):",
    ),
    (
        "entity_id accepts a list of entity IDs",
        "entity_id: str",
        "entity_id: str | List[str]",
    ),
    (
        "timer.start() duration accepts str, int, or None",
        "def start(self, duration):",
        "def start(self, duration: str | int | None):",
    ),
    (
        "timer.change() duration accepts str, int, or None",
        "def change(self, duration):",
        "def change(self, duration: str | int | None):",
    ),
    (
        "delay_secs is float not int",
        "delay_secs: int = 0.4",
        "delay_secs: float = 0.4",
    ),
    (
        "hold_secs is float not int",
        "hold_secs: int = 0",
        "hold_secs: float = 0",
    ),
]


def main() -> None:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <path/to/pyscript_generated.py>")
        sys.exit(1)

    path = Path(sys.argv[1])
    if not path.exists():
        print(f"Error: {path} not found")
        sys.exit(1)

    text = path.read_text()
    changed = False

    for desc, old, new in PATCHES:
        if new in text:
            # Check new first: old may be a substring of new (e.g. "str" in "str | List[str]")
            print(f"  Already applied: {desc}")
        elif old in text:
            count = text.count(old)
            text = text.replace(old, new)
            print(f"  Applied ({count}x): {desc}")
            changed = True
        else:
            print(f"  WARNING — pattern not found: {desc}")
            print(f"    Expected: {old!r}")

    if changed:
        path.write_text(text)
        print(f"\nPatched: {path}")
    else:
        print(f"\nNo changes needed: {path}")


if __name__ == "__main__":
    main()
