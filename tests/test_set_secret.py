"""Unit tests for bin/set-secret.

The tool file has no ``.py`` suffix, so it is loaded by path under the module
name ``set_secret_cli``. External programs (secret-tool, sops) are replaced with
mocks. Distinctive sentinel values prove that no secret reaches stdout, stderr
or the audit log.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load():
    path = ROOT / "bin" / "set-secret"
    loader = SourceFileLoader("set_secret_cli", str(path))
    spec = importlib.util.spec_from_loader("set_secret_cli", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["set_secret_cli"] = module
    loader.exec_module(module)
    return module


ss = _load()

SENTINEL = "SENTINEL-SECRET-VALUE-9f3a"
SENTINEL2 = "SENTINEL-OTHER-VALUE-77c1"
ENTRY = {
    "env": ["EXAMPLE_ID", "EXAMPLE_SECRET"],
    "desktop": {"attribute": "get-secret", "items": ["ex-id", "ex-secret"]},
    "headless": {"key": "example-service", "fields": ["id", "secret"]},
    "policy": {"cache": 900},
}
CONFIG = {"options": {"age_recipient": "age1xxxx"}, "secrets": {"example-service": ENTRY}}


def _ok(stdout: str = "", returncode: int = 0, stderr: str = ""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _with(entry_changes: dict) -> dict:
    """Return a config whose single entry has *entry_changes* applied (None removes a key)."""
    entry = {**ENTRY, **entry_changes}
    return {"secrets": {"example-service": {k: v for k, v in entry.items() if v is not None}}}


class TestValidateConfig(unittest.TestCase):
    def test_valid_configs(self):
        for config in (
            {},
            {"secrets": {}},
            {"options": {}, "secrets": {}},
            CONFIG,
            _with({"desktop": None}),
            _with({"headless": None}),
            _with({"policy": "deny"}),
            _with({"policy": None}),
            _with({"desktop": {"items": ["a", "b"]}}),
        ):
            with self.subTest(config=config):
                self.assertEqual(ss.validate_config(config), [])

    def test_problems_are_reported(self):
        bad = {
            "unknown top key": {"stuff": {}},
            "options not object": {"options": []},
            "unknown option": {"options": {"nope": "x"}},
            "empty option": {"options": {"age_recipient": ""}},
            "secrets not object": {"secrets": []},
            "bad name": {"secrets": {"bad/name": ENTRY}},
            "entry not object": {"secrets": {"x": []}},
            "unknown entry key": _with({"extra": 1}),
            "no env": _with({"env": None}),
            "bad env var": _with({"env": ["1BAD", "OK"]}),
            "duplicate env": _with({"env": ["A", "A"]}),
            "no backend": _with({"desktop": None, "headless": None}),
            "length mismatch": _with({"env": ["A"]}),
            "items not list": _with({"desktop": {"items": "x"}}),
            "unknown desktop key": _with({"desktop": {**ENTRY["desktop"], "x": 1}}),
            "empty attribute": _with({"desktop": {**ENTRY["desktop"], "attribute": ""}}),
            "bad headless key": _with({"headless": {"key": 'a"b', "fields": ["id", "secret"]}}),
            "bad field": _with({"headless": {"key": "k", "fields": ["id", 'se"cret']}}),
            "headless not object": _with({"headless": []}),
            "policy typo": _with({"policy": "prompt_always"}),
            "policy zero": _with({"policy": {"cache": 0}}),
            "policy bool": _with({"policy": {"cache": True}}),
            "policy extra key": _with({"policy": {"cache": 5, "x": 1}}),
        }
        for label, config in bad.items():
            with self.subTest(label):
                self.assertTrue(ss.validate_config(config), label)

    def test_message_names_the_secret(self):
        problems = ss.validate_config(_with({"policy": "nope"}))
        self.assertIn("example-service: invalid policy 'nope'", problems[0])


class TestReadConfig(unittest.TestCase):
    def test_missing_invalid_and_non_object(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ss.read_config(Path(d)), {})
            (Path(d) / "config.json").write_text("{bad")
            with self.assertRaises(ss.SecretError):
                ss.read_config(Path(d))
            (Path(d) / "config.json").write_text("[]")
            with self.assertRaises(ss.SecretError):
                ss.read_config(Path(d))


class TestSopsEnv(unittest.TestCase):
    def test_uses_option_key_file_and_recipient(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "key.txt"
            key.write_text("k")
            out = ss.sops_env(
                {"PATH": "/x"}, {"age_key_file": str(key), "age_recipient": "age1abc"}
            )
        self.assertEqual(out["SOPS_AGE_KEY_FILE"], str(key))
        self.assertEqual(out["SOPS_AGE_RECIPIENTS"], "age1abc")
        self.assertEqual(out["PATH"], "/x")

    def test_environment_wins(self):
        env = {"SOPS_AGE_KEY_FILE": "/mine", "SOPS_AGE_RECIPIENTS": "age1env"}
        out = ss.sops_env(env, {"age_key_file": "/other", "age_recipient": "age1opt"})
        self.assertEqual(out, env)

    def test_nothing_configured(self):
        out = ss.sops_env({}, {"age_key_file": "/does/not/exist"})
        self.assertNotIn("SOPS_AGE_KEY_FILE", out)
        self.assertNotIn("SOPS_AGE_RECIPIENTS", out)


class TestNamesAndTestEnv(unittest.TestCase):
    secrets = {
        "both": ENTRY,
        "desk": {"env": ["A"], "desktop": {"items": ["a"]}},
        "head": {"env": ["A"], "headless": {"fields": ["a"]}},
    }

    def test_names_for_backends(self):
        f = ss.names_for_backends
        self.assertEqual(f(self.secrets, True, True), ["both", "desk", "head"])
        self.assertEqual(f(self.secrets, True, False), ["both", "desk"])
        self.assertEqual(f(self.secrets, False, True), ["both", "head"])

    def _test_env(self, which, recipient=None, store=False, **kw):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d:
            if store:
                (Path(d) / "secrets.enc.json").write_text("{}")
            options = {"age_recipient": recipient} if recipient else {}
            with (
                mock.patch.object(ss.shutil, "which", side_effect=which),
                contextlib.redirect_stdout(out),
            ):
                ok = ss.test_env(True, True, Path(d), options, kw.get("env", {}))
        return ok, out.getvalue()

    def test_all_present_with_recipient(self):
        ok, text = self._test_env(lambda t: "/usr/bin/" + t, recipient="age1x")
        self.assertTrue(ok)
        self.assertIn("will be created on store", text)

    def test_existing_store_needs_no_recipient(self):
        ok, text = self._test_env(lambda t: "/usr/bin/" + t, store=True)
        self.assertTrue(ok)
        self.assertIn("store        OK", text)

    def test_missing_tool_and_recipient(self):
        ok, text = self._test_env(lambda t: None if t == "sops" else "/usr/bin/" + t)
        self.assertFalse(ok)
        self.assertIn("sops         MISSING", text)
        self.assertIn("no store and no age recipient", text)

    def test_recipient_from_environment(self):
        ok, _ = self._test_env(lambda t: "/usr/bin/" + t, env={"SOPS_AGE_RECIPIENTS": "age1e"})
        self.assertTrue(ok)


class TestPromptValues(unittest.TestCase):
    def test_prompts_in_order_without_echo(self):
        with mock.patch.object(ss.getpass, "getpass", side_effect=["v1", "v2"]) as gp:
            self.assertEqual(ss.prompt_values("n", ["A", "B"]), ["v1", "v2"])
        self.assertIn("A", gp.call_args_list[0].args[0])
        self.assertIn("B", gp.call_args_list[1].args[0])

    def test_empty_value_gets_one_retry(self):
        with mock.patch.object(ss.getpass, "getpass", side_effect=["", "v1"]):
            self.assertEqual(ss.prompt_values("n", ["A"]), ["v1"])

    def test_empty_twice_is_rejected(self):
        with (
            mock.patch.object(ss.getpass, "getpass", side_effect=["", ""]),
            self.assertRaises(ss.SecretError),
        ):
            ss.prompt_values("n", ["A"])


class TestStoreKeyring(unittest.TestCase):
    def test_value_goes_to_stdin_not_argv(self):
        with (
            mock.patch.object(ss.shutil, "which", return_value="/usr/bin/secret-tool"),
            mock.patch.object(ss.subprocess, "run", return_value=_ok()) as run,
        ):
            ss.store_keyring("n", ENTRY["desktop"], [SENTINEL, SENTINEL2], verbose=False)
        calls = run.call_args_list
        self.assertEqual(
            calls[0].args[0], ["secret-tool", "store", "--label", "ex-id", "get-secret", "ex-id"]
        )
        self.assertEqual(calls[0].kwargs["input"], SENTINEL)
        self.assertEqual(calls[1].kwargs["input"], SENTINEL2)
        for call in calls:
            self.assertNotIn(SENTINEL, " ".join(call.args[0]))

    def test_failure_does_not_leak_value(self):
        with (
            mock.patch.object(ss.shutil, "which", return_value="/usr/bin/secret-tool"),
            mock.patch.object(ss.subprocess, "run", return_value=_ok(returncode=1, stderr="boom")),
            self.assertRaises(ss.SecretError) as ctx,
        ):
            ss.store_keyring("n", ENTRY["desktop"], [SENTINEL, SENTINEL2], verbose=False)
        self.assertNotIn(SENTINEL, str(ctx.exception))
        self.assertIn("boom", str(ctx.exception))

    def test_missing_tool(self):
        with (
            mock.patch.object(ss.shutil, "which", return_value=None),
            self.assertRaises(ss.SecretError) as ctx,
        ):
            ss.store_keyring("n", ENTRY["desktop"], ["a", "b"], verbose=False)
        self.assertIn("secret-tool not found", str(ctx.exception))


class TestStoreHeadless(unittest.TestCase):
    def _store(self, d: str, run, env=None, existing=False):
        if existing:
            (Path(d) / "secrets.enc.json").write_text("encrypted")
        with (
            mock.patch.object(ss.shutil, "which", return_value="/usr/bin/sops"),
            mock.patch.object(ss.subprocess, "run", side_effect=run),
        ):
            ss.store_headless(
                "example-service",
                ENTRY["headless"],
                [SENTINEL, SENTINEL2],
                Path(d),
                env or {},
                False,
            )

    def test_existing_store_only_sets_values(self):
        calls = []

        def run(cmd, *a, **kw):
            calls.append(cmd)
            return _ok()

        with tempfile.TemporaryDirectory() as d:
            self._store(d, run, existing=True)
        self.assertEqual([c[:2] for c in calls], [["sops", "set"], ["sops", "set"]])
        self.assertEqual(calls[0][3], '["example-service"]["id"]')
        self.assertEqual(calls[0][4], json.dumps(SENTINEL))

    def test_missing_store_is_created_first(self):
        calls = []

        def run(cmd, *a, **kw):
            calls.append((cmd, kw.get("env")))
            return _ok()

        with tempfile.TemporaryDirectory() as d:
            self._store(d, run, env={"SOPS_AGE_RECIPIENTS": "age1x"})
        self.assertEqual(calls[0][0][:3], ["sops", "--encrypt", "--in-place"])
        self.assertEqual(calls[0][1], {"SOPS_AGE_RECIPIENTS": "age1x"})
        self.assertEqual(len(calls), 3)

    def test_missing_store_without_recipient(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ss.SecretError) as ctx:
            self._store(d, lambda *a, **k: _ok())
        self.assertIn("no age recipient", str(ctx.exception))
        self.assertFalse((Path(d) / "secrets.enc.json").exists())

    def test_encrypt_failure_removes_the_stub(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ss.SecretError):
                self._store(
                    d, lambda *a, **k: _ok(returncode=1), env={"SOPS_AGE_RECIPIENTS": "age1x"}
                )
            self.assertFalse((Path(d) / "secrets.enc.json").exists())

    def test_set_failure_does_not_leak_value(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ss.SecretError) as ctx:
            self._store(d, lambda *a, **k: _ok(returncode=1, stderr="nope"), existing=True)
        self.assertNotIn(SENTINEL, str(ctx.exception))
        self.assertIn("nope", str(ctx.exception))


class TestMain(unittest.TestCase):
    def _main(
        self, d: str, argv: list[str], config: object | None = None, interactive: bool = True
    ):
        if config is not None:
            path = Path(d) / "get-secret" / "config.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(config))
        env = {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d, "PATH": "/usr/bin:/bin"}
        if interactive:
            env[ss.ALLOW_NONINTERACTIVE] = "1"
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(ss.os.environ, env, clear=True),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            rc = ss.main(argv)
        log = Path(d) / "get-secret" / "audit.log"
        return rc, out.getvalue(), err.getvalue(), log.read_text() if log.exists() else ""

    def test_refuses_without_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err, log = self._main(d, ["--list"], CONFIG, interactive=False)
        self.assertEqual(rc, 1)
        self.assertIn("interactive human use only", err)
        self.assertIn("\tblocked\t", log)
        self.assertIn("\tinvoke\t", log)

    def test_list_filters_by_backend(self):
        config = {
            "secrets": {
                "a": _with({})["secrets"]["example-service"],
                "b": _with({"desktop": None})["secrets"]["example-service"],
            }
        }
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self._main(d, ["--list"], config)[1], "a\nb\n")
            self.assertEqual(self._main(d, ["--list", "--keyring"])[1], "a\n")
            self.assertEqual(self._main(d, ["--list", "--headless"])[1], "a\nb\n")

    def test_invalid_config_blocks_listing_and_storing(self):
        config = _with({"policy": "nope"})
        with tempfile.TemporaryDirectory() as d:
            rc, out, err, log = self._main(d, ["--list"], config)
            self.assertEqual((rc, out), (1, ""))
            self.assertIn("invalid policy", err)
            self.assertIn("\tconfig-error\t", log)
            with mock.patch.object(ss.getpass, "getpass") as gp:
                rc = self._main(d, ["example-service"])[0]
            self.assertEqual(rc, 1)
            gp.assert_not_called()

    def test_test_env_reports_config_problems(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(ss.shutil, "which", return_value="/usr/bin/x"):
                rc, out, _, _ = self._main(d, ["--test-env", "--keyring"], _with({"env": ["A"]}))
            self.assertEqual(rc, 1)
            self.assertIn("problem", out)
            with mock.patch.object(ss.shutil, "which", return_value="/usr/bin/x"):
                rc, out, _, log = self._main(d, ["--test-env", "--keyring"], CONFIG)
            self.assertEqual(rc, 0)
            self.assertIn("config    OK", out)
            self.assertIn("\ttest-env\t", log)

    def test_unknown_name_creates_empty_config_and_prints_example(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err, _ = self._main(d, ["my-service"])
            written = json.loads((Path(d) / "get-secret" / "config.json").read_text())
        self.assertEqual(rc, 1)
        self.assertEqual(written, {"options": {}, "secrets": {}})
        self.assertIn('"my-service": {', err)
        self.assertIn("MY_SERVICE_SECRET", err)

    def test_name_is_required(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err, _ = self._main(d, [], CONFIG)
        self.assertEqual(rc, 1)
        self.assertIn("a secret name is required", err)

    def test_store_both_backends_and_no_secret_in_output_or_log(self):
        stored = {}
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ss.getpass, "getpass", side_effect=[SENTINEL, SENTINEL2]),
            mock.patch.object(ss, "store_keyring", side_effect=lambda *a: stored.update(k=a[2])),
            mock.patch.object(ss, "store_headless", side_effect=lambda *a: stored.update(h=a[2])),
        ):
            rc, out, err, log = self._main(d, ["example-service"], CONFIG)
        self.assertEqual(rc, 0)
        self.assertEqual(stored, {"k": [SENTINEL, SENTINEL2], "h": [SENTINEL, SENTINEL2]})
        self.assertIn(
            "stored 2 value(s) for example-service in the keyring and headless store", out
        )
        for text in (out, err, log):
            self.assertNotIn(SENTINEL, text)
            self.assertNotIn(SENTINEL2, text)
        self.assertIn("\tstore\t", log)

    def test_default_skips_a_backend_the_entry_lacks(self):
        config = _with({"headless": None})
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ss.getpass, "getpass", side_effect=["a", "b"]),
            mock.patch.object(ss, "store_keyring") as keyring,
            mock.patch.object(ss, "store_headless") as headless,
        ):
            rc = self._main(d, ["example-service"], config)[0]
        self.assertEqual(rc, 0)
        keyring.assert_called_once()
        headless.assert_not_called()

    def test_explicit_backend_the_entry_lacks_is_an_error(self):
        config = _with({"headless": None})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ss.getpass, "getpass") as gp:
            rc, _, err, _ = self._main(d, ["example-service", "--headless"], config)
        self.assertEqual(rc, 1)
        self.assertIn("no storage configured", err)
        gp.assert_not_called()

    def test_audit_view(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _, _ = self._main(d, ["--audit"])
        self.assertEqual(rc, 0)
        self.assertIn("audit log:", out)
        self.assertIn("invoke", out)

    def test_audit_view_without_log(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ss.show_audit(Path(d) / "none")
        self.assertIn("(no entries yet)", out.getvalue())


if __name__ == "__main__":
    unittest.main()
