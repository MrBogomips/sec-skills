---
checks:
  - id: pinned-versions
    run: "python3 .sec-skills/scripts/supply_chain.py check pinned-versions"
    rules: [SEC-S1]
  - id: declared-sources
    run: "python3 .sec-skills/scripts/supply_chain.py check declared-sources"
    rules: [SEC-S2, SEC-S3, SEC-S4]
  - id: toolchain
    run: "python3 .sec-skills/scripts/supply_chain.py check toolchain"
    rules: [SEC-S5]
---

# Supply chain checks

Each check runs with one command from the project root. The commands use the copy of the skill's script that the
skill writes at `.sec-skills/scripts/supply_chain.py`, so that they run in CI without the plugin. They need Python
3.9 or later and no network.

| Exit status | Outcome printed | Meaning |
|-------------|-----------------|---------|
| 0 | `no findings on the rules verified` | the check ran and found nothing on the rules it verifies |
| 1 | `failed` | at least one finding |
| 2 | `not run: <reason>` | no tailoring file, no .NET project, an unknown variant, a file that cannot be parsed |

Every report opens with what it does not cover, lists the rules it verifies and those it leaves to other checks, and
ends with a block a script can read:

```yaml
findings:
  - {n: 1, source: check, severity: medium, rule: SEC-S1, where: "src/App/App.csproj:12", waived_by: null}
verdict: {high: 0, medium: 1, low: 0}
not_run: []
```

A report never says that the dependencies are safe: a source that is declared and a version that is fixed say where
the code comes from, not whether it can be trusted.
