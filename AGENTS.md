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
  the owner's e-mail address. The current maintainer is stored once in `AUTHOR`
  (name and e-mail). Generated files get it injected from `AUTHOR`. Two files
  may hold the address written out: `LICENSE`, a plain file, and
  `debian/changelog`, a history file where each entry names the maintainer at
  that time. Never write it anywhere else.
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

## Releasing

Follow these steps in order. Do not tag before every step passes.

1. Start from `main` with a clean working tree (`git status` shows nothing) and
   no unpushed work you did not intend to release.
2. Choose the version by semantic versioning: patch for fixes, minor for
   backward-compatible features, major for a change that breaks the command
   line or the `config.json` format.
3. Add the changelog entry: `tools/changelog.py new <version>`. The version is
   stored only in `debian/changelog`; every other file gets it injected. The
   tool writes the maintainer from `AUTHOR` into the entry and fills the bullets
   from the commit subjects since the last release tag.
4. Edit the entry in `debian/changelog`: rewrite the bullets so they tell a
   user what changed, drop noise, and remove any `<WRITE CHANGES HERE>`. Never
   edit older entries, their maintainers or their dates; they record the history.
5. Run `make all`. The changelog check, tests, lint, license check, package
   build and lintian must all pass. Fix any failure before continuing.
6. Check the built package: `dpkg -I build/get-secret_<version>_all.deb` shows
   the new version, and `man -l build/get-secret-<version>/man/get-secret.1`
   shows it in the footer.
7. Commit `debian/changelog` alone, with the subject `Release <version>`.
8. Tag that commit with an annotated tag: `git tag -a v<version> -m "get-secret <version>"`.
   The tag name is `v` plus the newest version in `debian/changelog`.
9. Run `make clean`.
10. Do not push the commit or the tag, make the repo public, or publish the
    package without the user's confirmation. Never move or delete a tag that
    was pushed. Fix a bad release with a new patch version.

## Layout

| Path | Content |
| --- | --- |
| `bin/` | the two executables |
| `tools/` | development tools (`changelog.py`) |
| `tests/` | unit tests (`python3 -m unittest discover -s tests`) |
| `docs/` | tutorial and how-to guides |
| `man/` | man pages (roff) |
| `debian/` | Debian packaging; `debian/changelog` is the history file |
| `changelog` | symlink to `debian/changelog`, for easy finding |
