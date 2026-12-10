#!/usr/bin/env python3
"""Supply chain survey and checks for .NET (NuGet) projects.

Part of the sec-skills plugin, skill supply-chain. The skill copies this file into the project at
.sec-skills/scripts/supply_chain.py, so that the checks run in CI without the plugin installed.
Standard library only, Python 3.9 or later.

    supply_chain.py survey [--root DIR] [--tailoring FILE] [--packages-dir DIR] [--out FILE]
    supply_chain.py check {pinned-versions|declared-sources|toolchain} [--root DIR] [--tailoring FILE]
    supply_chain.py select --since REF [--root DIR] [--tailoring FILE]

Exit status: 0 no findings on the rules verified (or survey written, or selection printed), 1 findings, 2 not run.
When HARNESS_TRACE_DIR names an absolute folder, every run appends one event to sec-skills.jsonl there.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import xml.parsers.expat
from dataclasses import dataclass, field
from pathlib import Path

SCRIPT_VERSION = "0.3.0"
PLUGIN_NAME, PLUGIN_VERSION = "sec-skills", "0.2.0"
SKILL_NAME, SCRIPT_PATH = "supply-chain", "skills/supply-chain/scripts/supply_chain.py"
TRACE_VARIABLE = "HARNESS_TRACE_DIR"
DEFAULT_TAILORING = ".sec-skills/supply-chain.md"
EXIT_CLEAN, EXIT_FINDINGS, EXIT_NOT_RUN = 0, 1, 2

SKIPPED_DIRS = {".git", "bin", "obj", "node_modules", ".venv", "venv", "__pycache__", "packages", ".sec-skills"}
PROJECT_SUFFIXES = (".csproj", ".fsproj", ".vbproj")
MSBUILD_FILES = ("directory.build.props", "directory.build.targets", "directory.packages.props")
OTHER_ECOSYSTEMS = {
    "package.json": "npm", "requirements.txt": "pip", "pyproject.toml": "python", "pipfile": "pipenv",
    "go.mod": "go", "pom.xml": "maven", "build.gradle": "gradle", "build.gradle.kts": "gradle",
    "cargo.toml": "cargo", "gemfile": "bundler", "composer.json": "composer", "dockerfile": "container image",
}
RULES = {
    "SEC-S1": ("medium", "Every direct dependency resolves to one version fixed in the repository."),
    "SEC-S2": ("medium", "Packages are restored only from sources declared in the tailoring."),
    "SEC-S3": ("medium", "A source added after setup cites the decision that accepted it."),
    "SEC-S4": ("high", "With more than one source, package source mapping assigns every source its packages."),
    "SEC-S5": ("low", "The SDK version and its roll-forward policy are fixed in global.json, as the tailoring records."),
}
CHECK_RULES = {
    "pinned-versions": ["SEC-S1"],
    "declared-sources": ["SEC-S2", "SEC-S3", "SEC-S4"],
    "toolchain": ["SEC-S5"],
}
NOT_COVERED = [
    "transitive dependencies (only what the repository declares directly is read)",
    "known vulnerabilities, SBOM and package signatures",
    "CI actions, container images and other build-time downloads",
    "the content and behaviour of the packages: a declared, pinned source is not a trusted one",
    "license obligations: licenses are reported as the package declares them, without judgement",
]


class NotRun(Exception):
    """The check cannot give an outcome: reported as not run, never as clean."""


# ---------------------------------------------------------------------------- XML with line numbers

@dataclass
class Node:
    tag: str
    attrs: dict
    line: int
    text: str = ""
    children: list = field(default_factory=list)

    def iter(self):
        yield self
        for child in self.children:
            yield from child.iter()

    def attr(self, name: str) -> str | None:
        for key, value in self.attrs.items():
            if key.lower() == name.lower():
                return value
        return None


def parse_xml(path: Path) -> Node:
    stack: list[Node] = []
    root: list[Node] = []
    parser = xml.parsers.expat.ParserCreate()

    def start(tag, attrs):
        node = Node(tag.split(":")[-1], dict(attrs), parser.CurrentLineNumber)
        (stack[-1].children if stack else root).append(node)
        stack.append(node)

    def end(_tag):
        stack.pop()

    def chars(data):
        if stack:
            stack[-1].text += data

    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, chars
    try:
        parser.Parse(path.read_bytes(), True)
    except xml.parsers.expat.ExpatError as exc:
        raise NotRun(f"{path.name}: not well-formed XML ({exc})") from exc
    return root[0]


# ---------------------------------------------------------------------------- tailoring

def _scalar(raw: str):
    raw = raw.strip()
    if raw in ("", "null", "~"):
        return None
    if raw in ("true", "false"):
        return raw == "true"
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    return raw


def _split_flow(body: str) -> list[str]:
    parts, depth, quote, cur = [], 0, None, ""
    for ch in body:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def _value(raw: str):
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        return [_value(p) for p in _split_flow(raw[1:-1])]
    if raw.startswith("{") and raw.endswith("}"):
        out = {}
        for part in _split_flow(raw[1:-1]):
            key, _, val = part.partition(":")
            out[key.strip()] = _value(val)
        return out
    return _scalar(raw)


def _strip_comment(line: str) -> str:
    quote = None
    for i, ch in enumerate(line):
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line.rstrip()


def read_tailoring(path: Path) -> tuple[dict, dict]:
    """Read the front matter subset the skill writes. Returns (values, line of each top-level key or list item)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        raise NotRun(f"{path}: no front matter")
    values, where, current = {}, {}, None
    for number, raw in enumerate(lines[1:], start=2):
        if raw.strip() == "---":
            return values, where
        line = _strip_comment(raw)
        if not line.strip():
            continue
        if line.startswith((" ", "\t")):
            if current and line.strip().startswith("- ") and isinstance(values.get(current), list):
                values[current].append(_value(line.strip()[2:]))
                where[(current, len(values[current]) - 1)] = number
            continue  # nested content of a key this script does not read (principle 12)
        match = re.match(r"^([A-Za-z_][\w-]*):(.*)$", line)
        if not match:
            raise NotRun(f"{path}:{number}: line not understood: {raw.strip()}")
        key, rest = match.group(1), match.group(2)
        where[key] = number
        if rest.strip():
            values[key], current = _value(rest), None
        else:
            values[key], current = [], key
    raise NotRun(f"{path}: front matter not closed")


# ---------------------------------------------------------------------------- repository reading

@dataclass
class Repo:
    root: Path
    projects: list = field(default_factory=list)
    msbuild: list = field(default_factory=list)
    configs: list = field(default_factory=list)
    global_json: Path | None = None
    tools: list = field(default_factory=list)
    others: list = field(default_factory=list)

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()


def scan(root: Path) -> Repo:
    repo = Repo(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIPPED_DIRS or d == ".config")
        for name in sorted(filenames):
            path, low = Path(dirpath) / name, name.lower()
            if low.endswith(PROJECT_SUFFIXES):
                repo.projects.append(path)
            elif low in MSBUILD_FILES:
                repo.msbuild.append(path)
            elif low == "nuget.config":
                repo.configs.append(path)
            elif low == "global.json" and Path(dirpath) == root:
                repo.global_json = path
            elif low == "dotnet-tools.json":
                repo.tools.append(path)
            elif low in OTHER_ECOSYSTEMS:
                repo.others.append((path, OTHER_ECOSYSTEMS[low]))
    return repo


def properties(repo: Repo) -> dict:
    props = {}
    for path in repo.msbuild + repo.projects:
        for node in parse_xml(path).iter():
            if node.tag == "PropertyGroup":
                for child in node.children:
                    props[child.tag] = child.text.strip()
    return props


def expand(value: str | None, props: dict) -> str | None:
    if value is None:
        return None
    return re.sub(r"\$\((\w+)\)", lambda m: props.get(m.group(1), m.group(0)), value)


def version_form(version: str | None) -> str:
    """How a NuGet version is written: none, property, floating, range, exact or plain."""
    if not version:
        return "none"
    if "$(" in version:
        return "property"
    if "*" in version:
        return "floating"
    if version.startswith(("[", "(")):
        inner = version.strip("[]()")
        return "exact" if version.startswith("[") and version.endswith("]") and "," not in inner else "range"
    return "plain"


@dataclass
class Dependency:
    kind: str
    name: str
    version: str | None
    where: str
    project: Path | None = None


def _central_versions(repo: Repo, props: dict) -> dict:
    out = {}
    for path in repo.msbuild:
        if path.name.lower() != "directory.packages.props":
            continue
        for node in parse_xml(path).iter():
            if node.tag == "PackageVersion" and node.attr("Include"):
                out[(path.parent, node.attr("Include").lower())] = (expand(node.attr("Version"), props),
                                                                  f"{repo.rel(path)}:{node.line}")
    return out


def _nearest_central(central: dict, project: Path, package: str):
    for folder in [project.parent, *project.parent.parents]:
        hit = central.get((folder, package.lower()))
        if hit:
            return hit
    return None


def dependencies(repo: Repo) -> list[Dependency]:
    props = properties(repo)
    central = _central_versions(repo, props)
    cpm = str(props.get("ManagePackageVersionsCentrally", "")).lower() == "true"
    deps: list[Dependency] = []
    for path in repo.projects + repo.msbuild:
        for node in parse_xml(path).iter():
            name = node.attr("Include")
            if node.tag not in ("PackageReference", "GlobalPackageReference") or not name:
                continue
            version = node.attr("VersionOverride") or node.attr("Version")
            version = version or next((c.text.strip() for c in node.children if c.tag == "Version"), None)
            where = f"{repo.rel(path)}:{node.line}"
            if not version and cpm:
                hit = _nearest_central(central, path, name)
                version, where = (hit[0], f"{where} (version at {hit[1]})") if hit else (None, where)
            kind = "global-package" if node.tag == "GlobalPackageReference" else "package"
            deps.append(Dependency(kind, name, expand(version, props), where, path))
    deps += _sdk_dependencies(repo)
    deps += _tool_dependencies(repo)
    return deps


def _line_of(path: Path, needle: str) -> int:
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if needle in line:
            return number
    return 1


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise NotRun(f"{path.name}: not valid JSON ({exc})") from exc


def _sdk_dependencies(repo: Repo) -> list[Dependency]:
    if not repo.global_json:
        return []
    data, rel = _load_json(repo.global_json), repo.rel(repo.global_json)
    out = []
    sdk = (data.get("sdk") or {}).get("version")
    if sdk:
        line = _line_of(repo.global_json, '"version"')
        out.append(Dependency("sdk", ".NET SDK", sdk, f"{rel}:{line}"))
    for name, version in (data.get("msbuild-sdks") or {}).items():
        out.append(Dependency("msbuild-sdk", name, version, f"{rel}:{_line_of(repo.global_json, name)}"))
    return out


def _tool_dependencies(repo: Repo) -> list[Dependency]:
    out = []
    for path in repo.tools:
        for name, tool in (_load_json(path).get("tools") or {}).items():
            out.append(Dependency("tool", name, tool.get("version"), f"{repo.rel(path)}:{_line_of(path, name)}"))
    return out


# ---------------------------------------------------------------------------- package sources

@dataclass
class Source:
    key: str
    url: str
    where: str


@dataclass
class Effective:
    sources: list
    cleared: bool
    mapping: dict          # source key -> patterns
    anchor: str | None = None       # path:line of the nearest <packageSources>, for findings
    replaced_by: str | None = None


def config_chain(repo: Repo, folder: Path) -> list[Path]:
    """nuget.config files that apply to a folder, from the repository root down to the folder."""
    chain = []
    for candidate in reversed([folder, *folder.parents]):
        if candidate == repo.root or repo.root in candidate.parents:
            chain += [c for c in repo.configs if c.parent == candidate]
    return chain


def read_config(repo: Repo, path: Path) -> tuple[bool, list[Source], dict, str]:
    cleared, sources, mapping, anchor = False, [], {}, f"{repo.rel(path)}:1"
    for node in parse_xml(path).iter():
        if node.tag == "packageSources":
            anchor = f"{repo.rel(path)}:{node.line}"
            for child in node.children:
                if child.tag == "clear":
                    cleared, sources = True, []
                elif child.tag == "add" and child.attr("key"):
                    sources.append(Source(child.attr("key"), child.attr("value") or "", f"{repo.rel(path)}:{child.line}"))
                elif child.tag == "remove":
                    sources = [s for s in sources if s.key != child.attr("key")]
        elif node.tag == "packageSourceMapping":
            for child in node.children:
                if child.tag == "packageSource" and child.attr("key"):
                    mapping[child.attr("key")] = [p.attr("pattern") for p in child.children if p.attr("pattern")]
    return cleared, sources, mapping, anchor


def effective_sources(repo: Repo, folder: Path, project: Path | None, props: dict) -> Effective:
    sources: dict = {}
    cleared, mapping, anchor = False, {}, None
    for path in config_chain(repo, folder):
        clear, found, mapped, anchor = read_config(repo, path)
        if clear:
            sources, cleared = {}, True
        sources.update({s.key: s for s in found})
        mapping.update(mapped)
    eff = Effective(list(sources.values()), cleared, mapping, anchor)
    if project is not None:
        for node in parse_xml(project).iter():
            if node.tag in ("RestoreSources", "RestoreAdditionalProjectSources") and node.text.strip():
                where = f"{repo.rel(project)}:{node.line}"
                urls = [Source(u, u, where) for u in expand(node.text.strip(), props).split(";") if u.strip()]
                if node.tag == "RestoreSources":
                    eff.sources, eff.cleared, eff.replaced_by = urls, True, where
                else:
                    eff.sources += urls
    return eff


def _norm(url: str) -> str:
    return url.strip().rstrip("/").lower()


def sources_for(dep: Dependency, eff: Effective) -> list[str]:
    if eff.mapping:
        patterns = {key: pats for key, pats in eff.mapping.items()}
        exact = [k for k, pats in patterns.items() if any(p.lower() == dep.name.lower() for p in pats)]
        if exact:
            return exact
        best, keys = -1, []
        for key, pats in patterns.items():
            for p in pats:
                if p.endswith("*") and dep.name.lower().startswith(p[:-1].lower()):
                    if len(p) > best:
                        best, keys = len(p), [key]
                    elif len(p) == best:
                        keys.append(key)
        return keys or ["(no mapping: restore fails)"]
    keys = [s.key for s in eff.sources]
    if not eff.cleared:
        keys.append("(machine-level sources)")
    return keys


# ---------------------------------------------------------------------------- licenses

def packages_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    return Path(os.environ.get("NUGET_PACKAGES") or Path.home() / ".nuget" / "packages")


def license_of(dep: Dependency, cache: Path) -> str:
    if dep.kind not in ("package", "global-package", "tool", "msbuild-sdk"):
        return "not read (toolchain)"
    if version_form(dep.version) not in ("plain", "exact"):
        return "not read (version not fixed)"
    version = dep.version.strip("[]").lower()
    nuspec = cache / dep.name.lower() / version / f"{dep.name.lower()}.nuspec"
    if not nuspec.is_file():
        return "not read (not in the local package cache)"
    try:
        node = parse_xml(nuspec)
    except NotRun:
        return "not read (nuspec not readable)"
    for item in node.iter():
        if item.tag == "license" and item.text.strip():
            kind = item.attr("type") or "expression"
            return item.text.strip() if kind == "expression" else f"{kind}: {item.text.strip()}"
    for item in node.iter():
        if item.tag == "licenseUrl" and item.text.strip():
            return f"url: {item.text.strip()}"
    return "none declared"


# ---------------------------------------------------------------------------- reports

def git_state(root: Path) -> str:
    try:
        sha = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True,
                               text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "not a git checkout"
    return f"{sha} (uncommitted changes)" if dirty else sha


def _cell(text) -> str:
    return str(text).replace("|", "\\|")


def _yaml_str(text) -> str:
    return json.dumps(text, ensure_ascii=False) if text is not None else "null"


def header(title: str, repo: Repo, tailoring: str) -> list[str]:
    return [f"# {title}", "",
            f"- Commit: {git_state(repo.root)}",
            f"- Date: {dt.date.today().isoformat()}",
            f"- Tailoring: {tailoring}",
            f"- Script: supply_chain.py {SCRIPT_VERSION}", ""]


def not_covered(repo: Repo) -> list[str]:
    lines = ["## Not covered", ""] + [f"- {item}" for item in NOT_COVERED]
    for path, eco in repo.others:
        lines.append(f"- {eco} dependencies declared in `{repo.rel(path)}`: ecosystem not supported, not read")
    return lines + [""]


def _home_relative(path: Path) -> str:
    for candidate, home in ((path, Path.home()), (path.resolve(), Path.home().resolve())):
        try:
            return "~/" + candidate.relative_to(home).as_posix()
        except ValueError:
            continue
    return path.as_posix()


def survey(repo: Repo, tailoring: str, cache: Path) -> str:
    deps = dependencies(repo)
    props = properties(repo)
    out = header("Supply chain survey", repo, tailoring) + not_covered(repo)
    read = [repo.rel(p) for p in repo.projects + repo.msbuild + repo.configs + repo.tools]
    if repo.global_json:
        read.append(repo.rel(repo.global_json))
    out += ["## Coverage", "", f"- Read in full: {', '.join(f'`{r}`' for r in read) or 'nothing'}",
            f"- Licenses read from the local package cache at `{_home_relative(cache)}`; a package not restored there is "
            "reported as not read.", ""]
    rows = []
    for dep in deps:
        if dep.project is not None:
            eff = effective_sources(repo, dep.project.parent, dep.project, props)
            srcs = sources_for(dep, eff)
        elif dep.kind in ("tool", "msbuild-sdk"):
            srcs = sources_for(dep, effective_sources(repo, repo.root, None, props))
        else:
            srcs = ["installed toolchain"]
        rows.append((dep, srcs, license_of(dep, cache)))
    out += ["## Direct dependencies", "",
            "| # | Kind | Name | Version | Form | Declared at | Sources | License |",
            "|---|---|---|---|---|---|---|---|"]
    for n, (dep, srcs, lic) in enumerate(rows, start=1):
        out.append(f"| {n} | {dep.kind} | {_cell(dep.name)} | {_cell(dep.version or '—')} | "
                   f"{version_form(dep.version)} | `{dep.where}` | {_cell(', '.join(srcs))} | {_cell(lic)} |")
    out += ["", "## Package sources", "", "| Key | URL | Declared at |", "|---|---|---|"]
    seen = set()
    for path in repo.configs:
        for src in read_config(repo, path)[1]:
            if (src.key, src.where) not in seen:
                seen.add((src.key, src.where))
                out.append(f"| {_cell(src.key)} | {_cell(src.url)} | `{src.where}` |")
    if not repo.configs:
        out.append("| — | no nuget.config in the repository: restore uses machine-level sources | — |")
    out += ["", "```yaml", f"survey: {{commit: {_yaml_str(git_state(repo.root))}, rows: {len(rows)}}}",
            "dependencies:" if rows else "dependencies: []"]
    for dep, srcs, lic in rows:
        out.append(f"  - {{kind: {dep.kind}, name: {_yaml_str(dep.name)}, version: {_yaml_str(dep.version)}, "
                   f"form: {version_form(dep.version)}, where: {_yaml_str(dep.where)}, "
                   f"sources: {json.dumps(srcs, ensure_ascii=False)}, license: {_yaml_str(lic)}}}")
    return "\n".join(out + ["```", ""])


@dataclass
class Finding:
    rule: str
    where: str
    text: str
    fix: str


PINNING_VARIANTS = ("exact-version", "bracketed", "lock-file")


def check_pinned(repo: Repo, tail: dict, _where: dict) -> list[Finding]:
    variant = tail.get("pinning") or "exact-version"
    if variant not in PINNING_VARIANTS:
        raise NotRun(f"pinning: unknown variant '{variant}' (use {', '.join(PINNING_VARIANTS)})")
    props = properties(repo)
    lock = str(props.get("RestorePackagesWithLockFile", "")).lower() == "true"
    locked = str(props.get("RestoreLockedMode", "")).lower() == "true"
    out = []
    for dep in dependencies(repo):
        if dep.kind == "sdk":
            continue  # SEC-S5
        form = version_form(dep.version)
        if variant == "lock-file" and dep.project is not None:
            if not (dep.project.parent / "packages.lock.json").is_file() or not lock or not locked:
                out.append(Finding("SEC-S1", dep.where, f"{dep.name}: the project has no lock file restored in "
                                   "locked mode", "set RestorePackagesWithLockFile and RestoreLockedMode to true "
                                   "and commit packages.lock.json"))
            continue
        if form == "exact" or (form == "plain" and variant != "bracketed"):
            continue
        reason = {"plain": f"bare version {dep.version} is a minimum in NuGet", "none": "no version", "property": f"version from an unresolved property ({dep.version})",
                  "floating": f"floating version {dep.version}", "range": f"version range {dep.version}"}[form]
        out.append(Finding("SEC-S1", dep.where, f"{dep.name}: {reason}", "write one exact version, e.g. [1.2.3]" if variant == "bracketed"
                           else "write one exact version, e.g. 1.2.3"))
    return out


def check_sources(repo: Repo, tail: dict, where: dict) -> list[Finding]:
    declared = tail.get("sources")
    if not isinstance(declared, list) or not declared:
        raise NotRun("sources: no declared source in the tailoring")
    urls = {_norm(s.get("url", "")): s for s in declared if isinstance(s, dict)}
    tail_rel = tail["_path"]
    out = []
    for i, src in enumerate(declared):
        if isinstance(src, dict) and src.get("origin") != "setup" and not src.get("decision"):
            out.append(Finding("SEC-S3", f"{tail_rel}:{where.get(('sources', i), 1)}",
                               f"source {src.get('key')} was added after setup without a decision",
                               "record the decision that accepted the source and cite its id in `decision`"))
    for path in repo.configs:
        for src in read_config(repo, path)[1]:
            if _norm(src.url) not in urls:
                out.append(Finding("SEC-S2", src.where, f"source {src.key} ({src.url}) is not declared",
                                   "remove it, or declare it in the tailoring with the decision that accepts it"))
    props = properties(repo)
    folders = [(p.parent, p) for p in repo.projects] or [(repo.root, None)]
    for folder, project in folders:
        eff = effective_sources(repo, folder, project, props)
        label = eff.anchor or f"{tail_rel}:{where.get('sources', 1)}"
        if not eff.cleared:
            out.append(Finding("SEC-S2", label, "restore also uses machine-level sources: no <clear/> in the "
                               "nuget.config files that apply", "add <clear/> as the first entry of <packageSources> "
                               "in the root nuget.config"))
        if eff.replaced_by:
            for src in eff.sources:
                if _norm(src.url) not in urls:
                    out.append(Finding("SEC-S2", src.where, f"source {src.url} is not declared",
                                       "remove it, or declare it in the tailoring"))
        keys = {s.key for s in eff.sources}
        if len(keys) > 1 and not (keys <= set(eff.mapping)):
            missing = sorted(keys - set(eff.mapping))
            out.append(Finding("SEC-S4", label, f"{len(keys)} sources and no package source mapping for "
                               f"{', '.join(missing)}", "add <packageSourceMapping> to the root nuget.config"))
    return _unique(out + _sources_in_scripts(repo))


SCRIPT_SUFFIXES = (".sh", ".ps1", ".cmd", ".bat", ".yml", ".yaml")
SOURCE_FLAG = re.compile(
    r"dotnet\s+nuget\s+(?:add|update)\s+source"
    r"|dotnet\s+(?:restore|build|publish|run|add|package|tool|new)\b.*\s--(?:add-)?source\b"
    r"|dotnet\s+(?:restore|add|package)\b.*\s-s\s", re.IGNORECASE)


def _sources_in_scripts(repo: Repo) -> list[Finding]:
    """Scripts and CI workflows that add a package source on the command line, outside nuget.config."""
    out = []
    for dirpath, dirnames, filenames in os.walk(repo.root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIPPED_DIRS)
        for name in sorted(filenames):
            if not name.lower().endswith(SCRIPT_SUFFIXES):
                continue
            path = Path(dirpath) / name
            text = path.read_text(encoding="utf-8", errors="replace")
            for number, line in enumerate(text.splitlines(), start=1):
                if SOURCE_FLAG.search(line):
                    out.append(Finding("SEC-S2", f"{repo.rel(path)}:{number}", "a command adds a package source "
                                       "outside nuget.config", "declare the source in nuget.config and the tailoring"))
    return out


def _unique(findings: list[Finding]) -> list[Finding]:
    seen, out = set(), []
    for f in findings:
        if (f.rule, f.where, f.text) not in seen:
            seen.add((f.rule, f.where, f.text))
            out.append(f)
    return out


def check_toolchain(repo: Repo, tail: dict, where: dict) -> list[Finding]:
    expected = tail.get("sdk_roll_forward")
    if not expected:
        raise NotRun("sdk_roll_forward: not recorded in the tailoring")
    if not repo.global_json:
        anchor = f"{tail['_path']}:{where.get('sdk_roll_forward', 1)}"
        return [Finding("SEC-S5", anchor, "no global.json at the repository root: the SDK is whatever is installed",
                        f"add global.json with sdk.version and rollForward {expected}")]
    data, rel = _load_json(repo.global_json), repo.rel(repo.global_json)
    sdk = data.get("sdk") or {}
    if not sdk.get("version"):
        return [Finding("SEC-S5", f"{rel}:1", "global.json does not fix sdk.version", "add sdk.version")]
    actual = sdk.get("rollForward") or "patch"
    if actual != expected:
        return [Finding("SEC-S5", f"{rel}:{_line_of(repo.global_json, 'rollForward')}",
                        f"rollForward is {actual}, the tailoring records {expected}",
                        f"set rollForward to {expected}, or change the tailoring with a decision")]
    return []


CHECKS = {"pinned-versions": check_pinned, "declared-sources": check_sources, "toolchain": check_toolchain}


def check_report(name: str, repo: Repo, tailoring: str, findings: list[Finding] | None, reason: str = "") -> str:
    rules = CHECK_RULES[name]
    out = header(f"Supply chain check: {name}", repo, tailoring) + not_covered(repo)
    out += ["## Rules", "", "Verified by this check:"] + [f"- {r} ({RULES[r][0]}): {RULES[r][1]}" for r in rules]
    out += ["", "Not verified by this check:"]
    out += [f"- {r}: see the check `{c}`" for c, rs in CHECK_RULES.items() if c != name for r in rs]
    out.append("")
    if findings is None:
        outcome = f"not run: {reason}"
    elif findings:
        outcome = "failed"
    else:
        outcome = "no findings on the rules verified"
    out += [f"Outcome: {outcome}", ""]
    if findings:
        out += ["## Findings", "", "| # | Severity | Rule | Where | Finding | Correction |", "|---|---|---|---|---|---|"]
        for n, f in enumerate(findings, start=1):
            out.append(f"| {n} | {RULES[f.rule][0]} | {f.rule} | `{f.where}` | {_cell(f.text)} | {_cell(f.fix)} |")
        out.append("")
    found = findings or []
    counts = {s: sum(1 for f in found if RULES[f.rule][0] == s) for s in ("high", "medium", "low")}
    out += ["```yaml", "findings:" if found else "findings: []"]
    out += [f"  - {{n: {n}, source: check, severity: {RULES[f.rule][0]}, rule: {f.rule}, "
            f"where: {_yaml_str(f.where)}, waived_by: null}}" for n, f in enumerate(found, start=1)]
    out += [f"verdict: {{high: {counts['high']}, medium: {counts['medium']}, low: {counts['low']}}}",
            f"not_run: [{name}]" if findings is None else "not_run: []", "```", ""]
    return "\n".join(out)


# ---------------------------------------------------------------------------- check selection

LOCK_FILE = "packages.lock.json"
SELECT_ALL_PREFIX = ".sec-skills/"   # the tailoring and the script copy: a change there can change every check


def _reads(check: str, rel: str) -> bool:
    """Whether a check reads this path: the checks read nothing else, so other paths cannot change their outcome."""
    name = rel.rsplit("/", 1)[-1].lower()
    msbuild = name.endswith(PROJECT_SUFFIXES) or name in MSBUILD_FILES
    if check == "pinned-versions":
        return msbuild or name in ("global.json", "dotnet-tools.json", LOCK_FILE)
    if check == "declared-sources":
        return msbuild or name == "nuget.config" or name.endswith(SCRIPT_SUFFIXES)
    return name == "global.json"


def changed_files(root: Path, since: str) -> list[str] | None:
    """Paths changed since a ref, working tree and untracked files included; None when git cannot tell."""
    try:
        diff = subprocess.run(["git", "-C", str(root), "diff", "--name-only", "--no-renames", since, "--"],
                              capture_output=True, text=True, check=True).stdout
        new = subprocess.run(["git", "-C", str(root), "ls-files", "--others", "--exclude-standard"],
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return sorted({line for line in (diff + new).splitlines() if line})


def select(root: Path, since: str, tailoring: str) -> dict:
    """Which checks the change since a ref needs (EFF-1). Anything uncertain selects every check."""
    changed = changed_files(root, since)
    if changed is None:
        return {**{c: True for c in CHECKS}, "reason": f"diff not computed against {since}: every check runs"}
    if any(f.startswith(SELECT_ALL_PREFIX) or f == tailoring for f in changed):
        return {**{c: True for c in CHECKS}, "reason": "tailoring or script copy changed: every check runs"}
    chosen = {c: any(_reads(c, f) for f in changed) for c in CHECKS}
    read = sum(1 for f in changed if any(_reads(c, f) for c in CHECKS))
    return {**chosen, "reason": f"{len(changed)} files changed since {since}, {read} read by the checks"}


# ---------------------------------------------------------------------------- execution traces

def write_trace(start: dt.datetime, elapsed_ms: int, code: int, extra: dict) -> None:
    """Append one event to $HARNESS_TRACE_DIR/sec-skills.jsonl. A trace that cannot be written is dropped."""
    folder = os.environ.get(TRACE_VARIABLE, "")
    if not folder or not os.path.isabs(folder):
        return
    outcome = {EXIT_CLEAN: "ok", EXIT_FINDINGS: "failed"}.get(code, "not_run")
    event = {"plugin": PLUGIN_NAME, "version": PLUGIN_VERSION, "skill": SKILL_NAME, "script": SCRIPT_PATH,
             "start": start.strftime("%Y-%m-%dT%H:%M:%S.") + f"{start.microsecond // 1000:03d}Z",
             "duration_ms": elapsed_ms, "outcome": outcome, **extra}
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{PLUGIN_NAME}.jsonl"), "ab") as trace:
            trace.write(json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n")
    except Exception:  # noqa: BLE001 - the trace never changes what the script does
        return


# ---------------------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    start, clock = dt.datetime.now(dt.timezone.utc), time.monotonic()
    args = parse_args(argv)
    code = run(args)
    extra = {"command": args.command, **({"check": args.name} if args.command == "check" else {})}
    write_trace(start, int((time.monotonic() - clock) * 1000), code, extra)
    return code


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("survey", help="describe the direct dependencies, without judging")
    s.add_argument("--packages-dir", help="NuGet global packages folder (default: NUGET_PACKAGES or ~/.nuget/packages)")
    s.add_argument("--out", help="write the report to this file instead of standard output")
    c = sub.add_parser("check", help="run one check")
    c.add_argument("name", choices=sorted(CHECKS))
    e = sub.add_parser("select", help="say which checks the change since a ref needs, as name=true|false lines")
    e.add_argument("--since", required=True, help="git ref of the last verification, e.g. the pull request's base")
    for p in (s, c, e):
        p.add_argument("--root", default=".", help="project root (default: current folder)")
        p.add_argument("--tailoring", default=DEFAULT_TAILORING, help=f"tailoring file (default: {DEFAULT_TAILORING})")
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if args.command == "select":
        sys.stdout.write("".join(f"{k}={str(v).lower() if isinstance(v, bool) else v}\n"
                                 for k, v in select(root, args.since, args.tailoring).items()))
        return EXIT_CLEAN
    tail_path = (root / args.tailoring) if not Path(args.tailoring).is_absolute() else Path(args.tailoring)
    tail_label = args.tailoring if tail_path.is_file() else "none"
    repo = scan(root)
    if args.command == "survey":
        try:
            text = survey(repo, tail_label, packages_dir(args.packages_dir))
        except NotRun as exc:
            print(f"survey not run: {exc}", file=sys.stderr)
            return EXIT_NOT_RUN
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return EXIT_CLEAN
    try:
        if not tail_path.is_file():
            raise NotRun(f"tailoring file {args.tailoring} not found")
        if not repo.projects:
            raise NotRun("no .NET project file found")
        tail, where = read_tailoring(tail_path)
        tail["_path"] = args.tailoring
        findings = CHECKS[args.name](repo, tail, where)
    except NotRun as exc:
        sys.stdout.write(check_report(args.name, repo, tail_label, None, str(exc)))
        return EXIT_NOT_RUN
    sys.stdout.write(check_report(args.name, repo, tail_label, findings))
    return EXIT_FINDINGS if findings else EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
