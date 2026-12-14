# Tutorial: your first secret

In about ten minutes you register a fake secret, store a value, and run a
command that receives it. You need a Linux desktop session with a keyring
(GNOME Keyring or compatible), `pkexec` and `secret-tool`
(`sudo apt install libsecret-tools policykit-1`), and a checkout or the
installed package.

The example uses a made-up service called `example-service`. Nothing here
contacts a network.

## 1. Check the setup

```bash
set-secret --test-env --keyring
```

Both `pkexec` and `secret-tool` should show `OK`. If one is missing, install it
and run the command again.

## 2. Ask for the config entry

```bash
set-secret example-service
```

The command stops and prints a block starting with `"example-service": {`. It
also created `~/.config/get-secret/config.json` with empty `options` and `secrets`. This is expected: the
name is not known yet.

## 3. Add the entry

Open `~/.config/get-secret/config.json` and paste the block inside `secrets`:

```json
{
  "options": {},
  "secrets": {
    "example-service": {
      "env": ["EXAMPLE_SERVICE_ID", "EXAMPLE_SERVICE_SECRET"],
      "desktop": {"attribute": "get-secret", "items": ["example-service-id", "example-service-secret"]},
      "headless": {"key": "example-service", "fields": ["id", "secret"]},
      "policy": {"cache": 60}
    }
  }
}
```

The policy `{"cache": 60}` means: approve once, then no more prompts until 60
idle seconds pass.

## 4. Store two dummy values

```bash
set-secret example-service --keyring
```

Type `demo-id` at the first hidden prompt and `demo-secret` at the second. Nothing
is echoed.

## 5. See the name

```bash
get-secret --list
```

`example-service` is in the list.

## 6. Run a command with the secret

```bash
get-secret example-service -- sh -c 'echo "id length: ${#EXAMPLE_SERVICE_ID}"'
```

Approve the dialog. The output is `id length: 7`. The shell command saw the
variable. Your own shell did not:

```bash
echo "${EXAMPLE_SERVICE_ID:-not set}"
```

prints `not set`.

## 7. Look at the audit log

```bash
set-secret --audit
```

You see `invoke` and `allow` lines for step 6. No line contains `demo-id` or
`demo-secret`.

## What you learned

- `set-secret` is for you, at a terminal. `get-secret` is what scripts and AI
  agents run.
- A secret reaches one command and is never in your shell or on a command line.
- The audit log records every access without recording a value.

## Next

- [How to use a secret in a command](howto-get-secret.md)
- [How to store and manage secrets](howto-set-secret.md), including the
  headless backend.
