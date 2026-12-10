# Supply chain rule catalog

Rules of the `supply-chain` skill, prefix `SEC-S`. Each rule has a stable identifier and a fixed severity: a review
or a check cites them and never changes the severity. The tailoring file chooses a rule's variant; it never waives a
rule. An exception is a decision accepted by a person in the project's decision register.

Severity: **high** lets a third party change the code that runs without any change in the repository; **medium**
lets the code that runs change without a reviewed change in the repository; **low** leaves a build input to the
machine that runs it.

This version covers .NET projects restored with NuGet.

The checks realize the efficiency patterns EFF-1 (selection by blast radius) and EFF-4 (repetitive work goes to
scripts): on a pull request a check runs only when a file it reads changed, and every check runs in full on a
schedule and on the integration branch.

## SEC-S1 · medium

Every direct dependency resolves to one version fixed in the repository.

- **Applies to:** `PackageReference`, `GlobalPackageReference`, `PackageVersion` under central package management
  and `VersionOverride`, in project files and `Directory.*.props` files; `msbuild-sdks` in `global.json`; local
  tools in `dotnet-tools.json`.
- **Does not apply to:** transitive dependencies, except with the `lock-file` variant; the SDK (SEC-S5);
  `ProjectReference`.
- **Variants** (tailoring key `pinning`):
  - `exact-version` (default): `1.2.3` or `[1.2.3]`. NuGet restores the lowest version that satisfies the
    reference, so a bare version restores that version as long as the source still has it.
  - `bracketed`: only `[1.2.3]`. A bare version is a minimum: if that version disappears from the source, restore
    moves up without any change in the repository.
  - `lock-file`: every project with packages commits `packages.lock.json`, and `RestorePackagesWithLockFile` and
    `RestoreLockedMode` are `true`. This also fixes transitive dependencies; a floating version is allowed because
    the lock file fixes what it resolves to.
- **Verified by:** check `pinned-versions`, selected by the diff on a pull request and run in full on a schedule
  (EFF-1, EFF-4).

## SEC-S2 · medium

Packages are restored only from sources declared in the tailoring.

- **Applies to:** every `nuget.config` in the repository; `RestoreSources` and `RestoreAdditionalProjectSources` in
  MSBuild files; source options on `dotnet` command lines in scripts and CI workflows. The root `nuget.config`
  starts its `<packageSources>` with `<clear />`: without it, the user's and the machine's sources apply too, and
  they differ from one machine to the next.
- **Does not apply to:** the offline folders the SDK adds by itself; credentials for a source, which belong to the
  project's secrets and configuration.
- **Variants:** none.
- **Verified by:** check `declared-sources`, selected by the diff on a pull request and run in full on a
  schedule (EFF-1, EFF-4).

## SEC-S3 · medium

A source added after setup cites the decision that accepted it.

- **Applies to:** entries of `sources` in the tailoring whose `origin` is not `setup`.
- **Does not apply to:** sources recorded when the tailoring was created (`origin: setup`): they describe what the
  project already used.
- **Variants:** none.
- **Verified by:** check `declared-sources` (EFF-1, EFF-4), for the presence of the `decision` field. Reviewer
  criterion for the rest: the cited identifier resolves to a decision with status accepted in the project's decision
  register.

## SEC-S4 · high

With more than one source, package source mapping assigns every source its packages.

- **Applies to:** every project whose effective sources, after `<clear />`, `<remove>` and the MSBuild properties,
  are two or more.
- **Does not apply to:** a project restored from a single source.
- **Variants:** none.
- **Verified by:** check `declared-sources` (EFF-1, EFF-4): every effective source has an entry in
  `<packageSourceMapping>`.
- **Why high:** without mapping, NuGet takes a package from any source that has it, so a package published on a
  public source under an internal package's name can replace it.

## SEC-S5 · low

The SDK version and its roll-forward policy are fixed in global.json, as the tailoring records.

- **Applies to:** the `global.json` at the repository root.
- **Does not apply to:** the runtime installed where the application runs; container base images.
- **Variants** (tailoring key `sdk_roll_forward`): any `rollForward` value of `global.json` (`patch`, `feature`,
  `minor`, `major`, `latestPatch`, `latestFeature`, `latestMinor`, `latestMajor`, `disable`). Without
  `rollForward`, `global.json` means `patch`.
- **Verified by:** check `toolchain`, selected by the diff on a pull request and run in full on a schedule
  (EFF-1, EFF-4).
