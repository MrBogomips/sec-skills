"""Tests of skills/supply-chain/scripts/supply_chain.py. Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import contextlib
import io
import re
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "supply-chain" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import supply_chain as sc  # noqa: E402

NUGET_ORG = "https://api.nuget.org/v3/index.json"
CONFIG = f"""<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <packageSources>
    <clear />
    <add key="nuget.org" value="{NUGET_ORG}" />
  </packageSources>
</configuration>
"""
TAILORING = f"""---
pinning: exact-version   # variant of SEC-S1
sdk_roll_forward: latestFeature
sources:
  - {{key: nuget.org, url: "{NUGET_ORG}", origin: setup, decision: null}}
---

# Notes
"""


def project(*refs: str, extra: str = "") -> str:
    items = "\n".join(f"    {r}" for r in refs)
    return f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>
  {extra}
  <ItemGroup>
{items}
  </ItemGroup>
</Project>
"""


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("nuget.config", CONFIG)
        self.write(".sec-skills/supply-chain.md", TAILORING)
        self.write("global.json", '{\n  "sdk": {\n    "version": "10.0.100",\n    "rollForward": "latestFeature"\n  }\n}\n')

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")
        return path

    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = sc.main([*args, "--root", str(self.root)])
        return code, out.getvalue()


class VersionForm(unittest.TestCase):
    def test_forms(self):
        cases = {None: "none", "": "none", "1.2.3": "plain", "[1.2.3]": "exact", "1.*": "floating",
                 "[1.0,2.0)": "range", "(1.0,)": "range", "$(XunitVersion)": "property", "[1.0, ]": "range"}
        for version, form in cases.items():
            with self.subTest(version=version):
                self.assertEqual(sc.version_form(version), form)


class PinnedVersions(Case):
    def test_plain_and_exact_versions_give_no_finding(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />',
                                                 '<PackageReference Include="B" Version="[2.0.0]" />'))
        code, out = self.run_cli("check", "pinned-versions")
        self.assertEqual(code, sc.EXIT_CLEAN)
        self.assertIn("Outcome: no findings on the rules verified", out)
        self.assertNotRegex(out.lower(), r"\bpass(ed)?\b|\bgreen\b")

    def test_floating_range_and_missing_versions_are_findings_with_line(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.*" />',
                                                 '<PackageReference Include="B" Version="[1.0,2.0)" />',
                                                 '<PackageReference Include="C" />'))
        code, out = self.run_cli("check", "pinned-versions")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn("Outcome: failed", out)
        self.assertIn('where: "src/App/App.csproj:5"', out)
        self.assertEqual(out.count("rule: SEC-S1"), 3)
        self.assertIn("verdict: {high: 0, medium: 3, low: 0}", out)

    def test_property_versions_are_resolved(self):
        props = "<PropertyGroup><XunitVersion>4.0.4</XunitVersion></PropertyGroup>"
        self.write("src/App/App.csproj", project('<PackageReference Include="xunit.v3" Version="$(XunitVersion)" />',
                                                 extra=props))
        self.assertEqual(self.run_cli("check", "pinned-versions")[0], sc.EXIT_CLEAN)

    def test_central_package_management(self):
        self.write("Directory.Packages.props", """<Project>
  <PropertyGroup><ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally></PropertyGroup>
  <ItemGroup><PackageVersion Include="A" Version="1.*" /></ItemGroup>
</Project>
""")
        self.write("src/App/App.csproj", project('<PackageReference Include="A" />'))
        code, out = self.run_cli("check", "pinned-versions")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn("version at Directory.Packages.props:3", out)

    def test_lock_file_variant(self):
        self.write(".sec-skills/supply-chain.md", TAILORING.replace("exact-version", "lock-file"))
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.*" />'))
        self.assertEqual(self.run_cli("check", "pinned-versions")[0], sc.EXIT_FINDINGS)
        self.write("Directory.Build.props", "<Project><PropertyGroup><RestorePackagesWithLockFile>true"
                   "</RestorePackagesWithLockFile><RestoreLockedMode>true</RestoreLockedMode></PropertyGroup></Project>")
        self.write("src/App/packages.lock.json", "{}")
        self.assertEqual(self.run_cli("check", "pinned-versions")[0], sc.EXIT_CLEAN)


class DeclaredSources(Case):
    def setUp(self):
        super().setUp()
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />'))

    def test_declared_source_gives_no_finding(self):
        self.assertEqual(self.run_cli("check", "declared-sources")[0], sc.EXIT_CLEAN)

    def test_undeclared_source_is_a_finding_at_its_line(self):
        self.write("nuget.config", CONFIG.replace("</packageSources>",
                   '  <add key="other" value="https://other.example/v3/index.json" />\n  </packageSources>'))
        code, out = self.run_cli("check", "declared-sources")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn('rule: SEC-S2, where: "nuget.config:6"', out)
        self.assertIn("rule: SEC-S4", out)  # two sources, no mapping

    def test_missing_clear_lets_machine_sources_in(self):
        self.write("nuget.config", CONFIG.replace("    <clear />\n", ""))
        code, out = self.run_cli("check", "declared-sources")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn("machine-level sources", out)

    def test_source_added_after_setup_needs_a_decision(self):
        extra = '  - {key: mirror, url: "https://mirror.example/v3/index.json", origin: added, decision: null}\n'
        self.write(".sec-skills/supply-chain.md", TAILORING.replace("---\n\n# Notes", extra + "---\n\n# Notes"))
        code, out = self.run_cli("check", "declared-sources")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn('rule: SEC-S3, where: ".sec-skills/supply-chain.md:6"', out)

    def test_mapping_covers_two_sources(self):
        mapping = """  <packageSourceMapping>
    <packageSource key="nuget.org"><package pattern="*" /></packageSource>
    <packageSource key="mirror"><package pattern="Contoso.*" /></packageSource>
  </packageSourceMapping>
</configuration>"""
        cfg = CONFIG.replace("</packageSources>", '  <add key="mirror" value="https://mirror.example/v3/index.json" />'
                             "\n  </packageSources>").replace("</configuration>", mapping)
        self.write("nuget.config", cfg)
        extra = ('  - {key: mirror, url: "https://mirror.example/v3/index.json", origin: added, decision: ADR-12}\n')
        self.write(".sec-skills/supply-chain.md", TAILORING.replace("---\n\n# Notes", extra + "---\n\n# Notes"))
        code, out = self.run_cli("check", "declared-sources")
        self.assertEqual(code, sc.EXIT_CLEAN, out)

    def test_source_on_the_command_line_is_a_finding(self):
        self.write(".github/workflows/ci.yml", "steps:\n  - run: dotnet restore --source https://x.example/v3/index.json\n")
        code, out = self.run_cli("check", "declared-sources")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn('where: ".github/workflows/ci.yml:2"', out)

    def test_restore_sources_property_is_read(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />',
                   extra="<PropertyGroup><RestoreSources>https://x.example/v3/index.json</RestoreSources></PropertyGroup>"))
        code, out = self.run_cli("check", "declared-sources")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn("https://x.example/v3/index.json is not declared", out)


class Toolchain(Case):
    def setUp(self):
        super().setUp()
        self.write("src/App/App.csproj", project())

    def test_matching_policy(self):
        self.assertEqual(self.run_cli("check", "toolchain")[0], sc.EXIT_CLEAN)

    def test_default_roll_forward_is_patch(self):
        self.write("global.json", '{"sdk": {"version": "10.0.100"}}')
        code, out = self.run_cli("check", "toolchain")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertIn("rollForward is patch", out)

    def test_missing_global_json(self):
        (self.root / "global.json").unlink()
        self.assertEqual(self.run_cli("check", "toolchain")[0], sc.EXIT_FINDINGS)


class NotRun(Case):
    def test_missing_tailoring_is_not_run(self):
        self.write("src/App/App.csproj", project())
        (self.root / ".sec-skills/supply-chain.md").unlink()
        code, out = self.run_cli("check", "pinned-versions")
        self.assertEqual(code, sc.EXIT_NOT_RUN)
        self.assertIn("Outcome: not run", out)
        self.assertIn("not_run: [pinned-versions]", out)

    def test_no_project_is_not_run(self):
        self.assertEqual(self.run_cli("check", "declared-sources")[0], sc.EXIT_NOT_RUN)

    def test_broken_xml_is_not_run(self):
        self.write("src/App/App.csproj", "<Project>")
        self.assertEqual(self.run_cli("check", "pinned-versions")[0], sc.EXIT_NOT_RUN)

    def test_unknown_variant_is_not_run(self):
        self.write("src/App/App.csproj", project())
        self.write(".sec-skills/supply-chain.md", TAILORING.replace("exact-version", "whatever"))
        self.assertEqual(self.run_cli("check", "pinned-versions")[0], sc.EXIT_NOT_RUN)

    def test_missing_roll_forward_is_not_run(self):
        self.write("src/App/App.csproj", project())
        self.write(".sec-skills/supply-chain.md", TAILORING.replace("sdk_roll_forward: latestFeature\n", ""))
        self.assertEqual(self.run_cli("check", "toolchain")[0], sc.EXIT_NOT_RUN)


class Formats(Case):
    def test_unknown_nested_keys_in_the_tailoring_are_ignored(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />'))
        extra = "consumer_notes:\n  owner: team-a\n  tags:\n    - x\n"
        self.write(".sec-skills/supply-chain.md", TAILORING.replace("sources:", extra + "sources:"))
        self.assertEqual(self.run_cli("check", "declared-sources")[0], sc.EXIT_CLEAN)

    def test_short_flags_that_are_not_sources_are_ignored(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />'))
        self.write("check.sh", "dotnet test -s test.runsettings\ndotnet pack -s -o out\n")
        self.assertEqual(self.run_cli("check", "declared-sources")[0], sc.EXIT_CLEAN)
        self.write("check.sh", "dotnet restore -s https://x.example/v3/index.json\n")
        self.assertEqual(self.run_cli("check", "declared-sources")[0], sc.EXIT_FINDINGS)

    def test_bracketed_variant_rejects_bare_versions(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />',
                                                 '<PackageReference Include="B" Version="[1.2.3]" />'))
        self.write(".sec-skills/supply-chain.md", TAILORING.replace("exact-version", "bracketed"))
        code, out = self.run_cli("check", "pinned-versions")
        self.assertEqual(code, sc.EXIT_FINDINGS)
        self.assertEqual(out.count("rule: SEC-S1"), 1)

    def test_every_finding_has_a_path_and_a_line(self):
        self.write("nuget.config", CONFIG.replace("    <clear />\n", "").replace(
            "</packageSources>", '  <add key="b" value="https://b.example/v3/index.json" />\n  </packageSources>'))
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.*" />'))
        (self.root / "global.json").unlink()
        for check in sc.CHECKS:
            out = self.run_cli("check", check)[1]
            for where in re.findall(r'where: "([^"]+)"', out):
                self.assertRegex(where, r"^[^\s:]+:\d+", f"{check}: {where}")


class CatalogInStep(unittest.TestCase):
    """The rule catalog and the list of checks say the same as the script."""

    SKILL = SCRIPTS.parent

    def test_rules_match_the_catalog(self):
        text = (self.SKILL / "references" / "rules.md").read_text(encoding="utf-8")
        found = re.findall(r"^## (SEC-S\d+) · (\w+)\n\n(.+)$", text, re.MULTILINE)
        self.assertEqual({r: (sev, txt) for r, sev, txt in found}, sc.RULES)

    def test_checks_match_the_list(self):
        text = (self.SKILL / "references" / "checks.md").read_text(encoding="utf-8")
        front = text.split("---")[1]
        ids = re.findall(r"- id: ([\w-]+)\n\s+run: \"([^\"]+)\"\n\s+rules: \[([^\]]*)\]", front)
        self.assertEqual({i: [r.strip() for r in rules.split(",")] for i, _, rules in ids}, sc.CHECK_RULES)
        for i, run, _ in ids:
            self.assertEqual(run, f"python3 .sec-skills/scripts/supply_chain.py check {i}")

    def test_template_is_read_by_the_script(self):
        values, _ = sc.read_tailoring(self.SKILL / "assets" / "supply-chain.md")
        self.assertIn(values["pinning"], sc.PINNING_VARIANTS)
        self.assertEqual(values["script_version"], sc.SCRIPT_VERSION)


class Survey(Case):
    def test_rows_licenses_and_uncovered_ecosystems(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="Foo" Version="1.2.3" />',
                                                 '<PackageReference Include="Bar" Version="2.*" />'))
        self.write("web/package.json", "{}")
        cache = self.root / "cache"
        nuspec = '<package><metadata><license type="expression">MIT</license></metadata></package>'
        (cache / "foo" / "1.2.3").mkdir(parents=True)
        (cache / "foo" / "1.2.3" / "foo.nuspec").write_text(nuspec, encoding="utf-8")
        code, out = self.run_cli("survey", "--packages-dir", str(cache))
        self.assertEqual(code, sc.EXIT_CLEAN)
        self.assertLess(out.index("## Not covered"), out.index("## Direct dependencies"))
        self.assertIn("npm dependencies declared in `web/package.json`", out)
        self.assertIn('name: "Foo", version: "1.2.3", form: plain', out)
        self.assertIn('license: "MIT"', out)
        self.assertIn('license: "not read (version not fixed)"', out)
        self.assertIn("survey: {commit:", out)
        for word in ("severity", "finding", "SEC-S"):
            self.assertNotIn(word, out)


if __name__ == "__main__":
    unittest.main()
