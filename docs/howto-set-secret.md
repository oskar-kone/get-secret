# How to store and manage secrets

Register a secret name, store its values, check the setup and review access.
Only a human at a terminal does this. An AI agent must never run `set-secret`.

## Before you start

- Pick a backend:
  - Desktop keyring: a graphical session, `pkexec`, `secret-tool` and a keyring
    such as GNOME Keyring.
  - Headless vault: `age`, `age-keygen` and `sops`. Use this over SSH, in CI or
    for services.
- Check the dependencies of the backend you use:

  ```bash
  set-secret --test-env --keyring
  set-secret --test-env --headless
  ```

## Steps: register a name and store values on the desktop

1. Ask `set-secret` for the config entry of a new name:

   ```bash
   set-secret example-service
   ```

   It prints a ready-to-paste entry and the config path, and creates
   `~/.config/get-secret/config.json` with empty `options` and `secrets` if none
   exists.

2. Add the entry under `secrets` in `~/.config/get-secret/config.json`. Each
   field:

   ```json
   {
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

   - `env`: the variables the command reads. The i-th stored value fills the
     i-th variable.
   - `desktop`: the keyring attribute and one item name per value.
   - `headless`: the top-level JSON key and one field per value.
   - `policy`: `"prompt-always"`, `"deny"` or `{"cache": <seconds>}`.

   You need only the backend you use: `desktop` or `headless`. Each needs one
   item per `env` variable.

3. Validate the config. `set-secret` checks names, variable names, list
   lengths, storage coordinates, policy and options, and refuses to store while
   anything is wrong:

   ```bash
   set-secret --test-env
   ```

4. Store the values. Each is asked with a hidden prompt and never appears on a
   command line:

   ```bash
   set-secret example-service --keyring
   ```

   Without `--keyring` or `--headless`, both backends are filled.

5. Check that the name is known:

   ```bash
   get-secret --list
   ```

## Steps: set up the headless vault

1. Create a passphrase-protected age key:

   ```bash
   mkdir -p ~/.config/sops/age
   age-keygen | age -p -o ~/.config/sops/age/keys.txt.age
   chmod 600 ~/.config/sops/age/keys.txt.age
   ```

   Use a passphrase or a hardware token. A key without one lets `sops` decrypt
   with no approval.

2. Print the public key and put it in `config.json` as `options.age_recipient`.
   It is used only to create the encrypted store, and a public key is not a
   secret:

   ```bash
   age -d ~/.config/sops/age/keys.txt.age | age-keygen -y
   ```

   ```json
   {"options": {"age_recipient": "age1..."}, "secrets": {}}
   ```

   Instead, you can set `SOPS_AGE_RECIPIENTS` in the environment.

3. Back up `~/.config/sops/age/keys.txt.age` offline. Without it there is no
   recovery.

4. Store the values. The encrypted vault is created on first use:

   ```bash
   set-secret example-service --headless
   ```

   If the key is elsewhere, set `options.age_key_file` in `config.json` or
   `SOPS_AGE_KEY_FILE` in the environment.

## Steps: rotate a value

1. Run `set-secret example-service` (add `--keyring` or `--headless` to limit
   it) and enter the new values.
2. Run a command through `get-secret` to confirm that the new value works.
3. Revoke the old value at the service that issued it.

## Steps: review access

1. Show the audit log path and its last 15 lines:

   ```bash
   set-secret --audit
   ```

2. Search the log (tab-separated: time, tool, name, backend, decision, pid,
   command):

   | Question | Command |
   | --- | --- |
   | What was run? | `grep -P '\tinvoke\t' <log>` |
   | What received a secret? | `grep -P '\tallow\t' <log>` |
   | Any denials? | `grep -P '\tdeny\t' <log>` |
   | When was a value changed? | `grep -P '\tstore\t' <log>` |
   | Is the config broken? | `grep -P '\tconfig-error\t' <log>` |

## Check the result

`set-secret --list` shows the name for the backend you filled, and a command run
through `get-secret` receives the values.

## If it fails

- `is not configured`: add the entry from step 1 to the config file.
- `refused non-interactive use`: you ran `set-secret` without a terminal. Run it
  in a terminal. A human-run automation script can set
  `SET_SECRET_ALLOW_NONINTERACTIVE=1`. Agents must not.
- `no age recipient`: do the headless setup steps 1 and 2.
- `config problem`: the config file is invalid. `set-secret --test-env` lists
  each problem.
- Run `set-secret --test-env` to see which helper is missing.
