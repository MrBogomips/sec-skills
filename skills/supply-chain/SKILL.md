---
name: supply-chain
description: Surveys and checks where a .NET project's code comes from - direct NuGet dependencies with version, source and license, pinned versions, declared package sources, source mapping, SDK version - with rules SEC-S1 to SEC-S5 and checks that run in CI. Use when asked to inventory or list a project's dependencies, check that dependency versions are pinned or that packages come only from declared sources, add or approve a new package source or feed, or set up supply chain checks. On first use it proposes a per-project tailoring file, `.sec-skills/supply-chain.md`. Not for vulnerability scans, SBOMs, license compliance, CI action pinning or ecosystems other than NuGet.
metadata:
  minimum-model: Sonnet class or above
---

# Supply chain

Paths to the skill's own files are relative to this skill's folder; every other path is relative to the project's
root. The script does the reading: run it and deliver what it prints, do not redo its work by hand.

```sh
python3 "${CLAUDE_SKILL_DIR}/scripts/supply_chain.py" survey               # describe, no judgement
python3 .sec-skills/scripts/supply_chain.py check <check-id>               # one check, see references/checks.md
```

This version reads NuGet only. Other ecosystems the script finds are listed as not covered; never fill the gap
from memory.

## 1. Tailoring and script copy

Read `.sec-skills/supply-chain.md`. If it is missing, propose it from [assets/supply-chain.md](assets/supply-chain.md):

- `sources`: every source the repository's `nuget.config` files declare today, with `origin: setup`.
- `sdk_roll_forward`: the value in `global.json` (`patch` if absent).
- `pinning`: ask the person once, with your recommendation: `exact-version` when the project has no lock files,
  `lock-file` when it has them. The variants and their trade-offs are in SEC-S1 of
  [references/rules.md](references/rules.md). The person chooses; take your recommendation only when they say so.

Propose also the copy of `scripts/supply_chain.py` at `.sec-skills/scripts/supply_chain.py`, which the checks run.
Show both files as a diff and write them only after the person agrees. If a copy exists and its `SCRIPT_VERSION`
differs from the skill's script, say so and propose the update.

The tailoring chooses variants; it never silences a rule. When a finding is unwelcome, the way out is a fix or a
decision accepted by a person, not an edit of the tailoring.

## 2. Survey

Run the survey. Licenses come from the local NuGet package cache: when rows say `not read (not in the local package
cache)`, offer to run `dotnet restore` and run the survey again.

Deliver the report as printed, with its "Not covered" section first. A survey describes: add no findings,
severities, latest versions, vulnerabilities or advice, and do not list CI actions or base images; if the person
wants those, say they are outside this skill. Save the report to a file only when asked (`--out <path>`).

## 3. Checks

Run every check of [references/checks.md](references/checks.md) from the project root, each with its own command,
and report each outcome with the words the script prints: `failed`, `no findings on the rules verified`, or
`not run: <reason>`. Never write "passed", "green", "secure" or an overall verdict, and never count a check that
did not run as clean. Give the findings table as printed, then propose fixes as diffs.

To run the checks in CI, propose one step per check, so that each keeps its own exit status. Changing the pipeline
itself is the job of the project's CI tooling.

## 4. A new package source

A new source is a decision, not an edit. Before adding it to `nuget.config`:

1. Record the decision in the decision register of an installed plugin that keeps one (for example an ADR), with
   the reason and the alternatives. Without a register, record it as an open choice in the tailoring's notes and
   stop there.
2. Once a person has accepted it, add the source to `nuget.config` and to `sources` with `origin: added` and the
   decision's identifier in `decision`.
3. With two or more sources, add `<packageSourceMapping>` in the same change (SEC-S4), then run `declared-sources`.
