"""Unit tests for tools/changelog.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load():
    path = ROOT / "tools" / "changelog.py"
    spec = importlib.util.spec_from_file_location("changelog_tool", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["changelog_tool"] = module
    spec.loader.exec_module(module)
    return module


cl = _load()

OLD = """get-secret (1.1.0) unstable; urgency=medium

  * Add a feature.
  * Fix a bug
    that needs a long line.

 -- Test Person <test@example.org>  Mon, 14 Dec 2026 16:35:00 +0200

get-secret (1.0.0) unstable; urgency=medium

  * First release.

 -- Test Person <test@example.org>  Fri, 11 Dec 2026 10:00:00 +0200

"""


NEW_AUTHOR = "New Maintainer <new@example.org>"
DATE = "Tue, 15 Dec 2026 09:00:00 +0200"


def _run(path: Path, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cl.main(list(argv), path, path.parent / "AUTHOR")
    return rc, out.getvalue(), err.getvalue()


class TestValidate(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(cl.validate(OLD), [])

    def test_the_real_changelog_is_valid(self):
        self.assertEqual(cl.validate(cl.CHANGELOG.read_text(encoding="utf-8")), [])

    def test_problems(self):
        bad = {
            "empty": "",
            "placeholder left": OLD.replace("Add a feature.", cl.PLACEHOLDER),
            "no bullets": OLD.replace("  * First release.\n", ""),
            "bad version": OLD.replace("(1.0.0)", "(1.0)"),
            "versions not decreasing": OLD.replace("(1.0.0)", "(1.2.0)"),
            "no trailer": OLD.replace(
                " -- Test Person <test@example.org>  Fri, 11 Dec 2026 10:00:00 +0200\n", ""
            ),
            "placeholder author": OLD.replace("Test Person <test@example.org>", "@AUTHOR@"),
            "author without email": OLD.replace("Test Person <test@example.org>", "Test Person"),
            "bad date": OLD.replace("Fri, 11 Dec 2026 10:00:00 +0200", "yesterday"),
            "text before first header": "intro\n" + OLD,
        }
        for label, text in bad.items():
            with self.subTest(label):
                self.assertTrue(cl.validate(text), label)

    def test_message_names_the_version(self):
        problems = cl.validate(OLD.replace("Add a feature.", cl.PLACEHOLDER))
        self.assertIn("get-secret (1.1.0)", problems[0])


class TestLatest(unittest.TestCase):
    def test_version_and_date(self):
        version, date = cl.latest(OLD)
        self.assertEqual(version, "1.1.0")
        self.assertEqual((date.year, date.month, date.day), (2026, 12, 14))


class TestNewEntry(unittest.TestCase):
    def test_entry_is_added_on_top_with_bullets_oldest_first(self):
        text = cl.new_entry(OLD, "1.2.0", ["newest", "older"], NEW_AUTHOR, DATE)
        self.assertTrue(text.startswith("get-secret (1.2.0) unstable; urgency=medium\n"))
        self.assertLess(text.index("  * older"), text.index("  * newest"))
        self.assertIn(f" -- {NEW_AUTHOR}  {DATE}", text)
        self.assertNotIn("@AUTHOR@", text)
        self.assertTrue(text.endswith(OLD))
        self.assertEqual(cl.validate(text.replace(cl.PLACEHOLDER, "x")), [])

    def test_placeholder_when_no_commits(self):
        text = cl.new_entry(OLD, "1.1.1", [], NEW_AUTHOR, DATE)
        self.assertIn(cl.PLACEHOLDER, text)
        self.assertTrue(cl.validate(text))  # check fails until it is edited

    def test_version_must_be_new_and_well_formed(self):
        for version in ("1.1.0", "1.0.5", "2.0", "x"):
            with self.subTest(version), self.assertRaises(ValueError):
                cl.new_entry(OLD, version, [], NEW_AUTHOR, DATE)


class TestCommitSubjects(unittest.TestCase):
    def _run_git(self, tag_known: bool, log: str):
        def fake(cmd, **kw):
            if cmd[1] == "rev-parse":
                return mock.Mock(returncode=0 if tag_known else 1)
            return mock.Mock(stdout=log)

        return mock.patch.object(cl.subprocess, "run", side_effect=fake)

    def test_release_commits_are_dropped(self):
        with self._run_git(True, "Add x\nRelease 1.0.0\nFix y\n") as run:
            self.assertEqual(cl.commit_subjects("1.0.0"), ["Add x", "Fix y"])
        self.assertIn("v1.0.0..HEAD", run.call_args.args[0])

    def test_without_tag_uses_all_commits(self):
        with self._run_git(False, "Add x\n") as run:
            cl.commit_subjects("1.0.0")
        self.assertIn("HEAD", run.call_args.args[0])
        self.assertNotIn("v1.0.0..HEAD", run.call_args.args[0])


class TestMain(unittest.TestCase):
    def _path(self, d: str, text: str = OLD) -> Path:
        path = Path(d) / "changelog"
        path.write_text(text)
        (Path(d) / "AUTHOR").write_text(NEW_AUTHOR + "\n")
        return path

    def test_version_and_date(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._path(d)
            self.assertEqual(_run(path, "version")[:2], (0, "1.1.0\n"))
            self.assertEqual(_run(path, "date")[:2], (0, "December 2026\n"))

    def test_check_reports_problems(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err = _run(self._path(d, OLD.replace("Add a feature.", cl.PLACEHOLDER)), "check")
        self.assertEqual(rc, 1)
        self.assertIn("replace <WRITE CHANGES HERE>", err)

    def test_version_refuses_an_invalid_file(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = _run(self._path(d, "garbage"), "version")
        self.assertEqual((rc, out), (1, ""))

    def test_new_writes_the_entry(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._path(d)
            with mock.patch.object(cl, "commit_subjects", return_value=["Add z"]):
                rc, out, _ = _run(path, "new", "1.2.0", "--date", "Tue, 15 Dec 2026 09:00:00 +0200")
            text = path.read_text()
        self.assertEqual(rc, 0)
        self.assertIn("added 1.2.0", out)
        self.assertTrue(text.startswith("get-secret (1.2.0)"))
        self.assertIn("  * Add z", text)
        self.assertIn(f" -- {NEW_AUTHOR}  Tue, 15 Dec 2026 09:00:00 +0200", text)
        self.assertEqual(cl.validate(text), [])

    def test_new_rejects_a_bad_author_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._path(d)
            (Path(d) / "AUTHOR").write_text("no email here\n")
            with mock.patch.object(cl, "commit_subjects", return_value=[]):
                rc, _, err = _run(path, "new", "1.2.0")
            self.assertEqual(path.read_text(), OLD)
        self.assertEqual(rc, 1)
        self.assertIn("author must be", err)

    def test_new_rejects_an_old_version_and_leaves_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._path(d)
            with mock.patch.object(cl, "commit_subjects", return_value=[]):
                rc, _, err = _run(path, "new", "1.0.0")
            self.assertEqual(path.read_text(), OLD)
        self.assertEqual(rc, 1)
        self.assertIn("must be newer", err)


if __name__ == "__main__":
    unittest.main()
