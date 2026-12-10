# Changelog

## 0.2.0

- Follows contract 0.4, principles 0.5 and taxonomy 0.6 of `filierai-hub` 0.3.0; `PRINCIPLES.md` regenerated.
- `supply-chain`: `select --since <ref>` reads the diff and says which checks a change needs (EFF-1, EFF-4); the
  full run moves to a scheduled job and the integration branch. The rules cite the patterns they realize.
- `supply-chain`: the script appends an execution trace per run to `$HARNESS_TRACE_DIR/sec-skills.jsonl` when the
  variable is set (C9). The skill's own run writes no event yet: declared as a known deviation.
- `supply-chain`: the tailoring is read only from its YAML front matter; a file in an earlier form is rewritten,
  keeping every value, and keys the skill does not know are kept.
- Script version 0.3.0: projects with an older copy in `.sec-skills/scripts/` are offered the update.
- CI runs the hub conformance checks of 0.3.0 and checks the traces the script writes.

## 0.1.0

- `supply-chain`: survey of a .NET project's direct dependencies and checks SEC-S1 to SEC-S5.
