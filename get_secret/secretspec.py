"""Shared config model for the get-secret reader and set-secret writer.

Both ``get-secret`` (reads a secret for a command) and
``set-secret`` (stores a secret) must agree on the same config,
the same name list, and the same backend coordinates, or ``--list`` and the
store/read paths could drift apart. This module is the single source of truth
for that model so they cannot.

The config is a per-machine file at ``$XDG_CONFIG_HOME/get-secret/config.json``
(default ``~/.config/get-secret/config.json``) — never in any repository. It
is a JSON object mapping a logical secret *name* to its env vars and backend
coordinates::

    {
      "<name>": {
        "env": ["VAR_A", "VAR_B"],
        "desktop":  {"attribute": "get-secret", "items": ["a-item", "b-item"]},
        "headless": {"key": "<name>", "fields": ["field_a", "field_b"]},
        "policy": "prompt-always" | "deny" | {"cache": <seconds>}
      }
    }

``env[i]`` pairs positionally with ``desktop.items[i]`` and
``headless.fields[i]`` — the i-th stored value becomes the i-th env var.

Stdlib only.
"""

from __future__ import annotations

import json
import shlex
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# Secrets config and the headless vault are LOCAL to the machine, never in the
# any repository: they live under $XDG_CONFIG_HOME/get-secret (default
# ~/.config/get-secret). The audit log lives under $XDG_STATE_HOME
# (default ~/.local/state).
APP_DIRNAME = "get-secret"
CONFIG_FILENAME = "config.json"
SECRETS_FILENAME = "secrets.enc.json"
RECIPIENT_FILENAME = "recipient.json"
AUDIT_DIRNAME = "get-secret"
# Default age identity sops decrypts the headless vault with. Used automatically
# so a default setup needs no SOPS_AGE_KEY_FILE export; override by setting that
# variable (or using a hardware token) for a non-default location.
DEFAULT_AGE_KEY = "~/.config/sops/age/keys.txt.age"
AUDIT_FILENAME = "audit.log"
# Default libsecret attribute used to tag desktop Secret Service items.
DESKTOP_ATTRIBUTE = "get-secret"

# Exact manual commands printed when a backend helper tool is missing. The
# tools never run these themselves; the operator does.
INSTALL_HINTS: dict[str, str] = {
    "pkexec": "sudo apt install policykit-1",
    "secret-tool": "sudo apt install libsecret-tools",
    "sops": "download sops from https://github.com/getsops/sops/releases "
    "and install it to /usr/local/bin",
    "age": "sudo apt install age",
}


class SecretError(RuntimeError):
    """A failure (bad config, missing tool/secret, denial, bad input)."""


@dataclass(frozen=True)
class SecretSpec:
    """Resolved config for one logical secret name.

    ``env[i]`` pairs positionally with ``desktop_items[i]`` and
    ``headless_fields[i]``. An unknown name yields a spec with empty backend
    coordinates and a default ``prompt-always`` policy, so a lookup still fails
    with an "add it manually" message rather than leaking that the name is
    unknown.
    """

    name: str
    env: tuple[str, ...]
    desktop_attribute: str
    desktop_items: tuple[str, ...]
    headless_key: str
    headless_fields: tuple[str, ...]
    policy: str | int  # "prompt-always" | "deny" | int (cache seconds)


def parse_policy(raw: object, name: str) -> str | int:
    """Validate and normalise a policy value from the config.

    Accepts ``"prompt-always"``, ``"deny"``, or ``{"cache": <seconds>}``.

    Raises:
        SecretError: on any other value.
    """
    if raw == "prompt-always" or raw == "deny":
        return raw
    if isinstance(raw, dict) and set(raw) == {"cache"}:
        secs = raw["cache"]
        if isinstance(secs, int) and not isinstance(secs, bool) and secs > 0:
            return secs
    raise SecretError(
        f"{name}: invalid policy {raw!r}; "
        'use "prompt-always", "deny", or {"cache": <positive seconds>}'
    )


def config_dir(env: dict[str, str]) -> Path:
    """Return the local app config dir: ``$XDG_CONFIG_HOME/get-secret``
    (default ``~/.config/get-secret``). This is a per-machine location,
    never inside any repository."""
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_DIRNAME


def config_path(env: dict[str, str]) -> Path:
    """Return the local config file path (``<config_dir>/config.json``)."""
    return config_dir(env) / CONFIG_FILENAME


def secrets_file_path(env: dict[str, str]) -> Path:
    """Return the local encrypted headless vault path
    (``<config_dir>/secrets.enc.json``)."""
    return config_dir(env) / SECRETS_FILENAME


def _parse_entry(name: str, entry: object) -> SecretSpec:
    """Parse and validate one config entry into a :class:`SecretSpec`.

    Raises:
        SecretError: if the entry is malformed (not an object, mismatched list
            lengths, or a bad policy).
    """
    if not isinstance(entry, dict):
        raise SecretError(f"{name}: entry must be a JSON object")
    env_vars = entry.get("env")
    desktop = entry.get("desktop", {})
    headless = entry.get("headless", {})
    items = desktop.get("items")
    fields = headless.get("fields")
    if not (isinstance(env_vars, list) and isinstance(items, list) and isinstance(fields, list)):
        raise SecretError(f"{name}: env, desktop.items and headless.fields must all be lists")
    if not (len(env_vars) == len(items) == len(fields)):
        raise SecretError(
            f"{name}: env ({len(env_vars)}), desktop.items ({len(items)}) and "
            f"headless.fields ({len(fields)}) must have equal length"
        )
    return SecretSpec(
        name=name,
        env=tuple(env_vars),
        desktop_attribute=str(desktop.get("attribute", DESKTOP_ATTRIBUTE)),
        desktop_items=tuple(items),
        headless_key=str(headless.get("key", name)),
        headless_fields=tuple(fields),
        policy=parse_policy(entry.get("policy", "prompt-always"), name),
    )


def _read_config_data(env: dict[str, str]) -> dict[str, object]:
    """Read the config file as a dict of raw entries.

    Returns ``{}`` when the file does not exist (that is a normal first-run
    state, not an error). Raises :class:`SecretError` only when the file exists
    but cannot be read or is not a JSON object.
    """
    path = config_path(env)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SecretError(f"config file is unreadable or not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SecretError("config must be a JSON object of name -> entry")
    return data


def validate_config(env: dict[str, str]) -> list[str]:
    """Return a list of human-readable problems with the config, or ``[]``.

    A missing config file is NOT a problem (empty config is valid). Reports an
    unreadable/non-object file and any malformed entry. Intended for
    ``set-secret`` (``--test-env`` and before storing), where the
    operator wants precise feedback.
    """
    problems: list[str] = []
    try:
        data = _read_config_data(env)
    except SecretError as exc:
        return [str(exc)]
    for name, entry in data.items():
        try:
            _parse_entry(name, entry)
        except SecretError as exc:
            problems.append(str(exc))
    return problems


def load_config(env: dict[str, str]) -> dict[str, SecretSpec]:
    """Return the name -> :class:`SecretSpec` map. **Never raises.**

    A missing config file yields an empty map (normal first-run state, not an
    audit event). If the file exists but is unreadable or contains malformed
    entries, the bad parts are skipped, the valid entries are still returned,
    and a single note is written to the audit log (so a broken config is visible
    to whoever reviews the log, without leaking a path to the caller).
    """
    try:
        data = _read_config_data(env)
    except SecretError as exc:
        append_audit(env, "config", "-", "-", "config-error", str(exc))
        return {}
    specs: dict[str, SecretSpec] = {}
    errors: list[str] = []
    for name, entry in data.items():
        try:
            specs[name] = _parse_entry(name, entry)
        except SecretError as exc:
            errors.append(str(exc))
    if errors:
        append_audit(env, "config", "-", "-", "config-error", "; ".join(errors))
    return specs


def resolve_name(config: dict[str, SecretSpec], name: str) -> SecretSpec:
    """Return the spec for *name*, or a default prompt-always spec with no
    backend coordinates for an unknown name (so a later lookup fails with an
    "add it manually" message rather than revealing the name is unknown)."""
    spec = config.get(name)
    if spec is not None:
        return spec
    return SecretSpec(
        name=name,
        env=(),
        desktop_attribute=DESKTOP_ATTRIBUTE,
        desktop_items=(),
        headless_key=name,
        headless_fields=(),
        policy="prompt-always",
    )


def format_name_list(config: dict[str, SecretSpec]) -> str:
    """Return the configured names, sorted, one per line (no trailing newline).

    Names only — never a value or any backend coordinate. Both ``get-secret
    --list`` and ``set-secret --list`` print exactly this, so they can
    never disagree.
    """
    return "\n".join(sorted(config))


def require_tool(name: str) -> None:
    """Raise :class:`SecretError` with the exact manual install command when
    *name* is not on PATH. Never installs anything."""
    if shutil.which(name) is not None:
        return
    hint = INSTALL_HINTS.get(name, f"install {name} manually")
    raise SecretError(f"{name} not found — install it manually: {hint}")


def audit_log_path(env: dict[str, str]) -> Path:
    """Return the audit log path: ``$XDG_STATE_HOME/get-secret/audit.log``
    (default ``~/.local/state/...``). Shared so every tool writes/reads the same
    location."""
    base = env.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / AUDIT_DIRNAME / AUDIT_FILENAME


def recipient_path(env: dict[str, str]) -> Path:
    """Return the age recipient file: ``<config_dir>/recipient.json``.

    It holds the public age recipient used to encrypt a NEW headless vault, as
    ``{"age": "age1..."}``. A public key is not a secret."""
    return config_dir(env) / RECIPIENT_FILENAME


def default_age_key_path(env: dict[str, str] | None = None) -> Path:
    """Return the default age identity path (``DEFAULT_AGE_KEY`` expanded).

    Honours ``$HOME`` from *env* when given, so it resolves consistently with
    the other env-based paths (and is testable)."""
    if env is not None and env.get("HOME"):
        return Path(DEFAULT_AGE_KEY.replace("~", env["HOME"], 1))
    return Path(DEFAULT_AGE_KEY).expanduser()


def sops_env(env: dict[str, str]) -> dict[str, str]:
    """Return the environment to run ``sops`` with.

    So a default setup needs no shell configuration, this points sops at the
    default age identity (:data:`DEFAULT_AGE_KEY`) when the user has not set
    ``SOPS_AGE_KEY_FILE`` / ``SOPS_AGE_KEY`` themselves and that default file
    exists. A user who keeps the key elsewhere (or uses a hardware token) simply
    exports ``SOPS_AGE_KEY_FILE`` and it is left untouched. The rest of the
    environment (PATH, etc.) is preserved so ``sops`` is still found. The age
    recipient from ``recipient.json`` is passed as ``SOPS_AGE_RECIPIENTS``, so
    sops needs no ``.sops.yaml``.
    """
    out = dict(env)
    already_set = out.get("SOPS_AGE_KEY_FILE") or out.get("SOPS_AGE_KEY")
    if not already_set:
        default = default_age_key_path(env)
        if default.is_file():
            out["SOPS_AGE_KEY_FILE"] = str(default)
    recipient = age_recipient(env)
    if recipient:
        out["SOPS_AGE_RECIPIENTS"] = recipient
    return out


def age_recipient(env: dict[str, str]) -> str | None:
    """Return the age recipient to encrypt a NEW vault to, or None.

    A recipient is needed only to *create* the vault. It comes from the
    ``SOPS_AGE_RECIPIENTS`` environment variable, or from ``recipient.json`` in
    the config dir (``{"age": "age1..."}``). Editing an existing vault needs the
    private key instead, which is not checked here. An unreadable or malformed
    file counts as not configured.
    """
    from_env = env.get("SOPS_AGE_RECIPIENTS")
    if from_env:
        return from_env
    try:
        data = json.loads(recipient_path(env).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("age") if isinstance(data, dict) else None
    return value if isinstance(value, str) and value else None


def age_recipient_configured(env: dict[str, str]) -> bool:
    """True if :func:`age_recipient` finds a recipient."""
    return age_recipient(env) is not None


def format_audit_line(
    ts: str, tool: str, name: str, backend: str, decision: str, command: str, pid: int | None
) -> str:
    """Return one tab-separated audit line.

    Fields: timestamp, tool (``get-secret`` / ``set-secret``), requested
    name, backend, decision/action, PID (or ``-``), and the command — never a
    secret value.
    """
    pid_text = str(pid) if pid is not None else "-"
    return f"{ts}\t{tool}\t{name}\t{backend}\t{decision}\t{pid_text}\t{command}"


def append_audit(
    env: dict[str, str],
    tool: str,
    name: str,
    backend: str,
    decision: str,
    command: str,
    pid: int | None = None,
) -> None:
    """Append one record to the shared audit log, creating its directory.

    Every secret access (``get-secret``) and every management action
    (``set-secret``) is recorded here. The line never contains a secret
    value — only what was done, by which tool, to which name.
    """
    path = audit_log_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).isoformat()
    line = format_audit_line(ts, tool, name, backend, decision, command, pid)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def format_command(tool: str, argv: list[str]) -> str:
    """Render the exact command line as a single, faithful, shell-safe string.

    ``shlex.quote`` each token so arguments containing spaces or special
    characters round-trip and stay on one audit line.
    """
    return " ".join(shlex.quote(part) for part in [tool, *argv])


def audit_invocation(env: dict[str, str], tool: str, argv: list[str]) -> None:
    """Log the exact command line for one invocation, as the first audit event.

    Call this at the very start of a tool's ``main`` so *every* use is recorded
    — including ones that later fail (an unconfigured name, a denied approval, a
    bad argument). The command is the tool plus its arguments, verbatim; it
    never contains a secret value (secrets are never passed on the command line
    by design).
    """
    append_audit(env, tool, "-", "-", "invoke", format_command(tool, argv))


def example_config_entry(name: str) -> str:
    """Return a compact, ready-to-paste JSON snippet for one config *name*.

    Derives the per-name coordinates from *name* so a copy-paste starting point
    is correct: env vars ``<NAME>_ID`` / ``<NAME>_SECRET`` paired with keyring
    items and headless fields. One line per key so it stays terminal-sized. The
    single source of truth for the config shape, used by the unknown-name hint
    (and tests).
    """
    env_stem = name.upper().replace("-", "_")

    def arr(*vals: str) -> str:
        return "[" + ", ".join(json.dumps(v) for v in vals) + "]"

    return (
        f'"{name}": {{\n'
        f'  "env": {arr(f"{env_stem}_ID", f"{env_stem}_SECRET")},\n'
        f'  "desktop": {{"attribute": "{DESKTOP_ATTRIBUTE}", '
        f'"items": {arr(f"{name}-id", f"{name}-secret")}}},\n'
        f'  "headless": {{"key": "{name}", "fields": {arr("id", "secret")}}},\n'
        f'  "policy": {{"cache": 900}}\n'
        f"}}"
    )
