# How to use a secret in a command

Run a command that needs a secret, without typing the secret and without
letting the caller see it. The secret reaches only that command's environment.

## Before you start

- The secret name is configured and its values are stored. If not, follow
  [How to store and manage secrets](howto-set-secret.md).
- You (or the AI agent) only ever run `get-secret`. Nobody needs `set-secret`
  for this.

## Steps

1. List the names that are available. Only names are shown, never values:

   ```bash
   get-secret --list
   ```

2. Run the command after `--`. Everything after `--` is the command and its
   arguments:

   ```bash
   get-secret example-service -- example-tool --search KEY --output-dir ./out
   ```

3. Approve the request when asked:
   - Desktop backend: a Polkit dialog appears. Approve it.
   - Headless backend: unlock the age key at the terminal.

   If you deny the request, the command does not run and the exit code is 1.

4. The command starts with the configured environment variables set (for
   example `EXAMPLE_SERVICE_ID` and `EXAMPLE_SERVICE_SECRET`). The command
   reads them. They are set in that process only, not in your shell.

5. For repeated calls, the name's policy decides how often you are asked.
   With `{"cache": 900}` you approve once, and later calls pass without a
   prompt until 900 seconds pass with no use. With `prompt-always` you are
   asked every time. With `deny` access is never granted.

## Check the result

The command runs and receives the values. The access is recorded in the audit
log (`~/.local/state/get-secret/audit.log`), which never holds a value. To see
the log path and its last lines, a human runs `set-secret --audit`.

The exit code of `get-secret` is the exit code of your command. Exit code 1
without your command running means an error or a denied approval.

## If it fails

- `no secret configured`: the name is not in `~/.config/get-secret/config.json`.
  Ask the person who manages secrets to add it with `set-secret`.
- `no stored value`: the name is configured but its values were never stored in
  the backend in use. Store them with `set-secret`.
- A missing helper (`pkexec`, `secret-tool`, `age`, `sops`): install it. A human
  can check the dependencies with `set-secret --test-env`.
- On a machine with no terminal (a service), a cache miss is denied. Approve
  once at start so the cache window is seeded.
- If the command prints a credential value, stop and report it. A tool run
  through `get-secret` must never print one.
