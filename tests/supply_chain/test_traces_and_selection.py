"""Execution traces and check selection of supply_chain.py. Run: python3 -m unittest discover -s tests/supply_chain"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_supply_chain import Case, project, sc

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
TRACE_FIELDS = {"plugin", "version", "skill", "script", "start", "duration_ms", "outcome"}


class Traces(Case):
    def setUp(self):
        super().setUp()
        self.traces = self.root / "traces" / "nested"
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />'))

    def events(self) -> list[dict]:
        data = (self.traces / "sec-skills.jsonl").read_bytes()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        return [json.loads(line) for line in data.decode("utf-8").split("\n")[:-1]]

    def run_traced(self, *args: str, trace_dir: str | None = None) -> tuple[int, str]:
        value = str(self.traces) if trace_dir is None else trace_dir
        with mock.patch.dict(os.environ, {"HARNESS_TRACE_DIR": value}):
            return self.run_cli(*args)

    def test_no_variable_writes_nothing(self):
        for value in ("", "relative/folder"):
            with self.subTest(value=value):
                self.run_traced("check", "toolchain", trace_dir=value)
                self.assertFalse((self.root / "traces").exists())
                self.assertFalse(Path(value or "x").exists())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.run_cli("check", "toolchain")
        self.assertFalse((self.root / "traces").exists())

    def test_one_event_per_run_with_the_contract_fields(self):
        self.run_traced("check", "toolchain")
        self.run_traced("check", "pinned-versions")
        events = self.events()
        self.assertEqual(len(events), 2)
        for event in events:
            self.assertLessEqual(TRACE_FIELDS, set(event))
            self.assertEqual(event["plugin"], "sec-skills")
            self.assertEqual(event["version"], sc.PLUGIN_VERSION)
            self.assertEqual(event["skill"], "supply-chain")
            self.assertEqual(event["script"], "skills/supply-chain/scripts/supply_chain.py")
            self.assertRegex(event["start"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
            self.assertIsInstance(event["duration_ms"], int)
            self.assertGreaterEqual(event["duration_ms"], 0)
        self.assertEqual([e["check"] for e in events], ["toolchain", "pinned-versions"])

    def test_outcome_follows_the_exit_status(self):
        self.assertEqual(self.run_traced("check", "toolchain")[0], sc.EXIT_CLEAN)
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.*" />'))
        self.assertEqual(self.run_traced("check", "pinned-versions")[0], sc.EXIT_FINDINGS)
        (self.root / ".sec-skills" / "supply-chain.md").unlink()
        self.assertEqual(self.run_traced("check", "toolchain")[0], sc.EXIT_NOT_RUN)
        self.assertEqual([e["outcome"] for e in self.events()], ["ok", "failed", "not_run"])

    def test_event_holds_no_project_content(self):
        self.run_traced("check", "declared-sources")
        line = (self.traces / "sec-skills.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), line)
        self.assertNotIn("nuget.org", line)

    def test_existing_events_are_kept(self):
        self.traces.mkdir(parents=True)
        (self.traces / "sec-skills.jsonl").write_bytes(b'{"plugin": "sec-skills", "earlier": true}\n')
        self.run_traced("check", "toolchain")
        self.assertEqual(len(self.events()), 2)
        self.assertTrue(self.events()[0]["earlier"])

    def test_a_trace_that_cannot_be_written_changes_nothing(self):
        blocker = self.root / "traces"
        blocker.write_text("a file where the folder should be", encoding="utf-8")
        expected = self.run_cli("check", "toolchain")
        self.assertEqual(self.run_traced("check", "toolchain", trace_dir=str(blocker / "x")), expected)

    def test_plugin_version_matches_the_manifest(self):
        manifest = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(sc.PLUGIN_NAME, manifest["name"])
        self.assertEqual(sc.PLUGIN_VERSION, manifest["version"])


@unittest.skipUnless(shutil.which("git"), "git not installed")
class Selection(Case):
    def setUp(self):
        super().setUp()
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.3" />'))
        self.write("docs/guide.md", "# Guide\n")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "base")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def select(self, since: str = "HEAD") -> tuple[int, dict]:
        code, out = self.run_cli("select", "--since", since)
        return code, dict(re.findall(r"^([\w-]+)=(.*)$", out, re.MULTILINE))

    def selected(self, values: dict) -> set:
        return {c for c in sc.CHECKS if values[c] == "true"}

    def test_nothing_changed_selects_nothing(self):
        code, values = self.select()
        self.assertEqual(code, sc.EXIT_CLEAN)
        self.assertEqual(self.selected(values), set())

    def test_documentation_change_selects_nothing(self):
        self.write("docs/guide.md", "# Guide, revised\n")
        self.assertEqual(self.selected(self.select()[1]), set())

    def test_project_file_selects_the_checks_that_read_it(self):
        self.write("src/App/App.csproj", project('<PackageReference Include="A" Version="1.2.4" />'))
        self.assertEqual(self.selected(self.select()[1]), {"pinned-versions", "declared-sources"})

    def test_lock_file_global_json_and_config(self):
        cases = {"src/App/packages.lock.json": {"pinned-versions"},
                 "global.json": {"pinned-versions", "toolchain"},
                 "nuget.config": {"declared-sources"},
                 "build/restore.sh": {"declared-sources"}}
        for rel, expected in cases.items():
            with self.subTest(rel=rel):
                self.git("reset", "-q", "--hard")
                self.git("clean", "-qfd")
                self.write(rel, "{}\n" if rel.endswith(".json") else "x\n")
                self.assertEqual(self.selected(self.select()[1]), expected)

    def test_deleted_manifest_is_a_change(self):
        (self.root / "src" / "App" / "App.csproj").unlink()
        self.assertIn("pinned-versions", self.selected(self.select()[1]))

    def test_tailoring_or_script_change_selects_everything(self):
        for rel in (".sec-skills/supply-chain.md", ".sec-skills/scripts/supply_chain.py"):
            with self.subTest(rel=rel):
                self.git("reset", "-q", "--hard")
                self.git("clean", "-qfd")
                self.write(rel, (self.root / rel).read_text(encoding="utf-8") + "\n" if (self.root / rel).exists()
                           else "# copy\n")
                self.assertEqual(self.selected(self.select()[1]), set(sc.CHECKS))

    def test_unknown_ref_selects_everything(self):
        code, values = self.select("no-such-ref")
        self.assertEqual(code, sc.EXIT_CLEAN)
        self.assertEqual(self.selected(values), set(sc.CHECKS))
        self.assertIn("diff not computed", values["reason"])

    def test_output_is_key_value_lines_only(self):
        out = self.run_cli("select", "--since", "HEAD")[1]
        for line in out.splitlines():
            self.assertRegex(line, r"^[\w-]+=[^\n]*$")


if __name__ == "__main__":
    unittest.main()
