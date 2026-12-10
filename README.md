# sec-skills

Claude Code plugin with skills for technical security decisions: access control, data protection, supply chain.

## Status

| Skill | Topic | Status |
|-------|-------|--------|
| `supply-chain` | where the code you run comes from | survey and checks, .NET (NuGet) only |
| `access-control` | authentication, authorization, identity provider | planned |
| `data-protection` | data protection, audit trail | planned |

### supply-chain

Describes a .NET project's direct dependencies (version, source, license, where each is declared) without judging
them, and checks five rules: versions fixed in the repository (SEC-S1), packages restored only from declared sources
(SEC-S2), a new source backed by an accepted decision (SEC-S3), package source mapping when there is more than one
source (SEC-S4), and the SDK version fixed in `global.json` (SEC-S5). The project's choices live in
`.sec-skills/supply-chain.md`; the checks run from a copy of the script in `.sec-skills/scripts/`, so CI needs only
Python 3.9 or later.

On a pull request, `select --since <base>` reads the diff and says which checks the change needs: a check runs only
when a file it reads changed (project files, lock files, `global.json`, `nuget.config`, scripts and workflows). The
full run of every check belongs to a scheduled job and to the integration branch.

When `HARNESS_TRACE_DIR` names a folder, the script appends one event per run to `sec-skills.jsonl` there: names,
times and outcome only.

Every report opens with what it does not cover. It does not scan for known vulnerabilities, produce an SBOM, judge
licenses, read transitive dependencies (except through lock files) or check CI actions and container images.

## Scope

The plugin helps decide and verify the technical security choices of a software product. It does not run
penetration tests, handle incidents or guide legal obligations, and it does not guarantee compliance with any
regulation.

## Installation

Add the repository as a Claude Code plugin source and install `sec-skills`. To try it from a working tree:

```sh
claude --plugin-dir .
```

## Development

```sh
claude plugin validate .
pipx run --spec git+https://github.com/MrBogomips/filierai-hub@v0.3.0 filierai-hub check plugin --root .
python3 -m unittest discover -s tests/supply_chain
```

`PRINCIPLES.md` is a generated copy of the shared principles; regenerate it, never edit it. `filierai.yml`
declares the contract and the skills the plugin provides.

## License

MIT
