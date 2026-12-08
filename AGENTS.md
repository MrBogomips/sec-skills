# AGENTS.md

This file provides guidance to coding agents working in this repository. `CLAUDE.md` is a symbolic link to it.

## Project

`sec-skills` is a Claude Code **plugin** for technical security decisions: access control, data protection and
supply chain. The product is skill content (Markdown instructions plus bundled references and scripts), not an
application: there is no build step. It ships the `supply-chain` skill; `access-control` and `data-protection`
are planned.

## Layout

- `.claude-plugin/plugin.json`: plugin manifest. Its version is the plugin's release version.
- `skills/<skill-name>/SKILL.md`: one directory per skill. The frontmatter `name` matches the directory name.
- `filierai.yml`: the plugin's declaration (contract, principles and taxonomy versions, skills). Keep it in step
  with the skills that exist.
- `PRINCIPLES.md`: generated copy of the shared principles. Never edit it by hand; regenerate it (see below).
- `.github/workflows/conformance.yml`: CI that validates the manifest and runs the conformance checks.

## Rules

- The plugin works on its own. No file may name or depend on any tool that consumes its output. The only
  allowed mentions are the file name `filierai.yml` and the hub tool `filierai-hub`.
- Skills and agents are generic: no project names, client names or project-specific identifiers.
- The repository is public and in English. Do not commit local paths or working notes.
- No attribution to AI tools or models in commits, pull requests, comments or documents.

## Commands

```sh
claude plugin validate .
pipx run --spec git+https://github.com/MrBogomips/filierai-hub@v0.2.0 filierai-hub check plugin --root .
pipx run --spec git+https://github.com/MrBogomips/filierai-hub@v0.2.0 filierai-hub generate principles --out PRINCIPLES.md
python3 -m unittest discover -s tests/supply_chain
```

Use the same hub tag in the CI workflow and in these commands.

## Git

Work on a `feature/<slug>` or `fix/<slug>` branch and open a pull request on `main`. Use conventional commit
messages (`feat`, `fix`, `docs`, `chore`, `ci`).
