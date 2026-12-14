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
sudo apt install ./build/get-secret_*_all.deb
```

From a checkout, run the tools directly:

```bash
bin/get-secret --help
bin/set-secret --help
```

Requirements: Python 3.12 or newer.

- Desktop backend: `pkexec` and `secret-tool` (`sudo apt install pkexec
  libsecret-tools`) and a running keyring.
- Headless backend: `age` (`sudo apt install age`) and `sops` (download it
  from https://github.com/getsops/sops/releases).

Check them with `set-secret --test-env`.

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

## Config format

One JSON file holds everything the tools configure. `set-secret` validates it
(`set-secret --test-env`). `get-secret` only reads it.

```json
{
  "options": {
    "age_key_file": "~/.config/sops/age/keys.txt.age",
    "age_recipient": "age1..."
  },
  "secrets": {
    "example-service": {
      "env": ["EXAMPLE_SERVICE_ID", "EXAMPLE_SERVICE_SECRET"],
      "desktop": {"attribute": "get-secret", "items": ["example-service-id", "example-service-secret"]},
      "headless": {"key": "example-service", "fields": ["id", "secret"]},
      "policy": {"cache": 900}
    }
  }
}
```

- `options.age_key_file`: the age key sops uses. Default `~/.config/sops/age/keys.txt.age`.
- `options.age_recipient`: the public age key used to create the encrypted store.
- `secrets.<name>.env`: the variables the command reads. The i-th stored value
  fills the i-th variable.
- `secrets.<name>.desktop` and `.headless`: where the values are stored. One of
  them is enough. Each needs one item (`items` or `fields`) per variable.
- `secrets.<name>.policy`: `prompt-always`, `deny` or `{"cache": <seconds>}`.

## Files

All paths honour `$XDG_CONFIG_HOME` and `$XDG_STATE_HOME`.

| What | Path |
| --- | --- |
| Config (options, names, variables, policy) | `~/.config/get-secret/config.json` |
| Headless encrypted vault | `~/.config/get-secret/secrets.enc.json` |
| age private key (headless) | `~/.config/sops/age/keys.txt.age` |
| Audit log | `~/.local/state/get-secret/audit.log` |

## Development

```bash
make           # make lint, then build the Debian package and check it with lintian
make lint      # format check, ruff, mypy (no unit tests)
make test      # format, ruff, mypy and unit tests
make all       # make test, then make deb
```

The version is stored once, in the newest entry of `debian/changelog`, and the
author once in `AUTHOR`. `make` injects them into the generated files: the man
pages (sources are `man/*.1`) and `debian/control` and `debian/copyright`
(sources are `debian/*.in`). Everything generated is written to
`build/`: a staged copy of the sources with the injected files, the Debian build
output and the `.deb`. The source tree stays clean, and `make clean` removes
`build/` and the tool caches. `make lint` also checks that `LICENSE` has the
address from `AUTHOR` and that the changelog is complete.

`debian/changelog` (also reachable as `changelog` in the repo root, a symlink) is a history file and is not generated. Every entry ends with
the name and e-mail address of the maintainer at the time of that release and a
fixed date, so a rebuild gives the same package. `tools/changelog.py` helps with it:

```bash
tools/changelog.py new 1.1.0   # add an entry for the maintainer in AUTHOR; bullets come from the commits since the last tag
tools/changelog.py check       # validate the changelog (make lint runs it)
tools/changelog.py version     # print the newest version
```

Standard library only at runtime. See [AGENTS.md](AGENTS.md) for the rules for
contributors and AI agents.

## Licence

MIT. See [LICENSE](LICENSE).
