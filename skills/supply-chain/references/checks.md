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

## Selection on a pull request

`python3 .sec-skills/scripts/supply_chain.py select --since <ref>` reads `git diff --name-only <ref>` and the
untracked files, and prints which checks the change needs, one line each, in a form a CI step can append to its
outputs:

```text
pinned-versions=true
declared-sources=true
toolchain=false
reason=3 files changed since origin/main, 1 read by the checks
```

| Check | Runs when one of these changed |
|-------|--------------------------------|
| `pinned-versions` | project files, `Directory.Build.*`, `Directory.Packages.props`, `global.json`, `dotnet-tools.json`, `packages.lock.json` |
| `declared-sources` | `nuget.config`, project files, `Directory.Build.*`, `Directory.Packages.props`, scripts (`.sh`, `.ps1`, `.cmd`, `.bat`) and CI workflows (`.yml`, `.yaml`) |
| `toolchain` | `global.json` |

Anything under `.sec-skills/` (the tailoring and the script copy), an unknown ref or a diff git cannot compute
selects every check. `select` always exits with 0: it chooses, it does not verify. The full run of every check
belongs to the scheduled job and to every push to the integration branch.

## Execution traces

When `HARNESS_TRACE_DIR` holds an absolute folder path, every run of the script (survey, check or select) appends
one JSON line to `sec-skills.jsonl` in that folder: plugin, version, skill, script, start, duration, outcome
(`ok`, `failed` or `not_run`, from the exit status) and the command and check that ran. A trace that cannot be
written is dropped: the output and the exit status stay the same.

A report never says that the dependencies are safe: a source that is declared and a version that is fixed say where
the code comes from, not whether it can be trusted.
