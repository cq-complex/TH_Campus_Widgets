"""Exercise failure paths in temporary files, without loading the application."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import project_status as status
import verify_handoff as check


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app, self.pets = self.root / "app", self.root / "pets"
        self.current = self.root / "fixture"
        self.current.mkdir()
        for name in check.REQUIRED:
            path = self.current / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("sample", encoding="utf8")
        self.baseline = {check.VERSION_KEY: "1.2.3", "index_sha256": "sample", "min_app_version": "1.0.0"}
        self.fixture = {"baseline": self.baseline.copy(), "git": {"unstaged_inputs": False},
                        "artifacts": {"dist/1.2.3/CampusWidgets.exe": None}}
        (self.current / "HANDOFF.md").write_text("~~~json\n" + json.dumps(self.baseline) + "\n~~~\n")
        (self.current / "CHANGELOG.md").write_text("## 1.2.3\n\n**参与开发的 Agent**：Codex\n", encoding="utf8")
        (self.current / "README.md").write_text(
            "# CampusWidgets Pets 1.2.3\n目标 CampusWidgets 1.0.0\ndist/1.2.3/CampusWidgets.exe", encoding="utf8")
        (self.current / "inventory.json").write_text("{}")
        if check.VERSION_KEY == "package_version":
            self.fixture["artifacts"] = {"dist/1.2.3/CampusWidgets-Pets-1.2.3.thcwpet": None}
            with (self.current / "README.md").open("a", encoding="utf8") as f:
                f.write("\n- CampusWidgets-Pets-1.2.3.thcwpet  " + "a" * 64 + "\n")

    def errors(self):
        return check.check_documents(self.current, self.fixture)

    def test_valid_then_stale_index(self):
        self.assertEqual([], self.errors())
        self.fixture["baseline"]["index_sha256"] = "new"
        self.assertIn("stale index_sha256", str(self.errors()))

    def test_missing_file_and_broken_link(self):
        (self.current / "AGENTS.md").write_text("[guide](missing.md)")
        (self.current / "CHANGELOG.md").write_text("")
        errors = str(self.errors())
        self.assertIn("broken link", errors)
        self.assertIn("missing/empty", errors)

    def test_wrong_release_and_unstaged_source(self):
        (self.current / "CHANGELOG.md").write_text("## 0.1.0")
        self.fixture["git"]["unstaged_inputs"] = True
        errors = str(self.errors())
        self.assertIn("CHANGELOG", errors)
        self.assertIn("unstaged", errors)

    def test_agent_credit_for_each_version(self):
        header = "## 1.2.3\n\n**参与开发的 Agent**：Antigravity\n\n## 1.2.0 · 示例\n\n"
        credit = "**参与开发的 Agent**：ZCode、Qoder、Codex"
        self.assertEqual([], check.check_changelog(header + credit, "1.2.3"))
        for text in ("", credit.split("：")[0] + "：", credit + "、Codex", credit + "、",
                     credit + "\n\n" + credit, "- Update\n" + credit):
            with self.subTest(text=text):
                self.assertIn("1.2.0", str(check.check_changelog(header + text, "1.2.3")))

    def test_wrong_artifact_hash(self):
        path = next(iter(self.fixture["artifacts"]))
        self.fixture["artifacts"][path] = {"sha256": "b" * 64}
        self.assertTrue(self.errors())

    def test_checkout_without_build(self):
        with patch.object(check, "ROOT", self.current), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, check.verify(self.fixture, None, False))
            self.assertEqual(1, check.verify(self.fixture, None, True))

    def test_pair_and_mismatch(self):
        src = self.app / "campuswidgets"
        src.mkdir(parents=True)
        self.pets.mkdir()
        (src / "__init__.py").write_text('__version__ = "1.2.3"\nraise RuntimeError()')
        digest = "a" * 64
        (src / "pet_package.py").write_text(f'RELEASES = {{"{digest}": "0.1.1"}}')
        (self.pets / "catalog.json").write_text('{"package_version":"0.1.1","min_app_version":"1.2.3"}')
        (self.pets / "README.md").write_text("- CampusWidgets-Pets-0.1.1.thcwpet  " + digest)
        (self.pets / "birthdays.json").write_text("{}")
        (src / "pet_birthdays.json").write_text("{}")
        self.assertEqual([], check.check_pair(self.app, self.pets))
        (self.pets / "birthdays.json").write_text('{"schema_version":1}')
        (self.pets / "README.md").write_text("incorrect")
        (src / "__init__.py").write_text('__version__ = "1.0.0"')
        errors = check.check_pair(self.app, self.pets)
        self.assertEqual(3, len(errors), errors)

    def test_reject_path_like_version(self):
        with self.assertRaises(ValueError):
            status.version("../1.2.3")


if __name__ == "__main__":
    unittest.main(verbosity=2)
