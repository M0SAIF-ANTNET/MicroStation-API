# Engineering knowledge

`rules/default_rules.json` holds the office drafting rules applied to every drawing: allowed units,
default layers, minimum text height, minimum line length, operation limits, sheet requirements.

Every rule key and its effect is documented in `docs/engineering-rules/README.md`.

Rules are data: a lead engineer can change them without touching code, and every job records what
the rules changed in `status.json`.
