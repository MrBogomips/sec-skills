---
pinning: exact-version             # SEC-S1 variant: exact-version | bracketed | lock-file
sdk_roll_forward: latestFeature    # SEC-S5: the rollForward value global.json must have
sources:                           # SEC-S2, SEC-S3: one entry per allowed package source
  - {key: nuget.org, url: "https://api.nuget.org/v3/index.json", origin: setup, decision: null}
script: .sec-skills/scripts/supply_chain.py
script_version: "0.3.0"
---

# Supply chain tailoring

Written by the `supply-chain` skill of sec-skills. The front matter above is read by the checks in
`.sec-skills/scripts/supply_chain.py`. Change it through the skill: a source added later has `origin: added` and
the identifier of the decision that accepted it in `decision`.

## Notes
