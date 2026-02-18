#!/bin/bash

# Apply these changes to fix the generated stubs:
sed -e 's/class _input_number_state(StateVal):/class _input_number_state(StateVal, float):/' \
	-e 's/entity_id: str/entity_id: str | List[str]/g' \
	-e 's/entity_id: str | List[str] | List[str]/entity_id: str | List[str]/g' \
	-e 's/def start(self, duration):/def start(self, duration: str | int | None):/' \
	-e 's/def change(self, duration):/def change(self, duration: str | int | None):/' \
	-e 's/delay_secs: int = 0.4,/delay_secs: float = 0.4,/' \
	-e 's/hold_secs: int = 0/hold_secs: float = 0/' \
	pyscript_builtins.py pyscript_generated.py
