"""Unit tests for set-secret. Stdlib only; no GUI/network/real secrets.

``secret-tool``/``sops``/``getpass`` are mocked so the tests are hermetic.
The module name has a hyphen, so it is loaded by path like the tool under test.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_set_secret():
    """Load ``bin/set-secret`` as module ``set_secret_cli``."""
    path = ROOT / "bin" / "set-secret"
    sys.path.insert(0, str(ROOT))
    loader = SourceFileLoader("set_secret_cli", str(path))
    spec = importlib.util.spec_from_loader("set_secret_cli", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["set_secret_cli"] = module
    loader.exec_module(module)
    return module


set_secret_cli = _load_set_secret()

import get_secret.secretspec  # noqa: E402, F401  (used via mock.patch string targets)

SecretError = set_secret_cli.SecretError
main = set_secret_cli.main
prompt_values = set_secret_cli.prompt_values
store_keyring = set_secret_cli.store_keyring
store_headless = set_secret_cli.store_headless
names_for_backends = set_secret_cli.names_for_backends
test_env = set_secret_cli.test_env
ensure_config_file = set_secret_cli.ensure_config_file

from get_secret import (  # noqa: E402
    SecretSpec,
    default_age_key_path,
    load_config,
    sops_env,
    validate_config,
)

SENTINEL = "TOPSECRET-VALUE-xyz"
SENTINEL2 = "TOPSECRET-VALUE-2"


def _spec(**kw) -> SecretSpec:
    base = dict(
        name="example-service",
        env=("EXAMPLE_CLIENT_ID", "EXAMPLE_CLIENT_SECRET"),
        desktop_attribute="get-secret",
        desktop_items=("example-service-id", "example-service-secret"),
        headless_yaml_key="example-service",
        headless_fields=("client_id", "client_secret"),
        policy="prompt-always",
    )
    base.update(kw)
    return SecretSpec(**base)  # type: ignore[arg-type]


def _ok(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr="")


_SAMPLE_CONFIG = {
    "example-service": {
        "env": ["EXAMPLE_CLIENT_ID", "EXAMPLE_CLIENT_SECRET"],
        "desktop": {
            "attribute": "get-secret",
            "items": ["example-service-id", "example-service-secret"],
        },
        "headless": {"yaml_key": "example-service", "fields": ["client_id", "client_secret"]},
        "policy": {"cache": 900},
    }
}


@contextlib.contextmanager
def _hermetic(config: dict | None = _SAMPLE_CONFIG):
    """Point config + state at temp dirs so main() is hermetic.

    Writes *config* (unless None) to the local config path and patches the
    environment, so load_config() and the audit log never touch the real home.
    """
    with tempfile.TemporaryDirectory() as d:
        if config is not None:
            cfg = Path(d) / "get-secret" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps(config))
        # ALLOW_NONINTERACTIVE so main() runs under the test's redirected stdio
        # (which is not a TTY); the interactive-use guard is tested separately.
        with mock.patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": d,
                "XDG_STATE_HOME": d,
                "SET_SECRET_ALLOW_NONINTERACTIVE": "1",
            },
            clear=False,
        ):
            yield Path(d)


# ---------------------------------------------------------------------------
# --list matches get-secret --list
# ---------------------------------------------------------------------------


class TestListParity(unittest.TestCase):
    def test_list_matches_get_secret(self):
        # Both tools read the same local config, so their --list must match.
        ag_path = ROOT / "bin" / "get-secret"
        ag_loader = SourceFileLoader("get_secret_x", str(ag_path))
        ag_spec = importlib.util.spec_from_loader("get_secret_x", ag_loader)
        assert ag_spec is not None
        agmod = importlib.util.module_from_spec(ag_spec)
        sys.modules["get_secret_x"] = agmod
        ag_loader.exec_module(agmod)

        with _hermetic():
            mgr_out = io.StringIO()
            with contextlib.redirect_stdout(mgr_out):
                self.assertEqual(main(["--list"]), 0)

            ag_out = io.StringIO()
            with contextlib.redirect_stdout(ag_out):
                self.assertEqual(agmod.main(["--list"]), 0)

        self.assertEqual(mgr_out.getvalue(), ag_out.getvalue())
        self.assertIn("example-service", mgr_out.getvalue().splitlines())


# ---------------------------------------------------------------------------
# prompt_values
# ---------------------------------------------------------------------------


class TestPromptValues(unittest.TestCase):
    def test_prompts_per_env_var_no_echo(self):
        spec = _spec()
        with mock.patch("set_secret_cli.getpass.getpass", side_effect=[SENTINEL, SENTINEL2]):
            values = prompt_values(spec)
        self.assertEqual(values, [SENTINEL, SENTINEL2])

    def test_empty_then_retry_accepts(self):
        spec = _spec(env=("ONE",), desktop_items=("i",), headless_fields=("f",))
        with mock.patch("set_secret_cli.getpass.getpass", side_effect=["", SENTINEL]):
            self.assertEqual(prompt_values(spec), [SENTINEL])

    def test_empty_twice_errors(self):
        spec = _spec(env=("ONE",), desktop_items=("i",), headless_fields=("f",))
        with mock.patch("set_secret_cli.getpass.getpass", side_effect=["", ""]):
            with self.assertRaises(SecretError):
                prompt_values(spec)


# ---------------------------------------------------------------------------
# store_keyring
# ---------------------------------------------------------------------------


class TestStoreKeyring(unittest.TestCase):
    def test_stores_each_item_value_on_stdin_not_argv(self):
        spec = _spec()
        calls = []

        def fake_run(cmd, *a, **kw):
            calls.append((cmd, kw.get("input")))
            return _ok()

        with (
            mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/secret-tool"),
            mock.patch("set_secret_cli.subprocess.run", side_effect=fake_run),
        ):
            store_keyring(spec, [SENTINEL, SENTINEL2], verbose=False)

        self.assertEqual(len(calls), 2)
        for (cmd, stdin_input), item, value in zip(
            calls, spec.desktop_items, [SENTINEL, SENTINEL2], strict=True
        ):
            self.assertEqual(cmd[:2], ["secret-tool", "store"])
            self.assertIn(item, cmd)
            self.assertIn("get-secret", cmd)
            # The value is on stdin, never in argv.
            self.assertEqual(stdin_input, value)
            self.assertNotIn(value, cmd)

    def test_missing_tool_errors(self):
        with mock.patch("get_secret.secretspec.shutil.which", return_value=None):
            with self.assertRaises(SecretError) as ctx:
                store_keyring(_spec(), [SENTINEL, SENTINEL2], verbose=False)
        self.assertIn("libsecret-tools", str(ctx.exception))

    def test_store_failure_errors(self):
        with (
            mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/secret-tool"),
            mock.patch("set_secret_cli.subprocess.run", return_value=_ok(returncode=1)),
        ):
            with self.assertRaises(SecretError):
                store_keyring(_spec(), [SENTINEL, SENTINEL2], verbose=False)


# ---------------------------------------------------------------------------
# store_headless
# ---------------------------------------------------------------------------


class TestStoreHeadless(unittest.TestCase):
    def test_sets_each_field_via_sops(self):
        spec = _spec()
        calls = []

        def fake_run(cmd, *a, **kw):
            calls.append(cmd)
            return _ok()

        with tempfile.TemporaryDirectory() as d:
            vault = Path(d) / "get-secret" / "secrets.enc.yaml"
            vault.parent.mkdir(parents=True)
            vault.write_text("encrypted")
            env = {"XDG_CONFIG_HOME": d}
            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/sops"),
                mock.patch("set_secret_cli.subprocess.run", side_effect=fake_run),
            ):
                store_headless(spec, [SENTINEL, SENTINEL2], env, verbose=False)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:2], ["sops", "set"])
        # The json-path targets the right key/field; value is json-encoded.
        self.assertIn('["example-service"]["client_id"]', calls[0])
        self.assertIn(json.dumps(SENTINEL), calls[0])
        self.assertIn('["example-service"]["client_secret"]', calls[1])

    def test_missing_vault_no_recipient_errors(self):
        # No vault and no age recipient: cannot create -> clear error.
        with tempfile.TemporaryDirectory() as d:
            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/sops"),
                self.assertRaises(SecretError) as ctx,
            ):
                store_headless(
                    _spec(), [SENTINEL, SENTINEL2], {"XDG_CONFIG_HOME": d}, verbose=False
                )
        self.assertIn("no age recipient", str(ctx.exception))

    def test_missing_vault_with_recipient_creates_it(self):
        # No vault but a .sops.yaml recipient exists: it is bootstrapped
        # (sops --encrypt an empty {}) then the values are set.
        spec = _spec()
        calls = []

        def fake_run(cmd, *a, **kw):
            calls.append(cmd)
            return _ok()

        with tempfile.TemporaryDirectory() as d:
            sops_cfg = Path(d) / "get-secret" / ".sops.yaml"
            sops_cfg.parent.mkdir(parents=True)
            sops_cfg.write_text("creation_rules:\n  - age: age1xxxx\n")
            env = {"XDG_CONFIG_HOME": d}
            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/sops"),
                mock.patch("set_secret_cli.subprocess.run", side_effect=fake_run),
            ):
                store_headless(spec, [SENTINEL, SENTINEL2], env, verbose=False)
        # First call creates the vault, then one sops set per field.
        self.assertEqual(calls[0][:3], ["sops", "--encrypt", "--in-place"])
        self.assertEqual([c[:2] for c in calls[1:]], [["sops", "set"], ["sops", "set"]])

    def test_missing_tool_errors(self):
        with tempfile.TemporaryDirectory() as d:
            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value=None),
                self.assertRaises(SecretError) as ctx,
            ):
                store_headless(
                    _spec(), [SENTINEL, SENTINEL2], {"XDG_CONFIG_HOME": d}, verbose=False
                )
        self.assertIn("getsops", str(ctx.exception))


# ---------------------------------------------------------------------------
# main() backend selection and errors
# ---------------------------------------------------------------------------


class TestMain(unittest.TestCase):
    def test_unknown_name_errors(self):
        err = io.StringIO()
        with _hermetic(), contextlib.redirect_stderr(err):
            rc = main(["no-such-name"])
        self.assertEqual(rc, 1)
        msg = err.getvalue()
        self.assertIn("not configured", msg)
        # Includes a ready-to-paste example entry for this exact name...
        self.assertIn('"no-such-name":', msg)
        self.assertIn("NO_SUCH_NAME_ID", msg)
        # ...and a short field description.
        self.assertIn("policy", msg)
        self.assertIn("prompt-always", msg)

    def test_missing_name_without_list_errors(self):
        err = io.StringIO()
        with _hermetic(), contextlib.redirect_stderr(err):
            rc = main([])
        self.assertEqual(rc, 1)
        self.assertIn("name is required", err.getvalue())

    def test_default_stores_both(self):
        out = io.StringIO()
        with (
            _hermetic(),
            mock.patch("set_secret_cli.prompt_values", return_value=[SENTINEL, SENTINEL2]),
            mock.patch("set_secret_cli.store_keyring") as sk,
            mock.patch("set_secret_cli.store_headless") as sh,
            contextlib.redirect_stdout(out),
        ):
            rc = main(["example-service"])
        self.assertEqual(rc, 0)
        sk.assert_called_once()
        sh.assert_called_once()
        self.assertNotIn(SENTINEL, out.getvalue())

    def test_keyring_only(self):
        with (
            _hermetic(),
            mock.patch("set_secret_cli.prompt_values", return_value=[SENTINEL, SENTINEL2]),
            mock.patch("set_secret_cli.store_keyring") as sk,
            mock.patch("set_secret_cli.store_headless") as sh,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = main(["example-service", "--keyring"])
        self.assertEqual(rc, 0)
        sk.assert_called_once()
        sh.assert_not_called()

    def test_headless_only(self):
        with (
            _hermetic(),
            mock.patch("set_secret_cli.prompt_values", return_value=[SENTINEL, SENTINEL2]),
            mock.patch("set_secret_cli.store_keyring") as sk,
            mock.patch("set_secret_cli.store_headless") as sh,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = main(["example-service", "--headless"])
        self.assertEqual(rc, 0)
        sk.assert_not_called()
        sh.assert_called_once()

    def test_keyring_and_headless_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            main(["example-service", "--keyring", "--headless"])

    def test_list_and_test_env_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            main(["--list", "--test-env"])


# ---------------------------------------------------------------------------
# Interactive-use guard (blocks the common agent case)
# ---------------------------------------------------------------------------


class TestInteractiveGuard(unittest.TestCase):
    def test_refuses_non_interactive_without_override(self):
        # Neither stdin nor stdout is a TTY and the override is not set -> the
        # tool refuses and logs the blocked attempt. The streams are faked so the
        # test also passes when the suite is run from a real terminal.
        with tempfile.TemporaryDirectory() as d:
            err = io.StringIO()
            env = {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d}
            env.pop("SET_SECRET_ALLOW_NONINTERACTIVE", None)
            with (
                mock.patch.dict(os.environ, env, clear=True),
                contextlib.redirect_stderr(err),
                mock.patch("set_secret_cli.sys.stdin") as stdin,
                mock.patch("set_secret_cli.sys.stdout") as stdout,
            ):
                stdin.isatty.return_value = False
                stdout.isatty.return_value = False
                rc = main(["--list"])
            self.assertEqual(rc, 1)
            self.assertIn("interactive human use only", err.getvalue())
            log = (Path(d) / "get-secret" / "audit.log").read_text()
            self.assertIn("blocked", log)

    def test_override_allows_non_interactive(self):
        with tempfile.TemporaryDirectory() as d:
            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "XDG_CONFIG_HOME": d,
                        "XDG_STATE_HOME": d,
                        "SET_SECRET_ALLOW_NONINTERACTIVE": "1",
                    },
                    clear=True,
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(["--list"]), 0)  # empty config -> OK

    def test_interactive_tty_allowed(self):
        # A real terminal (both stdio are TTYs) is allowed without the override.
        with tempfile.TemporaryDirectory() as d:
            with (
                mock.patch.dict(
                    os.environ,
                    {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d},
                    clear=True,
                ),
                mock.patch("set_secret_cli.sys.stdin") as stdin,
                mock.patch("set_secret_cli.sys.stdout") as stdout,
            ):
                stdin.isatty.return_value = True
                stdout.isatty.return_value = True
                self.assertEqual(main(["--list"]), 0)


# ---------------------------------------------------------------------------
# Backend-filtered --list
# ---------------------------------------------------------------------------


class TestBackendFilteredList(unittest.TestCase):
    def _config(self) -> dict:
        return {
            "both-name": _spec(name="both-name"),  # has desktop + headless
            "keyring-only": _spec(
                name="keyring-only", headless_fields=(), env=("A",), desktop_items=("i",)
            ),
            "headless-only": _spec(
                name="headless-only", desktop_items=(), env=("A",), headless_fields=("f",)
            ),
        }

    def test_both_lists_only_names_in_both(self):
        names = names_for_backends(self._config(), do_keyring=True, do_headless=True)
        self.assertEqual(names, ["both-name"])

    def test_keyring_lists_keyring_capable(self):
        names = names_for_backends(self._config(), do_keyring=True, do_headless=False)
        self.assertEqual(names, ["both-name", "keyring-only"])

    def test_headless_lists_headless_capable(self):
        names = names_for_backends(self._config(), do_keyring=False, do_headless=True)
        self.assertEqual(names, ["both-name", "headless-only"])

    def test_main_list_keyring_restricts(self):
        cfg = self._config()
        out = io.StringIO()
        with (
            _hermetic(config=None),
            mock.patch("set_secret_cli.load_config", return_value=cfg),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(main(["--list", "--keyring"]), 0)
        self.assertEqual(out.getvalue().splitlines(), ["both-name", "keyring-only"])


# ---------------------------------------------------------------------------
# --test-env
# ---------------------------------------------------------------------------


class TestTestEnv(unittest.TestCase):
    def _add_recipient(self, d: Path) -> None:
        """Give the headless storage check an age recipient to find."""
        sops_cfg = d / "get-secret" / ".sops.yaml"
        sops_cfg.parent.mkdir(parents=True, exist_ok=True)
        sops_cfg.write_text("creation_rules:\n  - age: age1xxxx\n")

    def test_both_all_present(self):
        out = io.StringIO()
        with _hermetic(config=None) as d:  # no config file -> config OK
            self._add_recipient(d)
            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
                contextlib.redirect_stdout(out),
            ):
                self.assertEqual(main(["--test-env"]), 0)
        text = out.getvalue()
        for tool in ("pkexec", "secret-tool", "age", "sops"):
            self.assertIn(tool, text)
        self.assertNotIn("MISSING", text)
        self.assertIn("config    OK", text)
        # Headless storage not created yet but a recipient exists -> INFO.
        self.assertIn("vault", text)

    def test_headless_only_checks_headless_tools(self):
        out = io.StringIO()
        with _hermetic(config=None) as d:
            self._add_recipient(d)
            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
                contextlib.redirect_stdout(out),
            ):
                self.assertEqual(main(["--test-env", "--headless"]), 0)
        text = out.getvalue()
        self.assertIn("sops", text)
        self.assertIn("age", text)
        self.assertIn("vault", text)  # storage is checked for headless
        # Keyring tools are not probed when only headless is selected.
        self.assertNotIn("pkexec", text)
        self.assertNotIn("secret-tool", text)

    def test_headless_missing_storage_fails(self):
        # Headless selected, tools present, but no vault and no recipient.
        out = io.StringIO()
        with (
            _hermetic(config=None),
            mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(main(["--test-env", "--headless"]), 1)
        self.assertIn("vault", out.getvalue())
        self.assertIn("MISSING", out.getvalue())

    def test_missing_tool_returns_nonzero(self):
        out = io.StringIO()
        with (
            _hermetic(config=None),
            mock.patch("get_secret.secretspec.shutil.which", return_value=None),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(main(["--test-env", "--keyring"]), 1)
        self.assertIn("MISSING", out.getvalue())

    def test_broken_config_makes_test_env_fail(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "get-secret" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text("{ not json")
            out = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "XDG_CONFIG_HOME": d,
                        "XDG_STATE_HOME": d,
                        "SET_SECRET_ALLOW_NONINTERACTIVE": "1",
                    },
                    clear=False,
                ),
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
                contextlib.redirect_stdout(out),
            ):
                # Tools present but the config is broken -> non-zero.
                self.assertEqual(main(["--test-env"]), 1)
            self.assertIn("problem", out.getvalue())

    def test_test_env_needs_no_config(self):
        # test_env must not build the full config via load_config (it only
        # validates). Use --keyring so no headless storage check is involved.
        out = io.StringIO()
        with (
            _hermetic(config=None),
            mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
            mock.patch(
                "set_secret_cli.load_config", side_effect=AssertionError("should not be called")
            ),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(main(["--test-env", "--keyring"]), 0)


# ---------------------------------------------------------------------------
# --audit
# ---------------------------------------------------------------------------


class TestAudit(unittest.TestCase):
    def test_audit_is_itself_logged_as_invocation(self):
        # Viewing the log is a use and is itself recorded (the requirement: the
        # exact command is logged whenever the log is viewed).
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ,
                    {"XDG_STATE_HOME": d, "SET_SECRET_ALLOW_NONINTERACTIVE": "1"},
                    clear=False,
                ),
                contextlib.redirect_stdout(out),
            ):
                self.assertEqual(main(["--audit"]), 0)
            text = out.getvalue()
            self.assertIn("audit log:", text)
            # The --audit invocation appears in its own output.
            self.assertIn("invoke", text)
            self.assertIn("--audit", text)

    def test_prints_path_and_last_lines(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "get-secret" / "audit.log"
            log.parent.mkdir(parents=True)
            # 20 pre-existing lines; --audit appends one invoke line (21 total),
            # and only the last 15 are shown.
            log.write_text("".join(f"line{i}\n" for i in range(20)), encoding="utf-8")
            out = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ,
                    {"XDG_STATE_HOME": d, "SET_SECRET_ALLOW_NONINTERACTIVE": "1"},
                    clear=False,
                ),
                contextlib.redirect_stdout(out),
            ):
                self.assertEqual(main(["--audit"]), 0)
            text = out.getvalue()
            self.assertIn(str(log), text)
            self.assertIn("last 15 of 21", text)
            self.assertIn("line19", text)  # newest pre-existing shown
            self.assertNotIn("line5", text)  # trimmed (now 1 further out)
            self.assertIn("line6", text)  # first of the last 15

    def test_audit_needs_no_config(self):
        with tempfile.TemporaryDirectory() as d:
            with (
                mock.patch.dict(
                    os.environ,
                    {"XDG_STATE_HOME": d, "SET_SECRET_ALLOW_NONINTERACTIVE": "1"},
                    clear=False,
                ),
                mock.patch(
                    "set_secret_cli.load_config",
                    side_effect=AssertionError("should not be called"),
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(["--audit"]), 0)


# ---------------------------------------------------------------------------
# example_config_entry (shared snippet)
# ---------------------------------------------------------------------------


class TestExampleConfigEntry(unittest.TestCase):
    def test_entry_is_valid_json_object_member(self):
        from get_secret import example_config_entry

        snippet = example_config_entry("my-svc")
        # Wrapping in braces must yield a parseable object with the right shape.
        obj = json.loads("{" + snippet + "}")
        self.assertIn("my-svc", obj)
        entry = obj["my-svc"]
        self.assertEqual(entry["env"], ["MY_SVC_ID", "MY_SVC_SECRET"])
        self.assertEqual(entry["desktop"]["items"], ["my-svc-id", "my-svc-secret"])
        self.assertEqual(entry["headless"]["yaml_key"], "my-svc")
        self.assertEqual(entry["policy"], {"cache": 900})


# ---------------------------------------------------------------------------
# load_config never raises / validate_config reports problems
# ---------------------------------------------------------------------------


class TestConfigRobustness(unittest.TestCase):
    def _write(self, d: str, text: str) -> dict[str, str]:
        cfg = Path(d) / "get-secret" / "config.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(text)
        return {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d}

    def test_missing_file_empty_no_problems(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d}
            self.assertEqual(load_config(env), {})
            self.assertEqual(validate_config(env), [])
            # A missing file is NOT an audit event.
            self.assertFalse((Path(d) / "get-secret" / "audit.log").exists())

    def test_bad_json_empty_and_audited(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._write(d, "{ not json")
            self.assertEqual(load_config(env), {})  # never raises
            problems = validate_config(env)
            self.assertTrue(problems)
            # The broken config is recorded in the audit log.
            log = (Path(d) / "get-secret" / "audit.log").read_text()
            self.assertIn("config-error", log)

    def test_malformed_entry_skipped_valid_kept(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._write(
                d,
                json.dumps(
                    {
                        "good": {
                            "env": ["A"],
                            "desktop": {"attribute": "get-secret", "items": ["i"]},
                            "headless": {"yaml_key": "good", "fields": ["f"]},
                            "policy": "prompt-always",
                        },
                        "bad": {
                            "env": ["A", "B"],
                            "desktop": {"items": ["one"]},
                            "headless": {"fields": ["x", "y"]},
                        },
                    }
                ),
            )
            config = load_config(env)
            self.assertIn("good", config)  # valid entry kept
            self.assertNotIn("bad", config)  # malformed entry skipped
            problems = validate_config(env)
            self.assertTrue(any("bad" in p for p in problems))

    def test_never_leaks_path_in_problems_for_missing_file(self):
        # validate_config for a missing file returns no problems at all.
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(validate_config({"XDG_CONFIG_HOME": d}), [])


class TestEnsureConfigFile(unittest.TestCase):
    def test_creates_empty_config_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d}
            path = ensure_config_file(env)
            self.assertTrue(path.is_file())
            self.assertEqual(json.loads(path.read_text()), {})

    def test_does_not_overwrite_existing(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "get-secret" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text('{"keep": 1}')
            ensure_config_file({"XDG_CONFIG_HOME": d})
            self.assertEqual(cfg.read_text(), '{"keep": 1}')


class TestSopsEnv(unittest.TestCase):
    def test_defaults_to_standard_key_when_present_and_unset(self):
        # Default setup: user has NOT exported SOPS_AGE_KEY_FILE; the standard
        # key exists -> the tool points sops at it automatically.
        with tempfile.TemporaryDirectory() as d:
            key = default_age_key_path({"HOME": d})
            key.parent.mkdir(parents=True)
            key.write_text("AGE-SECRET-KEY-fake")
            out = sops_env({"HOME": d, "PATH": "/usr/bin"})
            self.assertEqual(out["SOPS_AGE_KEY_FILE"], str(key))
            self.assertEqual(out["PATH"], "/usr/bin")  # rest of env preserved

    def test_user_setting_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            key = default_age_key_path({"HOME": d})
            key.parent.mkdir(parents=True)
            key.write_text("AGE-SECRET-KEY-fake")
            out = sops_env({"HOME": d, "SOPS_AGE_KEY_FILE": "/custom/path"})
            self.assertEqual(out["SOPS_AGE_KEY_FILE"], "/custom/path")

    def test_no_default_when_key_absent(self):
        with tempfile.TemporaryDirectory() as d:
            out = sops_env({"HOME": d})  # no key file at the default path
            self.assertNotIn("SOPS_AGE_KEY_FILE", out)


if __name__ == "__main__":
    unittest.main()
