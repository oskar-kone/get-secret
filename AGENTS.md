# AGENTS.md

Instructions for AI agents and contributors working in this repository.

## What this repo is

Two stand-alone command-line tools, `get-secret` and `set-secret`, written in
Python 3.12 with the standard library only. Each is a single file with no
shared module. They agree on the format of `config.json`: `set-secret`
validates it, `get-secret` only reads it. Debian packaging is in `debian/`,
documentation in `docs/` and `man/`.

## Security rules

- Never write a secret, or anything that identifies one (user name, client id,
  token, password, key), to a file, a commit, a log, stdout or stderr. This
  includes tests: use obvious dummy values and assert they do not leak.
- Never run `set-secret` as an agent. It manages stored secrets and is for a
  human at a terminal. If a secret is missing, stop and ask the user.
- Never run commands that print the environment (`env`, `printenv`, `set -x`).
- A tool prints at most a neutral word such as "Authenticated" to confirm that
  credentials were found. Error messages may name a variable, never its value.
- Do not publish, make the repo public, or push tags without the user's
  confirmation.

## Content rules

- Examples use neutral names such as `example-service`.
- No company, product, host or ticket names. The only personal identifier is
  the owner's e-mail address. It is stored once in `AUTHOR` (name and e-mail).
  `LICENSE` is a plain file and the only allowed copy. Never write the address
  anywhere else. Generated files get it injected from `AUTHOR`.
- Names are singular: `get-secret`, `set-secret`.

## Working rules

- `make test` must pass before a commit (ruff format and lint, mypy, unit tests).
- Keep commits small and single-purpose. The subject line says what was added
  or changed, in the imperative mood (for example "Add man page for set-secret").
- A change to a command-line option updates `--help`, the man page in `man/`
  and the how-to in `docs/` in the same commit or in the next one.
- A change to the Debian files is checked with `make deb`. It builds the package and
  runs `lintian` on it; the target fails on any lintian error or warning.
- Each tool stays runnable from a checkout (`bin/get-secret`) and from the
  installed package.

## Layout

| Path | Content |
| --- | --- |
| `bin/` | the two executables |
| `tests/` | unit tests (`python3 -m unittest discover -s tests`) |
| `docs/` | tutorial and how-to guides |
| `man/` | man pages (roff) |
| `debian/` | Debian packaging |
