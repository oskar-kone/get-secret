"""Unit tests for the get-secret tool. Stdlib only; no GUI/network/secrets.

The tool file is extensionless (``bin/get-secret``), so it is loaded by
path under the module name ``get_secret_cli`` rather than imported by filename.

The desktop (pkexec/secret-tool) and headless (sops) backends are exercised
only through mocked ``subprocess``/``shutil.which`` because those tools are not
installed on this host.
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


def _load_get_secret():
    """Load the extensionless ``bin/get-secret`` as module ``get_secret_cli``.

    The file has no ``.py`` suffix, so the loader is specified explicitly rather
    than inferred from the extension.
    """
    path = ROOT / "bin" / "get-secret"
    # The tool imports ``get_secret`` from the repository root, so that dir must be importable.
    sys.path.insert(0, str(ROOT))
    loader = SourceFileLoader("get_secret_cli", str(path))
    spec = importlib.util.spec_from_loader("get_secret_cli", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["get_secret_cli"] = module
    loader.exec_module(module)
    return module


get_secret_cli = _load_get_secret()

# require_tool/load_config/resolve_name live in the shared get_secret.secretspec
# module; import it so patches like "get_secret.secretspec.shutil.which" resolve.
import get_secret.secretspec  # noqa: E402, F401  (used via mock.patch string targets)

SecretError = get_secret_cli.SecretError
SecretSpec = get_secret_cli.SecretSpec
approve_headless = get_secret_cli.approve_headless
build_child_env = get_secret_cli.build_child_env
check_policy = get_secret_cli.check_policy
detect_backend = get_secret_cli.detect_backend
list_names = get_secret_cli.list_names
load_config = get_secret_cli.load_config
main = get_secret_cli.main
read_secret_desktop = get_secret_cli.read_secret_desktop
read_secret_headless = get_secret_cli.read_secret_headless
require_tool = get_secret_cli.require_tool
resolve_name = get_secret_cli.resolve_name
run = get_secret_cli.run
write_cache_marker = get_secret_cli.write_cache_marker

from get_secret import audit_log_path, format_audit_line, validate_config  # noqa: E402

# A sentinel secret value that must never appear in audit lines or cache markers.
SENTINEL = "TOPSECRET-VALUE-xyz"


def _completed(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr="")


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


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


class TestLoadConfig(unittest.TestCase):
    def _env_with_config(self, d: str, payload: dict) -> dict[str, str]:
        """Write the local config under temp *d* and return a matching env."""
        cfg = Path(d) / "get-secret" / "config.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps(payload))
        return {"XDG_CONFIG_HOME": d}

    def test_parses_entry(self):
        env = self._env_with_config(
            tempfile.mkdtemp(),
            {
                "example-service": {
                    "env": ["EXAMPLE_CLIENT_ID", "EXAMPLE_CLIENT_SECRET"],
                    "desktop": {"attribute": "get-secret", "items": ["a", "b"]},
                    "headless": {"yaml_key": "example-service", "fields": ["id", "secret"]},
                    "policy": {"cache": 900},
                }
            },
        )
        config = load_config(env)
        spec = config["example-service"]
        self.assertEqual(spec.env, ("EXAMPLE_CLIENT_ID", "EXAMPLE_CLIENT_SECRET"))
        self.assertEqual(spec.desktop_attribute, "get-secret")
        self.assertEqual(spec.policy, 900)

    def test_mismatched_lengths_skipped_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._env_with_config(
                d,
                {
                    "x": {
                        "env": ["A", "B"],
                        "desktop": {"attribute": "get-secret", "items": ["only-one"]},
                        "headless": {"yaml_key": "x", "fields": ["a", "b"]},
                        "policy": "prompt-always",
                    }
                },
            )
            env["XDG_STATE_HOME"] = d  # keep the config-error audit note hermetic
            # load_config never raises: the bad entry is skipped.
            self.assertEqual(load_config(env), {})
            # validate_config reports the precise problem.
            problems = validate_config(env)
            self.assertTrue(any("equal length" in p for p in problems))

    def test_bad_policy_skipped_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._env_with_config(
                d,
                {
                    "x": {
                        "env": ["A"],
                        "desktop": {"attribute": "get-secret", "items": ["i"]},
                        "headless": {"yaml_key": "x", "fields": ["f"]},
                        "policy": "sometimes",
                    }
                },
            )
            env["XDG_STATE_HOME"] = d
            self.assertEqual(load_config(env), {})
            problems = validate_config(env)
            self.assertTrue(any("invalid policy" in p for p in problems))

    def test_cache_policy_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._env_with_config(
                d,
                {
                    "x": {
                        "env": ["A"],
                        "desktop": {"attribute": "get-secret", "items": ["i"]},
                        "headless": {"yaml_key": "x", "fields": ["f"]},
                        "policy": {"cache": 300},
                    }
                },
            )
            config = load_config(env)
            self.assertEqual(config["x"].policy, 300)

    def test_missing_file_is_empty_not_error(self):
        # A missing config file is a normal first-run state: empty config, no
        # error, no problems reported (and no path leaked).
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d}
            self.assertEqual(load_config(env), {})
            self.assertEqual(validate_config(env), [])


# ---------------------------------------------------------------------------
# Name resolution and env mapping
# ---------------------------------------------------------------------------


class TestNameAndEnv(unittest.TestCase):
    def test_name_to_env_mapping(self):
        spec = _spec()
        self.assertEqual(list(spec.env), ["EXAMPLE_CLIENT_ID", "EXAMPLE_CLIENT_SECRET"])

    def test_build_child_env_sets_only_child(self):
        parent = {"PATH": "/usr/bin"}
        spec = _spec()
        child = build_child_env(parent, spec, ["ID-VALUE", SENTINEL])
        self.assertEqual(child["EXAMPLE_CLIENT_ID"], "ID-VALUE")
        self.assertEqual(child["EXAMPLE_CLIENT_SECRET"], SENTINEL)
        # Parent mapping is untouched.
        self.assertNotIn("EXAMPLE_CLIENT_ID", parent)
        self.assertNotIn("EXAMPLE_CLIENT_SECRET", parent)

    def test_unknown_name_has_no_backend_coords(self):
        spec = resolve_name({}, "mystery")
        self.assertEqual(spec.desktop_items, ())
        self.assertEqual(spec.headless_fields, ())
        self.assertEqual(spec.policy, "prompt-always")


# ---------------------------------------------------------------------------
# Backend detection
# ---------------------------------------------------------------------------


class TestDetectBackend(unittest.TestCase):
    def test_desktop_with_dbus_and_display(self):
        env = {"DBUS_SESSION_BUS_ADDRESS": "unix:x", "DISPLAY": ":0"}
        self.assertEqual(detect_backend(env), "desktop")

    def test_desktop_with_wayland(self):
        env = {"DBUS_SESSION_BUS_ADDRESS": "unix:x", "WAYLAND_DISPLAY": "wayland-0"}
        self.assertEqual(detect_backend(env), "desktop")

    def test_headless_without_display(self):
        self.assertEqual(detect_backend({"DBUS_SESSION_BUS_ADDRESS": "unix:x"}), "headless")

    def test_headless_empty(self):
        self.assertEqual(detect_backend({}), "headless")


# ---------------------------------------------------------------------------
# Tool presence
# ---------------------------------------------------------------------------


class TestRequireTool(unittest.TestCase):
    def test_missing_secret_tool_message(self):
        with mock.patch("get_secret.secretspec.shutil.which", return_value=None):
            with self.assertRaises(SecretError) as ctx:
                require_tool("secret-tool")
        self.assertIn("sudo apt install libsecret-tools", str(ctx.exception))

    def test_missing_sops_message(self):
        with mock.patch("get_secret.secretspec.shutil.which", return_value=None):
            with self.assertRaises(SecretError) as ctx:
                require_tool("sops")
        self.assertIn("github.com/getsops/sops/releases", str(ctx.exception))

    def test_present_tool_ok(self):
        with mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/pkexec"):
            require_tool("pkexec")  # no raise


# ---------------------------------------------------------------------------
# Desktop backend
# ---------------------------------------------------------------------------


class TestDesktopRead(unittest.TestCase):
    def test_reads_values(self):
        spec = _spec()
        outs = [_completed(stdout="ID-VALUE\n"), _completed(stdout=SENTINEL + "\n")]
        with (
            mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/secret-tool"),
            mock.patch("get_secret_cli.subprocess.run", side_effect=outs),
        ):
            values = read_secret_desktop(spec)
        self.assertEqual(values, ["ID-VALUE", SENTINEL])

    def test_not_found_names_missing_item(self):
        spec = _spec()
        with (
            mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/secret-tool"),
            mock.patch("get_secret_cli.subprocess.run", return_value=_completed(returncode=1)),
        ):
            with self.assertRaises(SecretError) as ctx:
                read_secret_desktop(spec)
        msg = str(ctx.exception)
        self.assertEqual(msg, "example-service: no stored value for example-service-id")


# ---------------------------------------------------------------------------
# Headless backend
# ---------------------------------------------------------------------------


class TestHeadlessRead(unittest.TestCase):
    def _env_with_vault(self, d: str, content: str | None) -> dict[str, str]:
        """Return an env pointing config at *d*; write the vault if *content*."""
        if content is not None:
            vault = Path(d) / "get-secret" / "secrets.enc.json"
            vault.parent.mkdir(parents=True, exist_ok=True)
            vault.write_text(content)
        return {"XDG_CONFIG_HOME": d}

    def test_reads_values_via_sops_and_inprocess_parser(self):
        spec = _spec()
        with tempfile.TemporaryDirectory() as d:
            env = self._env_with_vault(d, "encrypted")

            # Only sops is shelled out to now; the JSON is parsed in-process.
            decrypted = json.dumps(
                {
                    "example-service": {"client_id": "ID-VALUE", "client_secret": SENTINEL},
                    "sops": {"version": "3.9.0"},
                }
            )

            def fake_run(cmd, *a, **kw):
                if cmd[0] == "sops":
                    return _completed(stdout=decrypted)
                raise AssertionError(cmd)

            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
                mock.patch("get_secret_cli.subprocess.run", side_effect=fake_run),
            ):
                values = read_secret_headless(spec, env)
        self.assertEqual(values, ["ID-VALUE", SENTINEL])

    def test_missing_field_message(self):
        spec = _spec()
        with tempfile.TemporaryDirectory() as d:
            env = self._env_with_vault(d, "encrypted")

            def fake_run(cmd, *a, **kw):
                if cmd[0] == "sops":
                    # client_secret absent -> reported as missing.
                    return _completed(
                        stdout=json.dumps({"example-service": {"client_id": "ID-VALUE"}})
                    )
                raise AssertionError(cmd)

            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
                mock.patch("get_secret_cli.subprocess.run", side_effect=fake_run),
                self.assertRaises(SecretError) as ctx,
            ):
                read_secret_headless(spec, env)
        self.assertEqual(
            str(ctx.exception), "example-service: no stored value for example-service.client_secret"
        )

    def test_missing_file_message(self):
        spec = _spec()
        with tempfile.TemporaryDirectory() as d:
            env = self._env_with_vault(d, None)  # no vault created
            with (
                mock.patch("get_secret.secretspec.shutil.which", return_value="/usr/bin/x"),
                self.assertRaises(SecretError) as ctx,
            ):
                read_secret_headless(spec, env)
        self.assertIn("secrets file not found", str(ctx.exception))


# ---------------------------------------------------------------------------
# Audit line
# ---------------------------------------------------------------------------


class TestAuditLine(unittest.TestCase):
    def test_fields_present_no_secret(self):
        line = format_audit_line(
            "2026-10-16T00:00:00+00:00",
            "get-secret",
            "example-service",
            "desktop",
            "allow",
            "python3 example-tool",
            4242,
        )
        self.assertIn("get-secret", line)
        self.assertIn("example-service", line)
        self.assertIn("desktop", line)
        self.assertIn("allow", line)
        self.assertIn("4242", line)
        self.assertIn("python3 example-tool", line)
        self.assertNotIn(SENTINEL, line)

    def test_deny_no_pid(self):
        line = format_audit_line("t", "get-secret", "n", "headless", "deny", "cmd", None)
        self.assertIn("deny", line)
        self.assertIn("\t-\t", line)


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


class TestPolicy(unittest.TestCase):
    def test_deny_without_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            decision = check_policy(_spec(policy="deny"), "x", Path(d), now=100.0)
        self.assertFalse(decision.allow)
        self.assertFalse(decision.prompt)

    def test_prompt_always_prompts(self):
        with tempfile.TemporaryDirectory() as d:
            decision = check_policy(_spec(policy="prompt-always"), "x", Path(d), now=100.0)
        self.assertFalse(decision.allow)
        self.assertTrue(decision.prompt)

    def test_cache_hit_and_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            spec = _spec(policy=300)
            write_cache_marker(state, "x", now=1000.0)
            # Within window: allowed, no prompt.
            within = check_policy(spec, "x", state, now=1200.0)
            self.assertTrue(within.allow)
            self.assertFalse(within.prompt)
            # After window: must re-prompt.
            after = check_policy(spec, "x", state, now=2000.0)
            self.assertFalse(after.allow)
            self.assertTrue(after.prompt)
            # Marker never contains the secret value.
            marker = next(state.glob("cache-*"))
            self.assertNotIn(SENTINEL, marker.read_text())


# ---------------------------------------------------------------------------
# Headless approval: fails closed without a controlling TTY
# ---------------------------------------------------------------------------


class TestApproveHeadless(unittest.TestCase):
    def test_no_tty_fails_closed(self):
        with (
            mock.patch("get_secret_cli.sys.stdin") as stdin,
            mock.patch("get_secret_cli.sys.stderr") as stderr,
        ):
            stdin.isatty.return_value = False
            stderr.isatty.return_value = True
            self.assertFalse(approve_headless("example-service"))

    def test_tty_yes_approves(self):
        with (
            mock.patch("get_secret_cli.sys.stdin") as stdin,
            mock.patch("get_secret_cli.sys.stderr") as stderr,
        ):
            stdin.isatty.return_value = True
            stderr.isatty.return_value = True
            stdin.readline.return_value = "y\n"
            self.assertTrue(approve_headless("example-service"))

    def test_tty_no_denies(self):
        with (
            mock.patch("get_secret_cli.sys.stdin") as stdin,
            mock.patch("get_secret_cli.sys.stderr") as stderr,
        ):
            stdin.isatty.return_value = True
            stderr.isatty.return_value = True
            stdin.readline.return_value = "\n"
            self.assertFalse(approve_headless("example-service"))


# ---------------------------------------------------------------------------
# run() orchestration
# ---------------------------------------------------------------------------


class TestRun(unittest.TestCase):
    def _env(self, d: str) -> dict[str, str]:
        """Env that keeps the audit log inside the temp dir *d* (hermetic)."""
        return {"XDG_STATE_HOME": d}

    def _audit_lines(self, env: dict[str, str]) -> list[str]:
        log = audit_log_path(env)
        if not log.is_file():
            return []
        return [ln for ln in log.read_text().splitlines() if ln]

    def test_deny_policy_aborts_without_spawn(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            env = self._env(d)
            spec = _spec(policy="deny")
            with mock.patch("get_secret_cli.spawn") as sp:
                with self.assertRaises(SecretError):
                    run(spec, "headless", ["cmd"], state, env, now=100.0)
            sp.assert_not_called()
            lines = self._audit_lines(env)
            self.assertEqual(len(lines), 1)
            self.assertIn("deny", lines[0])

    def test_desktop_denial_aborts_without_spawn(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            env = self._env(d)
            spec = _spec()
            with (
                mock.patch("get_secret_cli.approve_desktop", return_value=False),
                mock.patch("get_secret_cli.spawn") as sp,
            ):
                with self.assertRaises(SecretError):
                    run(spec, "desktop", ["cmd"], state, env, now=100.0)
            sp.assert_not_called()
            self.assertEqual(len(self._audit_lines(env)), 1)

    def test_desktop_approval_spawns_once(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            env = self._env(d)
            spec = _spec()
            with (
                mock.patch("get_secret_cli.approve_desktop", return_value=True),
                mock.patch("get_secret_cli.read_secret", return_value=["ID-VALUE", SENTINEL]),
                mock.patch("get_secret_cli.spawn", return_value=(0, 4242)) as sp,
            ):
                rc = run(spec, "desktop", ["cmd"], state, env, now=100.0)
            self.assertEqual(rc, 0)
            sp.assert_called_once()
            lines = self._audit_lines(env)
            self.assertEqual(len(lines), 1)
            self.assertIn("allow", lines[0])
            self.assertNotIn(SENTINEL, lines[0])

    def test_headless_denial_aborts_without_spawn(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            env = self._env(d)
            spec = _spec()
            with (
                mock.patch("get_secret_cli.approve_headless", return_value=False),
                mock.patch("get_secret_cli.spawn") as sp,
            ):
                with self.assertRaises(SecretError):
                    run(spec, "headless", ["cmd"], state, env, now=100.0)
            sp.assert_not_called()
            lines = self._audit_lines(env)
            self.assertEqual(len(lines), 1)
            self.assertIn("deny", lines[0])

    def test_headless_approval_spawns_once(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            env = self._env(d)
            spec = _spec()
            with (
                mock.patch("get_secret_cli.approve_headless", return_value=True),
                mock.patch("get_secret_cli.read_secret", return_value=["ID-VALUE", SENTINEL]),
                mock.patch("get_secret_cli.spawn", return_value=(0, 4242)) as sp,
            ):
                rc = run(spec, "headless", ["cmd"], state, env, now=100.0)
            self.assertEqual(rc, 0)
            sp.assert_called_once()
            lines = self._audit_lines(env)
            self.assertEqual(len(lines), 1)
            self.assertIn("allow", lines[0])
            self.assertNotIn(SENTINEL, lines[0])

    def test_end_to_end_env_reaches_child_only(self):
        captured: dict[str, dict[str, str]] = {}

        def fake_spawn(child_env, command):
            captured["env"] = child_env
            return 0, 7

        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            parent_env = {"PATH": "/usr/bin", "XDG_STATE_HOME": d}
            spec = _spec()
            with (
                mock.patch("get_secret_cli.approve_headless", return_value=True),
                mock.patch("get_secret_cli.read_secret", return_value=["ID-VALUE", SENTINEL]),
                mock.patch("get_secret_cli.spawn", side_effect=fake_spawn),
            ):
                # Headless still requires an approval event (here mocked as
                # granted); this proves the env wiring end to end.
                rc = run(
                    spec,
                    "headless",
                    ["python3", "example-tool"],
                    state,
                    parent_env,
                    now=100.0,
                )
        self.assertEqual(rc, 0)
        child = captured["env"]
        self.assertEqual(child["EXAMPLE_CLIENT_ID"], "ID-VALUE")
        self.assertEqual(child["EXAMPLE_CLIENT_SECRET"], SENTINEL)
        # Secrets never reach the parent mapping.
        self.assertNotIn("EXAMPLE_CLIENT_ID", parent_env)
        self.assertNotIn("EXAMPLE_CLIENT_SECRET", parent_env)


# ---------------------------------------------------------------------------
# Sliding cache window: approve once, consecutive calls do not re-prompt
# ---------------------------------------------------------------------------


class TestSlidingCache(unittest.TestCase):
    def _marker_stamp(self, state: Path, name: str) -> float:
        marker = state / f"cache-{name}"
        return float(marker.read_text().strip().split()[-1])

    def test_fresh_approval_writes_marker(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            spec = _spec(policy=900)
            with (
                mock.patch("get_secret_cli.approve_headless", return_value=True) as ap,
                mock.patch("get_secret_cli.read_secret", return_value=["a", "b"]),
                mock.patch("get_secret_cli.spawn", return_value=(0, 1)),
            ):
                run(spec, "headless", ["cmd"], state, {"XDG_STATE_HOME": d}, now=1000.0)
            ap.assert_called_once()  # prompted on first call
            self.assertEqual(self._marker_stamp(state, spec.name), 1000.0)

    def test_cache_hit_does_not_prompt_and_slides_window(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            spec = _spec(policy=900)
            write_cache_marker(state, spec.name, now=1000.0)
            with (
                mock.patch("get_secret_cli.approve_headless", return_value=True) as ap,
                mock.patch("get_secret_cli.approve_desktop", return_value=True) as ad,
                mock.patch("get_secret_cli.read_secret", return_value=["a", "b"]),
                mock.patch("get_secret_cli.spawn", return_value=(0, 1)),
            ):
                # 800s later: still inside the 900s window -> no prompt.
                run(spec, "headless", ["cmd"], state, {"XDG_STATE_HOME": d}, now=1800.0)
            ap.assert_not_called()
            ad.assert_not_called()
            # Window slid forward to the time of this call.
            self.assertEqual(self._marker_stamp(state, spec.name), 1800.0)

    def test_burst_of_calls_prompts_only_once(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            spec = _spec(policy=900)
            prompts = 0

            def fake_approve(name):
                nonlocal prompts
                prompts += 1
                return True

            with (
                mock.patch("get_secret_cli.approve_headless", side_effect=fake_approve),
                # Fresh list each call: run() wipes the returned list in place.
                mock.patch("get_secret_cli.read_secret", side_effect=lambda *a: ["a", "b"]),
                mock.patch("get_secret_cli.spawn", return_value=(0, 1)),
            ):
                # 50 consecutive calls, each 100s apart (< 900s window).
                for i in range(50):
                    run(
                        spec,
                        "headless",
                        ["cmd"],
                        state,
                        {"XDG_STATE_HOME": d},
                        now=1000.0 + i * 100,
                    )
            self.assertEqual(prompts, 1)

    def test_window_lapses_after_idle(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            spec = _spec(policy=900)
            write_cache_marker(state, spec.name, now=1000.0)
            with (
                mock.patch("get_secret_cli.approve_headless", return_value=True) as ap,
                mock.patch("get_secret_cli.read_secret", return_value=["a", "b"]),
                mock.patch("get_secret_cli.spawn", return_value=(0, 1)),
            ):
                # 2000s later: idle longer than the 900s window -> re-prompt.
                run(spec, "headless", ["cmd"], state, {"XDG_STATE_HOME": d}, now=3000.0)
            ap.assert_called_once()


# ---------------------------------------------------------------------------
# --list (names only, never values)
# ---------------------------------------------------------------------------


class TestListNames(unittest.TestCase):
    def test_prints_sorted_names(self):
        config = {
            "zebra": _spec(name="zebra"),
            "alpha": _spec(name="alpha"),
        }
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            list_names(config)
        self.assertEqual(buf.getvalue().splitlines(), ["alpha", "zebra"])

    def test_never_prints_values(self):
        config = {"example-service": _spec()}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            list_names(config)
        out = buf.getvalue()
        self.assertEqual(out.strip(), "example-service")
        self.assertNotIn(SENTINEL, out)
        # Env-var names and backend coordinates are not disclosed either.
        self.assertNotIn("EXAMPLE_CLIENT_ID", out)
        self.assertNotIn("example-service-id", out)

    def _write_local_config(self, d: str) -> None:
        cfg = Path(d) / "get-secret" / "config.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(
            json.dumps(
                {
                    "example-service": {
                        "env": ["A", "B"],
                        "desktop": {"attribute": "get-secret", "items": ["a", "b"]},
                        "headless": {"yaml_key": "example-service", "fields": ["id", "secret"]},
                        "policy": {"cache": 900},
                    }
                }
            )
        )

    def test_main_list_reads_local_config(self):
        with tempfile.TemporaryDirectory() as d:
            self._write_local_config(d)
            buf = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}, clear=False),
                contextlib.redirect_stdout(buf),
            ):
                rc = main(["--list"])
            self.assertEqual(rc, 0)
            self.assertIn("example-service", buf.getvalue().splitlines())

    def test_main_list_short_flag(self):
        with tempfile.TemporaryDirectory() as d:
            self._write_local_config(d)
            buf = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}, clear=False),
                contextlib.redirect_stdout(buf),
            ):
                rc = main(["-l"])
            self.assertEqual(rc, 0)
            self.assertIn("example-service", buf.getvalue().splitlines())

    def test_main_missing_name_without_list_errors(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main([])
        self.assertEqual(rc, 1)
        self.assertIn("name is required", err.getvalue())


# ---------------------------------------------------------------------------
# Exact command line is always audited (even on failure)
# ---------------------------------------------------------------------------


class TestInvocationAudit(unittest.TestCase):
    def _audit_text(self, d: str) -> str:
        log = Path(d) / "get-secret" / "audit.log"
        return log.read_text() if log.is_file() else ""

    def test_unconfigured_name_still_logs_exact_command(self):
        # The reported bug: `get-secret hello env` failed with "no secret
        # configured" but was never recorded. It must be.
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d}
            with (
                mock.patch.dict(os.environ, env, clear=True),
                contextlib.redirect_stderr(io.StringIO()),
                # Force headless + no TTY so the unconfigured name fails fast.
                mock.patch("get_secret_cli.detect_backend", return_value="headless"),
                mock.patch("get_secret_cli.approve_headless", return_value=False),
            ):
                rc = main(["hello", "--", "env"])
            self.assertEqual(rc, 1)
            text = self._audit_text(d)
            # The exact command line is in the log, as an 'invoke' event.
            self.assertIn("invoke", text)
            self.assertIn("get-secret hello -- env", text)

    def test_list_logs_exact_command(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d}
            with (
                mock.patch.dict(os.environ, env, clear=True),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                main(["--list"])
            self.assertIn("get-secret --list", self._audit_text(d))

    def test_args_with_spaces_are_quoted(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d}
            with (
                mock.patch.dict(os.environ, env, clear=True),
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch("get_secret_cli.detect_backend", return_value="headless"),
                mock.patch("get_secret_cli.approve_headless", return_value=False),
            ):
                main(["hello", "--", "echo", "a b"])
            # The space-containing arg is shell-quoted so it stays one token.
            self.assertIn("'a b'", self._audit_text(d))


if __name__ == "__main__":
    unittest.main()
