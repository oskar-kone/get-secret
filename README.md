# get-secret

Hand a named secret to one command, after you approve it. The secret is never
written to disk, never passed on a command line and never shown on screen.

Two small command-line tools:

| Tool | Audience | What it does |
| --- | --- | --- |
| `get-secret` | anyone, including AI agents and scripts | Runs a command with the named secret in its environment, after approval. It cannot store or change secrets. |
| `set-secret` | a human at a terminal only | Stores the values of a named secret, lists names, checks dependencies and shows the audit log. |

Typical use: an AI coding agent needs an API token for a command. The agent runs
`get-secret my-service -- some-command`. You approve a dialog, the command gets
the token in its environment, and the agent never sees the value.

## How it works

- A per-machine config file lists secret names, the environment variables each
  name fills, where the values are stored and an approval policy. It holds no
  secret values.
- Values are stored in one of two backends:
  - **Desktop keyring** (Secret Service, for example GNOME Keyring). Approval is
    a Polkit dialog.
  - **Headless vault**: a file encrypted with [age](https://age-encryption.org)
    and [sops](https://github.com/getsops/sops). Approval is unlocking the age
    key at the terminal.
- `get-secret` reads the values, starts your command with them in its
  environment only, and records the access in an append-only audit log. The log
  never contains a secret value.
- Each name has a policy: `prompt-always`, `deny`, or `{"cache": <seconds>}`
  (approve once, then no prompt until that many idle seconds pass).

## Install

From the Debian package (installs both tools and their man pages):

```bash
make deb
sudo apt install ./dist/get-secret_*_all.deb
```

From a checkout, run the tools directly:

```bash
bin/get-secret --help
bin/set-secret --help
```

Requirements: Python 3.12 or newer. Desktop backend: `pkexec`, `secret-tool`
and a running keyring. Headless backend: `age` and `sops`. Check them with
`set-secret --test-env`.

## Quick start

```bash
set-secret example-service          # prints the config entry to add, then stores values
get-secret --list                   # names that are available
get-secret example-service -- env | grep -c EXAMPLE_   # run a command with the secret
```

More:

- [Tutorial: your first secret](docs/tutorial.md)
- [How to use a secret in a command](docs/howto-get-secret.md)
- [How to store and manage secrets](docs/howto-set-secret.md)
- Man pages: `man get-secret`, `man set-secret` (after installing the package)

## Files

All paths honour `$XDG_CONFIG_HOME` and `$XDG_STATE_HOME`.

| What | Path |
| --- | --- |
| Config (names, variables, policy) | `~/.config/get-secret/config.json` |
| age recipient (headless, public key) | `~/.config/get-secret/recipient.json` |
| Headless encrypted vault | `~/.config/get-secret/secrets.enc.json` |
| age private key (headless) | `~/.config/sops/age/keys.txt.age` |
| Audit log | `~/.local/state/get-secret/audit.log` |

## Development

```bash
make test      # format, lint, type check and unit tests
make deb       # build the Debian package
```

Standard library only at runtime. See [AGENTS.md](AGENTS.md) for the rules for
contributors and AI agents.

## Licence

MIT. See [LICENSE](LICENSE).
