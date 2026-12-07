# sec-skills

Claude Code plugin with skills for technical security decisions: access control, data protection, supply chain.

## Status

Version 0.1.0 is the empty, conformant skeleton: manifest, declaration, shared principles and CI. It ships no
skills yet. Planned skills:

| Skill | Topic |
|-------|-------|
| `access-control` | authentication, authorization, identity provider |
| `data-protection` | data protection, audit trail |
| `supply-chain` | where the code you run comes from |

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
pipx run --spec git+https://github.com/MrBogomips/filierai-hub@v0.1.0-rc.1 filierai-hub check plugin --root .
```

`PRINCIPLES.md` is a generated copy of the shared principles; regenerate it, never edit it. `filierai.yml`
declares the contract and the skills the plugin provides.

## License

MIT
