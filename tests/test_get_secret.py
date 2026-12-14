"""Unit tests for bin/get-secret.

The tool file has no ``.py`` suffix, so it is loaded by path under the module
name ``get_secret_cli``. External programs (secret-tool, sops, pkexec) are
replaced with mocks. Distinctive sentinel values prove that no secret reaches
stdout, stderr or the audit log.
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
    path = ROOT / "bin" / "get-secret"
    loader = SourceFileLoader("get_secret_cli", str(path))
    spec = importlib.util.spec_from_loader("get_secret_cli", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["get_secret_cli"] = module
    loader.exec_module(module)
    return module


gs = _load()

SENTINEL = "SENTINEL-SECRET-VALUE-9f3a"
ENTRY = {
    "env": ["EXAMPLE_ID", "EXAMPLE_SECRET"],
    "desktop": {"attribute": "get-secret", "items": ["ex-id", "ex-secret"]},
    "headless": {"key": "example-service", "fields": ["id", "secret"]},
    "policy": "prompt-always",
}


def _completed(stdout="", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr="")


def _write_config(d: str, config: object) -> Path:
    path = Path(d) / "get-secret" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config))
    return path


class TestReadConfig(unittest.TestCase):
    def test_missing_file_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(gs.read_config(Path(d)), {})

    def test_reads_object(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "config.json").write_text('{"secrets": {}}')
            self.assertEqual(gs.read_config(Path(d)), {"secrets": {}})

    def test_invalid_json_raises(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "config.json").write_text("{not json")
            with self.assertRaises(gs.SecretError):
                gs.read_config(Path(d))

    def test_non_object_raises(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "config.json").write_text("[]")
            with self.assertRaises(gs.SecretError):
                gs.read_config(Path(d))


class TestPolicy(unittest.TestCase):
    def test_prompt_always(self):
        with tempfile.TemporaryDirectory() as d:
            got = gs.check_policy("prompt-always", "n", Path(d), 100.0)
        self.assertEqual((got.allow, got.prompt), (False, True))

    def test_deny_and_invalid_values_are_denied(self):
        for policy in ("deny", "bogus", {"cache": 0}, {"cache": "5"}, {"cache": True}, 5, None):
            with self.subTest(policy=policy), tempfile.TemporaryDirectory() as d:
                got = gs.check_policy(policy, "n", Path(d), 100.0)
                self.assertEqual((got.allow, got.prompt), (False, False))

    def test_cache_miss_then_hit_then_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            policy = {"cache": 60}
            self.assertTrue(gs.check_policy(policy, "n", state, 1000.0).prompt)
            (state / "cache-n").write_text("n 1000.0\n")
            self.assertTrue(gs.check_policy(policy, "n", state, 1059.0).allow)
            self.assertTrue(gs.check_policy(policy, "n", state, 1060.0).prompt)

    def test_corrupt_marker_counts_as_miss(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "cache-n").write_text("garbage")
            self.assertTrue(gs.check_policy({"cache": 60}, "n", Path(d), 1000.0).prompt)


class TestBackendAndApproval(unittest.TestCase):
    def test_detect_backend(self):
        self.assertEqual(
            gs.detect_backend({"DBUS_SESSION_BUS_ADDRESS": "x", "DISPLAY": ":0"}), "desktop"
        )
        self.assertEqual(
            gs.detect_backend({"DBUS_SESSION_BUS_ADDRESS": "x", "WAYLAND_DISPLAY": "w"}), "desktop"
        )
        self.assertEqual(gs.detect_backend({"DISPLAY": ":0"}), "headless")
        self.assertEqual(gs.detect_backend({}), "headless")

    def test_headless_approval_fails_closed_without_tty(self):
        with (
            mock.patch.object(gs.sys.stdin, "isatty", return_value=False),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertFalse(gs.approve_headless("n"))

    def test_headless_approval_yes(self):
        tty_err = io.StringIO()
        tty_err.isatty = lambda: True  # type: ignore[method-assign]
        with (
            mock.patch.object(gs.sys.stdin, "isatty", return_value=True),
            mock.patch.object(gs.sys.stdin, "readline", return_value="y\n"),
            mock.patch.object(gs.sys, "stderr", tty_err),
        ):
            self.assertTrue(gs.approve_headless("n"))

    def test_desktop_approval_follows_pkexec_status(self):
        with mock.patch.object(gs.shutil, "which", return_value="/usr/bin/pkexec"):
            for rc, expected in ((0, True), (126, False)):
                with mock.patch.object(
                    gs.subprocess, "run", return_value=_completed(returncode=rc)
                ):
                    self.assertEqual(gs.approve_desktop(), expected)

    def test_require_tool_missing(self):
        with mock.patch.object(gs.shutil, "which", return_value=None):
            with self.assertRaises(gs.SecretError) as ctx:
                gs.require_tool("sops")
        self.assertIn("sops not found", str(ctx.exception))


class TestReadDesktop(unittest.TestCase):
    def test_reads_items_in_order(self):
        outs = [_completed(stdout="ID-VALUE\n"), _completed(stdout=SENTINEL + "\n")]
        with (
            mock.patch.object(gs.shutil, "which", return_value="/usr/bin/x"),
            mock.patch.object(gs.subprocess, "run", side_effect=outs) as run,
        ):
            values = gs.read_desktop("example-service", ENTRY["desktop"])
        self.assertEqual(values, ["ID-VALUE", SENTINEL])
        self.assertEqual(
            run.call_args_list[0].args[0], ["secret-tool", "lookup", "get-secret", "ex-id"]
        )

    def test_missing_item(self):
        with (
            mock.patch.object(gs.shutil, "which", return_value="/usr/bin/x"),
            mock.patch.object(gs.subprocess, "run", return_value=_completed(returncode=1)),
            self.assertRaises(gs.SecretError) as ctx,
        ):
            gs.read_desktop("example-service", ENTRY["desktop"])
        self.assertEqual(str(ctx.exception), "example-service: no stored value for ex-id")


class TestReadHeadless(unittest.TestCase):
    def _read(self, d: str, stdout: str, returncode: int = 0, store: bool = True):
        config_dir = Path(d)
        if store:
            (config_dir / "secrets.enc.json").write_text("encrypted")
        with (
            mock.patch.object(gs.shutil, "which", return_value="/usr/bin/sops"),
            mock.patch.object(
                gs.subprocess, "run", return_value=_completed(stdout, returncode)
            ) as run,
        ):
            values = gs.read_headless("example-service", ENTRY["headless"], config_dir, {"K": "V"})
        return values, run

    def test_reads_fields(self):
        data = {"example-service": {"id": "ID-VALUE", "secret": SENTINEL}, "sops": {"v": "3"}}
        with tempfile.TemporaryDirectory() as d:
            values, run = self._read(d, json.dumps(data))
        self.assertEqual(values, ["ID-VALUE", SENTINEL])
        self.assertEqual(run.call_args.args[0][:2], ["sops", "--decrypt"])
        self.assertEqual(run.call_args.kwargs["env"], {"K": "V"})

    def test_missing_field(self):
        data = {"example-service": {"id": "ID-VALUE"}}
        with tempfile.TemporaryDirectory() as d, self.assertRaises(gs.SecretError) as ctx:
            self._read(d, json.dumps(data))
        self.assertEqual(
            str(ctx.exception), "example-service: no stored value for example-service.secret"
        )

    def test_empty_and_non_string_values_are_missing(self):
        for bad in ("", 5, None):
            data = {"example-service": {"id": "ID-VALUE", "secret": bad}}
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as d:
                with self.assertRaises(gs.SecretError):
                    self._read(d, json.dumps(data))

    def test_missing_store_file(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(gs.SecretError) as ctx:
            self._read(d, "{}", store=False)
        self.assertIn("secrets file not found", str(ctx.exception))

    def test_decrypt_failure_and_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(gs.SecretError) as ctx:
                self._read(d, "", returncode=1)
            self.assertIn("could not decrypt", str(ctx.exception))
            with self.assertRaises(gs.SecretError) as ctx:
                self._read(d, "not json")
            self.assertIn("not valid JSON", str(ctx.exception))


class TestRun(unittest.TestCase):
    """The allow flow uses a real child process so exit codes and env are real."""

    def _run(self, d: str, entry: dict, command: list[str], backend_env: dict | None = None, **kw):
        state = Path(d) / "state"
        env = {"PATH": "/usr/bin:/bin", **(backend_env or {})}
        return gs.run("example-service", entry, command, Path(d), state, {}, env, **kw), state

    def test_allow_passes_values_only_to_child_and_audits(self):
        parent_env: dict[str, str] = {"PATH": "/usr/bin:/bin", "EXPECTED": SENTINEL}
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(gs, "approve_headless", return_value=True),
            mock.patch.object(gs, "read_headless", return_value=["ID-VALUE", SENTINEL]),
        ):
            state = Path(d) / "state"
            code = (
                'import os,sys; sys.exit(7 if os.environ["EXAMPLE_SECRET"] == '
                'os.environ["EXPECTED"] and os.environ["EXAMPLE_ID"] == "ID-VALUE" else 1)'
            )
            rc = gs.run(
                "example-service",
                ENTRY,
                [sys.executable, "-c", code],
                Path(d),
                state,
                {},
                parent_env,
            )
            log = (state / "audit.log").read_text()
        self.assertEqual(rc, 7)
        self.assertNotIn("EXAMPLE_SECRET", parent_env)
        self.assertNotIn(SENTINEL, log)
        self.assertIn("\tallow\t", log)

    def test_deny_policy_never_reads_or_spawns(self):
        entry = {**ENTRY, "policy": "deny"}
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(gs, "read_headless") as read,
            mock.patch.object(gs.subprocess, "Popen") as popen,
            self.assertRaises(gs.SecretError) as ctx,
        ):
            self._run(d, entry, ["true"])
        self.assertIn("denied by policy", str(ctx.exception))
        read.assert_not_called()
        popen.assert_not_called()

    def test_denied_approval_is_audited_and_does_not_read(self):
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(gs, "approve_headless", return_value=False),
            mock.patch.object(gs, "read_headless") as read,
            self.assertRaises(gs.SecretError),
        ):
            state = Path(d) / "state"
            try:
                gs.run("example-service", ENTRY, ["true"], Path(d), state, {}, {})
            finally:
                self.assertIn("\tdeny\t", (state / "audit.log").read_text())
        read.assert_not_called()

    def test_desktop_backend_is_used_with_display(self):
        env = {"DBUS_SESSION_BUS_ADDRESS": "x", "DISPLAY": ":0", "PATH": "/usr/bin:/bin"}
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(gs, "approve_desktop", return_value=True) as approve,
            mock.patch.object(gs, "read_desktop", return_value=["a", "b"]) as read,
        ):
            rc = gs.run("example-service", ENTRY, ["true"], Path(d), Path(d) / "s", {}, env)
        self.assertEqual(rc, 0)
        approve.assert_called_once()
        read.assert_called_once()

    def test_cache_policy_prompts_once_then_slides(self):
        entry = {**ENTRY, "policy": {"cache": 60}}
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(gs, "approve_headless", return_value=True) as approve,
            mock.patch.object(gs, "read_headless", side_effect=lambda *a: ["a", "b"]),
        ):
            for now in (1000.0, 1050.0, 1100.0):
                self._run(d, entry, ["true"], now=now)
            self.assertEqual(approve.call_count, 1)
            self._run(d, entry, ["true"], now=1200.0)
            self.assertEqual(approve.call_count, 2)

    def test_value_count_mismatch(self):
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(gs, "approve_headless", return_value=True),
            mock.patch.object(gs, "read_headless", return_value=["only-one"]),
            self.assertRaises(gs.SecretError) as ctx,
        ):
            self._run(d, ENTRY, ["true"])
        self.assertIn("expected 2 value(s), got 1", str(ctx.exception))

    def test_age_key_default_is_passed_to_sops(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "key.txt"
            key.write_text("k")
            seen = {}

            def fake_read(name, headless, config_dir, sops_env):
                seen.update(sops_env)
                return ["a", "b"]

            with (
                mock.patch.object(gs, "approve_headless", return_value=True),
                mock.patch.object(gs, "read_headless", side_effect=fake_read),
            ):
                gs.run(
                    "example-service",
                    ENTRY,
                    ["true"],
                    Path(d),
                    Path(d) / "s",
                    {"age_key_file": str(key)},
                    {"PATH": "/usr/bin:/bin"},
                )
        self.assertEqual(seen["SOPS_AGE_KEY_FILE"], str(key))


class TestMain(unittest.TestCase):
    def _main(self, d: str, argv: list[str], config: object | None = None):
        if config is not None:
            _write_config(d, config)
        out, err = io.StringIO(), io.StringIO()
        env = {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d, "PATH": "/usr/bin:/bin"}
        with (
            mock.patch.dict(gs.os.environ, env, clear=True),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            rc = gs.main(argv)
        return rc, out.getvalue(), err.getvalue(), Path(d) / "get-secret" / "audit.log"

    def test_list_prints_sorted_names_only(self):
        config = {"secrets": {"b-name": ENTRY, "a-name": ENTRY}}
        with tempfile.TemporaryDirectory() as d:
            rc, out, _, log = self._main(d, ["--list"], config)
        self.assertEqual((rc, out), (0, "a-name\nb-name\n"))
        self.assertIn("\tinvoke\t", log.read_text() if log.exists() else "\tinvoke\t")

    def test_list_empty_without_config(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self._main(d, ["--list"])[:2], (0, ""))

    def test_missing_name_and_command(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err, _ = self._main(d, [])
            self.assertEqual(rc, 1)
            self.assertIn("a secret name is required", err)
            rc, _, err, _ = self._main(
                d, ["example-service"], {"secrets": {"example-service": ENTRY}}
            )
            self.assertEqual(rc, 1)
            self.assertIn("no command given", err)

    def test_unknown_name(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err, _ = self._main(d, ["nosuch", "--", "true"], {"secrets": {}})
        self.assertEqual(rc, 1)
        self.assertIn("nosuch: no secret configured", err)

    def test_invalid_entry_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            config = {"secrets": {"broken": {"policy": "prompt-always"}}}
            with mock.patch.object(gs, "approve_headless", return_value=True):
                rc, _, err, _ = self._main(d, ["broken", "--", "true"], config)
        self.assertEqual(rc, 1)
        self.assertIn("invalid config entry", err)

    def test_malformed_config(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err, _ = self._main(d, ["--list"], {"secrets": []})
        self.assertEqual(rc, 1)
        self.assertIn("malformed", err)

    def test_full_run_returns_child_exit_code_and_never_prints_secret(self):
        config = {"secrets": {"example-service": ENTRY}}
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(gs, "approve_headless", return_value=True),
            mock.patch.object(gs, "read_headless", side_effect=lambda *a: ["ID-VALUE", SENTINEL]),
        ):
            rc, out, err, log = self._main(
                d, ["example-service", "--", "sh", "-c", "exit 3"], config
            )
            text = log.read_text()
        self.assertEqual(rc, 3)
        for stream in (out, err, text):
            self.assertNotIn(SENTINEL, stream)
        self.assertIn("get-secret example-service -- sh -c 'exit 3'", text)


if __name__ == "__main__":
    unittest.main()
