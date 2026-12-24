# Manual testing

The unit tests cover the logic; these recipes exercise the real Incus
integration end-to-end. They require a working Incus daemon, a populated
`<repo>/.jailbee/config.yaml`, and (for some) a Wayland session. Substitute your
own repo/container names for the `SampleApp` / `sampleapp` placeholders used
below.

> **Note on the in-container path:** these recipes assume the default
> `container_prefix` (unset → defaults to `repo_root.name`, e.g.
> `SampleApp`). When `container_prefix` is overridden in
> `.jailbee/config.yaml`, the in-container clone path becomes
> `~/<container_prefix>` rather than `~/SampleApp`. Substitute
> accordingly in the recipes below.

Recommended manual sequence:
```bash
jailbee config validate
jailbee doctor
jailbee init
jailbee registry up        # optional
jailbee base build         # 10–15 min, one-time
jailbee new feat/smoke --no-clone --no-autostart   # least-risk smoke test
jailbee ls
jailbee shell feat-smoke
# inside container, when github.enabled is on:
gh pr list             # sanity-check that GH_TOKEN was injected
exit
jailbee destroy feat-smoke --force
```

## LiteLLM proxy end to end

**Maintainer recipe; not a CI test.** Use a disposable, configured repository
and a real Incus daemon, a ChatGPT subscription you are willing to use through
the [LiteLLM integration](litellm.md), and network access to the image
server, Ubuntu packages, PyPI and ChatGPT. The dogfood dev container has the
Incus binary but its daemon is normally **stopped**: a nested rig can be
started with `sudo systemctl start incus` and `incus admin init --minimal`.
Image pulls and package installation may first require switching the **outer**
dogfood container to loose networking from its host (`jailbee net loose
<dogfood-container>`); an inner shell cannot switch its own outer network.

Keep the rig's host credentials separate with temporary `XDG_CONFIG_HOME` and
`XDG_DATA_HOME` values, then create `$XDG_CONFIG_HOME/jailbee/global.yaml`
with `litellm: {enabled: true}`. Use a disposable repo
config without unwanted host devices. On a nested daemon, do **not** follow
doctor's `root:1000000:1000000000` uid-delegation recommendation: it exceeds
the outer container's namespace. Preserve the existing `root:1000000:65536`
range and add only `root:53023:1` if delegation needs repair. Remove
`dri-renderD128`/`dri-renderD129` from the generated `<prefix>-base` profile
after `init` or `apply` if they block nested container starts (`mode: 0666`
on nested GPU devices is rejected). `base build` can appear idle while it
runs the provisioning script and then promotes the golden (renames the build
instance on btrfs, publishes an image otherwise); allow it to complete.

```bash
# Host in the disposable rig; pick a configured repo and keep this shell's XDG env.
mkdir -p /tmp/opencode
export XDG_CONFIG_HOME="$(mktemp -d /tmp/opencode/jailbee-litellm-config.XXXXXX)"
export XDG_DATA_HOME="$(mktemp -d /tmp/opencode/jailbee-litellm-data.XXXXXX)"
mkdir -p "$XDG_CONFIG_HOME/jailbee"
printf 'litellm:\n  enabled: true\n' > "$XDG_CONFIG_HOME/jailbee/global.yaml"
jailbee init                     # if this disposable repo has not been initialized
jailbee litellm up
jailbee litellm login            # interactive device code; the sole (`default`) account
jailbee litellm status           # running, healthy, logged in
jailbee base build               # installs claude-jb in this repo's golden image
jailbee new feat/litellm-smoke --no-autostart
jailbee shell feat-litellm-smoke
# Inside that dev container:
claude-jb -p "What is 17*23? Use Bash with python3, answer with only the number." --allowedTools Bash --model haiku
# Expect only 391; exit the shell to return to the rig host.
exit
jailbee litellm down
jailbee apply                    # removes the stale proxy JSON/key from running containers
jailbee shell feat-litellm-smoke
# Inside the same dev container:
claude-jb -p 'hello'
# Expect exit 2: "no LiteLLM proxy configured for this container" (not native fallback).
exit
jailbee destroy feat-litellm-smoke --force
```

`jailbee litellm logs` and `jailbee doctor` on the rig host help diagnose a
failed health check, login or provider reachability. Restore the outer
container's original networking when finished; clean up the disposable rig's
state separately, without deleting any pre-existing Incus resources or real
credentials. Do not count this recipe as executed merely because the mocked
unit suite passes.

### xAI subscription (needs a SuperGrok or X Premium+ account)

1. Add `grok: {model: xai/grok-4.3, oauth: true, context_window: 256000}` as a
   route and `grok: {opus: grok, sonnet: grok, haiku: grok}`
   as a profile (and, unless the rig already has a ChatGPT login for `default`,
   remap the built-in `codex` profile's four tiers to `grok` too, or `default`
   also needs a ChatGPT login and is held back), then run `jailbee litellm up`. Expect
   "Started without an xAI login: default".
2. Run `jailbee litellm login --provider xai` and open the printed URL in a
   browser on the same machine. Expect "Logged in."; afterwards
   `incus config device show jailbee-litellm` has no `xai-login` device.
3. `jailbee litellm status` shows `login (xai): logged in`, and `jailbee doctor`
   passes.
4. In a container, `claude-jb --profile grok -p "say hi"` answers.
5. Record the answer or the error text, whether console.x.ai lists the request
   as API usage, and the model name used.

Checks that only a real daemon can settle, and that the mocked suite cannot:

- The proxy container's ACL pins DNS to the `jailbee-loose` gateway and DHCP
  to broadcast/multicast/link-local. Incus must accept the comma-separated,
  mixed IPv4/IPv6 `destination` values, and the container must still get a
  lease and resolve `chatgpt.com`. From inside it, `dig @1.1.1.1 example.com`
  must time out.
- From a strict dev container the proxy's `ip:port` is reachable, `ip:22` and
  another dev container are not, and after `jailbee litellm down` the proxy is
  not reachable either. Repeat on the `jailbee-work` bridge.
- Editing a strict NIC's `security.acls` on a profile reaches a *running*
  container without a restart (`jailbee apply` no longer offers one when
  LiteLLM is off). If a running container cannot reach the proxy after
  `litellm up`, it needs a restart and this assumption is wrong.
- Interrupt `jailbee litellm up` after the install (block DNS for the provider
  hosts), then run it again: it must attach the state volume and come up
  without `--reinstall`.
- An open session survives a route rename. Start an interactive `claude-jb`
  with `--model haiku` and send one prompt. On the host, add
  `routes: {luna-mine: {model: chatgpt/gpt-6-luna}}` and
  `profiles: {codex: {haiku: luna-mine}}` to `global.yaml`, then run
  `jailbee apply`. Send a second prompt in the same session: it must still get
  an answer (not `400 ... no healthy deployments`), and `jailbee litellm logs`
  must show `jb.codex.cheap`. Claude Code's `/model` picker (gateway discovery)
  lists the two-dot `jb.codex.*` names.

### Several accounts, an API-key route, the state volume

Use a throwaway `XDG_CONFIG_HOME`/`XDG_DATA_HOME` exactly as above.

1. Set `accounts: [a, b]` and `routes: {sol-b: {model: chatgpt/gpt-6.2-sol, account: b}, luna-b: {model: chatgpt/gpt-6-luna, account: b}}`, with `profiles: {cb: {opus: sol-b, haiku: luna-b}}` in the rig's `global.yaml`, then run
   `jailbee litellm up`. Expect two ports in `jailbee litellm status`, and
   `incus storage volume list default` showing `jailbee-litellm-state`.
2. `incus config show jailbee-litellm --expanded | grep -c raw.idmap` prints
   `0`. `ls ~/.local/share/jailbee/litellm/*/` (with the rig's
   `XDG_DATA_HOME`) shows only `master.key` and `applied.sha256`.
3. Run `jailbee litellm login a` in tmux. Then `incus exec jailbee-litellm --
   ls -l /var/lib/jailbee-litellm/a/auth/`: `auth.json` is mode `0600`, owned by
   container root.
4. Add a route with `api_key: OPENROUTER_API_KEY` and a `0644` `secrets.env`:
   `up` refuses and names `chmod 600`. Fix the mode: `up` restarts both
   instances. `incus exec jailbee-litellm -- grep -c OPENROUTER
   /var/lib/jailbee-litellm/a/instance.env` prints `1`.
5. Remove `b` from `accounts` (and rebind or drop the `cb` profile): `up`
   prints `Stopped b`. `incus exec jailbee-litellm -- systemctl is-enabled
   jailbee-litellm@b` prints `disabled`.
6. Run `jailbee litellm up --reinstall`; during the install step,
   `incus config show jailbee-litellm | grep -A3 state:` finds nothing.
7. `jailbee litellm down --purge`: the volume is gone from
   `incus storage volume list default`.

### Per-repo overrides and autostart

Same throwaway rig, `litellm.enabled: true`, proxy up and logged in, one dev
container running in a repo whose `container_prefix` is `<prefix>`. Use Luna,
never Astra.

1. Write `$XDG_CONFIG_HOME/jailbee/repos/<prefix>.yaml` with
   `litellm: {routes: {terra-low: {effort: medium}}}` and run `jailbee apply`.
   Expect `Reloaded the routes of LiteLLM instance(s) default without a restart.` In the
   container `claude-jb -p 'say hi' --model haiku` answers, and
   `jailbee litellm logs` shows requests for `jb-<prefix>.codex.cheap`.
   `jailbee litellm ls` lists a `repo <prefix>` block with `terra-low  chatgpt/gpt-6.1-terra  medium (fixed)`.
2. Run `jailbee apply` again: no reload or restart message.
3. Change the effort to `high` and run `jailbee apply --no-restart`: it still
   reloads (`Reloaded the routes of LiteLLM instance(s) default without a
   restart.`). Then make a genuinely cold change instead: edit a key of the
   `litellm.extra` fragment outside `model_list` (for example `litellm_settings`; an `extra` edit touching only `model_list` is hot). Run `jailbee apply --no-restart`: it warns
   that instance `default` still serves the previous routes. A plain
   `jailbee apply` then restarts it.
4. Break the file (`litellm: {enabled: true}`): `jailbee litellm ls`, and
   `jailbee apply` run from a different repo, warn and skip it naming the file.
   Any command in this repo itself, `jailbee apply` included, fails at config
   load naming the file. Restore the file.
   A YAML syntax error in the file is reported as `is not valid YAML (line N)`
   without quoting the line.
5. Add `egress: [example.org]` to an existing route in the file and run `jailbee apply`:
   it prints nothing at all (egress is not part of the rendered instance
   files). `jailbee litellm up` then rewrites the allowlist.
6. Set `litellm: {autostart: true}` in the same file, run `jailbee apply`, then
   `jailbee restart <container>` and `jailbee tmux`: the Claude window runs
   `claude-jb`.

## Optional SSH service loopback smoke test

This recipe exercises the real SSH listener, PTY relay and systemd user unit.
It deliberately uses only `127.0.0.1` / `localhost`; do not open a firewall
port or change the listener to a non-loopback address for this test. Run it
from an initialized repo which appears in the registered-repository dashboard.

### Prepare the service and two client keys

Install the optional dependency, create disposable client keys, and configure
the host-global policy. Replace `sampleapp` below with this repo's exact
registered `container_prefix`, not its filesystem path.

```bash
uv tool install 'jailbee[ssh]'
ssh-keygen -q -t ed25519 -N '' -C jailbee-valid \
  -f /tmp/jailbee-ssh-valid
ssh-keygen -q -t ed25519 -N '' -C jailbee-invalid \
  -f /tmp/jailbee-ssh-invalid

jb remote ssh key add /tmp/jailbee-ssh-valid.pub
jb remote ssh key ls
jb config edit --global
```

Use this block in `~/.config/jailbee/global.yaml` for the smoke run:

```yaml
remote:
  ssh:
    listen: 127.0.0.1
    port: 8022
    dashboard: true
    console: true
    exec: true
    commands:
      mode: allowlist
      allow:
        - exec
        - git merge
        - ls
        - new
        - shell
        - tmux
        - version
```

Then start and inspect the service:

```bash
jb config validate
jb remote ssh enable
jb remote ssh status
systemctl --user status jailbee-ssh.service
journalctl --user -u jailbee-ssh.service -n 30
```

Expect `installed`, `enabled`, and `active` to be `yes`, listener
`127.0.0.1:8022`, entry points `dashboard, console, exec`, and one authorized
key. The journal must not print a complete remote argv, key material, or
terminal input.

The remaining snippets use Bash arrays to keep the client options identical:

```bash
rm -f /tmp/jailbee-ssh-known-hosts
JB_SSH_PREFIX=sampleapp
JB_SSH_CONTAINER=feat-ssh-smoke
JB_SSH_COMMON=(
  -o IdentitiesOnly=yes
  -o UserKnownHostsFile=/tmp/jailbee-ssh-known-hosts
  -i /tmp/jailbee-ssh-valid
  -p 8022
)
```

### Authentication, host identity and commandless help

Make the first valid connection:

```bash
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost
```

Expect the normal first-contact host-key prompt. Answer `yes`; the connection
then prints `Available remote commands:` with all three enabled routes —
`dashboard`, `shell [--repo PREFIX]`, and `--repo PREFIX COMMAND [ARGS...]` —
and exits zero. It must not
choose a repo or open a UI. Lines must render cleanly (no staircase effect) in
all three of these forms — plain `ssh` and `-t` both negotiate a PTY (OpenSSH
requests one automatically for a commandless, interactive login), so both use
CRLF; `-T` forces no PTY and keeps plain LF, which still renders fine since
the client's own line discipline handles it:

```bash
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost
ssh -T "${JB_SSH_COMMON[@]}" jailbee@localhost
```

Compare the shown host fingerprint when desired:

```bash
ssh-keygen -y -f ~/.local/share/jailbee/ssh/host_key \
  | ssh-keygen -lf - -E sha256
```

A key which was not added must fail public-key authentication:

```bash
ssh -o BatchMode=yes -o IdentitiesOnly=yes \
  -o UserKnownHostsFile=/tmp/jailbee-ssh-known-hosts \
  -i /tmp/jailbee-ssh-invalid -p 8022 jailbee@localhost
```

Expect `Permission denied (publickey)` and a nonzero status. Password and
keyboard-interactive fallbacks must not be offered.

### Dashboard, console and one-shot routing

First prove the PTY requirement:

```bash
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost dashboard
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost console --repo "$JB_SSH_PREFIX"
```

Both must fail with `This entry point requires a PTY; retry with ssh -t.` and
status 2. With `-t`, the existing interfaces should render normally:

```bash
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost dashboard
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost console --repo "$JB_SSH_PREFIX"
```

In the dashboard, verify only registered repos appear. Press `n` on this repo,
enter a branch and base, and confirm that the normal `jailbee new` questions
are interactive; decline once before accepting.

For the console, first connect with a bare `console` (no `--repo`): with more
than one repo registered, an arrow-key menu appears; move with the arrow keys
and press Enter to pick `$JB_SSH_PREFIX`. Reconnect and press Esc, then
separately Ctrl-C, then separately Ctrl-D at that same menu — each must close
the SSH session cleanly (status 0) rather than hang. Then, inside a console,
run `help` (it must list the console's own commands plus the JailBee command
paths this session's policy allows), `repos`, `use` with no argument (reopens
the arrow-key menu; Esc/Ctrl-D here returns to the prompt instead of exiting),
`use $JB_SSH_PREFIX`, tab-completion on a multi-word command (e.g. `git
p<Tab>` should offer `pull`/`push` when allowed), `ls`, and `dashboard`;
exiting the dashboard must return to `jb[$JB_SSH_PREFIX]>`, and `exit` must
close the SSH session.

Run a one-shot command without a PTY:

```bash
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" ls
```

Expect the repo's normal `jb ls` output and exit status. A path in place of
the prefix, an unknown prefix, an omitted `--repo`, or `dashboard extra` must
be rejected before JailBee starts.

Exercise a permitted canonical leaf through its alias, then confirm a
host-reaching option is rejected before any operation starts:

```bash
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" merge --help
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" new feat/ssh-must-not-mount --mount
```

The `merge` alias must reach the public `git merge` command help because that
exact leaf is allowlisted. `new --mount` must exit 2 with a host-restriction
message and must not create a container or modify the host tree. Separately,
use a disposable **clone-mode** container for the shell/tmux/exec checks below;
on a host with a disposable mount-mode container, confirm restricted shell,
tmux and exec attempts are refused. Do not create a mount-mode container just
for this check: never run it against valuable host data.

If the dashboard step did not create a disposable container, run the same
creation path directly. Choose an existing branch/base combination which
causes JailBee's normal confirmation, decline it once, then repeat and accept:

```bash
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" new feat/ssh-smoke
```

### Container terminals, resize, Ctrl-C and disconnect cleanup

The word `shell` after `--repo` is the ordinary JailBee container-shell leaf,
not the reserved remote console entry point:

```bash
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" shell "$JB_SSH_CONTAINER"
```

Inside the container run `stty size`, resize the local terminal, and run it
again. Expect the rows/columns to follow the client window. Exit back to the
client, then exercise tmux in the same PTY:

```bash
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" tmux "$JB_SSH_CONTAINER"
```

Expect the real tmux session; detach normally and confirm the SSH command
returns. Next start a long foreground command and press Ctrl-C:

```bash
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" exec "$JB_SSH_CONTAINER" -- sleep 300
```

Expect Ctrl-C to reach the foreground process group, the remote command to
end, and `jb remote ssh status` to remain active.

For abrupt-disconnect cleanup, enter a container shell, create a recognizable
process, then type OpenSSH's `~.` escape at the start of a line:

```bash
ssh -t "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" shell "$JB_SSH_CONTAINER"
# inside the container:
echo $$ >/tmp/jailbee-ssh-smoke.pid
exec sleep 300
# client: press Enter, then type ~.
```

Back on the host, the process must be gone rather than orphaned:

```bash
jb exec "$JB_SSH_CONTAINER" -- sh -lc \
  '! kill -0 "$(cat /tmp/jailbee-ssh-smoke.pid)" 2>/dev/null'
```

Open a dashboard in one terminal and a console in another. Both must remain
usable concurrently; closing one must not disturb the other.

### Live key and policy reload

Keep an authenticated console open. In another host terminal, copy its full
fingerprint from `ls` and remove it:

```bash
jb remote ssh key ls
jb remote ssh key rm SHA256:REPLACE_WITH_FULL_FINGERPRINT
ssh -o BatchMode=yes "${JB_SSH_COMMON[@]}" jailbee@localhost
```

The existing console must continue to work, while the new connection fails
public-key authentication. Re-authorize the same public key; a new connection
must work immediately, without restarting the unit:

```bash
jb remote ssh key add /tmp/jailbee-ssh-valid.pub
```

For policy reload, open a console while the allowlist above is active. Edit
the global block so `allow` contains only `version`, then validate it. `ls` in
the already-open console must still use its startup policy. A new one-shot
session must reject `ls` and accept `version`:

```bash
jb config edit --global
jb config validate
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" ls
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" version
```

Restore the original allowlist for the remaining checks. No service restart is
needed for policy. Now restart the unit explicitly:

```bash
jb remote ssh restart
jb remote ssh status
ssh "${JB_SSH_COMMON[@]}" jailbee@localhost
```

Expect active sessions to close, the unit to return active, the reconnect to
succeed, and no new host-key prompt because restart preserved the host key.

### Rejected SSH features (`files: false`)

With `remote.ssh.files: false` set explicitly (or unset under `commands.mode:
allowlist` or `disabled`, where it defaults to off), SFTP and both modern and legacy SCP
must fail rather than expose files:

```bash
sftp -o IdentitiesOnly=yes \
  -o UserKnownHostsFile=/tmp/jailbee-ssh-known-hosts \
  -i /tmp/jailbee-ssh-valid -P 8022 jailbee@localhost
scp -o IdentitiesOnly=yes \
  -o UserKnownHostsFile=/tmp/jailbee-ssh-known-hosts \
  -i /tmp/jailbee-ssh-valid -P 8022 /etc/hosts jailbee@localhost:ignored
scp -O -o IdentitiesOnly=yes \
  -o UserKnownHostsFile=/tmp/jailbee-ssh-known-hosts \
  -i /tmp/jailbee-ssh-valid -P 8022 /etc/hosts jailbee@localhost:ignored
```

Expect subsystem/route rejection and no transferred file. Agent and X11
forwarding requests are also refused. Run these with `-vv` (and a live local
agent / graphical session respectively) and inspect the client debug output:

```bash
ssh -vv -A -t "${JB_SSH_COMMON[@]}" jailbee@localhost dashboard
ssh -vv -X -t "${JB_SSH_COMMON[@]}" jailbee@localhost dashboard
```

The dashboard may still run, but the SSH client's debug output must report the
forwarding request as rejected. Do not infer that `SSH_AUTH_SOCK` or `DISPLAY`
must be absent from the child: it inherits the systemd user service's existing
environment. If either value was already present there, it is inherited service
environment, not an SSH-forwarded environment created by `-A` or `-X`; the
observable contract is that the client request establishes no forwarded agent
socket or X11 display.

Remote forwarding is refused at setup. Local forwarding can bind locally, so
open it in one terminal and trigger a channel from another:

```bash
ssh -N -o ExitOnForwardFailure=yes -R 18023:localhost:22 \
  "${JB_SSH_COMMON[@]}" jailbee@localhost

ssh -N -L 18022:localhost:22 \
  "${JB_SSH_COMMON[@]}" jailbee@localhost
# another terminal while the -L client is open:
nc -v 127.0.0.1 18022
```

Expect `-R` to fail, and the `-L` client's attempted channel to be rejected;
stop the waiting `-L` client with Ctrl-C. Finally, confirm a client
environment request no longer blocks the session — this is what stock
OpenSSH clients send by default (Ubuntu/Debian/Fedora/macOS all `SendEnv
LANG LC_*` out of the box), so this is the step that must work unmodified:

```bash
JAILBEE_SMOKE=blocked ssh -o SendEnv=JAILBEE_SMOKE \
  "${JB_SSH_COMMON[@]}" jailbee@localhost \
  -- --repo "$JB_SSH_PREFIX" ls &
child_ssh=$!
pid=$(pgrep -f "python3? -m jailbee --repo $JB_SSH_PREFIX ls" | head -1)
if [ -n "$pid" ]; then
  tr '\0' '\n' < "/proc/$pid/environ" | grep -q '^JAILBEE_SMOKE=' \
    && echo "FAIL: JAILBEE_SMOKE leaked into the child" \
    || echo "OK: JAILBEE_SMOKE is absent from the child"
fi
wait "$child_ssh"
echo "exit: $?"
```

Expect the repo's normal `jb ls` output, exit status 0 (the same as the
plain one-shot command run earlier), `OK: JAILBEE_SMOKE is absent from the
child`, and no `SSH environment requests are not supported` message. Check
the journal for the session's allowed audit row.

### File transfer (`files: true`)

Host only; under the default `commands.mode: full` file transfer is already on
(unset `files` follows the mode), so step 1 only matters for `allowlist` or
`disabled`, or after an explicit `files: false`; needs a real running container with a clone. Reuse the client key
and known-hosts file from above (add `-o IdentitiesOnly=yes -o
UserKnownHostsFile=... -i ...` to each command).

1. `jb remote ssh serve --files` (or set `remote.ssh.files: true` and run `jb
   remote ssh restart`).
2. `sftp -P 8022 jailbee@127.0.0.1`: `ls` lists container names; `cd
   <container>`; `put`/`get` a file; `mkdir`, `rename`, `rm`.
3. `scp -P 8022 file jailbee@127.0.0.1:<container>/dest` and the reverse; then
   the legacy protocol `scp -O ...` and record whether it works (the server
   reports a file type in every attribute set, so it should).
4. Escape attempts, all of which must fail: create `ln -s /etc/passwd evil`
   and `ln -s ../.. up` in the container's repo, then `get evil`, `cd up`,
   `put x evil`, and `ls ..` from the container root.
5. `ls /` never shows a stopped container or an `excluded_repos` repo; the
   audit log (`journalctl --user -u jailbee-ssh`) has one `SFTP ...` line per
   operation, refusals included.
6. Confirm `dd`, `find -printf`, `stat -c`, `realpath -e`, `truncate` and
   `touch -d @N` exist in a golden-image container:
   `incus exec <c> -- sh -c 'dd --version | head -1; find --version | head -1;
   realpath --version | head -1'`.

After the smoke run, destroy the disposable container if it was created,
remove the client key, and disable the service. The host key deliberately
remains so a later re-enable retains the known-host identity:

```bash
jb destroy "$JB_SSH_CONTAINER" --force
jb remote ssh key ls
jb remote ssh key rm SHA256:REPLACE_WITH_FULL_FINGERPRINT
jb remote ssh disable
rm -f /tmp/jailbee-ssh-valid /tmp/jailbee-ssh-valid.pub \
  /tmp/jailbee-ssh-invalid /tmp/jailbee-ssh-invalid.pub \
  /tmp/jailbee-ssh-known-hosts
```

## `jailbee git fetch / checkout` smoke test

`jailbee git fetch` fetches into `refs/jailbee/<short>/<branch>`, then points
the host branch (and any submodule branches of the same name) at what the
container has, **without switching the working tree**. `jailbee git checkout`
does the same and then switches onto it.

```bash
jailbee new feat/smoke
jailbee shell feat-smoke
# inside container, on branch feat/smoke already:
cd ~/SampleApp
echo "test" > smoke.txt && git add . && git commit -m "smoke commit"
exit

jailbee git fetch feat-smoke       # should report 1 new commit
git log refs/jailbee/feat-smoke/feat/smoke
git log feat/smoke                 # host branch 'feat/smoke' now exists and holds the commit too
git symbolic-ref --short HEAD      # unchanged — fetch never switches the tree
jailbee git fetch feat-smoke --as alt   # same fetch, written under host branch 'alt' instead
git log alt --oneline -1
git branch -D alt

jailbee git checkout feat-smoke    # creates/ff's host branch feat/smoke, AND switches onto it
git symbolic-ref --short HEAD      # now feat/smoke
jailbee destroy feat-smoke --force
git branch -D feat/smoke
git for-each-ref refs/jailbee/  # should be empty
```

### `--force` smoke test

```bash
jailbee new feat/forcesmoke
git fetch origin   # unrelated: keep origin/main current for the next diverging commit
git checkout -b feat/forcesmoke   # host branch diverges from the container from here
echo "host-side" > host-only.txt && git add . && git commit -m "host divergence"

jailbee shell feat-forcesmoke
cd ~/SampleApp && echo "container-side" > c.txt && git add . && git commit -m "container commit" && exit

jailbee git fetch feat-forcesmoke
# expect: warning — 'feat/forcesmoke' has diverged, left alone; --force to overwrite

git checkout main   # feat/forcesmoke must not be the checked-out branch for the next line
jailbee git fetch feat-forcesmoke --force
# expect: host branch feat/forcesmoke overwritten with the container's tip

git checkout feat/forcesmoke   # now IS the checked-out branch
jailbee shell feat-forcesmoke
cd ~/SampleApp && echo "container commit 2" > c2.txt && git add . && git commit -m "second" && exit
jailbee git fetch feat-forcesmoke --force
# expect: refused even with --force — never move the branch out from under its own checkout

git checkout main
jailbee destroy feat-forcesmoke --force
git branch -D feat/forcesmoke
```

## `jailbee git pull --cleanup` smoke test

`jailbee git pull` merges the container's branch into the container's **base
branch** (recorded as `user.jailbee.base_branch` at `jailbee new` time) by default,
not the host's current HEAD. Use `--into <branch>` to override the target.

If the base branch has diverged from the host's checked-out branch, `jailbee git
pull` stops and tells you to re-run with `--checkout`. `--checkout`
checks out the base branch and merges, leaving host HEAD on it; it refuses if the host working tree is dirty.

```bash
jailbee new feat/cleansmoke
jailbee shell feat-cleansmoke
# inside container, on branch feat/cleansmoke already:
cd ~/SampleApp
echo "cleanup" > cleanup.txt && git add . && git commit -m "cleanup smoke"
exit

# Default: merges feat/cleansmoke into its base (main) — no checkout needed
# when main is already checked out on the host.
jailbee git pull feat-cleansmoke --cleanup
# expect: git's own "Updating ..." / "Merge made by ..." output
# expect: "Merged 'feat/cleansmoke' from container 'feat-cleansmoke' into 'main'."
# expect: "HEAD now at <oid>."
# expect: "Destroyed container 'feat-cleansmoke'."
# (no host branch created, so no branch-delete line)
jailbee ls                          # feat-cleansmoke gone
git for-each-ref refs/jailbee/      # empty
git log --oneline | head -1     # shows the merge commit

# --into: override the merge target to an explicit branch.
jailbee new feat/intosmoke
jailbee shell feat-intosmoke
cd ~/SampleApp && echo "x" > x.txt && git add . && git commit -m "into smoke" && exit
git checkout -b staging
jailbee git pull feat-intosmoke --into staging
# expect: "Merged 'feat/intosmoke' from container 'feat-intosmoke' into 'staging'."
git checkout main
git branch -D staging
jailbee destroy feat-intosmoke --force

# --checkout: base has diverged from current HEAD; let pull handle the switch.
jailbee new feat/checkoutsmoke
jailbee shell feat-checkoutsmoke
cd ~/SampleApp && echo "y" > y.txt && git add . && git commit -m "checkout smoke" && exit
git checkout -b other-work   # host is NOT on the container's base (main)
jailbee git pull feat-checkoutsmoke
# expect: error — base branch 'main' is not checked out; re-run with --checkout
jailbee git pull feat-checkoutsmoke --checkout
# expect: checks out main, merges feat/checkoutsmoke, stays on main
# expect: "Now on 'main'."
git checkout main   # already there — no-op
git branch -D other-work
jailbee destroy feat-checkoutsmoke --force

# --checkout refused on a dirty tree.
jailbee new feat/dirtysmoke
jailbee shell feat-dirtysmoke
cd ~/SampleApp && echo "z" > z.txt && git add . && git commit -m "dirty smoke" && exit
git checkout -b dirty-branch
echo "unstaged" >> README.md    # dirty host tree
jailbee git pull feat-dirtysmoke --checkout
# expect: "Host working tree is dirty. Stash or commit before using --checkout."
git checkout README.md
git checkout main
git branch -D dirty-branch
jailbee destroy feat-dirtysmoke --force

# Interactive variant — answer the prompts:
jailbee new feat/cleansmoke2
jailbee shell feat-cleansmoke2
cd ~/SampleApp && echo x > x.txt && git add . && git commit -m smoke && exit
jailbee git checkout feat-cleansmoke2   # creates host branch feat/cleansmoke2
git checkout main
jailbee git pull feat-cleansmoke2
# expect: prompts "Destroy container 'feat-cleansmoke2'? [y/N]"
#         and (after y) a "fully merged into 'main', so deleting it loses no
#         commits" note followed by "Delete merged local branch 'feat/cleansmoke2'? [y/N]"
git branch | grep cleansmoke2   # gone if you answered y to both
```

## Stacked PRs (`jailbee git retarget`) smoke test

> Host-only. Exercises the chained-PR workflow: PR2's container is based
> on PR1's branch; when PR1 merges, the container is re-pointed at main.
> Chain maintenance is merge-based — never rebase a branch that has
> something stacked on it.

```bash
git checkout main
jailbee new feat/stack-a
jailbee shell feat-stack-a
cd ~/SampleApp && echo a > a.txt && git add . && git commit -m "a" && exit
jailbee git checkout feat-stack-a        # host branch feat/stack-a (→ push, PR1)

jailbee new feat/stack-b feat/stack-a    # B is based on A's branch
jailbee ls                               # feat-stack-b row shows BASE=feat/stack-a

# Review fix lands in A; propagate one link down the chain:
jailbee shell feat-stack-a
cd ~/SampleApp && echo fix > fix.txt && git add . && git commit -m "review fix" && exit
jailbee git checkout feat-stack-a        # FF host branch (→ push, PR1 updates)
jailbee git push feat-stack-b --merge    # fix flows into B (source = base = feat/stack-a)

# "PR1 merges": merge A into main locally, then retarget B.
git checkout main
git merge --no-ff feat/stack-a -m "merge PR1"
jailbee git retarget feat-stack-b main --merge
# expect: "Container 'feat-stack-b' base branch: 'feat/stack-a' → 'main'."
# expect: push summary — 'main' merged into feat/stack-b inside the container
jailbee ls                               # feat-stack-b BASE=main, MERGE=ok, ↑ counts vs main

# Without --merge, a hint is printed instead:
# expect: "Run 'jailbee git push feat-stack-b --merge' to merge 'main' into the container."

# Negative: unknown base branch is refused.
jailbee git retarget feat-stack-b nonexistent 2>&1 | grep "does not exist on host"

# Cleanup
jailbee destroy feat-stack-a --force
jailbee destroy feat-stack-b --force
git branch -D feat/stack-a
git reset --hard HEAD~1              # drop the local "merge PR1" commit
```

## `jailbee git pull` multi-select smoke test

> Host-only. Multi-select picker requires a TTY.

```bash
jailbee new feat/multi-a
jailbee new feat/multi-b
jailbee shell feat-multi-a
cd ~/SampleApp && echo a > a.txt && git add . && git commit -m "a" && exit
jailbee shell feat-multi-b
cd ~/SampleApp && echo b > b.txt && git add . && git commit -m "b" && exit

git checkout main
jailbee git pull
# expect: checkbox picker — space-toggle both rows, Enter
# expect: two merge summaries, both merged into each container's base branch (main)
git log --oneline | head -3   # two merge commits visible

# Fail-fast variant: introduce a conflict on c, leave a clean
jailbee new feat/multi-c
jailbee shell feat-multi-c
cd ~/SampleApp && echo conflict > a.txt && git add . && git commit -m "c-conflict" && exit
git checkout main
jailbee git pull
# Tick both feat-multi-c (first) and feat-multi-a (second).
# expect: feat-multi-c merge fails → "Stopping batch; 1 not attempted: feat-multi-a"
git merge --abort   # host tree is left in merge state
jailbee destroy --all --force
```

## `jailbee new --mount` smoke test

```bash
jailbee new mountsmoke --mount
jailbee shell mountsmoke
# inside container:
ls ~/SampleApp      # should show the host's working tree
touch ~/SampleApp/sentinel.txt
exit
ls SampleApp/sentinel.txt    # exists on host — RW bind worked
jailbee destroy mountsmoke --force
rm SampleApp/sentinel.txt

# Negative test: fetch/checkout/pull should refuse mount-mode containers
jailbee new mountsmoke --mount
jailbee git fetch mountsmoke 2>&1 | grep "mount mode"
jailbee destroy mountsmoke --force
```

## `jailbee new --pr` smoke test

```bash
# Pick a real open PR in the repo origin points at
gh pr list -L 1 --json number,headRefName

# Create the container; the head lands in refs/jailbee/pr/<N>/head, not a branch
jailbee new --pr <N>

# Verify access to the container
jailbee shell <derived-container-name>

# Verify the label and the fetched head; the host's branches are untouched
incus config get <derived-container-name> user.jailbee.pr   # → "<N>"
git -C ~/SampleApp log refs/jailbee/pr/<N>/head -1

# Works with that same branch checked out on the host (the old refs/heads
# target made git refuse: "refusing to fetch into branch ... checked out at")
git -C ~/SampleApp switch <head_ref> && jailbee new --pr <N> --name prsmoke2
jailbee destroy prsmoke2 --force

jailbee destroy <derived-container-name> --force

# Idempotency: second invocation should be a clean reuse or FF
jailbee new --pr <N>
jailbee new --pr <N>
jailbee destroy <derived-container-name> --force
```

This recipe is for host-side manual verification; it cannot be exercised
from inside a JailBee container session.

## `jailbee new --background` smoke test

> Host-only. Verifies detached creation and `jailbee ls` tracking. State is
> stored in the SQLite `background_op` table under
> `${XDG_STATE_HOME:-~/.local/state}/jailbee/`.

```bash
jailbee new feat/bgsmoke --background
# expect: "🌱 'feat-bgsmoke' is being created in the background (pid N) ..."
# the shell returns immediately

jailbee ls
# expect: feat-bgsmoke row with a JOB column showing creating/cloning/autostart
# Re-run a few times to watch the phase advance; the JOB value clears when ready.

# Tail the worker log for detail:
ls ~/.local/state/jailbee/logs/
tail -f ~/.local/state/jailbee/logs/<prefix>-feat-bgsmoke-*.log

# When JOB clears, the container is ready:
jailbee shell feat-bgsmoke
exit
jailbee destroy feat-bgsmoke --force
jailbee ls   # row gone, no stale JOB entry

# Failure path: force a failure (e.g. a non-existent base) and confirm it surfaces.
jailbee new feat/bgfail nonexistent-base --background
sleep 5
jailbee ls          # expect JOB=failed for feat-bgfail; container (if any) left intact
jailbee job ls      # expect the recorded error and the worker log path
jailbee job clear feat-bgfail          # acknowledge only — container left alone
jailbee ls          # JOB column empty; container still listed if one was created
jailbee destroy feat-bgfail --force   # also prunes the failed job row
jailbee ls          # clean

# Config default + override:
printf 'new:\n  background: true\n' >> .jailbee/config.yaml
jailbee new feat/bgdefault              # runs in background without the flag
jailbee new feat/bgfg --no-background   # forces foreground
# An explicit attach forces foreground too — no --no-background needed.
# Expect: provisioning output in this terminal, then the tmux session.
jailbee new feat/bgtmux --tmux --no-clone --no-autostart
# (detach with C-b d)
jailbee destroy --all --force
# remove the new: block from .jailbee/config.yaml afterwards

# Negative: an explicit --background plus an explicit attach is a conflict.
jailbee new feat/bgx --background --attach shell 2>&1 | grep -i background
jailbee new feat/bgx --background --tmux 2>&1 | grep -- --tmux
# Negative: the attach flags are mutually exclusive.
jailbee new feat/bgx --tmux --shell 2>&1 | grep -i "mutually exclusive"
```

## `jailbee destroy --background` smoke test

> Host-only. Verifies detached destroy + `jailbee ls` JOB tracking. State is in
> the SQLite `background_op` table (`op_kind='destroy'`).

```bash
jailbee new feat/delsmoke --no-clone --no-autostart
jailbee destroy feat-delsmoke --force --background
# expect: "🗑️  'feat-delsmoke' is being destroyed in the background (pid N) ..."
jailbee ls          # JOB column shows destroying/stopping/deleting until the row clears
jailbee ls          # re-run: feat-delsmoke gone, no stale JOB entry

# Batch:
jailbee new feat/dela --no-clone --no-autostart
jailbee new feat/delb --no-clone --no-autostart
jailbee destroy --all --force --background   # one worker per container
jailbee ls

# Attach guard: a container mid-destroy cannot be attached.
jailbee new feat/delwait --no-clone --no-autostart
jailbee destroy feat-delwait --force --background
jailbee shell feat-delwait 2>&1 | grep -i "being destroyed"

# Config default + override:
printf 'destroy:\n  background: true\n' >> .jailbee/config.yaml
jailbee new feat/delcfg --no-clone --no-autostart
jailbee destroy feat-delcfg --force            # backgrounds without the flag
jailbee new feat/delfg --no-clone --no-autostart
jailbee destroy feat-delfg --force --no-background   # forces foreground
# remove the destroy: block from .jailbee/config.yaml afterwards

# Failure path: a failed destroy leaves the container intact with JOB=failed.
# (Trigger by, e.g., revoking delete perms; container remains, row shows failed,
#  re-running `jailbee destroy <name> --force` clears it. To keep the container and
#  drop only the record: `jailbee job clear <name>`.)
```

## `jailbee restart --background` smoke test

> Host-only. Verifies the detached boot worker + `jailbee ls` JOB tracking.
> State is in the SQLite `background_op` table (`op_kind='boot'`). Use a
> container whose `on_start` steps take long enough to observe.

```bash
jailbee new feat/bootsmoke
jailbee restart feat-bootsmoke --background
# expect: "🔁 'feat-bootsmoke' is restarting in the background (pid N) ..."
jailbee ls          # JOB column: starting, then autostart, then clears
jailbee job ls      # KIND column shows `boot` while it runs

# The attach wait ends at `autostart`, not at completion:
jailbee restart feat-bootsmoke --background
jailbee tmux feat-bootsmoke   # returns as soon as the container is back up

# Second boot over a live one is refused (run both within the same run):
jailbee restart feat-bootsmoke --background
jailbee restart feat-bootsmoke --background 2>&1 | grep -i "already has a background job"

# `start` reuses the same worker without the reboot:
jailbee stop feat-bootsmoke
jailbee start feat-bootsmoke --background
# expect: "🔁 'feat-bootsmoke' is starting in the background (pid N) ..."

# Config default + override:
printf 'boot:\n  background: true\n' >> .jailbee/config.yaml
jailbee restart feat-bootsmoke                  # backgrounds without the flag
jailbee restart feat-bootsmoke --no-background  # forces foreground
# remove the boot: block from .jailbee/config.yaml afterwards

# Failure path: break an on_start step, then
jailbee restart feat-bootsmoke --background
jailbee ls          # JOB=failed; the container itself is up
jailbee job ls      # error message + worker log path
jailbee shell feat-bootsmoke   # warns about the failed job, offers to attach anyway
jailbee job clear feat-bootsmoke
```

## Tmux attach working directory (#105)

On a running container with an autostart session:

1. Attach with `jailbee tmux <name>` from outside the repository directory.
2. Create a window with prefix + `c`; `pwd` must show the repository checkout,
   not `/home/dev`.
3. Split with prefix + `"` and prefix + `%`; `pwd` must show the checkout
   in both new panes.
4. Detach, then repeat through the dashboard's tmux action. For an orphan
   container, repeat with `jailbee orphan tmux <full-name>`.

For an isolated local tmux reproduction, use a private socket
(`tmux -L test-105 -f /dev/null ...`) and create a detached `autostart`
session with `-c <repo_dir>`. Attach from a different directory through
`tmux -L test-105 new-session -t autostart -c <repo_dir>` in a real terminal
or PTY. Use the default prefix + `c`, prefix + `"`, and prefix + `%`
bindings: the new window and both split panes must start in `<repo_dir>`.
Clean up only that private server with
`tmux -L test-105 kill-server`.

## `jailbee tmux`/`shell` wait-for-background smoke test

> Host-only. Verifies attach commands block until a backgrounded
> `jailbee new` finishes, then attach.

```bash
jailbee new feat/waitsmoke --background
# immediately, before the worker finishes:
jailbee tmux feat-waitsmoke
# expect: a "⏳ waiting for 'feat-waitsmoke' — creating…/cloning…/autostart…"
# spinner that advances, then drops you into the tmux session once ready.

# The picker path also shows the in-flight row:
jailbee new feat/waitsmoke2 --background
jailbee shell            # no name → picker lists feat-waitsmoke2 with JOB=cloning/...
# pick it → waits, then opens the shell.

# Failure path: an autostart step fails, so the container is created and
# running but the job row is `failed`. The attach reports it and offers to go
# in anyway — no flag needed. Works on shell/tmux/ide/chrome.
jailbee new feat/waitfail --background   # let it fail in an autostart step
jailbee tmux feat-waitfail
# expect: "⚠ background creation of 'feat-waitfail' failed: ...",
#         "  The container itself is up — 'jailbee tmux' can still reach it."
#         "  Once you're done, clear the stale job record: jailbee job clear feat-waitfail"
#         then "Continue anyway? [Y/n]" — Enter drops you into the tmux
#         session with the failed window. Answering `n` exits 1.
# (The job row stays `failed` until you acknowledge it:
#    jailbee job clear feat-waitfail
#  — the container is left alone. `jailbee job ls` shows the recorded error and
#  the worker log path first; `jailbee job log feat-waitfail` prints the log.)

# --force only skips the question, so scripts and the dashboards don't stall.
# A non-interactive stdin (a script, a cron job) is treated the same way.
jailbee tmux feat-waitfail --force        # same warning, no prompt

# From the dashboard, `t`/`s`/`a i`/`a c` (and the Enter menu) dispatch with
# --force: the JOB column already showed `failed`.
jailbee dashboard                         # highlight feat-waitfail, press t

# Nothing to attach to: when the create failed before `incus init` there is no
# container, so the attach refuses without asking.
jailbee new feat/nosuchbase nonexistent-base --background   # fails before creating
jailbee tmux feat-nosuchbase
# expect: "✗ background creation of 'feat-nosuchbase' failed: ...", the
#          "Nothing was created; clear the job record: jailbee job clear
#          feat-nosuchbase" hint, exit 1, no prompt and no traceback.

# Ctrl-C out of a healthy wait, once the container exists: same offer.
jailbee new feat/waitslow --background
jailbee tmux feat-waitslow                # Ctrl-C while the spinner runs
# expect: "⚠ 'feat-waitslow' is still being created in the background — its
#          setup is unfinished." then "Attach anyway? [y/N]" — defaulting to
#          no, and asked even under --force, because Ctrl-C means cancel.
#          Before the container exists you get the "check `jailbee ls`" exit.

jailbee destroy --all --force
```

## `jailbee new` `.local` share smoke test

```bash
mkdir -p .local
echo 'echo hello from container' > .local/run-me.sh
jailbee new feat/localsmoke --no-autostart
jailbee shell feat-localsmoke
# inside container:
cat ~/SampleApp/.local/run-me.sh        # the host file is visible
echo 'made in container' > ~/SampleApp/.local/back.txt
git -C ~/SampleApp status --porcelain    # .local/ does NOT appear (excluded)
exit
cat .local/back.txt                      # written from the container, on host
jailbee destroy feat-localsmoke --force

# Disabled + mount-mode are inert:
jailbee new feat/localoff --no-autostart   # after setting share_local: false
jailbee shell feat-localoff
ls ~/SampleApp/.local 2>&1 | grep -i "no such" || echo "(present)"
exit
jailbee destroy feat-localoff --force
rm -rf .local
```

## `jailbee net refresh / status / unregister` smoke test

```bash
# First time: jailbee init installs the timer and registers the repo.
# `make install` also runs `jailbee setup --yes`, whose `timer` step
# re-installs the timer without touching profiles/networks — safe to
# re-run any time, as is `jailbee setup --yes --only timer` on its own.
jailbee init
systemctl --user is-active jailbee-net-refresh.timer    # → active
jailbee net status                                       # shows this repo

# Trigger a manual refresh
jailbee net refresh
jailbee net refresh --json | jq .                       # machine-readable

# Wait 60s and confirm the timer fires automatically
journalctl --user -u jailbee-net-refresh.service -n 5 --no-pager

# Inspect the pool growth over a few cycles (github.com should accrue IPs)
jailbee net status | grep -A1 "github.com"
sleep 70
jailbee net status | grep -A1 "github.com"              # may show more IPs

# Unregister and verify removal
jailbee repo rm
jailbee net status                                       # this repo gone

# Re-register via apply
jailbee apply --no-restart
jailbee net status                                       # back
```

### Offline-mode removal migration

Requires a container created by a pre-removal `jailbee`.

1. On the old version: `jailbee net offline feat-x` and confirm
   `jailbee ls` shows `offline`.
2. Upgrade JailBee, then run `jailbee apply`.
3. Expect a `Migrating myrepo-feat-x off myrepo-net-offline → myrepo-net-strict`
   line, followed by `Deleted stale profile myrepo-net-offline`.
4. `jailbee ls` shows `strict`; `incus profile list | grep net-offline` is empty.
5. `jailbee net loose feat-x` and `jailbee net strict feat-x` both succeed — proving
   the container has a recognised net profile again.

## Container-scope egress reaches the bridge chain

Verifies the `<repo>-container-extras` union ACL. Needs a real daemon: the
unit suite can only assert which Incus calls are made, never that a packet
gets out. Pick a host that is *not* in `egress_allow` (below: `example.com`)
and a strict container.

```bash
CT=myrepo-feat                      # a strict container of this repo
jailbee net egress add example.com:443 feat
jailbee net egress ls feat          # → example.com:443 | container

# 1. The union ACL exists and is on the bridge — this is the fix.
incus network acl list | grep container-extras          # myrepo-container-extras
incus network get incusbr0 security.acls | tr ',' '\n' | grep container-extras

# 2. It is on NO container's NIC. Per-container isolation depends on this.
incus config show "$CT" --expanded | grep security.acls
# → myrepo-allowlist,myrepo-feat-extra     (no -container-extras)

# 3. The destination is in BOTH nftables families. Before the fix it was
#    only in `table bridge incus`, and that was the whole bug.
IP=$(getent ahostsv4 example.com | head -1 | cut -d' ' -f1)
sudo nft list table bridge incus | grep "$IP"           # was already there
sudo nft list table inet incus | grep "$IP"             # must not be empty

# 4. The packet actually gets out.
incus exec "$CT" -- curl -4 -sS -o /dev/null -w '%{http_code}\n' \
  "https://example.com/"
# A `curl: (7) ... after 0 ms` here means the network chain rejected it:
# the union ACL is missing from incusbr0's security.acls.

# 5. Teardown removes it again, in the right order (Incus refuses to delete
#    an ACL a network still references).
jailbee net egress rm example.com:443 feat
incus network get incusbr0 security.acls | grep -c container-extras   # 0
incus network acl list | grep -c container-extras                     # 0
```

Also worth exercising once: a second container with a *different* override
(the union must carry both), `jailbee net loose feat` (the container leaves
the union), `jailbee destroy feat` (same), and `jailbee apply` on a repo
whose containers already have overrides — that is the upgrade path, and the
only thing that wires up a fleet created before this fix.

## `jailbee git push` smoke test

> **Host-only:** this recipe cannot be exercised from inside a `jailbee shell`
> session — `jailbee git push` operates between the host repo and a container,
> so a nested `jailbee` does not have a host repo to push from.

> **`--from-local` throughout:** these steps build host commits that only
> exist locally (never pushed to origin). The default `push.push_from:
> origin` would fetch and push `origin/main` instead, so the local host
> commit would not travel. `--from-local` is what makes each step
> demonstrate what it claims. See the recipe below for the origin path.

```bash
git checkout main
jailbee new feat/pushsmoke
jailbee shell feat-pushsmoke
# inside container:
cd ~/SampleApp
echo "container-side" > c.txt && git add . && git commit -m "container commit"
exit

# Host: advance main
echo "host-side" > host.txt && git add . && git commit -m "host commit"

# 1. Transport only (default_source=base → pushes 'main' into the container).
jailbee git push feat-pushsmoke --from-local
jailbee shell feat-pushsmoke
git -C ~/SampleApp log refs/jailbee/host/main -1   # host commit visible
exit

# 2. Merge
jailbee git push feat-pushsmoke --merge --from-local
jailbee shell feat-pushsmoke
cd ~/SampleApp && git log --oneline | head -3   # merge commit + both parents
exit

# 3. Rebase (fresh container so history is linear)
jailbee destroy feat-pushsmoke --force
jailbee new feat/rebasesmoke
jailbee shell feat-rebasesmoke
cd ~/SampleApp && echo "x" > x.txt && git add . && git commit -m "feature commit" && exit

jailbee git push feat-rebasesmoke --rebase --from-local
jailbee shell feat-rebasesmoke
cd ~/SampleApp && git log --oneline
exit

# 4. Conflict
jailbee destroy feat-rebasesmoke --force
jailbee new feat/conflict
jailbee shell feat-conflict
cd ~/SampleApp && echo "CONFLICTING" > host.txt && git add . && git commit -m "conflict setup" && exit
jailbee git push feat-conflict --merge --from-local
# expect: conflict message, hint pointing to 'jailbee shell feat-conflict'
jailbee shell feat-conflict
cd ~/SampleApp && git status | grep -i "unmerged"   # merge state present
git merge --abort && exit

# 5. Dirty tree refused
jailbee shell feat-conflict
cd ~/SampleApp && echo "dirty" >> README.md && exit
jailbee git push feat-conflict --merge --from-local
# expect: "Container working tree is dirty. ..."

# 6. Mount-mode refused
jailbee new mount-push --mount
jailbee git push mount-push 2>&1 | grep "mount mode"
jailbee destroy mount-push --force
jailbee destroy feat-conflict --force
```

## `jailbee git merge` smoke test

Merges one container's branch into another **without a host checkout** —
objects travel source → host → target, and no host branch, index or
superproject working tree is touched (a host sub-repo can still be created,
for a submodule born in the source container).

```bash
# 1. Two-source merge, no conflicts.
jailbee new feat/merge-a
jailbee shell feat-merge-a
cd ~/SampleApp && echo "a" > a.txt && git add . && git commit -m "feature a" && exit

jailbee new feat/merge-b
jailbee shell feat-merge-b
cd ~/SampleApp && echo "b" > b.txt && git add . && git commit -m "feature b" && exit

jailbee new feat/merge-target
jailbee git merge feat-merge-a feat-merge-b --into feat-merge-target
# expect: both merges reported, in order, and neither touches a host branch
git symbolic-ref --short HEAD   # unchanged — jailbee git merge never touches the host tree
jailbee shell feat-merge-target
cd ~/SampleApp && test -f a.txt && test -f b.txt && echo "both landed" && exit

# 2. Three sources, a conflict in the middle one — the run stops there.
jailbee new feat/merge-c
jailbee shell feat-merge-c
cd ~/SampleApp && echo "c" > a.txt && git add . && git commit -m "conflicting a" && exit
# feat-merge-c's a.txt now conflicts with feat-merge-a's a.txt, already merged above.

jailbee new feat/merge-d
jailbee shell feat-merge-d
cd ~/SampleApp && echo "d" > d.txt && git add . && git commit -m "feature d" && exit

jailbee git merge feat-merge-a feat-merge-c feat-merge-d --into feat-merge-target
# expect: feat-merge-a reported as already merged/landed, feat-merge-c stops
# the run with a conflict report, feat-merge-d listed as "not attempted", and
# a resume command naming feat-merge-c and feat-merge-d
jailbee shell feat-merge-target
cd ~/SampleApp && git status | grep -i "unmerged"
git merge --abort && exit

# 3. --plain transports without merging.
jailbee git merge feat-merge-d --into feat-merge-target --plain
# expect: report says "transported", never "merged", and prints NO
# "── Submodules" block — nothing was merged, so no gitlink moved
jailbee shell feat-merge-target
cd ~/SampleApp && git log refs/jailbee/from/feat-merge-d/feat/merge-d --oneline -1 && exit

# 4. Neither end is inferred off a TTY.
jailbee git merge feat-merge-a < /dev/null
# expect: exit 2, "missing target container (--into)" with its candidates
jailbee git merge < /dev/null
# expect: exit 2, names BOTH the source container and "--into", with candidates

# 4a. Interactive selection (needs a real terminal — pickers only render on a
#     TTY, so this step cannot be piped or run under `script -c`'s stdin).
jailbee git merge
# expect: a checkbox titled "Select containers to merge FROM (merged in
# listed order):" listing only RUNNING clone-mode containers, then — after
# space-toggling one or more and pressing Enter — a single-select "Select the
# container to merge INTO:" over the same list, the source rows included.
# Ctrl+C at either prompt: "Aborted", nothing merged.
# Enter with nothing ticked at the first prompt: "Nothing selected.", exit 0,
# and the second prompt never appears.
jailbee git merge feat-merge-a
# expect: only the INTO prompt (the source was given)
jailbee git merge --into feat-merge-target
# expect: only the FROM checkbox
jailbee git merge --into feat-merge-target -b feat/merge-a
# expect: the FROM prompt is a SINGLE-select ("Select the container to merge
# FROM:"), not a checkbox — `-b` cannot describe several sources

# 5. A submodule born inside the source container — the least-travelled
#    line in this branch (submodules.py's create-then-`checkout --detach`
#    path) and the one the whole-branch review most wants host-verified.
#    Neither the source's host sub-repo nor the target's exists yet.
jailbee new feat/merge-sub-src
jailbee shell feat-merge-sub-src
cd ~/SampleApp && git submodule add https://github.com/octocat/Hello-World libs/hello \
  && git commit -m "add libs/hello submodule" && exit

jailbee new feat/merge-sub-tgt
jailbee git merge feat-merge-sub-src --into feat-merge-sub-tgt
# expect: reported as landed, no error about a missing or unresolvable
# submodule ref

# 5-i. The submodule block. Step 5's merge moved a gitlink (added one, in
#      fact), so it must print a "── Submodules" block naming `libs/hello`.
#      The two superproject commits exist ONLY inside the target, so this is
#      also the check that the diff is read there and not on the host — a
#      host-side read fails silently, printing nothing at all.
# expect (from step 5's output): "── Submodules" and a `libs/hello  new → <sha>`
#      line. Then a second merge that moves the same pointer:
jailbee shell feat-merge-sub-src
cd ~/SampleApp/libs/hello && git commit --allow-empty -m "move the pointer" \
  && cd ~/SampleApp && git commit -am "bump libs/hello" && exit
jailbee git merge feat-merge-sub-src --into feat-merge-sub-tgt
# expect: "libs/hello  <old>..<new>  (1 commits, +0 -0)"

# 5a. Target sub-repo exists and is at the source's commit — proves the
#     create + checkout --detach path ran and actually resolved.
jailbee shell feat-merge-sub-tgt
cd ~/SampleApp && test -d libs/hello/.git && echo "subrepo present"
git -C libs/hello rev-parse HEAD && exit
jailbee shell feat-merge-sub-src
git -C ~/SampleApp/libs/hello rev-parse HEAD && exit
# expect: the two rev-parse outputs above are identical

# 5b. The checkout landed on the SOURCE's ref namespace, not `host`'s —
#     this is the ruling-R18 change. Getting it wrong is silent: the merge
#     in step 5 would either fail outright (checking out a ref that was
#     never pushed) or silently resolve to a stale `host` ref if one
#     happened to already exist, so "the merge landed" does not by itself
#     prove this.
jailbee shell feat-merge-sub-tgt
git -C ~/SampleApp/libs/hello for-each-ref refs/jailbee-sub && exit
# expect: refs/jailbee-sub/feat-merge-sub-src/libs/hello/HEAD (+ .../heads/*)
# — NOT anything under refs/jailbee-sub/host/...

# 5c. Host side: a new sub-repo directory appears in the superproject
#     working tree. Per item 2's docstring correction this is expected,
#     not a bug — it's how the relay reaches a submodule neither side had
#     cloned before. No host branch, index or superproject commit is
#     touched; `libs/hello` is untracked (`git status` shows it as such).
git symbolic-ref --short HEAD   # unchanged, same as scenario 1's check
test -d libs/hello/.git && echo "host sub-repo created"
git -C libs/hello remote get-url origin   # the real upstream URL, never ext::
git status --short libs/hello             # untracked — no gitlink was ever recorded

# Cleanup (one name per invocation)
jailbee destroy feat-merge-a --force
jailbee destroy feat-merge-b --force
jailbee destroy feat-merge-c --force
jailbee destroy feat-merge-d --force
jailbee destroy feat-merge-target --force
jailbee destroy feat-merge-sub-src --force
jailbee destroy feat-merge-sub-tgt --force
rm -rf libs/hello   # the host sub-repo from step 5c; no host commit to reset
```

## `jailbee git push` source-ref smoke test

> **Host-only.** Verifies that a push carries the *fetched* upstream tip,
> not a host branch that only moves on `git pull` — and that local-only
> commits are reported rather than silently skipped. Needs a real origin
> whose default branch has moved since the host last pulled.

```bash
# Setup: local main deliberately behind origin/main.
git checkout main
git fetch origin
git rev-parse main origin/main    # expect: different SHAs (main behind)

jailbee new feat/refsmoke
git rev-list --count main..origin/main   # N commits the local branch lacks

# 1. Default: fetches + pushes origin/main.
jailbee git push feat-refsmoke --plain
# expect: "Pushed 'main' (refs/remotes/origin/main) ... as refs/jailbee/host/main"
jailbee shell feat-refsmoke
git -C ~/SampleApp rev-parse refs/jailbee/host/main   # == host's origin/main
exit

# 2. --from-local sends the (older) local branch instead.
jailbee git push feat-refsmoke --plain --from-local
# expect: "(refs/heads/main)" in the summary, no fetch line

# 3. Local-only commits are reported, not dropped.
echo "unpushed" > u.txt && git add . && git commit -m "host-only commit"
jailbee git push feat-refsmoke --plain
# expect: pushed refs/remotes/origin/main + a warning naming the
#         host-only commit count and suggesting --from-local
git reset --hard HEAD~1

# 4. A push can still refresh the container's transport anchor, but status
#    compares against the host's local main target.
jailbee ls   # DIFF ±/↑/↓ use refs/heads/main, not the container anchor

# 5. An unfetchable source degrades to the local ref, not a failure.
git branch local-only-branch
jailbee git push feat-refsmoke --plain --from local-only-branch
# expect: "(refs/heads/local-only-branch)" pushed, and NO fetch warning —
#         the failed fetch did not affect what travelled
git branch -d local-only-branch
jailbee git push feat-refsmoke --plain --from nowhere-at-all 2>&1 | tail -2
# expect: "does not exist on host" (neither refs/heads nor origin)

# 6. Offline host: the origin ref travels but is flagged as possibly stale.
#    (Disconnect the network, then:)
jailbee git push feat-refsmoke --plain
# expect: origin/main pushed + a warning quoting git's fetch error

jailbee destroy feat-refsmoke --force
```

## `jailbee git push --force` smoke test

> **Host-only.** `--force` hard-resets the container's current branch +
> working tree to the pushed ref, discarding container-only commits. It
> is single-container only, refuses a dirty tree / divergent branch, and
> is flag-only (never a configured `push.default_action`). Discarded
> commits remain in the container reflog until gc.

```bash
git checkout main
jailbee new feat/forcesmoke
jailbee shell feat-forcesmoke
# inside container: add a commit that --force will discard
cd ~/SampleApp
echo "doomed" > doomed.txt && git add . && git commit -m "container-only commit"
exit

# Host: advance main so the reset target differs from the container tip.
echo "host-side" > host.txt && git add . && git commit -m "host commit"

# 1. Force-reset: container's 'main' is replaced by host 'main'.
jailbee git push feat-forcesmoke --from main --force
# expect: push summary, "Reset 'main' to 'main' inside container 'feat-forcesmoke'."
# expect: "Container HEAD now at <oid>."
# expect: "⚠ discarded 1 container-only commit(s) (was <oid>)."
jailbee shell feat-forcesmoke
cd ~/SampleApp && git log --oneline | head -2   # host commit on top, doomed.txt gone
ls doomed.txt 2>&1 | grep -i "no such"          # working tree matches host
git reflog | grep "container-only commit"        # discarded commit recoverable
exit

# 2. Idempotent re-run: already in sync -> no discard warning.
jailbee git push feat-forcesmoke --from main --force
# expect: "Reset 'main' to 'main' ..." and "HEAD now at ..." with NO discard line.

# 3. Divergent-branch refusal: container on a different branch than source.
jailbee shell feat-forcesmoke
cd ~/SampleApp && git checkout -b feat/elsewhere && exit
jailbee git push feat-forcesmoke --from main --force 2>&1 | grep "only replaces the same"

# 4. No-name refusal (flag-only, not in the picker).
jailbee git push --force 2>&1 | grep "explicit container name"

# 5. Mutually exclusive with --merge/--rebase/--plain.
jailbee git push feat-forcesmoke --force --merge 2>&1 | grep "mutually exclusive"

# 6. Dirty tree refused.
jailbee shell feat-forcesmoke
cd ~/SampleApp && git checkout main && echo dirty >> README.md && exit
jailbee git push feat-forcesmoke --from main --force 2>&1 | grep -i "dirty"

# 7. Mount-mode refused.
jailbee new mount-force --mount
jailbee git push mount-force --force 2>&1 | grep "mount mode"
jailbee destroy mount-force --force

# 8. Submodules: a --force that moves a submodule pointer leaves the
#    container's submodule working tree matching the pushed ref (not stale).
# (Advance a submodule pointer on host main, commit, then:)
jailbee git push feat-forcesmoke --from main --force
jailbee shell feat-forcesmoke
cd ~/SampleApp && git submodule status --recursive   # at host's submodule commit, clean
exit

jailbee destroy feat-forcesmoke --force
git reset --hard HEAD~1   # drop the local "host commit"
```

## `jailbee git push` interactive picker + config defaults smoke test

> Host-only. Requires a TTY (won't work from inside `jailbee shell`).

`push.default_source` now defaults to **`base`** — the container's base branch
(e.g. `main`) is pushed into the container without prompting. Set it to `ask`
to get the interactive source picker; when `ask` is active and a single
non-PR container is targeted, the picker offers the container base branch as
the first/default choice. `--from`/`--current`/`--pr` always override.

```bash
git checkout main
jailbee new feat/picker-a
jailbee new feat/picker-b

# 1. Out-of-the-box: default_source=base, default_action=ask.
#    With no args: container picker → action picker only (source = base, no prompt).
jailbee git push
# pick: feat-picker-a → action picker: "merge"
# expect: "Merged 'main' (base branch) into feat-picker-a ..."

# 2. --current overrides the source.
jailbee git checkout -b feat/host-current
jailbee git push feat-picker-a --current --merge
# expect: no prompts; merge runs with feat/host-current as source

# 3. default_source=ask: picker shows base branch first for a single container.
cat >> ~/.config/jailbee/global.yaml <<'YAML'
push:
  default_action: merge
  default_source: ask
YAML
jailbee git push feat-picker-b
# expect: source picker — first choice is "main (base branch)", then current, etc.
# pick: main → "Merged 'main' into feat-picker-b ..."

# 4. Per-repo override takes precedence.
cat >> .jailbee/config.yaml <<'YAML'
push:
  default_action: rebase
  default_source: base
YAML
jailbee git push feat-picker-b
# expect: no prompts; "Rebased 'feat-picker-b' onto 'main' ..."

# 5. Cleanup.
jailbee destroy feat-picker-a --force
jailbee destroy feat-picker-b --force
git checkout main && git branch -D feat/host-current
# Edit ~/.config/jailbee/global.yaml and .jailbee/config.yaml to remove the push: blocks.
```

## `jailbee git push` multi-select smoke test

> Host-only. Multi-select picker requires a TTY.

```bash
git checkout main
jailbee new feat/push-multi-a
jailbee new feat/push-multi-b
jailbee new feat/push-multi-c
# Make c's tree dirty so its push fails
jailbee shell feat-push-multi-c
cd ~/SampleApp && echo dirty >> README.md && exit

jailbee git push
# expect: checkbox picker — space-toggle a, b, c, Enter
# expect: one source prompt (e.g. main), one action prompt (merge)
# expect: per-container ✓ for a, b; ✗ for c (dirty)
# expect: Summary block at the end with "2 succeeded, 1 failed"

jailbee destroy --all --force
```

## `jailbee git push --pr` smoke test

> Host-only. Refreshes a PR container with commits the PR author pushed
> after the container was created.

```bash
# Create a container from an open PR
gh pr list -L 1 --json number,headRefName
jailbee new --pr <N>
DERIVED=<derived-container-name>

# (Simulate upstream movement: have a new commit land on the PR on GitHub.)

# Refresh + push the PR head into the container, fast-forwarding its branch
jailbee git push $DERIVED --pr
# expect: "PR #<N> '<head_ref>' refreshed (<old>..<new>)." then the push summary

# No name: select a single PR container (or auto-select if it is the only one)
jailbee git push --pr
# expect: no ordinary, stopped or mount-mode containers in the selection

# Interactive: source picker offers the PR head first/default
jailbee git push $DERIVED          # with push.default_source=ask
# expect: first choice "<head_ref> (PR #<N> head — refresh from GitHub)"

# No-arg flow with a single PR container also offers it
jailbee git push
# pick the PR container → source menu shows the PR head first

# Negative: --pr on a non-PR container is refused
jailbee new feat/notapr --no-clone --no-autostart
jailbee git push feat-notapr --pr 2>&1 | grep "not created from a PR"
jailbee destroy feat-notapr --force
jailbee destroy $DERIVED --force
```

## `jailbee pr push` smoke test

> Host-only. Requires `gh auth login` on the host and push access to origin.
> SSH pushes may need a YubiKey touch. `jailbee pr push` creates a draft PR when the
> container has none yet; when one already exists (the container is its
> author), re-running pushes new commits and updates the head, optionally
> touching the description/state via `--description`/`--title`/`--body`/
> `--ready`/`--draft`.

```bash
git checkout main
jailbee new feat/prsmoke
jailbee shell feat-prsmoke
# inside container:
cd ~/SampleApp
echo "pr smoke" > pr.txt && git add . && git commit -m "feat: pr smoke"
exit

jailbee pr push feat-prsmoke
# expect: fetch summary, git push output, then
#         "Draft PR #<N> created for 'feat/prsmoke': https://github.com/..."
gh pr view <N>                       # draft, base main, title "feat: pr smoke"
incus config get <prefix>-feat-prsmoke user.jailbee.pr         # → "<N>"
incus config get <prefix>-feat-prsmoke user.jailbee.pr_author  # → "1"

# Idempotent re-run: new commits are pushed and the PR head moves; the
# description is left untouched by default.
jailbee shell feat-prsmoke
cd ~/SampleApp && echo more > more.txt && git add . && git commit -m "more" && exit
jailbee pr push feat-prsmoke
# expect: "PR #<N> updated — head moved; description unchanged. https://github.com/..."

# Since the container now counts as a PR container, the refresh path works:
jailbee git push feat-prsmoke --pr

# --description: regenerate + apply the PR body with Claude (requires claude.enabled).
jailbee pr push feat-prsmoke --description
# expect: spinner "Regenerating PR description with Claude…", then
#         "PR #<N> updated — head moved, description refreshed. https://github.com/..."
gh pr view <N>                       # body reflects the diff, applied via `gh pr edit`

# --ready / --draft: toggle PR state independently of pushing commits.
jailbee pr push feat-prsmoke --ready
# expect: "... updated — head moved; description unchanged. (marked ready) https://github.com/..."
gh pr view <N> --json isDraft        # false
jailbee pr push feat-prsmoke --draft
# expect: "... (marked draft) https://github.com/..."
gh pr view <N> --json isDraft        # true

# AI-generated title/body on CREATE (requires claude.enabled):
jailbee new feat/aismoke
jailbee shell feat-aismoke
cd ~/SampleApp && echo ai > ai.txt && git add . && git commit -m "wip" && exit
jailbee pr push feat-aismoke --ai
# expect: spinner "Generating PR title/description with Claude in 'feat-aismoke'…"
#         then a Claude-written title/body on the PR (not the placeholder).
gh pr view <N>                      # title/body reflect the diff, not "wip"

# Fallback: if Claude errors/times out, expect the warning
#   "Claude PR-text generation failed; using a placeholder. Edit the PR
#    later with `jailbee pr push --description`."
# and the PR still gets created with placeholder text.
jailbee destroy feat-aismoke --force

# Opt out per-invocation on create (fresh container, no existing PR):
jailbee new feat/noaismoke
jailbee shell feat-noaismoke
cd ~/SampleApp && echo x > x.txt && git add . && git commit -m "wip no-ai" && exit
jailbee pr push feat-noaismoke --no-ai  # uses commit subject + placeholder
jailbee destroy feat-noaismoke --force
# AI is off by default: keep pr.ai_description and pr.ai_branch false.
# Explicit true opts in to an interactive offer (default No).

# Another agent writes the text: enable codex (or any agent with a `headless`
# command), pin it in global.yaml, and watch which agent the spinner names.
#   pr:
#     agent: codex
jailbee new feat/codexpr
jailbee shell feat-codexpr
cd ~/SampleApp && echo x > x.txt && git add . && git commit -m "wip codex" && exit
jailbee pr push feat-codexpr            # spinner and any warning say "codex", not "Claude"
jailbee destroy feat-codexpr --force
# A pinned agent that is off must be reported, not replaced:
#   pr: {agent: gemini}   with agents.gemini unset
jailbee pr push feat-codexpr --description   # warns: set agents.gemini.enabled

# Adoption: a `jailbee new --pr` (review) container no longer refuses `jailbee pr push`
# outright — it asks whether to push the container's commits to that PR's
# head, then remembers the answer. Reuse PR #<N> from feat-prsmoke above: the
# point is a container jailbee did NOT open the PR from (no user.jailbee.pr_author),
# on a PR you do have push access to.
#
# Destroy feat-prsmoke FIRST: `jailbee new --pr` derives the container name from
# the PR head ref ('feat/prsmoke' → 'feat-prsmoke'), so it would collide.
# PR #<N> and the origin branch stay; only the container goes.
jailbee destroy feat-prsmoke --force
jailbee new --pr <N>                     # → container 'feat-prsmoke' again
jailbee shell feat-prsmoke
cd ~/SampleApp && echo adopt > adopt.txt && git add . && git commit -m "adopt" && exit
incus config get <prefix>-feat-prsmoke user.jailbee.pr_author   # → "" (not jailbee's own PR)

# No TTY and no --yes: errors out and names --yes — it does NOT push silently.
echo "" | jailbee pr push feat-prsmoke 2>&1 | grep -- "--yes"

# Interactive, DECLINED: answer "n" at the prompt. Nothing is pushed and
# nothing is recorded, so the next run asks again.
jailbee pr push feat-prsmoke
# expect: "Container 'feat-prsmoke' was created from PR #<N> by @<author>
#          (OPEN); head '<head>' → base '<base>'."
#         "Push this container's commits to PR #<N>'s head '<head>'? [y/N]" → n
#         then "Aborted." and NO push output.
incus config get <prefix>-feat-prsmoke user.jailbee.pr_adopted  # → "" (still unset)

# Interactive, ACCEPTED: answer "y". The same summary line, then the push.
jailbee pr push feat-prsmoke
# expect: the summary line, prompt → y, fetch summary, git push output,
#         "PR #<N> updated — head moved; description unchanged. https://..."
incus config get <prefix>-feat-prsmoke user.jailbee.pr_adopted  # → "1"
incus config get <prefix>-feat-prsmoke user.jailbee.pr_branch   # → PR #<N>'s head branch

# `--yes` skips the prompt (this is the scripted path) — and still prints the
# "was created from PR #<N> by @<author>" line BEFORE pushing.
jailbee shell feat-prsmoke
cd ~/SampleApp && echo again > again.txt && git add . && git commit -m "again" && exit
jailbee pr push feat-prsmoke --yes
# expect: the summary line, then "PR #<N> updated — head moved; ...", no prompt.

# Re-run without --yes: adoption is recorded, so no adoption prompt. The PR is
# still not jailbee's own, so it also never offers to rewrite the author's
# description — even on a TTY with claude.enabled.
jailbee shell feat-prsmoke
cd ~/SampleApp && echo third > third.txt && git add . && git commit -m "third" && exit
jailbee pr push feat-prsmoke
# expect: "PR #<N> updated — head moved; description unchanged. https://..."
#         NO "Push this container's commits…?" and NO "Update the PR
#         description with Claude?" prompt.
# An explicit request still works:
jailbee pr push feat-prsmoke --title "adopted title"   # expect: "title updated"

# `--as` is refused on any container that already has a PR (exit 2) — the PR's
# head is fixed, so a different name would leave the PR untouched.
jailbee pr push feat-prsmoke --as some/other-name 2>&1 | grep -- "--as cannot be combined"

# `--force` on a PR jailbee did not create asks a second time, naming the head.
jailbee shell feat-prsmoke
cd ~/SampleApp && git commit --amend -m "third (amended)" && exit
echo "" | jailbee pr push feat-prsmoke --force 2>&1 | grep -- "--yes"   # no TTY → error
jailbee pr push feat-prsmoke --force
# expect: "--force will overwrite PR #<N>'s head '<head>' …" then
#         "Force-push over PR #<N>'s head '<head>'? [y/N]" → y
#         "PR #<N> updated — head force-pushed (--force-with-lease) …"

jailbee destroy feat-prsmoke --force

# Cleanup (closes nothing on GitHub — close/delete the smoke PR manually).
git push origin --delete feat/prsmoke   # requires explicit user approval

# AI-generated head branch name (requires an enabled agent with `headless` + pr.ai_branch):
jailbee new dev-7           # generic container/branch name
jailbee shell dev-7
cd ~/SampleApp && echo x > x.txt && git add . && git commit -m "wip" && exit
jailbee pr push dev-7
# expect (TTY): a proposed head name (e.g. "user/...") you can accept/edit,
#         then "Draft PR #N created for 'user/...'".
# If a local 'dev-7' branch exists (from jailbee git checkout), expect:
#   "Renamed local branch 'dev-7' → 'user/...' to match the PR head."
incus config get <prefix>-dev-7 user.jailbee.pr_branch   # → the chosen name
gh pr view <N> --json headRefName                     # → the chosen name

# Re-run reuses the stored name (no new AI, no new branch):
jailbee shell dev-7 && cd ~/SampleApp && echo y > y.txt && git add . && git commit -m more && exit
jailbee pr push dev-7
# expect: "PR #N updated — head moved; ...", head still 'user/...'.

# …and --as is refused on the re-run too (the PR head is fixed), even though
# jailbee itself opened this PR:
jailbee pr push dev-7 --as user/other 2>&1 | grep -- "--as cannot be combined"   # exit 2

# --as overrides the name; --no-ai keeps the container branch:
jailbee new dev-8 && jailbee pr push dev-8 --as user/manual-name
jailbee destroy dev-8 --force

# --force: rebase in the container, then update the PR head safely.
jailbee shell dev-7 && cd ~/SampleApp && git rebase -i HEAD~2 && exit  # rewrite history
jailbee pr push dev-7          # expect: non-ff rejection + hint pointing at --force
jailbee pr push dev-7 --force  # expect: "head force-pushed (--force-with-lease)"
jailbee pr push --force 2>&1 | grep "explicit container name"   # picker refused

jailbee destroy dev-7 --force
```

## `jailbee review apply` and `jailbee outbox ls/show` smoke test

> Host-only. Requires `gh auth login` on the host, push access to origin, and
> a real PR — nothing about the outbox parser or the gates has ever run
> against a real GitHub API. Replace `<owner>/<repo>` and `<N>` throughout.
> The proposal below is worked example 1 from the `jailbee-pr-review` skill's
> `references/manifest-schema.md` — read that file first if anything here is
> unclear about the JSON shape. It is staged with the in-container
> `jailbee pr` commands into the host outbox store (`broker.db`); the broker
> must be running.

```bash
# 1. A container and a real PR to review against.
git checkout main
jailbee new feat/outboxsmoke
jailbee shell feat-outboxsmoke
# inside container:
cd ~/SampleApp && echo "outbox smoke" > outbox.txt && git add . && git commit -m "feat: outbox smoke"
exit
jailbee pr push feat-outboxsmoke
# expect: "Draft PR #<N> created for 'feat/outboxsmoke': https://github.com/..."
gh pr view <N> --json headRefOid   # copy the sha — this is the manifest's head_sha

# 2. Stage a review through the container commands — no agent involved, this
#    is exactly what `jailbee outbox ls`/`show` and `review apply` must parse and
#    gate.
jailbee shell feat-outboxsmoke
jailbee pr review add <N> --file outbox.txt --line 1 --body "manual outbox smoke comment"
jailbee pr review submit <N> --body "Smoke-testing the outbox."
# expect: "staged pr/<name> - publish on the host: jb outbox apply <container> pr/<name>"
exit

# 3. Inspect without publishing.
jailbee outbox ls feat-outboxsmoke
# expect: one row — CONTAINER feat-outboxsmoke, PR #<N>, MANIFEST
#         001-review.json, ACTIONS "review:1", STATE ok
jailbee outbox show feat-outboxsmoke pr/001-review.json
# expect: "Smoke-testing the outbox." and "manual outbox smoke comment"
#         printed in full (this is `show`'s whole job: no truncation, no
#         hidden text; on a terminal the Markdown is rendered, piped it is raw)
jailbee review apply feat-outboxsmoke 001-review.json --dry-run
# expect: the plan (PR #<N>, repo, head sha, the one comment), then
#         "1 action will be published to GitHub as <your-gh-login>.",
#         then "Dry run: nothing was published." — exit 0, nothing posted.
gh api repos/<owner>/<repo>/pulls/<N>/reviews
# expect: [] — the dry run posted nothing.

# 4. Publish for real.
jailbee review apply feat-outboxsmoke 001-review.json -y
# expect: the same plan, then
#         "  ✓ 001-review.json action 0: https://github.com/<owner>/<repo>/pull/<N>#..."
gh api repos/<owner>/<repo>/pulls/<N>/reviews
# expect: one review, body "Smoke-testing the outbox.", with one comment on
#         outbox.txt line 1 reading "manual outbox smoke comment"

# 5. Cleanup happened, and a re-run does not double-post.
jailbee outbox ls feat-outboxsmoke          # expect: the review manifest is GONE
jailbee outbox sent ls feat-outboxsmoke
# expect exactly one applied record for PR #<N> with the review URL
jailbee review apply feat-outboxsmoke -y
# expect: exit 2, "no pending proposals in feat-outboxsmoke" (without the
#         container argument: "no container has pending proposals")
#         — confirms the re-run found nothing left to post.
gh api repos/<owner>/<repo>/pulls/<N>/reviews
# expect: still exactly one review — no duplicate.

# 6. Stale-head refusal, and --force.
jailbee shell feat-outboxsmoke
# Stage against the CURRENT head (the one from step 2, soon stale):
jailbee pr review add <N> --file outbox.txt --line 2 --body "stale comment"
jailbee pr review submit <N> --body "This should be refused as stale, then forced."
echo "moved the head" >> outbox.txt && git add . && git commit -m "move the PR head"
exit
jailbee pr push feat-outboxsmoke   # pushes the new commit; the PR head moves
# expect, among the push output: a warning shaped like
#   "held back: manifest 002-review.json: PR #<N>'s head moved <old-sha> →
#    <new-sha>; re-anchor the comments (ask the agent to re-read the diff) or
#    pass --force
#      `jailbee review apply --force feat-outboxsmoke 002-review.json` posts
#      them as outdated
#    comments."
#   (the offer finds nothing publishable, so no "Post N pending..." prompt)
jailbee review apply feat-outboxsmoke 002-review.json
# expect: refused with "manifest 002-review.json: PR #<N>'s head moved
#         <old-sha> → <new-sha>; ... or pass --force" (the raw gate error,
#         no "held back" wrapper this time — `apply`'s own mode treats it as
#         a refusal) — exit non-zero, WITHOUT even asking to confirm, since
#         there is nothing left to plan.
jailbee review apply --force feat-outboxsmoke 002-review.json -y
# expect: the plan now shows "the PR head has moved since this was written",
#         then publishes normally.
gh api repos/<owner>/<repo>/pulls/<N>/comments
# expect: the new line comment is present, and GitHub's own UI shows it as
#         "outdated" (anchored to the old, no-longer-current commit).

jailbee destroy feat-outboxsmoke --force

# Cleanup (closes nothing on GitHub — close/delete the smoke PR manually).
git push origin --delete feat/outboxsmoke   # requires explicit user approval
```

## Draft review publication

> Host-only GitHub write verification, still owed. Requires `gh auth login` on
> the host with write access to a disposable scratch PR and its repository.
> Use a fresh PR so the draft review can be submitted or discarded afterward.
> This recipe checks live GitHub behavior; unit tests mock these mutations.

1. Create a scratch PR with a committed file, for example `review.txt`, and
   note its current head SHA. Ensure the host's `gh` identity is the account
   whose pending review should be created.
2. In a review container for that PR, stage one PR manifest with a `review`
   action containing a body and an inline comment on `review.txt` line 1, a
   `reply` action targeting an existing review comment's REST database ID, a
   general `comment` action, and a `description` action. Keep the manifest's
   `head_sha` equal to the PR head. See the jailbee-pr-review skill's manifest
   schema for exact field names.
3. On the host, run `jailbee review apply <name> <manifest> --dry-run --draft`. Confirm
   the plan labels review/reply actions pending, the general comment held back,
   and the description published; GitHub must remain unchanged. Then run
   `jailbee review apply <name> <manifest>` and choose **Publish as draft review**.
4. In the GitHub UI, verify that the pending review contains the review body,
   inline comment and reply, and is visible only to the host user's account.
   Confirm the general comment was not posted and the PR description changed.
   The description edit is public. Inspect, edit or discard the pending review
   in GitHub; JailBee does not submit it.
5. Stage a second manifest with a nonempty review summary and an inline
   comment. Draft publication must refuse with instructions to add the summary
   in GitHub or stage an empty summary; neither the summary nor the comment may
   change remotely. Repeat with a body-only action: it must also refuse. For a
   concurrent-submission check, submit the existing review in GitHub immediately
   after JailBee's pending lookup (use a debugger pause in `DraftSession.review`
   after `_get_pending` if needed), then resume the body-only action. It must
   refuse without editing the now-public summary. Verify with a second account
   that the unseen text was not published. Create a fresh pending review and
   retry the inline action with `body: ""`; it must append to that review without
   changing its summary. Replies must also remain private. Submit or discard
   that review in GitHub before continuing. Summaries remain supported only on
   initial creation, not on later actions even within the same session.
6. For reply-only creation, use a fresh scratch PR with an existing review
   comment to reply to, and verify the host account has no pending review on
   that PR. Stage a manifest containing only a `reply` action. Run
   `jailbee review apply <name> <manifest> --draft -y`; verify GitHub shows a new pending
   review with an empty summary and the reply, visible only to the host account.
   Confirm no public reply was posted. This specifically tests whether GitHub
   accepts creating an empty pending review before attaching a reply.
7. For the other-commit refusal, start with no pending review. Record PR head A,
   then create a pending review at A in the GitHub UI (or with
   `gh api repos/<owner>/<repo>/pulls/<N>/reviews --method POST -f commit_id=<A> -f body=''`). Advance the PR head to B and record B; pushing
   that commit to the scratch PR requires separate approval. Stage a fresh
   manifest with `head_sha` B and a review comment. `jailbee review apply <name>
   <manifest> --draft -y` must refuse because the existing pending review is on A. Verify
   the pending review and its comments are unchanged.

A pending reply uses GraphQL `addPullRequestReviewComment` with the pending
review's node ID and `inReplyTo` comment node ID. JailBee first resolves the
REST comment database ID via `GET repos/{owner}/{repo}/pulls/comments/{id}` to
obtain that node ID. This mutation remains documented in GitHub's current
schema but is deprecated; live verification on a real host PR is still owed.

## `jailbee issue apply/resolve` smoke test

> Host-only. Requires `gh auth login` on the host with write access to a
> real, disposable test repository (Issues enabled) and a declared test
> submodule with its own GitHub repository (also Issues-enabled, already
> known to `.gitmodules`/`git submodule status`) — nothing about the outbox
> parser or the gates has ever run against a real GitHub API. Manifests
> below are the worked examples from the `jailbee-issue-management` skill's
> `references/manifest-schema.md` — read that file first if the JSON shape
> is unclear. Replace `<owner>/<repo>`, `<submodule-path>`/`<sub-owner>/<sub-repo>`,
> and every `<N>` throughout. Issue proposals live in the host outbox store,
> not in a container directory: each manifest below is staged from inside the
> container through the broker with the helper defined in step 0 (the broker
> numbers the proposals itself, so `001-`, `002-` ... below are only
> indicative; read the real names from `jailbee outbox ls`).

```bash
# 0. A container, and one pre-existing superproject issue to edit/label/close.
git checkout main
jailbee new feat/issuesmoke
gh issue create --repo <owner>/<repo> \
  --title "Dashboard CPU column is wrong for frozen containers" \
  --body "Placeholder for the smoke test."
# note the number -> <N>
# Stage helper, used inside the container shell below (reads the manifest
# JSON on stdin, prints the staged proposal name):
#   stage_issue() { python3 -c 'import json,sys; from jailbee.container_outbox import broker; print(broker.put("issue", sys.argv[1], json.load(sys.stdin), {}))' "$1"; }
```

### 1. Decline leaves GitHub and the host journal unchanged

```bash
jailbee shell feat-issuesmoke
stage_issue decline <<'JSON'
{
  "version": 1,
  "actions": [
    {"type": "create", "repo": ".", "ref": "decline-me", "title": "Should never exist",
     "body": "If you see this on GitHub, the decline path is broken.", "labels": []}
  ]
}
JSON
exit

jailbee issue apply feat-issuesmoke 001-decline.json
# expect: the plan (one create action, [pending]), then
#         "Publish 1 pending actions? [y/N]"
# answer n:
# expect: nothing published — exit 0
gh issue list --repo <owner>/<repo> --search "Should never exist in:title"
# expect: empty — nothing was created
jailbee outbox ls feat-issuesmoke
# expect: 001-decline.json STATE=pending (unchanged — nothing was journaled)
jailbee shell feat-issuesmoke
jailbee outbox ls               # the decline proposal is still there — declining consumed nothing
jailbee outbox discard issue/<decline-name>   # name as printed by `outbox ls`
exit
```

### 2. One batch creates two issues and comments on one through `issue_ref`

```bash
jailbee shell feat-issuesmoke
stage_issue batch <<'JSON'
{
  "version": 1,
  "actions": [
    {"type": "create", "repo": ".", "ref": "bug-a", "title": "First smoke-test issue",
     "body": "Created by the issue outbox smoke test.", "labels": []},
    {"type": "create", "repo": ".", "ref": "bug-b", "title": "Second smoke-test issue",
     "body": "Created by the issue outbox smoke test.", "labels": []},
    {"type": "comment", "repo": ".", "issue_ref": "bug-a",
     "body": "Following up on the first one — resolved via issue_ref, not a number."}
  ]
}
JSON
exit

jailbee issue apply feat-issuesmoke 002-batch.json -y
# expect: two "create" lines then one "comment" line in the plan, then three
#         "... action N: applied (https://github.com/...)" lines, then
#         "002-batch.json: fully applied and removed from the outbox"
gh issue list --repo <owner>/<repo> --search "smoke-test issue in:title" --json number,title
# expect: two open issues, "First smoke-test issue" and "Second smoke-test issue"
# note the number of "First smoke-test issue" -> <bug-a-number>
gh issue view <bug-a-number> --repo <owner>/<repo> --json comments -q '.comments[].body'
# expect: "Following up on the first one — resolved via issue_ref, not a number."
jailbee shell feat-issuesmoke
jailbee outbox sent --kind issue          # 3 records, one per action
exit
```

### 3. `edit`/`labels`/`state` affect an existing superproject issue

```bash
gh issue view <N> --repo <owner>/<repo> --json title,body,labels,state
# copy the exact title/labels/state into `expected` below
jailbee shell feat-issuesmoke
stage_issue triage <<'JSON'
{
  "version": 1,
  "actions": [
    {"type": "edit", "repo": ".", "issue": <N>,
     "title": "Dashboard CPU column shows 0% for frozen containers",
     "expected": {"title": "Dashboard CPU column is wrong for frozen containers"}},
    {"type": "labels", "repo": ".", "issue": <N>, "add": ["bug"], "remove": [],
     "expected": {"labels": []}},
    {"type": "state", "repo": ".", "issue": <N>, "state": "closed", "reason": "completed",
     "expected": {"state": "open"}}
  ]
}
JSON
exit

jailbee issue apply feat-issuesmoke 003-triage.json -y
gh issue view <N> --repo <owner>/<repo> --json title,labels,state
# expect: the new title, labels ["bug"], state CLOSED
```

### 4. `create`/`comment` affect a submodule issue repository

```bash
jailbee shell feat-issuesmoke
stage_issue submodule <<'JSON'
{
  "version": 1,
  "actions": [
    {"type": "create", "repo": "<submodule-path>", "ref": "sub-bug",
     "title": "Submodule smoke-test issue",
     "body": "Created from the superproject container.", "labels": []},
    {"type": "comment", "repo": "<submodule-path>", "issue_ref": "sub-bug",
     "body": "repo names the submodule's own GitHub repo, not the superproject."}
  ]
}
JSON
exit

jailbee issue apply feat-issuesmoke 004-submodule.json -y
# expect: "Repository: <submodule-path> (<sub-owner>/<sub-repo>)" in the plan —
#         never the superproject's own slug
gh issue list --repo <sub-owner>/<sub-repo> --search "Submodule smoke-test issue in:title" --json number
# note the number -> <sub-bug-number> (reused by scenario 6 below)
gh issue view <sub-bug-number> --repo <sub-owner>/<sub-repo> --json comments -q '.comments[].body'
# expect: one open issue, with the comment attached
gh issue list --repo <owner>/<repo> --search "Submodule smoke-test issue in:title"
# expect: empty — nothing landed in the superproject repo
```

### 5. Changing an `expected` title after the manifest was written causes zero writes

```bash
gh issue view <N> --repo <owner>/<repo> --json title
# note the CURRENT title -> <old-title>
jailbee shell feat-issuesmoke
stage_issue stale <<'JSON'
{
  "version": 1,
  "actions": [
    {"type": "edit", "repo": ".", "issue": <N>, "title": "A title nobody approved",
     "expected": {"title": "<old-title>"}}
  ]
}
JSON
exit

# Retitle the issue from OUTSIDE the manifest — what `expected.title` was
# copied from is now stale.
gh issue edit <N> --repo <owner>/<repo> --title "<old-title> (retitled by hand)"

jailbee issue apply feat-issuesmoke 005-stale.json
# expect: refused BEFORE any confirmation —
#   "005-stale.json action 0: expected.title differs from the current issue"
#   — exit 1, no confirmation prompt at all
gh issue view <N> --repo <owner>/<repo> --json title
# expect: "<old-title> (retitled by hand)" — the manifest's title was NEVER written
jailbee outbox ls feat-issuesmoke
# expect: 005-stale.json STATE=pending — nothing was journaled either
jailbee shell feat-issuesmoke && jailbee outbox drop issue/<stale-name> && exit
```

### 6. An injected failure stops later actions; retrying skips already-applied receipts

Force a real, definite GitHub-side rejection that no collaborator
permission can route around: **archive the submodule repository** from
scenario 4. An archived repository stays fully readable — so the preflight
read still passes — but rejects every write with a 403 regardless of who
is asking, unlike locking an issue (which only blocks *non-collaborators*
and would not fail for the repo's own owner or a collaborator token):

```bash
gh api -X PATCH repos/<sub-owner>/<sub-repo> -f archived=true

jailbee shell feat-issuesmoke
stage_issue stops <<'JSON'
{
  "version": 1,
  "actions": [
    {"type": "create", "repo": ".", "ref": "lands-fine", "title": "Lands before the failure",
     "body": "This one should succeed and be journaled applied.", "labels": []},
    {"type": "comment", "repo": "<submodule-path>", "issue": <sub-bug-number>,
     "body": "This comment should fail — the submodule repo is archived."},
    {"type": "comment", "repo": ".", "issue_ref": "lands-fine",
     "body": "This should never be attempted — the batch stopped one step earlier."}
  ]
}
JSON
exit

jailbee issue apply feat-issuesmoke 006-stops.json -y
# expect: "006-stops.json action 0: applied (...)" then
#         "006-stops.json action 1: failed — GitHub mutation was rejected" then
#         "006-stops.json action 2: pending"  — never attempted
# exit 1
gh issue list --repo <owner>/<repo> --search "Lands before the failure in:title"
# expect: the issue exists — action 0 really landed
gh issue view <sub-bug-number> --repo <sub-owner>/<sub-repo> --json comments -q '.comments | length'
# expect: 1 (just scenario 4's comment) — action 1's new comment never posted

# Un-archive, then retry the SAME manifest.
gh api -X PATCH repos/<sub-owner>/<sub-repo> -f archived=false
jailbee issue apply feat-issuesmoke 006-stops.json -y
# expect: "006-stops.json action 0: applied (...)" — SKIPPED, no new issue created
gh issue list --repo <owner>/<repo> --search "Lands before the failure in:title" --json number
# expect: still exactly ONE issue — the retry did not create a duplicate
# expect: action 1 now applied for real, action 2 applied too, manifest cleaned up
gh issue view <sub-bug-number> --repo <sub-owner>/<sub-repo> --json comments -q '.comments[].body'
# expect: two comments now — scenario 4's, and "This comment should fail —
#         the submodule repo is archived."
```

### 7. An `uncertain` result blocks the manifest until it is resolved

Force a transport-level failure — not an HTTP rejection — by cutting host
network reachability to `api.github.com` for the duration of one mutation
(a bogus `/etc/hosts` entry or a short-lived firewall rule, restored right
after the command returns):

```bash
jailbee shell feat-issuesmoke
stage_issue uncertain <<'JSON'
{
  "version": 1,
  "actions": [
    {"type": "create", "repo": ".", "ref": "uncertain-bug", "title": "Uncertain outcome smoke test",
     "body": "Whether this landed on GitHub is exactly what this test is checking.", "labels": []}
  ]
}
JSON
exit

# On the HOST: break api.github.com reachability, run, then restore it. A
# firewall DROP (hangs until gh's own timeout) and a bogus /etc/hosts entry
# (fails fast on connection refused) exercise the two different messages
# below, both safe, both `uncertain` — never `failed` or `applied`:
jailbee issue apply feat-issuesmoke 007-uncertain.json -y
# expect (with the block in place): the plan, then one of
#   "007-uncertain.json action 0: uncertain — GitHub mutation transport failed after dispatch"
#   "007-uncertain.json action 0: uncertain — GitHub mutation outcome is uncertain"
# restore connectivity
jailbee outbox ls feat-issuesmoke
# expect: 007-uncertain.json STATE=uncertain
jailbee issue apply feat-issuesmoke 007-uncertain.json -y
# expect: refused — "a previous run's outcome is uncertain ... must be
#         reconciled before this batch can proceed" — exit 1, no silent retry

# Check GitHub directly to see whether the create actually landed.
gh issue list --repo <owner>/<repo> --search "Uncertain outcome smoke test in:title" --json number,url

# 7a. It did NOT land — forget it and let the next apply create it for real.
jailbee outbox resolve feat-issuesmoke issue/007-uncertain.json 0 --retry -y
# expect: "007-uncertain.json action 0: retried"
jailbee outbox ls feat-issuesmoke   # STATE=pending again
jailbee issue apply feat-issuesmoke 007-uncertain.json -y   # now creates it
gh issue list --repo <owner>/<repo> --search "Uncertain outcome smoke test in:title"
# expect: exactly one issue

# 7b. To exercise the OTHER branch (it DID land despite the transport
#     error): repeat the block-then-apply steps above with a fresh manifest
#     (a new ref/title), confirm the issue exists on GitHub this time, then:
jailbee outbox resolve feat-issuesmoke issue/<manifest> 0 --applied --issue <the-number-that-appeared> \
  --url https://github.com/<owner>/<repo>/issues/<the-number-that-appeared> -y
# expect: "<manifest> action 0: marked applied" — no duplicate issue created,
#         and re-running `jailbee issue apply feat-issuesmoke <manifest>` finds
#         nothing left pending for that manifest.
```

### 8. A write-capable host login vs. the container's read-only PAT

```bash
# Host: your own, normally-scoped login.
gh auth status
jailbee issue apply feat-issuesmoke <manifest> --dry-run
# expect: "Host GitHub login: <your-login>" as the FIRST line of the plan —
#         this is the identity that actually performs every mutation.

# Container: confirm its gh cannot write even if asked to directly —
# github.enabled + a per-repo github.token must be configured (see
# git-bridge.md#github-cli-gh-inside-containers) with a read-only PAT.
incus exec <prefix>-feat-issuesmoke -- gh issue comment <N> --body "written directly, bypassing the outbox"
# expect: an authorization error from GitHub (HTTP 403) — the token has no
#         write scope, so this is refused at the API, not by jailbee
gh issue view <N> --repo <owner>/<repo> --json comments -q '.comments[].body'
# expect: the direct comment above is NOT present
```

### 9. Native sub-issue and blocked-by links (`sub_issue`, `dependency`)

The GitHub sub-issue and dependency APIs have never run against the real
service: the unit suite fakes them. This step checks the endpoints, the
database-id payloads, the receipts and the refusals. `<N>` is the issue from
step 0 (reopen it first if step 3 closed it); `<M>` is another open issue of
the same repository, for example `<bug-b-number>` from step 2.

```bash
jailbee shell feat-issuesmoke
jailbee issue create --title "Relation smoke parent" --body "Parent." --ref epic --batch rel
jailbee issue create --title "Relation smoke child" --body "Child." --ref task \
  --parent @epic --blocked-by <N> --batch rel
jailbee issue blocked-by <M> @task --batch rel
jailbee outbox submit rel --kind issue
jailbee outbox ls               # note the proposal name -> <rel>
exit

jailbee outbox apply feat-issuesmoke issue/<rel> -y
# expect: the plan shows two creates, then "sub_issue ref epic" with
#         "add sub-issue ref task", "dependency ref task" with
#         "add blocked by #<N>", and "dependency #<M>" with
#         "add blocked by ref task"; every action is applied, and each relation
#         receipt is the target issue's own /issues/<n> URL
gh api repos/<owner>/<repo>/issues/<epic-number>/sub_issues -q '.[].number'
# expect: <task-number>
gh api repos/<owner>/<repo>/issues/<task-number>/dependencies/blocked_by -q '.[].number'
# expect: <N>
gh api repos/<owner>/<repo>/issues/<M>/dependencies/blocked_by -q '.[].number'
# expect: <task-number>

# The same links again are refused before anything is sent:
jailbee shell feat-issuesmoke
jailbee issue sub-issue <epic-number> <task-number>
exit
jailbee outbox apply feat-issuesmoke issue/<that-name> -y
# expect: refused — "#<task-number> is already a sub-issue of #<epic-number>"

# A child that already has another parent is refused before anything is sent.
# The preflight reads the child's `parent_issue_url`; first confirm GitHub
# returns that field (if it prints null or nothing, the check is dead — report it):
gh api repos/<owner>/<repo>/issues/<task-number> -q '.parent_issue_url'
# expect: https://api.github.com/repos/<owner>/<repo>/issues/<epic-number>
jailbee shell feat-issuesmoke
jailbee outbox discard issue/<that-name>
jailbee issue sub-issue <N> <task-number>
exit
jailbee outbox apply feat-issuesmoke issue/<other-parent> -y
# expect: refused — "#<task-number> is already a sub-issue of #<epic-number>",
#         and no 422 from GitHub

# Removal, and a removal of a link that does not exist:
jailbee shell feat-issuesmoke
jailbee outbox discard issue/<other-parent>
jailbee issue sub-issue <epic-number> <task-number> --remove --batch unrel
jailbee issue blocked-by <task-number> <N> --remove --batch unrel
jailbee outbox submit unrel --kind issue
jailbee issue blocked-by <task-number> <M> --remove   # never linked that way round
exit
jailbee outbox apply feat-issuesmoke issue/<unrel> -y
# expect: both applied; the two gh api reads above for <epic-number> and
#         <task-number> now print nothing
jailbee outbox apply feat-issuesmoke issue/<never-linked> -y
# expect: refused — "#<task-number> is not blocked by #<M>"

# A pull request on either side is refused at preflight:
jailbee shell feat-issuesmoke
jailbee issue sub-issue <N> <some-open-PR-number>
exit
jailbee outbox apply feat-issuesmoke issue/<that-name> -y
# expect: refused — "#<pr> is a pull request, not an issue"
```

Also note in the result whether the publishing account needed more than the
usual Issues write permission, and what GitHub answers for a link whose issues
are in different repositories (the outbox stages same-repository links only).

```bash
jailbee destroy feat-issuesmoke --force
# Cleanup (does not touch GitHub — close the smoke issues by hand):
#   gh issue close <N> <bug-a-number> <bug-b-number> --repo <owner>/<repo>
#   gh issue close <sub-bug-number> --repo <sub-owner>/<sub-repo>
#   gh api -X PATCH repos/<sub-owner>/<sub-repo> -f archived=false   # in case step 6 was interrupted
```

## `pr: null` outbox description + post-update offer smoke test

> Host-only. Requires `gh auth login` on the host, push access to origin, and
> `claude.enabled: true` (to prove the manifest wins over the Claude run, the
> spinner for it must never appear). Replace `<owner>/<repo>`, `<N>` and
> `<id>` throughout. The description manifest is worked example 2 from the
> `jailbee-pr-review` skill's `references/manifest-schema.md`. Descriptions
> and replies are staged with the in-container `jailbee pr` commands into the
> host outbox store; the broker must be running.

```bash
# 1. A container with commits, and a description proposal staged before any
#    PR exists — `pr: null` — proposing a title, body AND head branch name.
git checkout main
jailbee new feat/descoutbox
jailbee shell feat-descoutbox
cd ~/SampleApp && echo "desc outbox" > desc.txt && git add . && git commit -m "wip"
jailbee pr description --repo <owner>/<repo> --branch feat/outbox-desc-smoke \
  --title "feat: outbox description smoke" \
  --body "## Summary

Smoke-tests a pr: null description proposal consumed by jailbee pr push."
# expect: "staged pr/<name> - publish on the host: ..."
exit

jailbee pr push feat-descoutbox
# expect: NO "Generating PR title/description with Claude in
#         'feat-descoutbox'…" spinner — the pending manifest wins over Claude
#         even with claude.enabled on. A branch-name confirmation appears for
#         "feat/outbox-desc-smoke" exactly as an AI proposal would; accept
#         it. Then: "description from <name> (staged in the container)" and "Draft PR #<N> created for
#         'feat/outbox-desc-smoke': https://github.com/...".
gh pr view <N> --json title,body,headRefName
# expect: title "feat: outbox description smoke", body containing "Smoke-tests
#         a pr: null description manifest", headRefName
#         "feat/outbox-desc-smoke"
jailbee shell feat-descoutbox
jailbee outbox ls feat-descoutbox    # expect: the description proposal is gone
jailbee outbox sent ls feat-descoutbox
# expect: one applied description record

# 2. Post-update offer with one reply pending. Post one real line comment on
#    the PR through the GitHub UI first (or `gh api ... -X POST`, from the
#    HOST, since the container's gh is read-only), and note its id.
gh api repos/<owner>/<repo>/pulls/<N>/comments
# copy the id of the comment to reply to → <id>

jailbee shell feat-descoutbox
jailbee pr reply <N> --to <id> --body "Fixed, thanks."
cd ~/SampleApp && echo more >> desc.txt && git add . && git commit -m "address feedback"
exit
jailbee pr push feat-descoutbox
# expect: the usual push/update line, then — because 002-reply.json still
#         holds an unapplied non-description action —
#         "Post 1 pending PR comment(s) now? [y/N]"
# Answer n:
# expect: "Nothing published. `jailbee review apply feat-descoutbox` posts
#         them later." — the reply is still pending, nothing lost.
jailbee outbox ls feat-descoutbox
# expect: one row, feat-descoutbox, MANIFEST 002-reply.json, ACTIONS
#         "reply:1", STATE ok

jailbee review apply feat-descoutbox 002-reply.json -y
gh api repos/<owner>/<repo>/pulls/<N>/comments/<id>/replies
# expect: a reply reading "Fixed, thanks." now on GitHub
jailbee outbox ls feat-descoutbox      # expect: the reply proposal is gone
jailbee outbox sent ls feat-descoutbox # expect: a second record, the reply

jailbee destroy feat-descoutbox --force

# Cleanup (closes nothing on GitHub — close/delete the smoke PR manually).
git push origin --delete feat/outbox-desc-smoke   # requires explicit user approval
```

## Adopted-PR description smoke test

> Host-only, and the one path unit tests cannot reach: a PR jailbee did not
> open. Requires `gh auth login` on the host and push access to origin.
> Replace `<owner>/<repo>` and `<N>` throughout.

```bash
# 1. A PR jailbee knows nothing about, opened from the HOST.
git checkout main
git checkout -b feat/adoptdesc
echo "adopted desc" > adopted.txt && git add . && git commit -m "feat: adopted desc"
git push -u origin feat/adoptdesc          # requires explicit user approval
gh pr create --fill --draft                # note the number → <N>
git checkout main

# 2. A container on that branch, with a description naming that PR.
jailbee new feat/adoptdesc
jailbee shell feat-adoptdesc
jailbee pr description <N> --title "feat: adopted description smoke" \
  --body "## Summary

Written in a container for a PR jailbee did not open."
cd ~/SampleApp && echo more >> adopted.txt && git add . && git commit -m "more"
exit

# 3. Bind the PR by number. The description is NOT applied silently.
jailbee pr push feat-adoptdesc --pr <N>
# expect: "PR #<N> by @<you> (OPEN); head 'feat/adoptdesc' → base 'main'.",
#         the bind confirmation, the push, then — because jailbee did not open
#         this PR —
#           "Replace PR #<N>'s description with the one <name>
#            proposes? [y/N]"
# Answer n:
# expect: "…description unchanged." and, after it,
#           "<name> still holds a description this run did not use.
#             `jailbee review apply feat-adoptdesc <name>` publishes it."
gh pr view <N> --json title      # expect: unchanged — declining consumed nothing

jailbee pr push feat-adoptdesc        # nothing new to push; answer y this time
gh pr view <N> --json title,body
# expect: "feat: adopted description smoke" and the manifest's body, and the
#         success line ends "(description from <name>)"

jailbee destroy feat-adoptdesc --force

# Cleanup (closes nothing on GitHub — close/delete the smoke PR manually).
git push origin --delete feat/adoptdesc    # requires explicit user approval
```

## Remote-git retry smoke test

Covers `retry.with_remote_retry` at all three call sites. Each needs a
*recoverable* remote failure, so the trick is to break the remote reachably and
then fix it while the prompt waits.

### `jailbee pr push` — a failed origin push

1. In a container with commits to publish, break the host's push credentials
   without breaking the container fetch. With an SSH origin, the simplest way is
   to point the agent at nothing:
   `SSH_AUTH_SOCK=/nonexistent jailbee pr push <name>`
2. Expect the container fetch to succeed and print its refs, then git's own
   authentication error, then:
   `Retry pushing '<branch>' to origin? [y/N]:`
3. **Do not answer yet.** Confirm the prompt appears *before* any `--force` /
   `--as` advice — that hint must only show after a decline.
4. Answer `n`. Expect the full `SyncError` with the hint, exit 1, and no
   `gh pr create`. Nothing should mention any specific authentication device.
5. Re-run and answer `y` at the prompt after restoring credentials in another
   shell (`ssh-add -l` should list a key). Expect the push to succeed on the
   second attempt and the PR to be created with the description generated
   *before* the first failure — no second Claude run, so the whole command
   should finish within seconds of the retry.
6. Verify the container fetch did **not** run twice: step 5's output should show
   the "Fetched N commits" summary once.

### `jailbee new --pr` — a failed PR-head fetch

1. `jailbee new --pr <N>` with the host offline (or `git remote set-url origin` to a
   bogus host, then restore it).
2. Expect `✗ Fetching PR #<N>'s head failed: ...` followed by
   `Retry fetching PR #<N>'s head? [y/N]:`
3. Restore the remote, answer `y`, and expect creation to continue normally.
4. Separately, create a local branch of the head's name that diverges from the
   PR head and re-run. Expect success: the fetch targets
   `refs/jailbee/pr/<N>/head`, so a diverging (or checked-out) branch of that name
   is irrelevant, and the container is built from the PR head regardless.

### `jailbee new` — a failed origin-mode autofetch

1. With `new.autofetch: true` (the default) and a branch that exists only on
   origin, run `jailbee new <branch>` while offline.
2. Expect `✗ Fetching origin/<branch> failed: ...` then
   `Retry fetching origin/<branch>? [y/N]:`
3. Answer `n`: expect the existing "autofetch of 'origin/<branch>' failed"
   error and **no container created** (`incus list` unchanged).
4. Re-run, restore the network, answer `y`: expect creation to proceed.

### Non-interactive paths must never prompt

1. `JAILBEE_NONINTERACTIVE=1 SSH_AUTH_SOCK=/nonexistent jailbee pr push <name>` — expect the
   old behaviour: failure, hint, exit 1, no prompt.
2. `jailbee new --background <branch>` with a broken origin — expect the job to fail
   and be recorded by `jailbee job ls`, not to hang waiting on stdin.

## `jailbee git` top-level alias smoke test

> Host-only. Every `jailbee git <sub>` command has a top-level alias
> (`jailbee fetch`/`checkout`/`pull`/`retarget`/`diff`/`push`) **except
> `jailbee git merge`**, which has none — deliberately: the bare `merge` verb
> used to name today's `jailbee git pull`, and a second command answering to
> it would resurrect that ambiguity.
> The aliases are **hidden** from `jailbee --help` — the top-level list stays
> short — but stay invocable, and the canonical forms are listed under
> `jailbee git --help`. The top-level `jailbee pr` group replaces the removed
> `jailbee git pr` alias. This also verifies
> `jailbee git create-pr` (removed pre-1.0 name) no longer exists.

```bash
# Aliases are HIDDEN from the top-level help (no "Alias for" rows).
uv run jailbee --help | grep -c "Alias for"          # -> 0

# Canonical subcommands are listed under the git group.
uv run jailbee git --help | grep -E "fetch|checkout|pull|retarget|diff|push|merge"

# `pr` is a top-level group; the git alias has been removed.
uv run jailbee --help | grep " pr "        # expect: listed as a normal top-level command
uv run jailbee git --help | grep " pr "    # expect: no match — removed alias
uv run jailbee git pr --help  # expect: unknown command (removed alias)

# Each hidden alias is still reachable; its --help points at the canonical form.
uv run jailbee checkout --help | grep "jailbee git checkout"   # "Alias for `jailbee git checkout`."
uv run jailbee fetch --help    | grep "jailbee git fetch"
uv run jailbee retarget --help | grep "jailbee git retarget"
uv run jailbee diff --help     | grep "jailbee git diff"
uv run jailbee merge --help    | grep "jailbee git merge"
# (The full docstring with Examples lives on the canonical form:)
uv run jailbee git pull --help | grep "Examples:"

# The `merge` alias never merges into a guess: off a TTY it names --into.
uv run jailbee merge feat-foo 2>&1 | grep -- "--into <target>"

# The old commands are gone.
uv run jailbee git create-pr 2>&1 | grep -i "no such command"

# Functional smoke: alias and canonical produce identical behaviour.
git checkout main
jailbee new feat/alias-smoke
jailbee shell feat-alias-smoke
cd ~/SampleApp && echo "alias" > a.txt && git add . && git commit -m "alias smoke" && exit

jailbee pull feat-alias-smoke --ff   # `jailbee pull` == `jailbee git pull`
jailbee diff feat-alias-smoke --stat # `jailbee diff` == `jailbee git diff`
jailbee destroy feat-alias-smoke --force
```

## `jailbee submodule` support smoke test

> Host-only. Requires the host repo to have at least one initialized
> submodule (`git submodule update --init --recursive` already run on host).

```bash
# 1. jailbee new brings submodules along (offline), each on the CONTAINER branch.
jailbee new feat/submod --no-autostart
jailbee shell feat-submod
cd ~/SampleApp
git submodule status --recursive   # all submodules present + checked out
git -C <submodule-path> branch --show-current   # -> feat/submod (the container branch)
# Diff a submodule against its default branch / base anchor:
git -C <submodule-path> diff <default>                 # e.g. master/main
git -C <submodule-path> diff refs/jailbee/base/<base>       # jailbee's fetch-proof anchor
exit

# 2. Bump a submodule pointer in the container, then pull.
jailbee shell feat-submod
cd ~/SampleApp/<submodule-path>
git fetch && git checkout <some-other-commit>
cd ~/SampleApp && git add <submodule-path> && git commit -m "bump submodule"
exit
git checkout main
jailbee pull feat-submod
git submodule status --recursive   # host submodule now at the new commit
# After jailbee checkout/pull on the host, submodules are on the superproject branch too:
git -C <submodule-path> branch --show-current   # -> <host branch>, not detached

# 3. Author a NEW submodule commit in the container, then pull (round-trip).
jailbee new feat/submod2 --no-autostart
jailbee shell feat-submod2
cd ~/SampleApp/<submodule-path>
echo x > new.txt && git add new.txt && git commit -m "new submodule commit"
cd ~/SampleApp && git add <submodule-path> && git commit -m "point at new submodule commit"
exit
git checkout main
jailbee pull feat-submod2          # transports the new submodule objects to host
git submodule update --init --recursive   # succeeds offline (objects present)

# 4. Reverse direction via push.
git checkout main
# (advance a submodule pointer on host, commit)
jailbee new feat/submod3
jailbee git push feat-submod3 --merge
jailbee shell feat-submod3
cd ~/SampleApp && git submodule status --recursive   # container updated
exit

# 5. Hard-fail path: host submodule not initialized.
git submodule deinit -f <submodule-path>
jailbee new feat/submodfail --no-autostart 2>&1 | grep "not initialized"
git submodule update --init <submodule-path>   # restore

# 6. Opt out.
printf 'new:\n  submodules: false\n' >> .jailbee/config.yaml
jailbee new feat/nosubmod --no-autostart
jailbee shell feat-nosubmod
ls ~/SampleApp/<submodule-path>   # empty (not initialized)
exit
jailbee destroy --all --force
# remove the new: block from .jailbee/config.yaml afterwards

# 7. Gitlink conflict auto-resolution: both sides move the same submodule.
git checkout main
jailbee new feat/submod-conflict
jailbee shell feat-submod-conflict
cd ~/SampleApp/<submodule-path>
echo container > c.txt && git add c.txt && git commit -m "container submodule commit"
cd ~/SampleApp && git add <submodule-path> && git commit -m "container: bump submodule"
exit
# advance the SAME submodule on the host to a different commit
cd <submodule-path> && echo host > h.txt && git add h.txt && git commit -m "host submodule commit"
cd .. && git add <submodule-path> && git commit -m "host: bump submodule"
jailbee pull feat-submod-conflict
# expect: submodule auto-merged, superproject merge committed automatically,
#         "auto-merged (1):  ✓ <submodule-path>" — no manual gitlink fix needed
git submodule status --recursive   # submodule on a real merge commit
git -C <submodule-path> branch --show-current   # -> main (the superproject branch), not detached

# If a submodule has a genuine CONTENT conflict (same file edited both sides),
# expect a non-zero exit, that submodule under "in merge state — resolve these"
# with git's CONFLICT lines, and the superproject left in merge state.
jailbee destroy feat-submod-conflict --force

# 7b. NESTED gitlink conflict (requires a submodule that has its own submodule).
# Both sides move the inner submodule, so BOTH gitlink levels conflict.
git checkout main
jailbee new feat/nested-conflict
jailbee shell feat-nested-conflict
cd ~/SampleApp/<submodule-path>/<inner-path>
echo ctr > c.txt && git add c.txt && git commit -m "container inner commit"
cd .. && git add <inner-path> && git commit -m "container: bump inner"
cd ~/SampleApp && git add <submodule-path> && git commit -m "container: bump submodule"
exit
cd <submodule-path>/<inner-path> && echo hst > h.txt && git add h.txt && git commit -m "host inner commit"
cd .. && git add <inner-path> && git commit -m "host: bump inner"
cd .. && git add <submodule-path> && git commit -m "host: bump submodule"
jailbee pull feat-nested-conflict
# expect BOTH levels resolved in one pass and the merge committed:
#   auto-merged (2):
#     ✓ <submodule-path>/<inner-path>
#     ✓ <submodule-path>
git -C <submodule-path> log -1 --format=%p          # two parents (a real merge)
git -C <submodule-path>/<inner-path> log -1 --format=%p   # two parents as well
jailbee destroy feat-nested-conflict --force

# 8. jailbee ls / jailbee diff reflect submodule changes.
jailbee new feat/submod-vis --no-autostart
jailbee shell feat-submod-vis
cd ~/SampleApp/<submodule-path>
printf 'a\nb\nc\n' >> some_tracked_file && git add . && git commit -m "sub edit"
cd ~/SampleApp && git add <submodule-path> && git commit -m "bump submodule"
exit
jailbee ls            # feat-submod-vis DIFF ± reflects the direct submodule gitlink change
jailbee diff feat-submod-vis   # shows the submodule's file hunk inline
# Working-tree (uncommitted) submodule changes show in the WT column too:
jailbee shell feat-submod-vis
cd ~/SampleApp/<submodule-path> && printf 'd\ne\n' >> some_tracked_file && exit
jailbee ls            # feat-submod-vis WT now reflects the +2 uncommitted submodule lines
jailbee destroy feat-submod-vis --force
```

## Per-submodule change reporting smoke test

> Host-only. Requires the host repo to have at least one initialized
> submodule. Tests the three new surfaces: `jailbee ls` sub-rows,
> `jailbee diff --stat` grouping, and the `jailbee pull` submodule report block.

```bash
# Setup: a container with one committed submodule bump (and one uncommitted).
git checkout main
jailbee new feat/submod-report --no-autostart
jailbee shell feat-submod-report
cd ~/SampleApp/<submodule-path>
echo x > x.txt && git add x.txt && git commit -m "sub-commit A"
echo y > y.txt && git add y.txt && git commit -m "sub-commit B"
cd ~/SampleApp && git add <submodule-path> && git commit -m "bump submodule (2 commits)"
# Also leave an uncommitted change in the submodule working tree:
cd ~/SampleApp/<submodule-path> && printf 'line1\nline2\n' >> x.txt
exit

# 1. jailbee ls sub-rows (default: shown when .gitmodules exists).
jailbee ls
# expect: feat-submod-report row followed by:
#   └ <submodule-path>   +N -N (ahead)   +2 -0 (wt)
# Clean submodules never appear as sub-rows.

# --no-submodules collapses to aggregate-only (no sub-rows).
jailbee ls --no-submodules
# expect: feat-submod-report row only, no └ sub-rows

# 2. jailbee diff --stat: grouped per superproject / submodule.
jailbee diff feat-submod-report --stat
# expect sections like:
#   === superproject ===
#   <superproject files>
#   === <submodule-path> ===
#   x.txt  | 2 ++
#   y.txt  | 1 +
#   2 files changed, 3 insertions(+)

# Plain jailbee diff (no --stat) is unchanged — still inlines via --submodule=diff.
jailbee diff feat-submod-report
# expect: inline submodule diff hunks (no === sections)

# 3. jailbee pull: Submodules report block at the END.

# Success path (pointer move).
git checkout main
jailbee pull feat-submod-report --into main --no-cleanup
# expect: git's own merge output, then at the end:
#   ── Submodules ──────────────────────────────────────────────
#   <submodule-path>   <old>..<new> (2 commits, +N -N)

# Conflict + auto-merge path.
jailbee new feat/submod-conflict2 --no-autostart
jailbee shell feat-submod-conflict2
cd ~/SampleApp/<submodule-path>
echo ctr > c.txt && git add c.txt && git commit -m "container sub-commit"
cd ~/SampleApp && git add <submodule-path> && git commit -m "container: bump submodule"
exit
# Advance the SAME submodule on the host to a different commit.
cd <submodule-path> && echo hst > h.txt && git add h.txt && git commit -m "host sub-commit"
cd .. && git add <submodule-path> && git commit -m "host: bump submodule"
git checkout main
jailbee pull feat-submod-conflict2 --into main --no-cleanup
# expect end of output:
#   ── Submodules ──────────────────────────────────────────────
#   auto-merged (1):
#     ✓ <submodule-path>

# Unresolvable content conflict path: if a submodule has the same file
# edited on both sides, jailbee pull exits non-zero and groups the outcome:
#   ── Submodules ──────────────────────────────────────────────
#   in merge state — resolve these (1):
#     ✗ <submodule-path>  file conflicts
#         CONFLICT (content): Merge conflict in <file>
#   superproject left in merge state
# A submodule left dirty instead lands under "skipped, not touched" — it was
# never touched, so it needs a stash/commit and a re-run, not a merge commit.

# Cleanup.
jailbee destroy feat-submod-report --force
jailbee destroy feat-submod-conflict2 --force
git reset --hard HEAD~1   # drop the local "host: bump submodule" commit
```

## `jailbee branch` smoke test

> Host-only. Puts the tree on a branch locally (no host<->container transport).

```bash
# Host repo: detach a submodule, then re-align it to the current branch.
git checkout -b feat/align-smoke
git -C <submodule-path> checkout --detach
git submodule status --recursive            # shows detached
jailbee branch
# expect: per-submodule "✓ feat/align-smoke" lines, then
#         "Submodules aligned to 'feat/align-smoke'."
git -C <submodule-path> branch --show-current   # -> feat/align-smoke

# BRANCH switches the superproject too: one command for the whole tree.
git branch feat/other
jailbee branch feat/other
git branch --show-current                       # -> feat/other  (superproject moved)
git -C <submodule-path> branch --show-current   # -> feat/other

# --submodules-only keeps the superproject put.
jailbee branch feat/align-smoke --submodules-only
git branch --show-current                       # -> feat/other  (unchanged)
git -C <submodule-path> branch --show-current   # -> feat/align-smoke

# A refused superproject checkout aligns nothing.
jailbee branch no/such/branch    # expect: exit 1, git's own error
git -C <submodule-path> branch --show-current   # -> feat/align-smoke (untouched)

# Container target (aligns the container's submodules to its branch).
jailbee new feat/submod-align
jailbee branch --container feat-submod-align
# expect: "✓ feat/submod-align" per submodule
# --submodules-only with a container is a usage error, not a silent no-op:
jailbee branch --container feat-submod-align --submodules-only   # expect: exit 2
jailbee destroy feat-submod-align --force

# Detached-HEAD host without BRANCH is refused.
git checkout --detach
jailbee branch 2>&1 | grep "detached HEAD"
git checkout main && git branch -D feat/align-smoke

# The old spelling was removed in 2.0 and says what replaces it:
jailbee submodule checkout feat-submod-align2 -b feat/align-smoke   # expect: exit 2
# expect: "`jb submodule checkout feat-submod-align2` was removed in 2.0; use `jb branch [BRANCH] --container feat-submod-align2`"
# (the old positional was a container; `-b` is gone)
```

## `jailbee submodule pr push` smoke test

> Host-only. Requires a superproject with a submodule that has a GitHub remote
> of its own, and `gh auth login` on the host for that remote. This is the one
> part of the feature no unit test can cover: the real push goes to a real
> GitHub submodule remote.

```bash
jailbee new feat-sub
jailbee shell feat-sub
# inside container, inside the submodule:
cd ~/SampleApp/libs/foo
echo "submodule pr smoke" > sub.txt && git add . && git commit -m "feat: submodule pr smoke"
exit

jailbee submodule pr push feat-sub
# expect: transport summary, git push output, then
#         "Draft PR #<N> created for 'libs/foo': https://github.com/..."
gh pr view <N> --repo <submodule-org>/<submodule-repo>   # base is the submodule's own default branch
git -C libs/foo log --oneline <base>..<head>             # only the submodule commits, nothing from the superproject
incus config get <prefix>-feat-sub user.jailbee.sub_pr    # → {"libs/foo": {"pr": <N>, ...}}

# Re-run: updates the same PR rather than opening a second one (the recorded
# head name is what protects this).
jailbee shell feat-sub
cd ~/SampleApp/libs/foo && echo more > more.txt && git add . && git commit -m "more" && exit
jailbee submodule pr push feat-sub
# expect: "PR #<N> updated — head moved..." — same PR number as above
gh pr list --repo <submodule-org>/<submodule-repo> --head <head>   # exactly one open PR

# pr open opens it in the browser without touching anything.
jailbee submodule pr open feat-sub

jailbee destroy feat-sub --force
```

Off a TTY, two submodules with commits ahead are worth checking too:
`jailbee submodule pr push feat-sub` with no `<path>` should list both candidates
and exit 2 asking you to name one; on a TTY it offers the submodule picker.

### Orchestration and reciprocal PR links

Host-only: use disposable GitHub repositories you own for both the
superproject and its submodule, with host `gh` credentials that can push and
edit PRs in both. These commands publish real commits and PRs; the host
operator runs them, not an agent inside the container. Substitute the repo
paths, container prefix, PR numbers and head/base branches below.

```bash
jb new feat-sub-family
jb shell feat-sub-family
# Inside the container: one submodule commit and its superproject gitlink bump.
cd ~/SampleApp/libs/foo
printf 'PR family smoke\n' > family.txt
git add family.txt
git commit -m "feat: PR family smoke"
cd ../..
git add libs/foo
git commit -m "feat: bump foo for PR family smoke"
exit

# Host, on a real terminal: keep libs/foo ticked in the all-ticked checklist.
jb pr push feat-sub-family
# Expect: the submodule PR is published before the superproject push;
# both draft PRs exist. Record their numbers and the submodule head SHA.
gh pr view <super-N> --repo <super-org>/<super-repo> --json body
gh pr view <sub-N> --repo <sub-org>/<sub-repo> --json body
# Superproject body: <!-- jailbee:submodule-prs --> block links to the sub PR.
# Submodule body: Part of ... links to the superproject PR.

# Decline description regeneration if offered; no source or outbox changes.
jb pr push feat-sub-family
# Expect: same PR numbers, no body edits. Check both GitHub timelines show
# no new description edit and compare the bodies to the first run.

jb pr push feat-sub-family < /dev/null | cat
# Expect: warning naming libs/foo, no submodule push (head SHA unchanged).
# The recorded submodule PR remains a candidate even without new commits.
```

Also check `--yes` selects all candidates without the checklist and
`--no-submodules` skips their publishing without the warning. `--no-ai`,
`--no-outbox` and `--ready`/`--draft` carry through to selected submodule PRs;
other `jb pr push` flags apply only to the superproject. In either dashboard,
a container with submodule changes offers **Create/update submodule PR…**
in its PR menu, entering the single-submodule flow.

For a failure check, temporarily deny host push permission to the disposable
submodule repo, add a new submodule commit and gitlink bump, and run `jb pr push`
with that candidate selected. Expect its failure summary, a continuing
superproject PR update and exit 1. Restore permission before retrying. A
partially failed submodule outbox publication also exits 1 but retains the
published PR identity; retry updates that PR, not a duplicate. Bind a foreign
PR without pushing with `jb submodule pr bind feat-sub-family libs/foo <N>`.
Separately run `jb pr push feat-sub-family` to refresh links, and verify the
foreign PR's body remains unchanged (do not pass explicit description editing
flags). Merge order remains advice: submodule first, superproject
second. Close the disposable PRs and remove their remote branches manually
when finished, then destroy the test container.

## Submodule created in a container: interactive pr + transport smoke test

> Host-only. Needs a real Incus daemon and a real terminal (not redirected).
> Covers two things no unit test can: what `jailbee submodule pr push` asks when
> only one container and one submodule exist, and what a submodule created
> inside a container looks like on the host once transported.

```bash
# Setup: add a brand-new submodule inside a container — the host has never
# cloned it.
jailbee new feat/new-submod
jailbee shell feat-new-submod
cd ~/SampleApp
git submodule add https://github.com/octocat/Hello-World libs/hello
git commit -m "add libs/hello submodule"
exit

# 1. `jailbee submodule pr push` is interactive on a TTY, even with one container
#    and one submodule — and declining transports nothing.
jailbee submodule pr push
# expect, in order:
#   - container picker offers 'feat-new-submod' (asked despite being the only
#     one)
#   - submodule picker offers 'libs/hello' (asked despite being the only
#     submodule with commits)
#   - a plan block (container/submodule/source/base/remote/action), then
#     "Continue? [Y/n]"
# answer n → expect: aborted, exit 1
# nothing printed: the host has never cloned it, and declining transported
# nothing.
ls libs/hello/.git 2>/dev/null

# 2. `jailbee git pull` is what actually transports it — check the layout
#    and the origin it lands with.
jailbee git pull feat-new-submod --into main
file libs/hello/.git   # -> ASCII text (a gitdir: pointer file, not a directory)
test -d .git/modules/libs/hello && echo absorbed
# -> the real GitHub URL, never an ext::incus exec … URL
git -C libs/hello remote get-url origin

jailbee destroy feat-new-submod --force
git reset --hard HEAD~1   # drop the local "add libs/hello submodule" commit
```

## Branch-only submodule smoke test

Needs a disposable checkout and a real container. The host's `main` starts
without submodules; `dev` adds `libs/hello`.

```bash
cd ~/SampleApp
git checkout main
git status --porcelain             # must be clean
jailbee new main --name branch-smoke

git checkout -b dev
git submodule add https://github.com/octocat/Hello-World libs/hello
git commit -m "add hello"
jailbee branch main                  # remove libs/hello, retaining its gitdir
jailbee git push branch-smoke --from dev --from-local --plain
# Push from host main while the container receives dev and its submodule objects.
jailbee exec branch-smoke -- git checkout dev
jailbee exec branch-smoke -- git -C libs/hello log -1  # transported commit is available
jailbee branch dev                  # restore the host's dev submodule checkout

# From the container's superproject root, add a sibling submodule, then commit.
jailbee exec branch-smoke -- git submodule add https://github.com/octocat/Spoon-Knife libs/spoon
jailbee exec branch-smoke -- git commit -m "add spoon"
jailbee branch main                  # prune libs/hello before testing pull
git status --porcelain               # clean; libs/hello is absent
test ! -e libs/hello
test -d .git/modules/libs/hello      # its gitdir remains available
jailbee git pull branch-smoke --into dev --no-cleanup  # host stays on main
test -d .git/modules/libs/spoon && echo "spoon gitdir present"
git status --porcelain               # clean; no new checkout on main
jailbee branch dev                  # libs/hello and libs/spoon appear at container commits

echo x > libs/hello/untracked
jailbee branch main                  # refused; still on dev, nothing changed
rm libs/hello/untracked
```

Expected: each successful operation leaves `git status --porcelain` empty;
the refused switch leaves the branch and files unchanged. The push selects
`dev` explicitly while the host is checked out on `main`, and the container's
checkout and `git log` confirm the selected branch and submodule commit arrived.
The pull checks that the previously unseen sibling submodule is stored in
`.git/modules` without a working-tree checkout on the host's current branch.
After switching back to `dev`, verify both gitlinks resolve to the commits
recorded by the container. The recipe deliberately creates `libs/spoon` beside
`libs/hello` from the superproject root; do not `cd libs` when adding it, or the
recorded path will differ.

## `jailbee new` clone source (`new.clone_from` / `new.autofetch`) smoke test

```bash
# Default: clone_from=origin, autofetch=true. New container is based on
# the *upstream* tip, not the host's possibly-stale local default branch.
git fetch origin            # ensure origin/main is up to date locally
git -C ~/SampleApp reset --hard HEAD~5   # simulate stale host main
jailbee new feat/freshmain --no-autostart
jailbee shell feat-freshmain
git -C ~/SampleApp log --oneline -1  # should match origin/main tip, not local HEAD~5
exit
jailbee destroy feat-freshmain --force

# Disable autofetch — clone uses whatever the host already has cached
# as origin/<default>. Useful offline or when ACLs block fetch.
cat >> .jailbee/config.yaml <<'YAML'
new:
  autofetch: false
YAML
jailbee new feat/noautofetch --no-autostart
jailbee destroy feat-noautofetch --force

# Switch to local mode — classic behaviour (host's local refs/heads).
sed -i 's/autofetch: false/clone_from: local/' .jailbee/config.yaml
jailbee new feat/localmode --no-autostart
jailbee destroy feat-localmode --force

# Restore defaults (delete the `new:` block from .jailbee/config.yaml)
```

## Branch-sourced autostart + privilege gate smoke test

> Host-only. The unit suite mocks every git read here, so this is the only
> place the real ref resolution, the baseline read and the background
> pre-flight run against an actual repo.

```bash
# 1. The ordinary case that must NOT ask anything: a checkout older than
#    origin/<default>. Commit a loose autostart step on the default branch,
#    push it, then rewind the checkout so it lags.
cat >> .jailbee/config.yaml <<'YAML'
autostart:
  on_start:
    - name: warmup
      run: echo warm
      network: loose
YAML
git commit -qam "add a loose warmup step" && git push
git reset --hard HEAD~1        # checkout now lags origin/<default>
jailbee new feat/lagging-checkout --background
# expect: it detaches immediately. The log (jailbee job log / the printed path)
# shows the `autostart config comes from …` diff — the container runs the
# branch's steps — and NO `widens privileges` block and no question, because
# the loose step is already in the reviewed baseline.
jailbee ls                         # JOB empties as it finishes; container comes up
jailbee destroy feat-lagging-checkout --force

# 2. A branch that widens beyond the baseline, from your own repo: warns,
#    proceeds, no question. (Push a branch whose step adds `network: loose`
#    where origin/<default> has none — e.g. revert step 1 on the default
#    branch first, keeping it on the feature branch.)
jailbee new feat/own-widening --background
# expect: `branch autostart widens privileges beyond refs/remotes/origin/<default>`
#         with `⚠ network access 'loose' in: …`, then it detaches — no prompt.
jailbee destroy feat-own-widening --force

# 3. A step attaching a host mount always asks — even from your own repo.
#    Commit `mounts: [<an optional_mounts key>]` on a branch and push it.
jailbee new feat/mount-widening --background
# expect: the ⚠ block with `attaches host mount(s): …` and the question
#         "Provision with the branch's widened privileges? [y/N]" IN THIS
#         TERMINAL, before anything detaches.
#   answer n → "✗ Aborted: … Nothing was created."; `jailbee ls` shows no row and
#              `jailbee job ls` no job. Nothing to clean up.
#   answer y → it detaches; the worker does not ask again.
jailbee new feat/mount-widening --background --yes   # accepts up front, no question
jailbee destroy feat-mount-widening --force

# 4. No terminal to ask on: the answer is not silently "no".
jailbee new feat/mount-widening2 --background < /dev/null
# expect: exit 2 with "…needs confirmation — and there is no terminal to ask
#         on. Re-run with --yes…". Nothing created.

# 5. A FORK PR is the one case where a loose step DOES ask.
jailbee new --pr <N> --background   # N from a fork, adding a loose autostart step
# expect: the question, in this terminal.
jailbee new --pr <M> --background   # M an INTERNAL PR with the same kind of step
# expect: no question — its head is a branch in your own origin, so it is
#         treated exactly like `jailbee new <that-branch>`.
# `--no-autostart` skips the read entirely (no diff, no question) — the
# least-risk way to build a review container from a fork.
```

## `jailbee destroy --all` and interactive picker smoke test

```bash
# Set up a couple of containers
jailbee new feat/destroysmoke-a --no-clone --no-autostart
jailbee new feat/destroysmoke-b --no-clone --no-autostart
jailbee new feat/destroysmoke-c --no-clone --no-autostart
jailbee ls

# 1. Interactive checkbox (no args) — tick a and c, leave b
jailbee destroy
# expect: questionary checkbox list with all three rows
# expect after confirming: "Destroyed: feat-destroysmoke-a", "Destroyed: feat-destroysmoke-c"
jailbee ls   # only feat-destroysmoke-b remains

# 2. --all with confirmation — answer "y"
jailbee destroy --all
# expect: "Destroy 1 container(s) (feat-destroysmoke-b)? [y/N]"
jailbee ls   # empty (or just the "(no containers found)" line)

# 3. --all on an empty repo
jailbee destroy --all
# expect: "No containers to destroy."

# 4. --all --force on a fresh batch — no prompt
jailbee new feat/destroysmoke-d --no-clone --no-autostart
jailbee new feat/destroysmoke-e --no-clone --no-autostart
jailbee destroy --all --force
jailbee ls   # empty

# 5. Mutex error
jailbee destroy feat-x --all
# expect: exit 2, "--all and a container name are mutually exclusive"

# 6. Non-TTY guard (run from a script or pipe)
echo "" | jailbee destroy
# expect: exit 2, "missing container; pass it explicitly or use --all, or run in a
#         terminal to choose. Candidates: ..."
```

## `jailbee ls` git-status columns + `jailbee git diff` smoke test

DIFF ± compares committed trees directly (`git diff <target> HEAD`) against the
host's live target branch. The target is the container's recorded base branch
(`user.jailbee.base_branch`): use host `refs/heads/<base>` when present, else
`refs/remotes/<configured-upstream>/<base>` as a last-fetched fallback. Local
always wins when both exist. Listing does not fetch, fast-forward, or update
container anchors. Mark tracking fallback on BASE; when tracking is ahead of
local, expect a grouped `local target behind fetched <upstream>/<base>` notice,
and when they diverge expect `diverged`. These describe local refs only, not the
remote server's live state. If neither ref resolves, or the chosen target
object cannot be read from a container, comparison-dependent values are `?`
(and `jailbee git diff` errors); there is no stale-anchor/default-branch
fallback. WT and live merge/rebase state remain independent.

**↑** is the number of commits unique to container HEAD, **↓** the commits
unique to the host target, calculated from `<target>...HEAD`. These graph counts
are independent of DIFF ±: equal trees can have nonzero counts. `jailbee git
diff` uses the same target for its direct default diff; `--incoming` gives the
contribution-only three-dot diff. `--stat` applies to either committed view,
`--wt` remains working-tree-only, and `--all` combines working-tree and default
committed changes. `LOCAL ±`/`L↑`, when requested, still compare with the host's
currently checked-out HEAD, not the base target.

The **MERGE** column shows the container's live merge/rebase state when one is
active, and otherwise a best-effort conflict prediction against the base. An
active state always outranks the prediction — see priority order below:
- `conflict!` — unresolved conflict in the container **right now** (unmerged
  paths), e.g. left mid-merge by `jailbee git push --current`
- `merging` / `rebasing` / `cherry-picking` / `reverting` — that operation is
  in progress, conflicts already resolved, the commit is pending
- `conflict` — *prediction only*: would conflict if merged into base; nothing
  is running
- blank / `ok` — *prediction only*: container branch merges cleanly into its
  base branch
- `?` — target ref/object unavailable for prediction, or the live state could
  not be probed
- `—` — container is stopped or in mount mode (no git access)

```bash
# 1. Verify columns appear and update as the container's git state changes.
jailbee new feat/lsstat --no-autostart
jailbee ls
# expect: feat-lsstat row shows BASE=main, WT=clean, DIFF ±=clean, ↑=0, ↓=0, MERGE=ok

jailbee shell feat-lsstat
cd ~/SampleApp
echo dirty > dirty.txt && git add dirty.txt
exit
jailbee ls
# expect: WT shows "+1 -0" (or similar), DIFF ± stays clean, ↑=0, ↓=0

jailbee shell feat-lsstat
cd ~/SampleApp
git commit -m "smoke commit"
exit
jailbee ls
# expect: WT=clean, DIFF ±="+1 -0", ↑=1, ↓=0, MERGE=ok

# 2. MERGE=conflict: create a divergence between the container and its base.
# Advance main on the host with a change that conflicts with the container.
echo "conflict-from-host" > dirty.txt
git add dirty.txt
git commit -m "host conflict"
jailbee ls
# expect: feat-lsstat MERGE=conflict (same file modified on both sides)

# 2b. MERGE=conflict! — a *live* conflict outranks the prediction above.
# Push that same conflicting commit into the container and leave it unresolved.
jailbee git push feat-lsstat --merge --from-local
# expect: conflict message, hint pointing to 'jailbee shell feat-lsstat'
jailbee ls
# expect: feat-lsstat MERGE=conflict! (unresolved conflict right now, not
# the merge-would-conflict prediction from step 2)

jailbee shell feat-lsstat
cd ~/SampleApp && git merge --abort && exit
jailbee ls
# expect: feat-lsstat MERGE=conflict again (prediction only; nothing in
# progress once the merge is aborted) — `merging`/`rebasing`/`cherry-picking`/
# `reverting` are the same "active" family for the matching git op, reachable
# the same way (`git merge --no-commit`, `git rebase`, `git cherry-pick -n`,
# `git revert -n`, left uncommitted inside the container).

# Undo the host commit to restore a clean baseline for remaining steps.
git revert HEAD --no-edit

# 3. jailbee git diff variants
jailbee git diff feat-lsstat                  # default: direct patch for the smoke commit (vs host target)
jailbee git diff feat-lsstat --incoming       # contribution-only (three-dot) patch
jailbee git diff feat-lsstat --stat           # shortstat summary only
jailbee git diff feat-lsstat --wt             # empty (nothing uncommitted)
jailbee git diff feat-lsstat --all            # full patch (committed only since WT clean)

# 4. Edge cases: stopped + mount-mode show "—" in all four git columns.
jailbee stop feat-lsstat
jailbee ls
# expect: feat-lsstat row WT/DIFF ±/↑/↓/MERGE all "—"

jailbee new mountsmoke --mount
jailbee ls
# expect: mountsmoke row WT/DIFF ±/↑/↓/MERGE all "—"; BASE=main
jailbee git diff mountsmoke 2>&1 | grep "mount mode"

# 5. Legacy containers (created before this feature)
# A container without the user.jailbee.base_branch label shows BASE="—".
# Verify by manually unsetting the label:
incus config unset feat-lsstat user.jailbee.base_branch
jailbee start feat-lsstat
jailbee ls
# expect: feat-lsstat row shows BASE="—", MERGE="?"

jailbee destroy feat-lsstat --force
jailbee destroy mountsmoke --force

# 6. Picker shows the same fields
jailbee new feat/pickersmoke --no-autostart
jailbee destroy
# expect: questionary checkbox row contains BASE=main, WT, DIFF ±, ↑, ↓, MERGE
# (Ctrl+C to cancel)
jailbee destroy feat-pickersmoke --force
```

The JSON status field is also versioned with these semantics: `git_status`
contains `target_diff`, `ahead_count`, `behind_count`, `base_source` (`local`,
`tracking`, or `unavailable`), `base_sha`, `tracking_relation`, and
`upstream_ref`. Per-submodule line fields are `target_ins`/`target_del`;
`ahead_ins`/`ahead_del` are retired. `ahead_diff` is removed from field
selection: explicitly requesting it errors with a migration hint, and a
configured `ls`/dashboard field emits a warning. Use `target_diff` or
`jailbee git diff --incoming` as appropriate. `local_diff`/`local_count` remain
the opt-in checked-out-HEAD comparison.

### Maintainer-only live-target smoke: Incus objects and combined → workers

This cannot be verified in the mocked test environment; run on a host with a
real Incus daemon and the representative combined/worker repositories. Do not
interpret a pass here as checking the remote server's live state.

1. Make sure the local host `main` ref points at a commit not yet present in
   one worker clone, while the shared object store makes it available; list
   containers and confirm both workers show the same local `base_sha`,
   `base_source=local`, and direct DIFF ±/↑/↓ values for `main`.
2. Advance `origin/main` without moving local `main` (fetch it, but do not pull).
   Confirm local remains the selected `base_sha` and a grouped
   `local target behind fetched origin/main` notice appears. Then create a
   local divergence and confirm the notice says `diverged`; listing must not
   fetch, move refs, or rewrite `refs/jailbee/base/*`.
3. Remove the local target branch in a disposable test repo and confirm the
   last-fetched tracking ref becomes the selected target and BASE is marked
   tracking. With neither target ref present, expect `?`; with a deliberately
   unreadable target commit object, expect comparison fields `?` and a clear
   `jailbee git diff` error rather than an anchor fallback.
4. Create identical committed trees in two worker containers with different
   histories. Merge the same `vaaka-combined` source into each using
   `jailbee git merge vaaka-combined --into <worker-a> --into <worker-b>`.
   Confirm their direct DIFF ± totals match the host target even if ↑/↓ differ.
   Then `jailbee git pull <worker-a> --into main` (or the project's normal
   combined-to-worker integration sequence) to move the host target, and
   confirm the next listing uses the new local `main` SHA for both workers
   without a merge-time anchor fan-out. Verify default diff, `--incoming`,
   `--stat`, and submodule endpoints against that same target.

## `jailbee dashboard` smoke test

> Host-only. Requires a terminal on stdin, stdout and stderr (alternate screen). Shows
> every jailbee-managed container across all registered repos plus the cwd
> repo, grouped by repo.

```bash
# From any repo (or none): launch the live view.
jailbee dashboard
# expect: alternate-screen TUI, one section per repo with its containers,
#         and a highlighted row. The normal table has no persistent key-hint
#         footer; keybindings are shown with h / ?.

# Create activity in another terminal and watch it appear within a few seconds:
jailbee new feat/dashsmoke --background
# expect: the feat-dashsmoke row appears with a JOB phase, then clears when ready.

# Navigate + act:
#  ↑/↓ (or j/k) to move the highlight (spans repos; repo headers are cursor
#       stops now, not skipped — see the folding recipe below)
#  Enter -> action menu (tmux, Launch →, Outbox, Git →, PR →, Lifecycle →,
#           Network → when Running; start/destroy when Stopped). It opens inline BELOW the table —
#           expect the container rows to stay on screen and keep refreshing
#           behind it. ↑/↓ move the menu cursor, Esc/q close it without acting.
#           Press `s` (Open shell is not in the menu) -> lands in the container; exit -> returns to the
#           dashboard, which refreshes.
#           On an orphan row, Enter opens the small orphan menu (tmux, shell,
#           stop/start, destroy); in a remote SSH session it opens nothing and
#           prints a yellow note in the panel footer instead of going silent.
#  t -> attaches tmux for the highlighted container without the menu; exit ->
#       back to the dashboard. s = shell, i = IDE, c = Chrome, p = open PR,
#       P = create/update the PR, u = update from base, d = show the diff.
#       On a row that does not offer the action (Stopped container, IDE/Chrome
#       disabled in that repo's config, no PR, orphan row) expect NO dispatch
#       and a yellow footer note naming the key and the reason.

# Workflow entries (the menu block above tmux/shell). Make a commit inside the
# container first, so there is something for git pull and git diff to show:
jailbee shell feat-dashsmoke -- bash -lc 'cd ~/*/ && echo x >> README.md && git commit -am wip'
#  d (or the "Show diff (git diff)" entry) -> the dashboard keeps drawing, no
#     screen pops up; the ⟳/⚠ badge appears at the top. Q (or a click on the
#     badge) opens the queue; Enter on the entry, then o, shows the diff in a
#     scrollable output screen WITH colour; Enter/Esc/q returns to the
#     dashboard with the table intact. A click outside the queue closes it.
#  u ("Update from base (git push)") -> in a repo with push.default_action:
#     ask, the merge/rebase question appears as a dashboard modal (the screen
#     is NOT handed over); Esc cancels exactly as Esc at the CLI picker. On
#     success expect a short "done" notice, on failure an "exited N" notice
#     and the badge's ⚠ count goes up; the output is in the queue entry.
#  "Send commits to host (git pull)" -> same notice / queue behaviour.
#  Destroy from the menu -> a "DESTRUCTIVE:" red-bordered confirmation modal
#     with "No" focused. Quit the dashboard (q) while it is open -> the
#     dashboard exits at once and no `jailbee destroy` process is left behind. On a container
#     with nothing ahead of its base, expect the entry to be ABSENT from the
#     menu.
#  "Job log" -> present only while a job row exists; on a live background job
#     it follows the worker log until the job ends (or Ctrl-C stops the
#     viewer); on a finished one it prints once.
#  A --mount container offers none of pr/git push/git pull/git diff (no clone
#     of its own): jailbee new feat/mnt --mount, then Enter on that row.
#  h (or ?) -> keybinding help below the table; h again or Esc closes it.
#              Pressing h with the action menu open swaps the menu for help.
#  r -> forces an immediate full refresh (incl. git status)
#  q -> quits (closes the action menu or help first, if open)
#  Ctrl-C -> quits from the plain view, menus and panels, restoring the
#            terminal; at an inline prompt or picker it cancels just that
#            question

# Folding a repo group:
#  Enter on a repo header -> opens a menu below the table with "New container…"
#     and "Fold". Select Fold -> the header collapses to "▸ <prefix> (N)" and
#     its container rows disappear; Enter again, then Unfold -> rows return.
#  Select New container… -> asks for branch/base, then runs `jailbee new` in
#     the selected repo. On an orphan header the menu offers only Fold/Unfold.
#  Enter on a container row -> opens that container's action menu; Space on a
#     repo header folds/unfolds it.
#  Fold a group, then jailbee new inside it in another terminal -> the new
#     container's row stays hidden until you unfold; the header's count goes
#     up regardless.
#  Fold every group -> confirm the panel title still reports the total
#     container count plus an "N folded" note, and the cursor still has
#     somewhere to land (the headers).

# The settings overlay (F2 or S):
jailbee dashboard
#  F2 -> opens a panel below the table: "Fields", "Repos" and "Visibility" tabs, ↑/↓ move,
#     Space toggles, Tab switches tabs, Esc closes. Changes apply and persist
#     immediately -- there is no OK/Cancel; watch the live table update
#     behind the panel as you toggle a column.
#  S -> opens the same overlay. Terminals disagree on what F2 sends (some
#     send nothing usable over SSH/tmux); if F2 does nothing on your setup,
#     S is the reliable fallback -- try both once so you know which works
#     for your terminal.
#  On the Fields tab, toggle a column off then back on -> the table's header
#     row and every container row gain/lose that column immediately.
#  Toggle "pr" on with no PR container present -> column does not appear in
#     the table; the overlay row for it carries a dim
#     "(shown only when it applies)" note explaining why, rather than
#     looking like a bug.
#  Try to turn off the last enabled column -> refused (the checkbox stays
#     checked); there is no such thing as a table with zero columns.
#  Switch to the Repos tab (Tab) -> toggle a repo's fold state from here too;
#     confirm it matches Fold/Unfold from the live-table header's menu.
#  A field vocabulary this long does not fit under a normal terminal height:
#     confirm the list scrolls with a scrollbar on the right and that moving
#     to the very last field scrolls it into view rather than losing it.
#  On the Fields tab, enabled fields come first in your order, then the
#     disabled ones alphabetically. Shift+↓ on an enabled field -> it moves one
#     place down and the table's column moves with it; Shift+↑ at the top of
#     the enabled list, or on `name`, does nothing (`name` is always first).
#     Enable a disabled field -> it is appended after the enabled ones.
#  Esc -> closes the overlay, back to the plain table.

# Sorting the rows (terminal dashboard):
#  Press > -> rows sort by the next shown column and its header gains ▲/▼;
#     < steps back, through a "default order" stop (newest first) with no
#     indicator. I -> the direction flips.
#  Click a header -> sorts by it, largest first for most numeric columns (`created`/AGE, cpu,
#     memory, git counts), ascending for text, `pr`, `ttl` and `loose_until`; `state`, `network`, `job` and `agent` sort by rank, not alphabetically; click it again -> flips. Rows with no value stay last either way.
#  Rows move inside their repo group only -- the groups keep their place.
#  Quit and reopen `jailbee dashboard` -> the column order and the sort are
#     both still there.

# Mouse (on by default; `M` toggles it for the session):
#  Click a container row -> it is selected. Double-click or right-click ->
#     its menu opens. Click ▾/▸ on a repo header -> the repo folds/unfolds.
#  Narrow the terminal until › appears; click it -> the columns step right.
#  Hover a table row or a menu entry -> only that row is underlined; the
#     cursor's grey band stays put; click a menu entry -> it runs.
#  Wheel over the table -> the view scrolls, the selection does not move;
#     the next j/k moves from the selection and brings it back into view.
#  Shift-drag -> the terminal selects text. m -> notice "mouse off — terminal
#     text selection active"; a plain drag now selects, clicks do nothing;
#     m again -> "mouse on".
#  Try at least two terminals (e.g. GNOME Terminal and kitty or WezTerm), and
#     once through `jailbee remote ssh` (`ssh -t … dashboard`).

# Typing ahead (keys faster than the screen redraws):
#  Paste or type these very fast, or send each as one write
#  (`tmux send-keys -l $'…'`):
#    Enter g        on a container row -> the menu opens at "Git →"
#    !ls Enter j    -> `jailbee ls` runs; after it, j moves the selection
#    n feat Enter Ctrl-U dev
#                   -> the base-branch question shows "dev" (branch "feat")
#    Enter h h h    -> help shows once, nothing crashes

# Refresh: base state (state/ip/op) updates every ~3s; git columns
# (WT/DIFF ±/↑/↓/MERGE) every ~10s. The pace is `dashboard.refresh` in the global config.

# Orphans: a jailbee-managed container whose repo isn't registered and isn't the
# cwd repo shows under its prefix as "(orphan — no config)". Enter opens a small
# menu: Attach tmux, Open shell, Stop (Start when stopped), Destroy. Each runs
# `jailbee orphan <verb> <name>` in the terminal; Destroy asks there. Make one by
# creating a container and then moving its repo away, then refresh. CLI:
# `jailbee orphan ls`, `jailbee orphan tmux`, `jailbee orphan destroy <full-name>`.
# Remote SSH sessions still show it view-only.

# Cleanup:
jailbee destroy feat-dashsmoke --force

# Non-TTY guard:
echo "" | jailbee dashboard
# expect: exit 1, "jailbee dashboard requires an interactive terminal."
jailbee dashboard 2>/dev/null
# expect: the same refusal — stderr must be a terminal too
```

### Column content: LOOSE, USED / MEM%, OUTBOX, recently idle AI

1. Have one loose container (`jb net loose <c>`), one with a staged outbox
   proposal (stage one with `jailbee issue create` in it),
   and one where a Claude session finished a turn a few minutes ago.
2. `jb dashboard`: the loose row shows a red `●` and its remaining time under
   LOOSE (`● ∞` after `jb net loose --no-revert`); strict rows are blank there.
   USED and MEM% show used memory and its share of `limits.memory`; a stopped
   container shows `—`. OUTBOX shows `✉N`; the PR cell has no `✉`.
   The recently idle agent's `○` is bright white; after 30 minutes it dims.
3. A dashboard database from before this change: the first launch prints one
   "Dashboard columns updated: …" notice; re-enable MEM in settings (`S`),
   quit, relaunch — MEM stays and no notice appears.
4. `jb ls` and `jb ls -o json` are unchanged (no USED/MEM%/OUTBOX columns).

## Host target status after pull smoke test

```bash
git checkout main
jailbee new feat/baseref
jailbee shell feat-baseref
cd ~/SampleApp && echo x > x.txt && git add . && git commit -m "baseref smoke" && exit
jailbee ls            # feat-baseref DIFF ± shows the commit (↑=1, ↓=0)

jailbee pull feat-baseref --into main --no-cleanup   # keep container; merges into base 'main'
jailbee ls            # feat-baseref now ↑=0, ↓=0, DIFF ±=clean (host main advanced)

# A later in-container fetch must NOT re-inflate the number.
jailbee shell feat-baseref
cd ~/SampleApp && git fetch origin && exit
jailbee ls            # still uses host refs/heads/main; container fetch changes no target

jailbee destroy feat-baseref --force
```

## Claude auto-update smoke test

> Requires `claude.enabled: true` (e.g. in `~/.config/jailbee/global.yaml`)
> and network access to `downloads.claude.ai`.

```bash
# Fresh shared store: first container full-installs Claude into
# <shared_dir>/claude-install (shared across all containers).
rm -rf <shared_dir>/claude-install/*    # simulate empty store (optional)
jailbee new feat/claude-a
jailbee shell feat-claude-a
claude --version        # latest release, not a golden-baked version
ls ~/.local/share/claude/versions
exit

# Second container reuses the shared store (no re-download) and, with
# auto_update on (default), advances to any newer release.
jailbee new feat/claude-b
jailbee shell feat-claude-b
readlink ~/.local/bin/claude   # points into the shared versions dir
exit

# auto_update=false leaves an existing install untouched but still
# installs when missing.
cat >> .jailbee/config.yaml <<'YAML'
claude:
  auto_update: false
YAML
jailbee new feat/claude-c     # links to existing shared version, no `claude update`

# The shared store is pruned by Claude's own updater, so a version another
# container is pinned to can disappear under it. /etc/profile.d/jailbee-claude.sh
# heals that at login — simulate it by pinning to a version that doesn't exist:
jailbee shell feat-claude-a
ln -sfn ~/.local/share/claude/versions/0.0.0 ~/.local/bin/claude
exit
jailbee shell feat-claude-a    # a fresh login shell repairs the launcher
readlink ~/.local/bin/claude   # newest version in the store again, not 0.0.0
claude --version
exit

jailbee destroy --all --force
# Remove the claude.auto_update block from .jailbee/config.yaml afterwards.
```

## Shared credential groups (`credentials`) smoke test

Several repos on one host can share one Claude Code login by pointing
`credentials` in `~/.config/jailbee/global.yaml` at the same group
name — see `.local/superpowers/specs/2026-08-27-claude-shared-credentials-design.md`
for the design. The mechanism rests entirely on **undocumented observations
of Claude Code 2.1.247**: that `CLAUDE_SECURESTORAGE_CONFIG_DIR` resolves the
credential directory independently of `CLAUDE_CONFIG_DIR`, and that the OAuth
refresh lock (`.oauth_refresh.lock`) is created inside that same directory.
Nothing here is read from public documentation, and none of it is guaranteed
to survive a future Claude Code release. The checks below are what stand in
for a contract until it breaks.

Needs a real Incus daemon and real Claude Code logins. Run the steps **in
this order** — the happy path looks identical whether or not step 1's repair
actually worked, so running it first would mask the one finding most likely to
regress silently.

Two repos, `SampleApp` and `SampleApp2` (any second checkout with its own
`container_prefix` will do), both with
`agents.claude.enabled: true`. Point both at the same group in
`~/.config/jailbee/global.yaml`:

```yaml
credentials:
  group: worktest
```

1. **`jailbee new` before `jailbee apply` does not log the container out.**
   This is Finding 2 of the 2026-08-27 review: the `jailbee new` repair for
   `CLAUDE_SECURESTORAGE_CONFIG_DIR` used to fire unconditionally once the key
   was absent, which — in a repo that had `credentials` added but never
   `apply`ed — wrote the env key to `<prefix>-base` while `<prefix>-binds`
   still had no `claude-creds` device, so Claude Code resolved an unmounted
   directory and reported "Not logged in" in every container of the repo. The
   fix makes the repair wait for the device.

   Starting from a repo that has **never** run `jailbee apply` since
   `credentials` was set (a fresh `jailbee init` followed by editing
   `global.yaml`, or reuse a repo that predates this feature and add the key
   now):

   ```bash
   cd SampleApp
   incus profile show SampleApp-binds | grep -c claude-creds
   # expect: 0 — apply has not run yet
   jailbee new feat/creds-before-apply
   jailbee shell feat-creds-before-apply
   # inside: claude -p "hi"
   ```

   Expected: whatever this container's login state was before (logged in, or
   asking for `/login`) — **not** a "Not logged in" for a container that was
   previously authenticated via `<shared_dir>/claude`. That mount is
   unaffected either way; only the new `.claude-creds` mount is missing.

   ```bash
   exit
   jailbee apply
   incus profile show SampleApp-binds | grep claude-creds
   # expect: the device, now present
   jailbee shell feat-creds-before-apply
   # inside: claude -p "hi"
   # expect: logged in as the group's account (or /login if the group has
   #         no credential yet — see step 3)
   exit
   ```

2. **Concurrent rotation from two different repos is mutually excluded.**
   The one check that could invalidate the whole design. The primary lock
   (`.oauth_refresh.lock`) lives inside the shared group directory and is
   taken by every container that mounts it; the *legacy* sibling lock
   (`${realpath(dir)}.lock`) is a sibling path outside the shared directory
   and is therefore per-container, not shared. Exclusion depends entirely on
   both sides taking the primary lock.

   ```bash
   jailbee shell <a SampleApp container>
   # inside: start a long-running agentic prompt, don't wait for it to finish
   # from another terminal, while it's still running:
   jailbee shell <a SampleApp2 container>
   # inside, concurrently: another long-running agentic prompt
   ```

   Watch `<xdg_data_home>/jailbee/claude-credentials/worktest/` on the host
   for `.oauth_refresh.lock` and `.credentials.json` while both are running
   (`watch -n1 'ls -la ...; stat .credentials.json'`). Expected: no corrupted
   `.credentials.json` (valid JSON throughout, no truncation), and neither
   container gets logged out. A torn write, or one side rotating the other's
   token out from under it, is a real finding — it means the primary-lock
   assumption is wrong and the design needs re-examining, not a workaround.

3. **The happy path, both directions.**

   Join with an existing login — the credential should *move*, not be
   copied, and the container should stay authenticated:

   ```bash
   # before joining: SampleApp2 has its own login, group dir is empty
   ls <shared_dir(SampleApp2)>/claude/.credentials.json    # exists
   ls <xdg_data_home>/jailbee/claude-credentials/worktest/ # empty or absent
   # add credentials to global.yaml for SampleApp2, then:
   jailbee apply
   ls <shared_dir(SampleApp2)>/claude/.credentials.json    # gone
   ls <xdg_data_home>/jailbee/claude-credentials/worktest/.credentials.json
   # expect: present — the file moved, not copied
   jailbee shell <a SampleApp2 container>
   # inside: claude -p "hi" — expect still logged in, no re-auth
   exit
   ```

   Leave, by removing the repo from `credentials` (or setting it to
   `null` under `repos:`) and re-running `jailbee apply`:

   ```bash
   jailbee apply
   incus profile show SampleApp2-binds | grep -c claude-creds
   # expect: 0 — device gone
   incus profile show SampleApp2-base | grep -c CLAUDE_SECURESTORAGE_CONFIG_DIR
   # expect: 0 — env key gone
   jailbee shell <a SampleApp2 container>
   # inside: claude -p "hi"
   # expect: "Not logged in" — there is nothing to fall back to (see spec §8);
   #         one /login here re-establishes this repo's own credential
   exit
   ```

4. **A group rename only takes effect on `jailbee apply`.** The
   container-side path (`~/.claude-creds`) is a constant; only the *source*
   of the mount changes when the group name changes, and only `jailbee apply`
   rewrites that source.

   ```bash
   # rename the group in global.yaml, e.g. worktest -> worktest2, but do NOT
   # run `jailbee apply` yet
   jailbee new feat/creds-after-rename
   incus profile show SampleApp-binds | grep claude-creds
   # expect: source still names the OLD group directory (.../worktest/)
   jailbee doctor
   # expect: reports the NEW group name (worktest2) as this repo's resolved
   #         group — doctor and the actual mount disagree until `apply` runs
   jailbee apply
   incus profile show SampleApp-binds | grep claude-creds
   # expect: source now names .../worktest2/
   jailbee destroy feat-creds-after-rename --force
   ```

5. **The container's dev user can read the host `0700` group directory.**
   Unlike every other shared-mount subdirectory, the group directory lives
   outside `shared_dir` and is created `0700` on the host (deliberately: it
   holds a live credential). This is reasoned from the existing `raw.idmap
   uid<->uid` mapping on `<prefix>-base` — the same mechanism every other
   host mount relies on — but has never been measured for a directory outside
   `shared_dir` specifically.

   ```bash
   ls -la <xdg_data_home>/jailbee/claude-credentials/worktest/
   # note the host owner/mode (0700, host user)
   jailbee shell <a SampleApp container>
   # inside:
   ls -la ~/.claude-creds/
   cat ~/.claude-creds/.credentials.json > /dev/null && echo "readable"
   # expect: readable and writable as the container's dev user, same as any
   #         other idmapped mount — no permission denied
   exit
   ```

6. **Two credentials: the prompt, all three answers.** The case every host
   that adopts a group after already logging in per-repo hits on the second
   `jailbee apply` — this used to be a hard refusal thrown from the middle of
   `run_apply`, leaving the profiles unwritten. Needs two *different* logins
   to be worth running: the point is watching which account each container
   reports afterwards, and two `/login`s to the same account are
   indistinguishable here.

   ```bash
   # SampleApp is grouped and applied (its login is now the group's).
   # Give SampleApp2 its own, different login, then point it at the group:
   ls <shared_dir(SampleApp2)>/claude/.credentials.json               # exists
   ls <xdg_data_home>/jailbee/claude-credentials/worktest/.credentials.json  # exists
   cd SampleApp2
   jailbee apply
   ```

   Expected: a warning naming both paths, a hint naming the local
   `credentials.group` setting (`jailbee config migrate` moves old
   per-repo entries there), then a three-row picker.

   * **cancel** (or Ctrl-C) → exit 1 with the original refusal text; both
     files still present and byte-identical. Verify with `md5sum` on both
     before and after — "changes nothing" is the claim most worth checking.
   * **the group's login** → `<shared_dir(SampleApp2)>/claude/.credentials.json`
     is gone, the group's file is unchanged (same `md5sum` as before), and a
     `jailbee shell` in a SampleApp2 container reports the *group's* account.
   * **this repo's login** → the group file now has SampleApp2's old
     `md5sum`, SampleApp2's copy is gone, and a container in **SampleApp**
     (the other member) reports SampleApp2's account after a restart. That
     re-points every member repo, which is the answer worth being sure about.

   Finally, the no-TTY path, which must refuse rather than block:

   ```bash
   # restore a credential on both sides first, then:
   jailbee apply < /dev/null
   # expect: exit 1 with the refusal, no prompt rendered, both files intact
   ```

Afterwards, clean up: `jailbee destroy` the containers created above, remove
`credentials` from `global.yaml` if it was added only for this test,
`jailbee apply` in each affected repo, and (if step 3's group directory was a
throwaway) delete `<xdg_data_home>/jailbee/claude-credentials/worktest*/` by
hand — jailbee never deletes a group directory automatically.

## Clearing a failed job from the dashboard

1. Make a background create fail (see the `feat-bgfail` recipe above).
2. `jailbee dashboard` → highlight the container → `Enter`.
   Expect **Clear failed job** as the *first* menu entry. Choose it.
   Expect the JOB column to go empty on the next refresh; the container
   stays running.
3. `jailbee job clear <name>` on a container whose worker is still alive must
   refuse with a "still running" message and leave the row in place.

## Verifying `list_containers` reads config from the list payload

`list_containers()` reads each container's `user.jailbee.*` keys from the
`incus list --format json` `config` block rather than per-key
`incus config get` calls. This assumes the running Incus daemon inlines the
instance-local `user.*` keys into the list payload (verified 2026-07-20).
Re-run the check after an Incus upgrade:

    bash .local/verify-list-config-keys.sh

PASS means the refactor is safe on that daemon. FAIL means some set key is
missing from the list JSON — restore `incus.config_get` for the affected
keys in `list_containers`.

## Auto-target confirmation smoke test

Exercises `confirm.auto_target` (default on): the plan-and-confirm block that
`push`/`pull`/`checkout` show when JailBee — not the user — picks the container.
Requires a real Incus daemon and exactly one running container for the repo.

```bash
# 1. Auto-selected push is confirmed, and the block names the real branches.
jailbee push
# expect: "Push  host ──▶ container", source = the container's base branch
#         (origin/<base>), target = the container's current branch, then [Y/n].

# 2. Declining aborts before anything reaches the container or a host branch.
jailbee exec <name> -- git rev-parse HEAD     # note the OID (runs in the container's clone)
jailbee push                                  # answer "n"
# expect: exit != 0, and the container HEAD is unchanged. Note: the host's
#         own origin/<source> remote-tracking ref may have moved regardless
#         of the answer — push runs its "git fetch origin <source>" before
#         the prompt so the block can show the real tip. That's the only
#         side effect of declining; no container state, no host branch, no
#         working tree changes.

# 3. The flag skips the prompt.
jailbee push --no-confirm
# expect: no block, no prompt, the push runs.

# 4. Pull and checkout behave the same, in the other direction.
jailbee pull        # expect "Pull  container ──▶ host" + [Y/n]
jailbee git checkout  # expect "Checkout  container ──▶ host" + [Y/n]

# 5. Two containers -> picker, no confirmation.
jailbee new feat-second
jailbee push
# expect: the multi-select picker, and no plan block afterwards.

# 6. Config opt-out.
#    Add to .jailbee/config.yaml:  confirm: { auto_target: false }
jailbee push
# expect: no block (back to the pre-feature behaviour). Remove the key after.

# 7. Push off a TTY never reaches the confirmation at all (unlike pull/checkout).
jailbee push < /dev/null
# expect: exit 2, "missing container; pass it explicitly, or run in a terminal
#         to choose. Candidates: ..." — no plan block, because off a TTY push
#         lists the candidates and stops instead of choosing one.
```

## LOCAL diff and the destroy guard

Both features depend on real object presence in the container's and host's
git object stores, so they need a real Incus daemon to exercise honestly.

`LOCAL ±`/`L↑` (`local_diff`/`local_count`) compare the container's HEAD to
the host's **currently checked-out branch** — not the live host target branch
used by **DIFF ±**/↑/↓. These local fields are off by
default; request them with `--fields` or an `ls: {fields: [...]}` config
block.

**A note on `?` before you try to force it:** a clone-mode container is
cloned with `git clone --shared` against the read-only `host-source` bind
mount, which stays attached for the container's whole life. Because of
that, the container can read *any* object the host repo currently holds —
including one the host committed after the container was created — the
moment it needs to, with no fetch involved. In practice this means the
everyday "host moved on since the container was cloned" case still resolves
to a real number, not `?`. The reliable way to force `?` is a container
with **no git repository to probe at all** (step 3 below) — there is
nothing for the probe to check object presence against, on either side.

```bash
# 1. Commit inside a container without pulling it to the host. With the
#    host on the same branch the container was cloned from, the probe
#    resolves the direction from inside the container in one round-trip.
git checkout main
jailbee new feat/localdiffsmoke
jailbee shell feat-localdiffsmoke
cd ~/SampleApp && echo x > x.txt && git add . && git commit -m "container-only commit" && exit

jailbee ls --fields name,local_diff,local_count
# expect: feat-localdiffsmoke row shows real numbers, e.g. LOCAL ±="+1 -0", L↑=1
# (the container already holds the host's current HEAD as an object from
# its own clone, so the container-side probe answers directly)

jailbee destroy feat-localdiffsmoke
# expect: a risk summary "feat-localdiffsmoke: 1 commits not on the host",
# "Destroying loses this." and then the one confirmation "Destroy container
# 'feat-localdiffsmoke'? [y/N]" — decline (n) to keep the container for step 2

# 2. Pull the work to the host (this fetches the container's branch into
#    refs/jailbee/feat-localdiffsmoke/feat/localdiffsmoke before merging, which is
#    what makes the commit "on the host" from here on) — the same destroy
#    then has nothing to warn about.
jailbee git pull feat-localdiffsmoke --no-cleanup
jailbee ls --fields name,local_diff,local_count
# expect: LOCAL ±=clean, L↑=0 (the container's HEAD is now an ancestor of
# the host's new merge commit, which the container can also read live)
jailbee destroy feat-localdiffsmoke
# expect: no risk summary, just "Destroy container 'feat-localdiffsmoke'?"
# [y/N] -> y, then "Destroyed: feat-localdiffsmoke" (the commit is reachable
# from the host now)

# 3. Force "?" deliberately, and exercise the guard's "could not inspect"
#    branch at the same time: a container with no git repo at all still
#    gets probed (it's running, not mount-mode), but the probe finds no
#    .git to check — every field, including LOCAL, comes back "?".
jailbee new noclonesmoke --no-clone --no-autostart
jailbee ls --fields name,wt,target_diff,local_diff,local_count
# expect: noclonesmoke row shows "?" in every git column shown, LOCAL ± and
# L↑ included — nothing was measured, and that is rendered as unknown, not
# "clean"

jailbee destroy noclonesmoke
# expect, in order: "noclonesmoke: could not inspect the container",
# "Destroying loses this." and then the one confirmation "Destroy container
# 'noclonesmoke'? [y/N]" — the guard treats
# an all-unmeasured probe on a running container as a real risk it cannot
# rule out, the same as a genuine probe failure would read; decline, then:
jailbee destroy noclonesmoke --force

# 4. --force skips the prompt and the probe entirely.
jailbee new feat/forcesmoke2 --no-clone --no-autostart
jailbee destroy feat-forcesmoke2 --force
# expect: no confirmation, no risk summary, immediate "Destroyed: ..."

# 5. A container that was never probed at all — the normal state for a
#    STOPPED container — gets a note but no risk summary: there is nothing
#    measured to call a risk, and the guard never invents one.
jailbee new feat/stopsmoke --no-autostart
jailbee stop feat-stopsmoke
jailbee destroy feat-stopsmoke
# expect: "git status unknown for: feat-stopsmoke", then "Destroy container
# 'feat-stopsmoke'? [y/N]" -> y and "Destroyed: ..." — one prompt only

# 6. jailbee git pull's post-merge cleanup runs the identical guard — it only
#    fetches the container's committed history, so it never sees
#    uncommitted work on its own; the guard is what catches that here.
jailbee new feat/pullguard
jailbee shell feat-pullguard
cd ~/SampleApp && echo z > z.txt && git add . && git commit -m "pull-guard commit" && exit
jailbee shell feat-pullguard
cd ~/SampleApp && echo "not committed" >> z.txt && exit   # leave uncommitted work
git checkout main
jailbee git pull feat-pullguard
# expect (after the merge output): a risk summary "feat-pullguard: working
# tree +1 -0" (exact numbers may vary), "Destroying loses this." and then the
# one prompt "Destroy container 'feat-pullguard'? [y/N]" — decline it to keep
# the container; verify it is still present:
jailbee ls | grep feat-pullguard

# `destroy_container: always` is this call's own --force equivalent and
# skips the guard outright (uncommitted work would be silently discarded):
cat >> .jailbee/config.yaml <<'YAML'
pull:
  destroy_container: always
YAML
jailbee git pull feat-pullguard
# expect: no prompt at all; the container is destroyed regardless of the
# uncommitted change from above
# remove the pull: block from .jailbee/config.yaml afterwards
```

## Registry mirror recovery smoke test

Simulate a provisioning run that died after `apt-get install` but before the
Quadlet unit landed, then confirm `jailbee registry up` repairs it in place.

```bash
jailbee registry up                    # start from a healthy mirror
# if no mirror exists yet on this host, this first call takes the full
# create-and-provision path (multi-minute: apt-get install podman etc.) —
# run it once and confirm it succeeds before continuing below
# run inside the mirror:
incus exec jailbee-registry-mirror -- rm /etc/containers/systemd/jailbee-registry-proxy.container
incus exec jailbee-registry-mirror -- systemctl stop jailbee-registry-proxy.service
jailbee registry status
# expect: degraded

jailbee registry up
# expect: reinstall starts immediately (no 60s wait)
# expect: "Registry mirror running on jailbee-registry-mirror.incus:3128"
jailbee registry status
# expect: running
```

Confirm the per-repo upstream list survived the repair — this is what the
`test -f` guard in install.sh protects:

```bash
incus exec jailbee-registry-mirror -- cat /etc/jailbee-registry-proxy.env
# expect: REGISTRIES= still lists the repo's extra_registries, not an empty value
```

Then the escape hatch, which must preserve the CA (user containers trust it):

```bash
sha256sum ~/.local/share/jailbee/registry/ca/ca.crt
jailbee registry up --recreate
# expect: "Recreating jailbee-registry-mirror from scratch; ..." then a full provision
sha256sum ~/.local/share/jailbee/registry/ca/ca.crt
# expect: identical hash
jailbee registry status
# expect: running
```

## Registry mirror proxy tuning

`sync_mirror_env` writes `DISABLE_IPV6` and the two connect timeouts into the
proxy's env file. The unit suite proves what lands in the file; whether
rpardini acts on it is only visible on a real mirror. The load-bearing
assumption is that Quadlet runs the proxy with `--rm`, so a service restart
gives a fresh container whose entrypoint regenerates `resolvers.conf` — an
existing one is otherwise kept as-is.

On a mirror provisioned before 1.3.1:

```bash
incus exec jailbee-registry-mirror -- cat /etc/jailbee-registry-proxy.env
# expect: REGISTRIES= only
jb apply                               # from any repo with the mirror enabled
incus exec jailbee-registry-mirror -- cat /etc/jailbee-registry-proxy.env
# expect: DISABLE_IPV6=true, PROXY_CONNECT_CONNECT_TIMEOUT=5s,
#         PROXY_CONNECT_TIMEOUT=5s, and REGISTRIES= unchanged

incus exec jailbee-registry-mirror -- systemctl cat jailbee-registry-proxy.service | grep ExecStart
# expect: `podman run` carrying --rm (Quadlet's default)
incus exec jailbee-registry-mirror -- podman exec systemd-jailbee-registry-proxy \
  cat /etc/nginx/resolvers.conf /etc/nginx/nginx.timeouts.config.conf
# expect: `resolver … ipv6=off;`, `proxy_connect_timeout 5s;`,
#         `proxy_connect_connect_timeout 5s;`
```

The sync must not restart the proxy when nothing changed — a restart drops
every pull in flight:

```bash
incus exec jailbee-registry-mirror -- systemctl show -p ActiveEnterTimestamp jailbee-registry-proxy.service
jb apply
incus exec jailbee-registry-mirror -- systemctl show -p ActiveEnterTimestamp jailbee-registry-proxy.service
# expect: identical timestamps
```

Finally, on a host without IPv6 egress, pull an uncached image through any
container and read the mirror's access log: `upstream_response_time` should no
longer open with a run of `0.000` entries against `[2600:…]` addresses.

## Registry mirror lockdown

The mirror must serve its registries and nothing else: no CONNECT tunnel to
another host, no fetching an arbitrary `Host` through the MITM layer, no
method but GET/HEAD. The unit suite pins the config text and the self-test's
logic; only a real mirror shows nginx enforcing them.

On a mirror provisioned before the lockdown (or with stock rpardini config):

```bash
jailbee doctor
# expect: "registry lockdown" red, naming connect, host-header and method
jb apply                               # or `jailbee new` / `jailbee registry up`
incus exec jailbee-registry-mirror -- cat /etc/jailbee-registry-proxy/nginx.conf | head -1
# expect: # derived from rpardini/docker-registry-proxy:0.7.0
jailbee doctor
# expect: "registry lockdown" green — no tunnels, allowlisted hosts only, GET/HEAD only
# (right after the restart the probe may say "not probed — Connection refused"
#  for a few seconds while rpardini's entrypoint regenerates its certificate)
```

From a strict container that uses the mirror (`M` is the mirror's proxy URL):

```bash
M=http://jailbee-registry-mirror.incus:3128
for img in alpine:3.20 ghcr.io/linuxcontainers/alpine:latest gcr.io/distroless/static:latest \
           quay.io/prometheus/busybox:latest registry.k8s.io/pause:3.10; do
  docker pull -q "$img"; done
# expect: all five pull (gcr.io needs rpardini >= 0.7.0: its blob redirects are relative)
curl -sv -x $M https://example.com 2>&1 | grep -i "tunnel failed"
# expect: CONNECT tunnel failed, response 403
curl -sk -x $M https://registry-1.docker.io/ -H 'Host: example.com' -i | head -1
# expect: HTTP/1.1 403 Forbidden (body: jailbee-refused: host not allowed)
curl -sk -x $M -X PATCH https://registry-1.docker.io/v2/ -i | head -1
# expect: HTTP/1.1 405 Not Allowed (body: jailbee-refused: method not allowed)
docker pull public.ecr.aws/docker/library/alpine:3.20
# expect: ... failed to do request: Head "https://public.ecr.aws/v2/...": Forbidden
# then add public.ecr.aws to docker_registry_mirror.extra_registries, `jb apply`,
# and the same pull succeeds
```

## Registry cache verification

Reproduces the corrupt-blob failure and its repair. Needs a running mirror
with at least one cached image; `docker pull` runs in any JailBee container
using the mirror.

```bash
# inside the mirror: flip one byte in the middle of a cached blob
incus exec jailbee-registry-mirror -- sh -c '
  f=$(grep -rl "blobs/sha256:" /docker_mirror_cache | head -1)
  printf "\377" | dd of="$f" bs=1 seek=$(( $(stat -c%s "$f") / 2 )) conv=notrunc
  echo "$f"'
# note which image that blob belongs to (`head -c 2000 <file> | strings | grep KEY`)
docker pull <that image>        # in a container, after `docker image rm` of it
# expect: failed commit on ref … unexpected commit digest
```

```bash
jb doctor
# expect: "registry cache" spins with entries/GB and elapsed time, every other
#         row already filled in; then ✗ FAIL "1 corrupt entry (<repo> sha256:…)"
jb doctor                        # press Ctrl+C while the cache row spins
# expect: the full table stays, "registry cache" reads "– SKIPPED interrupted
#         after N/M entries — run 'jailbee registry verify'", exit code 0
incus exec jailbee-registry-mirror -- pgrep -f registry_cache_scan || echo gone
# expect: gone
jb registry verify
# expect: the entry listed by image and digest, then "Remove 1 corrupt entry? [y/n]"
# answer y → "Removed 1 entry"
docker pull <that image>
# expect: succeeds (the layer is fetched from upstream again)
jb registry verify
# expect: "… cache entries verified (…), none corrupt."
```

Host-only facts this recipe establishes: `python3` exists in the mirror
container; a full sweep of a large cache takes minutes, not hours (the bug
report measured under two for 18 GB); the parse matches real nginx entries
(a clean cache reports `none corrupt` and a skipped count in the hundreds, not
thousands of errors).

## Nested Incus probe rig (verifying device behaviour from inside a container)

Every recipe above needs the host's daemon. This one does not: it brings up a
second Incus daemon *inside* a JailBee container, so questions of the form
"does Incus really accept these device properties, and what does it say when
it doesn't?" can be answered without leaving the container. The unit suite is
fully mocked by design, so this rig is the only place those answers come from.

It works because JailBee's base profile already sets `security.nesting: true`
(`profiles.base_profile_yaml`). `.jailbee/install.d/75-incus.sh` bakes the
daemon into this repo's golden image with its units disabled, a `default` dir
pool already created, root's subuid range capped so instances start without
per-instance tuning, and the `dev` user in `incus-admin` so `incus` — and
therefore `jailbee` — works without `sudo`. Two commands from a fresh
container:

```bash
sudo systemctl start incus.service
incus launch images:alpine/edge probe1
incus list
# expect: RUNNING, no IPv4/IPv6 beyond loopback (nothing here creates a NIC)
```

Starting the unit needs root; everything after it does not. If `incus` reports
"You don't have the needed permissions to talk to the incus daemon", the shell
predates the `incus-admin` grant — group membership is per-session, so reopen
`jailbee shell`.

A `cgroup2_devices ... Failed to load bpf program` line in the instance log is
expected under nesting and harmless.

With that up, a proxy device round-trip takes two commands. The "host" side is
the JailBee container itself:

```bash
# host side: something to reach
python3 -m http.server 5037 --bind 127.0.0.1 &

# instance listens, traffic lands on the host's service (the adb-style case)
incus config device add probe1 probe-fwd proxy \
    listen=tcp:127.0.0.1:5037 connect=tcp:127.0.0.1:5037 bind=instance
incus exec probe1 -- wget -qO- http://127.0.0.1:5037/
# expect: the host service's response

# the other direction: host listens, traffic lands on the instance's service
incus exec probe1 -- sh -c \
    'nohup sh -c "while true; do printf \"HTTP/1.0 200 OK\r\n\r\nOK\n\" | nc -l -p 8080 -s 127.0.0.1; done" >/dev/null 2>&1 &'
incus config device add probe1 probe-pub proxy \
    listen=tcp:127.0.0.1:18080 connect=tcp:127.0.0.1:8080 bind=host
curl -s http://127.0.0.1:18080/
# expect: OK
```

### Findings (Incus 6.0.5, 2026-08-18)

Kept here because they are what the mocked tests are written against.

- `bind=instance` is Incus's name; `bind=container` and `bind=guest` are both
  accepted as LXD aliases and work — the device was accepted and the
  instance's listener reached the host service exactly as with `instance` —
  but the daemon stores whichever string it was given, so reads must treat
  all three as the same thing.
- `incus list --format json` returns each instance's `devices` and
  `expanded_devices` maps, so reading forwards back needs no new wrapper
  method — `Incus.list_containers()` already carries them.
- Adding a device to a **stopped** instance succeeds and starts working on the
  next boot; devices survive restarts.
- `nat=true` is unusable for this purpose: instance-bound proxies are refused
  outright (`Only host-bound proxies can use NAT`) and host-bound ones require
  the connect address to be one of the instance's static IPs.
- A forward whose target has nothing listening is added without complaint —
  connections are refused at connect time, not at add time. So no pre-flight
  check on the target service is needed, or possible.
- Conflicts and typos, verbatim:
  - duplicate device name → `The device already exists`
  - **a port already taken on the side that must listen** → one of two strings,
    for the one same cause. Usually `Failed to listen on 127.0.0.1:5037:
    listen tcp 127.0.0.1:5037: bind: address already in use`; sometimes
    `Failed to receive fd from listener process: Failed to receive file
    descriptor via abstract unix socket`, when the forkproxy handshake is what
    notices first. Both were produced against one occupied port in a single
    session (2026-08-19), the first reproducibly, so **handling only one of
    them is a bug** — see `ports._LISTEN_FAILURE_MARKERS`.

    Neither string says *whose* port it is, and the address is no help:
    `Failed to listen on 127.0.0.1:5037` names the **listen** side, which for
    `bind=instance` is inside the instance. Only the forward's direction
    disambiguates, which is why `ports._translate` takes a `direction`. Reading
    that address as the host's is what made `to-container` answer a
    container-side collision with "Host port 5037 is already in use — pick
    another with `--host-port N`": advice that cannot help, since a
    `to-container` forward's host end is a *connect* target where a listener is
    exactly what is wanted.
  - missing protocol prefix → `Unknown protocol type "127.0.0.1"`
  - `udp:` listen with a `tcp:` connect → `Proxying from udp to non-udp
    protocol is not supported`
- An out-of-range port (`70000`) passes validation and fails only at device
  start, so range checking belongs on JailBee's side.
- IPv6 endpoints are stored byte-identically, brackets included. Adding a device
  with `listen='tcp:[::1]:5099' connect='tcp:127.0.0.1:5037' bind=instance` and
  reading back with `incus config device get` returned both values unchanged —
  no normalisation of the bracket form. This matters because `ports._props_differ`
  compares the rendered strings verbatim to detect drift; had Incus normalised,
  every `jailbee apply` would see permanent drift and replace the device on every
  run. The forward itself worked: `wget -qO- http://[::1]:5099/` from inside the
  instance reached the host-side service.

### What is not verified yet

Running JailBee itself inside a container was open until 2026-08-25, when the
[`.claude.json` relocation
findings](#findings-nested-rig-2026-08-25) answered half of it:
**`jailbee init` does work at nesting depth two.** It creates the shared-dir
tree, runs the shared-state migrations, and writes both the `<prefix>-base` and
`<prefix>-binds` profiles into the nested daemon — then stops at
`incus network get incusbr0` failing, because nothing created a bridge. A
subsequent `jailbee apply` fails at the missing `<prefix>-net-strict` profile.
Create the bridge first (`incus network create incusbr0`) and `jailbee init`
goes all the way: ACL, `jailbee-loose`, and both net profiles. `jailbee base
build` publishes a golden image at this depth too, and `jailbee new` produces a
working container — given the two prerequisites in [Prerequisites for a nested
`jailbee new`](#prerequisites-for-a-nested-jailbee-new). What still does not
work here is `jailbee apply`, which regenerates `<prefix>-base` with the
`dri-*` render-node devices that nesting rejects.

The `jailbee port` recipe below needs none of it — proxy devices are
per-instance and want no profile, bridge or ACL — but anything that reconciles
the *whole repo* does: against a daemon that was never `jailbee init`ed,
`jailbee doctor` fails every profile/ACL/network/shared-dir check with "run
`jailbee init`" (the checks above it — `incus binary`, `container_user`,
`upstream remote` — pass, so a red `doctor` here says nothing about the
install), and `jailbee apply` exits at `jailbee-registry-mirror container not
found` long before its port-forward loop. Verified 2026-08-19.

What is known about the rest:

- A nested bridge comes up: `incus network create incusbr0` succeeds, dnsmasq
  serves the range, nft masquerade rules are installed, and an instance on it
  reaches the bridge gateway.
- A DHCP lease did **not** arrive in a hotplugged instance (`udhcpc` hung);
  static addressing on the same bridge worked, so this is a client/hotplug
  detail rather than a broken bridge.
- Egress *out* of the nested bridge was never actually tested: the container
  it was tried in was in `strict` mode with an empty allowlist at the time, so
  it had no egress of its own to forward. Re-test from a `loose` container
  before drawing any conclusion.
- Untouched beyond that: whether network ACLs enforce correctly two levels
  deep, and whether `jailbee base build` can publish an image from inside a
  container (that needs a full apt provision at nesting depth two).

Tear the rig down when done; the pool is a plain directory under
`/var/lib/incus`:

```bash
incus delete probe1 --force
sudo systemctl stop incus.service
```

## `jailbee port` against the nested rig (exercising the real commands)

The rig above talks to the nested daemon with raw `incus config device add`.
This recipe exercises **`jailbee port`** itself against the same daemon:
`Incus()` shells out to the `incus` CLI, and inside this container that CLI
resolves to the nested daemon, so `jailbee port to-container`/`ls`/`rm` are
exactly as real here as they are on the host.

Bring the nested daemon up as above (only `sudo systemctl start
incus.service` needs root — once that grant is in place, `incus` and
`jailbee` both reach the nested daemon as the `dev` user; if a shell
predates the grant, reopen `jailbee shell` rather than reaching for `sudo`
on the commands below). Launch the instance named to this repo's
`container_prefix` convention (`<container_prefix>-<name>`) so `jailbee`
can resolve it by its short name:

```bash
incus launch images:alpine/edge <prefix>-probe

# host side (this container, from jailbee's point of view): a service to reach
python3 -m http.server 5037 --bind 127.0.0.1 &

jailbee port to-container 5037 probe
# expect: "... connecting to 127.0.0.1:5037 inside the container now reaches
#          the host's 127.0.0.1:5037 (port-tc-tcp-5037)"
jailbee port ls probe
# expect: one row — HANDLE port-tc-tcp-5037, DIRECTION to-container, SOURCE ad-hoc

incus exec <prefix>-probe -- wget -qO- http://127.0.0.1:5037/
# expect: the host service's response (the http.server's directory listing)

jailbee port rm 5037 probe
jailbee port ls probe
# expect: No port forwards.
```

`jailbee port ls` **with no container argument** lists the whole repo, and that
path goes through `lifecycle.list_containers`, which selects on the
`<prefix>-base` *profile* — not on the name prefix. A bare `images:alpine/edge`
instance therefore shows nothing there however it is named, which is correct
rather than a bug. Give it an empty stand-in profile to exercise the repo-wide
path (and `jailbee ls`):

```bash
incus profile create <prefix>-base
incus profile add <prefix>-probe <prefix>-base
jailbee port ls          # expect: the probe's rows, titled "Port forwards for <prefix>"
```

The other direction, with real traffic — a service *inside* the instance
reachable on the host. This is the half `host_ports` cannot declare, so the
ad-hoc command is the only way to it:

```bash
# a service inside the instance
incus exec <prefix>-probe -- sh -c \
    'nohup sh -c "while true; do printf \"HTTP/1.0 200 OK\r\n\r\nOK\n\" | nc -l -p 8080 -s 127.0.0.1; done" >/dev/null 2>&1 &'

jailbee port to-host 8080 probe --host-port 18080
# expect: "... connecting to 127.0.0.1:18080 on the host now reaches
#          127.0.0.1:8080 inside the container (port-th-tcp-8080)"
curl -s http://127.0.0.1:18080/
# expect: OK

jailbee port to-host 8081 probe --host-port auto
# expect: an OS-chosen high port in the success line; nothing listens on
#         container 8081, and the device is still added — see the finding above
jailbee port rm port-th-tcp-8081 probe
```

Negative case — the container-side port is already taken, which is the
scenario JailBee's translation exists for. Note the host's own
`http.server` is still on 5037, so this is exactly the case that used to be
misdiagnosed as a host-port clash:

```bash
# Occupy port 5037 *inside* the instance first (its own listener, adb-style).
incus exec <prefix>-probe -- sh -c 'nc -l -p 5037 -s 127.0.0.1 >/dev/null 2>&1 &'

jailbee port to-container 5037 probe
# expect JailBee's translated message, e.g.:
#   "Could not open port 5037 inside <prefix>-probe — something is already
#    listening on port 5037 inside the container. Stop it, or forward to a
#    different container port."
# NOT "Host port 5037 is already in use ... pick another with --host-port N",
# and NOT either of Incus's two raw strings for this (see the finding above).

incus exec <prefix>-probe -- pkill nc
jailbee port to-container 5037 probe   # now succeeds
jailbee port rm 5037 probe
```

The mirror image, to keep the two directions honest: with the host's 5037 taken
and nothing listening inside the instance, `to-host` must blame the *host*.

```bash
jailbee port to-host 9000 probe --host-port 5037
# expect: "Host port 5037 is already in use on the host. Pick another with
#          `--host-port N`, or `--host-port auto`."
```

### The `host_ports` (declarative) half

`jailbee apply` is the shipped entry point for this, and it cannot run here (it
exits at the registry-mirror check — see "What is not verified yet" above). Its
port work is one prefetched `list_forwards` plus a `reconcile_config_ports` per
container, with `PortError` collected instead of raised, so driving that shape
directly covers everything the wrapper does not:

```bash
# Put entries in .jailbee/config.yaml first, e.g.
#   host_ports:
#     - name: adb
#       port: 5037
python3 - <<'PY'
from jailbee.config import load_config
from jailbee.incus import Incus
from jailbee.paths import find_repo_config
from jailbee.ports import PortError, list_forwards, reconcile_config_ports

cfg, incus = load_config(find_repo_config()), Incus()
names = ["<prefix>-probe", "<prefix>-probe2"]
prefetched = list_forwards(incus, names)
for name in names:
    try:
        r = reconcile_config_ports(cfg, incus, name, forwards=prefetched.get(name, []))
    except PortError as e:
        print(name, "FAILED:", e)      # apply collects this into port_failures
    else:
        print(name, "+", r.added, "~", r.replaced, "-", r.removed)
PY
```

Worth checking here, all confirmed 2026-08-19:

- a second run reports nothing changed — including for an entry with IPv6
  addresses, which is what the byte-identity finding above predicts
- editing an entry replaces its device, deleting one removes it, and ad-hoc
  (`port-tc-*`/`port-th-*`) plus hand-made devices are left alone throughout
- `jailbee port rm adb` resolves a `host_ports` entry by name, and the next
  reconcile puts it straight back
- one container refusing a device does not stop the sweep: the other still
  reconciles

Teardown:

```bash
kill %1   # stop the python http.server
incus delete <prefix>-probe --force
incus profile delete <prefix>-base
sudo systemctl stop incus.service
```

## `.claude.json` relocation smoke test

Claude Code's global config moved from a file-level bind mount
(`<shared_dir>/claude.json` → `~/.claude.json`) to living inside the existing
`claude` directory mount (`<shared_dir>/claude/.claude.json` → `~/.claude`),
via `CLAUDE_CONFIG_DIR=$HOME/.claude` exported from the golden image. Unit
tests cover the relocate/seed helpers
(`init_command._relocate_claude_json` / `_seed_claude_json`) and the
`install.sh` env export in isolation — they mock the filesystem and never run
a real Claude Code. Only a real login proves the *actual CLI* writes to the
new path. This is the gate; there is no other verification of that claim.

Requires `claude.enabled: true`, a real Incus daemon, and network access for
`jailbee base build` + Claude Code's own login flow. Run the checks in order
and write down each command's real output next to it — a plausible
sounding "should work" is not evidence, and several of these steps look
identical whether they passed or silently no-opped.

> **Mostly verified already — see [Findings](#findings-nested-rig-2026-08-25)
> at the end of this section.** On 2026-08-25 the whole pipeline (`init` →
> `base build` → `new`) was run at nesting depth two from inside a JailBee
> container, and Steps 1, 2, 4, 5 and the mechanism half of Step 6 all passed,
> alongside a direct probe of the real `claude` binary. What no rig can supply
> is a genuine Claude Code login, so "the CLI resumes rather than re-onboards"
> is still an inference from verified parts rather than an observation. Run the
> steps below on the host anyway if you want that last link.

### 1. Upgrade path on a repo that already has state

Start from a container built **before** this change, with a non-trivial
`<shared_dir>/claude.json` (i.e. Claude Code has been logged in at least
once). If convenient, leave a `claude` session running inside that old
container in a `jailbee tmux <name>` pane — reused by Step 5 below.

```bash
ls -la <shared_dir>/claude.json
# expect: a regular file, not a symlink; clearly bigger than the 3-byte
# "{}\n" seed (a real config, from an actual login)
sha256sum <shared_dir>/claude.json

jailbee base build      # rebuilds the golden image with the CLAUDE_CONFIG_DIR export
jailbee apply            # runs _relocate_claude_json then _seed_claude_json, updates <prefix>-binds

ls -la <shared_dir>/claude.json
# expect: "No such file or directory" — relocated, not copied
ls -la <shared_dir>/claude/.claude.json
sha256sum <shared_dir>/claude/.claude.json
# expect: identical hash to the sha256sum taken above, before `jailbee apply`

incus profile show <prefix>-binds | grep -c claude-json
# expect: 0 — the file-level device is gone from the profile
```

### 1b. Upgrade path with `jailbee new` *before* `jailbee apply`

The migration also runs from `jailbee new`, for a repo whose profiles are
still the pre-upgrade ones — otherwise the fresh container onboards into
`<shared_dir>/claude/.claude.json` and the real pre-move file is orphaned for
good. `jailbee new` therefore retires the `shared-claude-json` device from
`<prefix>-binds` before moving the file: without that the profile would keep
pointing at a source that no longer exists, and Incus refuses every
subsequent `start` / `profile assign` for the repo (nothing on this path
rewrites the profile again, so it would not self-heal).

Same starting point as Step 1 — a repo with a real `<shared_dir>/claude.json`
and profiles written by the previous release — but **skip `jailbee apply`**:

```bash
sha256sum <shared_dir>/claude.json
incus profile show <prefix>-binds | grep -c claude-json
# expect: 1 — the pre-upgrade profile still declares the device

jailbee base build
jailbee new upgrade-probe        # no `jailbee apply` in between

sha256sum <shared_dir>/claude/.claude.json
# expect: identical hash to the one above — moved, not re-seeded
incus profile show <prefix>-binds | grep -c claude-json
# expect: 0 — retired by `jailbee new`

# The point of the fix: a start after the move must still work.
jailbee stop upgrade-probe
jailbee start upgrade-probe
# expect: starts, not `Missing source path ... for disk "shared-claude-json"`
```

### 1c. `jailbee new` with neither `base build` nor `apply` run

The half that is easy to miss: retiring the device removes the only thing
that made `.claude.json` shared, so `jailbee new` must also put
`CLAUDE_CONFIG_DIR` on `<prefix>-base` — otherwise Claude Code resolves the
container-local `$HOME/.claude.json` and onboards from scratch in every
container, and in the repo's existing ones too (the profile rewrite drops the
device from their expanded config as well).

Same starting point as Step 1b, but skip **both** upgrade actions — this is
the state a user is in immediately after upgrading the tool:

```bash
incus profile show <prefix>-base | grep -c CLAUDE_CONFIG_DIR
# expect: 0 — the pre-upgrade base profile

jailbee new upgrade-probe2       # no `jailbee base build`, no `jailbee apply`

incus profile show <prefix>-base | grep CLAUDE_CONFIG_DIR
# expect: environment.CLAUDE_CONFIG_DIR: /home/dev/.claude

jailbee shell upgrade-probe2
echo $CLAUDE_CONFIG_DIR
# expect: /home/dev/.claude — the image predates the /etc/profile.d export,
# so this can only be the base profile `jailbee new` just repaired
ls -la ~/.claude/.claude.json
# expect: the relocated file, mounted from <shared_dir>/claude
claude
# expect: resumes the existing login — no onboarding, no /login prompt
exit
```

An already-migrated repo (the device retired by an earlier `jailbee new`,
before this repair existed) is healed by the same run: `jailbee new`, or
`jailbee apply`, whichever comes first.

### 2. Fresh repo

```bash
# in a repo whose <shared_dir> does not exist yet
jailbee init
cat <shared_dir>/claude/.claude.json
# expect: {}
ls <shared_dir>/claude.json
# expect: "No such file or directory" — never created
```

### 3. The variable actually relocates the file

In a container built from the image produced by Step 1's `jailbee base
build`:

```bash
jailbee new feat/claudereloc --no-clone --no-autostart
jailbee shell feat-claudereloc
echo $CLAUDE_CONFIG_DIR
# expect: /home/dev/.claude — from BOTH the base profile's
# `environment.CLAUDE_CONFIG_DIR` (every `incus exec`, this container's own
# path too) and `/etc/profile.d/jailbee-env.sh` (this is a login shell).
# Step 6 below isolates the profile source alone, on a container whose image
# predates the `/etc/profile.d` export.
claude
# complete onboarding (fresh shared state) or resume (if state was carried
# over), then exit the session
exit

ls -la <shared_dir>/claude/.claude.json
# expect: mtime just updated by the run above
ls <shared_dir>/claude.json 2>&1
# expect: "No such file or directory" — Claude Code never wrote back to the
# old path
```

### 4. State survives across containers of the repo

```bash
jailbee new feat/claudereloc2 --no-clone --no-autostart
jailbee shell feat-claudereloc2
claude
# expect: no onboarding prompt
/mcp
# expect: the same MCP servers configured from the Step 3 container, if any
exit
```

### 5. Live device removal

Uses the old container from Step 1 (`<prefix>-<old-name>` below), with its
`claude` session still running from before `jailbee apply` ran in that step.
Note this only proves the *already-running* session survives — it holds its
config in memory, so it looks fine whether or not a fresh start would work.
Step 6 below is the check that actually distinguishes a pass from a failure.

```bash
incus config show <prefix>-<old-name> --expanded | grep -A2 claude-json
# expect: no output — the device is gone from the running container's
# expanded config, not just from the profile source
```

In the pane where `claude` has been running since before Step 1's `jailbee
apply`, type something and confirm it still replies — expect it to still be
responsive, with no crash, no restart and no session drop.

### 6. Fresh `claude` in the old-image container, right after `jailbee apply`

Same old container as Step 5 (`<prefix>-<old-name>`) — its *image* was never
rebuilt, so it does not have the `/etc/profile.d/jailbee-env.sh` export. This
is the positive check finding 1's fix makes possible: `jailbee apply` already
put `CLAUDE_CONFIG_DIR` on the `<prefix>-base` profile, and Incus injects
`environment.*` into every `incus exec` regardless of image contents or shell
type — no rebuild, no re-create needed.

```bash
jailbee shell <old-name>
echo $CLAUDE_CONFIG_DIR
# expect: /home/dev/.claude — this container's image predates the
# /etc/profile.d export, so this value can only be coming from the
# <prefix>-base profile Step 1's `jailbee apply` just rewrote
claude
# expect: resumes the session relocated in Step 1 — no onboarding prompt.
# This is the check that would have failed before finding 1's fix: the old
# image's `claude` would have resolved $HOME/.claude.json (unmounted,
# container-local) and re-onboarded from scratch.
exit
```

Teardown:

```bash
jailbee destroy feat-claudereloc --force
jailbee destroy feat-claudereloc2 --force
```

### Findings (nested rig, 2026-08-25)

Run from inside a JailBee container against the nested Incus daemon
(`sudo systemctl start incus.service`, see [Nested Incus probe
rig](#nested-incus-probe-rig-verifying-device-behaviour-from-inside-a-container)),
plus one probe of the real `claude` binary that needs no daemon at all.

**The `CLAUDE_CONFIG_DIR` claim holds — Claude Code 2.1.245, real binary.**
Two runs of `claude -p "hi"` under `env -i` with an isolated `HOME`, so
neither could touch this container's own state:

| | Files created |
|---|---|
| no `CLAUDE_CONFIG_DIR` | `$HOME/.claude.json` and `$HOME/.claude/` |
| `CLAUDE_CONFIG_DIR=$HOME/.claude` | `$HOME/.claude/.claude.json`, and **no** `$HOME/.claude.json` |

Both runs exited at `Not logged in · Please run /login`, which is far enough:
the config file is written before the auth check. This is the claim the whole
change rests on, and it was previously supported only by reading claude-swap's
`paths.py`.

**The base-profile env var reaches non-login shells.** A profile carrying only
`environment.CLAUDE_CONFIG_DIR: /home/dev/.claude`, added to a plain
`images:alpine/edge` instance:

```
incus exec probe1 -- env | grep -i claude
# observed: CLAUDE_CONFIG_DIR=/home/dev/.claude
incus exec probe1 -- sh -c 'echo "[$CLAUDE_CONFIG_DIR]"'
# observed: [/home/dev/.claude]        <- the `gui.py` bash -c case
incus config set probe1 environment.CLAUDE_CONFIG_DIR=/custom/override
incus exec probe1 -- env | grep -i claude
# observed: CLAUDE_CONFIG_DIR=/custom/override   <- instance config wins
```

No shell profile is sourced by `incus exec`, so this is the direct evidence
that the export in `/etc/profile.d/jailbee-env.sh` is a fallback, not the
mechanism — an IDE launched under `bash -c` gets the variable anyway.

**Steps 1 and 2 pass end to end, against a real daemon.** `jailbee init` does
work at nesting depth two (this was listed as an open question under the
nested-rig section until now), far enough to write both profiles:

- A repo seeded with a legacy `<shared_dir>/claude.json` → `jailbee init`
  printed `✓ Moved …/claude.json → …/claude/.claude.json`, the destination's
  content was byte-identical to the source's, and the old path was gone.
- The stored `<prefix>-binds` profile contained exactly `shared-claude`,
  `shared-claude-install` and `shared-ssh` — **no `shared-claude-json`**.
- The stored `<prefix>-base` profile contained
  `environment.CLAUDE_CONFIG_DIR: /home/dev/.claude`.
- A fresh repo with no legacy file → `<shared_dir>/claude/.claude.json` seeded
  as `{}`, and no `claude.json` at the old path.

**The never-overwrite branch behaves and says so.** Re-creating a legacy
`claude.json` alongside an existing destination and re-running produced a
warning naming both paths and telling the user to merge by hand, and left
both files untouched. This is the branch that would silently orphan a user's
login if it ever moved a file over live state.

`jailbee init` stops after the profiles with `incus network get incusbr0`
failing — the nested daemon has no bridge — and `jailbee apply` then fails at
the missing `<prefix>-net-strict` profile. Neither touches the claude paths,
which run earlier; a nested rig simply cannot complete a repo's network setup.

**The whole pipeline runs at nesting depth two.** With `incus network create
incusbr0` done first, `jailbee init` completes — ACL, `jailbee-loose`, both net
profiles — and `jailbee base build` publishes a golden image (~870 MiB, a full
apt provision two levels deep). `jailbee new` then works, after two rig-only
prerequisites; see [Prerequisites for a nested `jailbee
new`](#prerequisites-for-a-nested-jailbee-new) below.

**Steps 4 and 6 pass in real containers built from a real golden image.** In a
`jailbee new` container:

```
incus exec <c> -- env | grep CLAUDE_CONFIG          # non-login: base profile
# observed: CLAUDE_CONFIG_DIR=/home/dev/.claude
incus exec <c> -- su - dev -c 'echo $CLAUDE_CONFIG_DIR'   # login: profile.d
# observed: /home/dev/.claude
incus exec <c> -- cat /home/dev/.claude/.claude.json
# observed: the migrated content, byte-identical
incus exec <c> -- ls -la /home/dev/.claude.json
# observed: No such file or directory
```

Both routes to the variable work independently — which is the point of having
two. Cross-container (Step 4): a second `jailbee new` container read the same
file, and a write from the first was immediately visible in the second.

**Step 5, and one artifact worth knowing about.** Hot-removing the file device
from the `<prefix>-binds` profile detaches the mount from the *running*
container and leaves it otherwise healthy, shared dir intact. But it leaves
behind a stub:

```
incus exec <c> -- ls -la /home/dev/.claude.json
# observed: ---------- 1 root root 0 ... /home/dev/.claude.json
```

A zero-byte, mode-000, root-owned file, and it persists. It is inert while
`CLAUDE_CONFIG_DIR` is set — nothing reads `$HOME/.claude.json` any more — but
it is a concrete reason the CHANGELOG tells users to re-create containers after
upgrading rather than only running `jailbee apply`.

`jailbee apply` itself cannot finish in the nested rig: it regenerates
`<prefix>-base` with the `dri-*` devices, which nesting rejects. The device
removal above was therefore done directly, which is the same operation apply's
profile rewrite performs.

#### Prerequisites for a nested `jailbee new`

Two host-container settings, both rig-only — neither is a JailBee bug:

1. **`root:<uid>:1` in `/etc/subuid` and `/etc/subgid`.** JailBee's `raw.idmap`
   identity-maps the host user's UID into the container so bind mounts stay
   readable. At depth two, root's subuid range does not cover that UID and the
   container refuses to start with `newuidmap: uid range [N-N+1) -> [N-N+1) not
   allowed`. Append the line for your own `id -u`, then restart `incus.service`.
2. **Remove the `dri-*` devices from `<prefix>-base`.** A nested container
   rejects them with `The "mode" property may not be set when adding a device
   to a nested container`. `profiles._host_render_nodes()` adds one per host
   render node unconditionally, so they come back on every `jailbee apply`.

**Still needs the host:** the one thing no rig can supply — a real Claude Code
login, proving the CLI resumes an existing session at the new path rather than
re-onboarding. Every mechanism that outcome depends on is verified above; only
the end-to-end observation is missing. **Do not** copy a login into a rig
container to fake it: two live copies of one credential rotate each other out,
which is the failure that removed host-seeding in the first place.

## Remote GPG agent forwarding

Requires a real Jailbee host, a Linux or macOS SSH client with GnuPG, and
preferably a real card with a touch policy. Follow
[GPG keys over remote SSH](commands.md#gpg-keys-over-remote-ssh) for setup.

1. Enable `remote.ssh.gpg` on the host and `gpg.enabled` for two repos; import
   the client's public keys on the host. Restart both containers. Before
   starting the SSH service, confirm local decryption still uses the host agent.
2. Inspect both containers' disk devices: `gpg-socket`, `gpg-host-socket` and
   `gpg-remote-socket` must all have `readonly: "true"`. Check the idmapped dev
   user can traverse the 0700 directories and connect to the forwarded socket;
   record its owner and permissions. Attempts to unlink a socket must fail.
3. On the client, `gpg --card-status` if needed, then add the `RemoteForward`
   using the output of `gpgconf --list-dirs agent-extra-socket`. Connect to
   Jailbee and decrypt/sign from both containers. Expected: the client card
   asks for touch; no client private-key files appear on the host. Repeat with
   a software key and record passphrase-cache behavior.
4. Open a second client connection using a distinguishable key. Expected: the
   latest forward wins across both repos. Close it: the first forward resumes.
   Close the first: the host agent works again without restarting containers.
5. Repeat with a killed client and network loss (allow SSH transport detection
   time). Expected: connection cleanup restores the previous agent/host and
   removes its stale remote socket. `SSH_AUTH_SOCK` never changes.
6. Kill/restart the SSH server with an active forward. Expected: startup resets
   a stale switch to the host and clears stale remote sockets. Host GPG socket
   inodes are unchanged. Reconnect to use the client again.
7. Turn `remote.ssh.gpg` off: new marker requests must fail. After restarting
   containers, only the original direct `gpg-socket` mount remains. With
   `gpg.enabled: false`, no GPG device is attached even when the remote flag is
   on. Confirm waypipe still works independently and random Unix paths and a
   second GPG forward on one connection are refused.
8. Record GnuPG, SSH and OS versions on both ends. A benign fast-path key-listing
   `Forbidden - ignored` warning is expected on some GnuPG versions; decryption
   must still succeed.

## Host gpg-agent survives a container boot smoke test

Needs a host with `gpg.enabled: true` and a live agent — ideally a smartcard,
since the failure mode is invisible without one. Before this fix, the *first*
`jb restart` was enough to kill the host's agent for the rest of the session.

```bash
# Host baseline — note the agent PID and, with a card, the keys it offers.
systemctl --user status gpg-agent.service | head -3
pgrep -a gpg-agent
ssh-add -l                            # cardno:... keys listed

jb restart <container>

# The device must be read-only. Without `readonly: "true"` here, the
# container can still unlink the host's sockets. `pulse-socket` is only
# there with `gui.audio: true`; without it, it must be absent altogether.
incus config device show <container> | grep -A4 'gpg-socket\|pulse-socket'

# The host's agent must be the *same process* as before the restart, and
# still offering the card's keys. A different PID (or none) means the
# container's socket units clobbered the sockets again.
pgrep -a gpg-agent
ssh-add -l
gpg-connect-agent 'SCD SERIALNO' /bye  # S SERIALNO D276...  OK

# Nothing may be listening on the shared sockets from inside the container.
incus exec <container> -- pgrep -a gpg-agent   # no output

# Forwarding still works through the read-only mount (needs a card touch).
jb exec <container> -- ssh -T git@github.com
jb exec <container> -- git -C ~/<repo> commit -S --allow-empty -m 'signing smoke'
```

After a `jb base build`, also confirm the masking half landed — the units
should report `masked`, and the container's user session should carry no
failed units:

```bash
incus exec <container> -- systemctl --user --machine=dev@ is-enabled \
    gpg-agent.socket dirmngr.socket pulseaudio.socket
incus exec <container> -- systemctl --user --machine=dev@ --failed
```

Audio is the other half of the same fix. With `gui.audio: true` (the socket
is opt-in), `pulse-socket` must be read-only, `jb chrome` (or any GUI app)
must still play sound from inside the container, and the host's own audio
must survive the container's boot. With `gui.audio` unset, and likewise
`gui.dbus`, `incus config device show <container>` must list neither
`pulse-socket` nor `dbus-socket` after a `jb restart`.

## Unprivileged user namespaces (Chrome's sandbox) smoke test

Needs a host with `kernel.apparmor_restrict_unprivileged_userns = 1` (Ubuntu
24.04 and later). Before the golden image installed `apparmor`, the
container's own AppArmor namespace held no policy, so every user namespace
the dev user tried to create was denied, and `jb chrome` aborted in
`credentials.cc` with `Permission denied`. Run this after `jb base build`,
in a container created from the new image:

```bash
cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns     # 1

# Policy is loaded in the container's namespace, and reloads on boot.
jb exec <container> -- sudo grep -c . /sys/kernel/security/apparmor/profiles  # ~180
jb exec <container> -- sudo grep -E '^(unprivileged_userns|chrome|firefox) ' \
    /sys/kernel/security/apparmor/profiles
jb restart <container>
jb exec <container> -- sudo grep -c . /sys/kernel/security/apparmor/profiles  # same

# The one-line stand-in for the Chrome failure: denied before the fix.
jb exec <container> -- unshare -U true && echo ok

# Chrome renders with its sandbox on: the renderers must sit in a different
# user namespace from the browser process, under the `chrome` profile.
jb exec <container> -- /opt/google/chrome/google-chrome --headless=new \
    --disable-gpu --dump-dom about:blank      # <html><head></head><body>...
jb chrome <container>                         # a window opens
cat /tmp/jailbee-app-chrome.log               # no FATAL
```

Docker inside the container must be unaffected. With AppArmor loaded,
`dockerd` now detects it and loads `docker-default` despite the
`container=lxc` drop-in from `50-docker.sh`, but its containers still run
under `runc (unconfined)`, as they did before:

```bash
jb exec <container> -- docker run --rm hello-world
jb exec <container> -- docker run --rm busybox cat /proc/1/attr/current   # runc (unconfined)
```

Verified from inside a container, 2026-09-11: every step above except the
restart and `jb chrome`'s window. The same run pinned down why a
Chromium-based `apps:` entry needs an AppArmor profile on **both** sides.
The test binary made the same identity-mapping user namespace calls
Chromium's sandbox check makes. With a profile for its path in the container
and on the host (VS Code's path, which Ubuntu ships profiles for), those
calls succeeded. With a profile on only one side, the capabilities inside
the new namespace were stripped. Still host-only: a *custom* profile, like
the Figma one in `docs/config.md`, loaded on the host and in the image, must
make that app start with its sandbox on.

## `jailbee account` pool smoke test

The command surface is generic, but Claude is the only pooled agent in
phase 2, so this recipe is Claude-backed. Needs two Claude accounts.
Everything below runs on the host.

1. `jailbee account ls` — the row for this repo's holder is `live` and bold,
   names the account in use, and its `GROUP` and `USED BY` cells match the
   repo's group and the repos/containers reading it. Every other credential
   group on the host is a row too; `STATE` is `empty` for one holding no
   login. `jailbee account ls -a claude` narrows to the same rows, and `-a`
   naming an agent with no account pool is refused by name.
2. `jailbee account park` — that row becomes `empty`, a new `parked` row
   appears, and `ls <holder>/.credentials.json` is gone.
3. In a container of that holder, run `claude` and `/login` as the **second**
   account. Back on the host, `jailbee account ls` shows the holder `live`
   again with the new account, the first still `parked`.
4. **The hot-reload gate.** Leave an interactive `claude` running in a
   container. On the host, `jailbee account use <first account>`. Ask the
   session a question **without restarting it**: it must answer. Then check
   `/status` — a lagging account name there is expected and harmless; a
   login prompt is not, and would mean the mtime hot-reload (spec §5.1) does
   not hold on this Claude Code version.
5. **The identity gate.** In each member repo's `<shared_dir>/claude/.claude.json`,
   `oauthAccount` must be absent right after the switch and repopulated with
   the *new* account's email after the next container run.
6. **The concurrency gate.** With two containers of *different* repos in one
   group both running Claude, switch on the host. Neither container may end
   up on the old account, and no `.oauth_refresh.lock` may be left behind
   (`ls -a <holder>`).
7. `jailbee account rm <parked account>` — confirms, then the row is gone.
8. **The group-visibility gate** (what `account ls` was rebuilt for). Move one
   container into a group no repo resolves to:
   `jailbee account group use <fresh-group> <container>`, then on the host
   `jailbee account ls`. That group must be a row of its own, `USED BY` must
   name **that container** (not a count, since no repo resolves to the
   group), and the row must be `empty` until a `/login` in the container or a
   `jailbee account use -g <fresh-group>` fills it. `jailbee account ls -g
   <fresh-group>` must narrow to that row plus the parked store, and
   `jailbee account group` must point at `jailbee account ls` rather than
   printing a list of group names.
9. **The degradation gate.** With the Incus daemon stopped
   (`sudo systemctl stop incus`), `jailbee account ls` must still print the
   table, with `containers ?` in `USED BY` and a warning — not an error.
10. **The redundant-override gate.** With the repo in group `Y` and one
    container overridden to `X` (`jailbee account group use X <container>`),
    run `jailbee account group set X`. The command must report dropping that
    container's override, and afterwards `incus config show <container>`
    must carry **neither** `user.jailbee.credential_group` nor a local
    `claude-creds` device — the container inherits the profile's. Prove the
    point by then running `jailbee account group set Z`: the container must
    follow to `Z` rather than staying on `X`. `jailbee account group use Y
    <container>` (naming the repo's own group) must likewise clear the
    override instead of writing one, and `jailbee new --credential-group Y`
    must create a container with no label at all.
11. **The group lifecycle gate.** `jailbee account group ls` must list every
    group on the host and no parked login;
    `jailbee account group create tmpgrp` must
    make a 0700 directory that `jailbee account ls` shows as `empty` /
    `unused`, and `jailbee account group rm tmpgrp` must remove it. Then check
    each refusal against real state: `rm` on the repo's own group (names the
    repo), on the host default (names `global.yaml`), and on a group one
    container was moved into (names the container). Finally activate a login
    into a spare group and `rm` it: the login must come back as a `parked`
    row in `jailbee account ls`, and `jailbee account use` must be able to
    activate it again — parking, not deletion, is the promise.

## Cache pool smoke test (`pool.py`, `pooled_caches`)

`src/jailbee/pool.py`'s unit tests mock `subprocess`/Incus throughout, except
`test_seed_really_hardlinks_link_paths_and_really_copies_the_rest` in
`tests/test_pool.py`, which runs a real `rsync` against a `tmp_path` fixture
(skipped if `rsync` isn't installed) and proves hardlinking in isolation.
None of that proves the three things the feature actually exists for: that
Gradle stops blocking on `Waiting to acquire ... lock` with two containers
up, that migrating a real multi-gigabyte cache into `slot-0` behaves, and
that Incus accepts the `<cache>-slot` disk device on a container that's
already running. Needs a real Incus daemon and a repo with `golden.stacks:
{java: true}` (or an equivalent `shared_caches`/`pooled_caches` setup).

### 1. Real hardlinks across slots

```bash
jb new hardlink-test
jb new hardlink-test-2
# Run (or repeat) a Gradle build in each container first, so both slots
# actually hold artifacts — a build against an empty cache has nothing to
# hardlink and this check would pass vacuously.

find <shared_dir>/caches/gradle/slots -name '*.jar' -links +1 | head
# expect: non-empty — a jar with link count > 1 is the same inode in more
# than one slot, i.e. actually shared rather than copied.

jb pool ls gradle
# expect: per-slot SIZE values that, summed, considerably overstate the
# real footprint (each slot recounts every hardlinked jar); the printed
# "total on disk (deduplicated)" footer is the number that matters — it
# counts each inode once (see `pool.unique_bytes`) and should be close to
# the size of one warm ~/.gradle, not N times that.
```

### 2. A second container's Gradle build no longer waits on the first

This is the actual bug this feature fixes — reproduce it once against a
repo predating the change (or with `pooled_caches: {gradle: false}`) before
confirming the fix, or a passing run proves nothing:

```bash
# Baseline (pooling off): with a real ~/.gradle shared mount, start a build
# with a long-held daemon/lock in one container...
jb exec repro-a -- bash -c 'cd <repo> && ./gradlew build --no-daemon &
                             sleep 2 && ./gradlew help' # or any two overlapping invocations
# ...and a concurrent build in a second container of the same repo.
jb exec repro-b -- ./gradlew build
# expect (pooling off): the second build's output includes
# "Waiting to acquire ... lock" and it stalls until the first releases it.

# Now with pooling on (the default) for the same repo. `jailbee apply` only
# creates the pool layout on disk — a pooled cache attaches when a container
# next boots, so restart both to actually pick up a slot:
jb apply
jb restart repro-a
jb restart repro-b
jb pool ls gradle
# expect: one slot per running container, no two containers sharing a slot

jb exec repro-a -- ./gradlew build &
jb exec repro-b -- ./gradlew build
wait
# expect: both complete without ever printing "Waiting to acquire ... lock" —
# each container's Gradle daemon holds a lock on its own private slot.
```

### 3. Slot-0 migration on a multi-gigabyte cache

Unit tests exercise `ensure_pool_dirs`'s migration against tiny synthetic
directories; they can't show that moving a real, multi-gigabyte `~/.gradle`
behaves — in particular that `shutil.move` (used because the pool root and
the destination slot are on the same filesystem) is a rename and not a
slow, space-doubling copy, and that nothing partially moves on failure.

```bash
# A repo with a real, multi-GB pre-pooling cache — either an existing repo
# that's been building for a while, or seed one:
du -sh <shared_dir>/caches/gradle       # note the size; should be several GB

jailbee apply
# expect: near-instant even for a multi-GB cache (same-filesystem rename,
# not a copy) — time it if the size is large enough to notice a copy.
# Console should print "Migrated the existing gradle cache into .../slot-0"

du -sh <shared_dir>/caches/gradle/slots/slot-0
# expect: same size as the pre-migration figure above — nothing lost

ls <shared_dir>/caches/gradle
# expect: only slots/, by-container/, .lock — no loose cache content left
# directly under the pool root

jailbee doctor
# expect: no "pool roots not migrated" line for gradle
```

### 4. Incus accepts the pool device on an already-running container

`boot_container` calls `allocate_startup` — which calls `incus config
device add` — **before** it stops the container for the restart, so the add
happens against a container Incus still considers Running, not one that's
already stopped. This ordering is the one part of the mechanism no mock can
validate, since the unit tests fake the Incus client entirely.

```bash
# A container created before gradle pooling was turned on for this repo
# (or with pooled_caches: {gradle: false} at creation time), left running:
incus list <prefix>-live-attach-test --format csv -c s
# expect: RUNNING
jb pool ls gradle
# expect: no slot for live-attach-test yet

jb apply                    # picks up the config change, creates the pool layout
jb restart live-attach-test # boot_container: allocate_startup runs while
                             # the container is still Running, *then* restarts it

incus config device show <prefix>-live-attach-test | grep -A3 gradle-slot
# expect: a "disk" device named gradle-slot, source pointing at a real
# slots/slot-N directory — added without Incus rejecting the live device add

jb exec live-attach-test -- ls ~/.gradle
# expect: the slot's contents visible inside the container after the restart
```

### 5. What a Running container sees between `apply` and its restart — OPEN QUESTION

`jailbee apply` drops the pooled cache's bind mount from the binds profile
(pooled caches are attached per container instead) and, in the same run,
`ensure_pool_dirs` renames the old loose cache content into
`slots/slot-0`. Nothing in this checkout settles what a container that was
already Running at that moment then sees, because it depends on whether
Incus hot-unplugs a disk device dropped from a profile of a running
container. Both answers are bad, which is why `apply` tells the user to
restart rather than making a claim:

- if Incus **does** hot-unplug, the container loses `~/.gradle` immediately
  and a build running in it starts failing;
- if Incus **does not**, the container keeps a mount pointing at the pool
  *root*, whose contents were just moved into `slots/slot-0` — so a live
  build writes fresh loose content straight into the pool root, and the
  next `ensure_pool_dirs` refuses it as "both pool slots and loose cache
  content".

Record what you actually observe here.

```bash
# A container of a repo whose gradle cache is not yet pooled, left Running,
# with `pooled_caches` about to turn pooling on (or a pre-pooling install):
incus list <prefix>-apply-race-test --format csv -c s
# expect: RUNNING

jb apply                     # DECLINE the restart prompt when it asks
# expect: the "a pooled cache attaches when a container next boots" hint

incus config device show <prefix>-apply-race-test | grep shared-gradle
# record: is the old profile-level shared mount still on the container?
jb exec apply-race-test -- ls ~/.gradle
# record: contents, empty, or an error?

# Then check whether the pool root got polluted behind apply's back:
ls <shared_dir>/caches/gradle
# expect (if it did): loose entries alongside `slots`/`by-container`, and
# `jailbee doctor` reporting "pool roots not migrated: gradle"

jb restart apply-race-test   # the documented fix, either way
jb pool ls gradle
# expect: a slot allocated to apply-race-test
```

## Work-network migration, isolation and continuity (real host)

> Manual integration recipe only: unit tests mock Incus and do not establish
> firewall reachability, packet filtering or TCP continuity. Run on a
> disposable host with two registered repos and a reachable TCP service that
> holds connections open (a test server you control is preferable).

1. Apply the host firewall instructions in
   [Installation](installation.md#host-networking-only-if-you-use-a-firewall),
   then run `jb net migrate` in one repo and confirm. Create one work container
   in each repo. Record each `incus config show --expanded <name>` NIC's bridge,
   IPv4 reservation and `security.ipv4_filtering`; both should use
   `jailbee-work`, with distinct addresses and filtering enabled.
2. In repo A, start a long-lived TCP echo connection from a container to the
   controlled service while loose. Send a numbered line every second and
   record each reply (a silent `nc <server> <port>` session does not prove the
   socket survived). Keep sending while switching strict, loose, then strict
   again. Confirm replies continue on the **same socket**, the NIC's IPv4 and
   interface index stay unchanged, and a **new** connection forbidden by
   strict fails after the final switch. Existing loose-established flows may
   survive strict; this is intentional, not immediate revocation.
3. Keep repo B strict throughout. Verify it cannot reach a destination allowed
   only by repo A's loose exception. Attempt source spoofing from A by
   configuring its NIC with B's reserved IPv4 and initiating a fresh request;
   the request must not acquire B's broader access. Remove the temporary
   address immediately and confirm the original address remains configured.
4. Run `jb doctor` with work containers stopped and again with one running.
   The stopped case must say reachability is **not verified**; the running case
   should probe DHCP lease, gateway DNS and an allowlisted TCP destination.
   On a disposable host, temporarily remove one bridge firewall opening to
   verify the matching DHCP, DNS or egress instruction names `jailbee-work`.
5. Start an unmanaged Incus instance on `incusbr0`; confirm it remains
   unaffected. A foreign/unmarked instance attached to `jailbee-work` must be
   diagnosed and must prevent policy widening; do not add one to a production
   host. Finally run `jb net migrate --undo`, verify future containers default
   to legacy and confirm existing work instances remain on `jailbee-work`.

Record host, Incus version, firewall, commands and observed outcomes separately
from mocked unit-test results. This recipe is not evidence that it has been run.

### Nested-rig observation (2026-09-25)

On a disposable nested Incus 6.0.5 daemon (nftables, Ubuntu 26.04), two
work-generation containers received distinct filtered IPv4 reservations on
`jailbee-work` (`10.164.79.2` and `.3`); an unmanaged container stayed on
`incusbr0`. A TCP echo socket opened in loose mode returned 40 consecutive
numbered replies across loose → strict → loose → strict without changing its
work NIC or reserved address. A fresh connection to the same endpoint timed
out in strict mode. While repo B was loose, repo A's strict container could
not connect even after temporarily adding B's source IPv4; B could connect.
An unmarked work-bridge occupant blocked a loose grant and was flagged by
`jb doctor`. `jb net migrate --undo` changed the future default to legacy
without moving either existing work instance. After detaching the test-only
ACL from `incusbr0`, `incus exec jb-net-smoke-legacy -- nc -vz -w 5
1.0.0.1 443` succeeded while the same probe from repo A's strict container
timed out. The work bridge still carried the repo ACL; `incusbr0` had none.

The rig required removing GPU devices, `raw.idmap`, and the `/etc/localtime`
bind from **test-owned** profiles to start nested containers (see the nested
rig prerequisites above). For the test allowlist, the first `jb net refresh`
reported an nftables `acl.incusbr0` flush-chain error as cosmetic, but the
ACL in Incus remained empty. Attaching the test ACL to the test rig's
`incusbr0` created that chain; a second refresh then populated the ACL, and
the temporary attachment was removed before the unmanaged-container check.
This is an observed setup limitation, not proof that the first refresh applied
its allowlist. UFW/firewalld behavior, Docker mirror access, and a real host
outside nested Incus were **not tested**.

## AGENT column (host-only checks)

The unit suite drives the match against a fake `/proc`. Three facts it
rests on can only be confirmed on a real host, as the non-root user that
runs the dashboard:

1. **No time-namespace offset.** Inside a container running Claude,
   `cat ~/.claude/sessions/*.json` shows `pid` and `procStart`. On the host,
   for that process (`jailbee` finds it via the container's cgroup),
   field 22 of `/proc/<hostpid>/stat` must equal `procStart`.
2. **`NSpid` is readable.** `grep NSpid /proc/<hostpid>/status` as the
   dashboard user prints two numbers, the last equal to the file's `pid`
   (no `hidepid` on `/proc`).
3. **The cgroup walk works unprivileged** — the same prerequisite as
   CPU/DOING: `jailbee ls --fields name,cpu,doing,agent_compact` shows values,
   not dashes, for a busy container.

Then, in `jailbee dashboard`: start Claude in a container and leave it at a
prompt — the row reads `claude: waiting …` in yellow. `kill -9` it inside
the container (with no other session running in that container) — the file stays behind, and the row returns to `—` on the
next tick.

Per-container session state (nested rig or host): with two running
containers of one repo, each restarted after `jailbee apply`,
`findmnt ~/.claude/sessions ~/.claude/daemon ~/.claude/jobs` inside each
shows three mounts sourced from `<shared_dir>/.private/<container>/claude/`;
`ls ~/.claude/sessions` shows only that container's sessions;
`echo $CLAUDE_CODE_DISABLE_AGENT_VIEW` prints `1` and the left arrow in
Claude Code does not open agent view; `/resume` in the second container lists
a session made in the first. Start a session in each at the same
in-container pid if you can arrange it: both rows show their own state.
Then, with `agents.claude.agent_view: true` (apply, restart), a `claude --bg`
job runs to completion — this guards against a rename across the new
`daemon/` and `jobs/` mount boundaries.

### Details-panel activity lines

Host or nested rig. Start a Claude session in a container and leave it busy,
then run `jailbee dashboard` under `tmux` and press `v` on the container row.

1. The head line (state, matching the AGENT column) and the tool line appear under the grid, then the last message wrapped in full, then the recent history when rows allow.
2. A background command shows as `N shells` (its bash is a direct child of the
   `claude` process); a running subagent shows as `~N subagents` while it
   works and drops about 30 s after it finishes.
3. Set `dashboard.refresh.agent_activity: false` in the global config and let
   the state service exit (close every dashboard, wait 30 s). The lines are
   gone and the panel is the old 8-row shape.
4. At a terminal height of about 24 rows the grid keeps two rows and the
   message is cut first (its last line ends in `…`).
5. Moving the cursor between a container, an idle container and a repo
   heading does not resize the table.
6. Full-screen frame: at 80×24, 120×40 and 200×60 (`tmux resize-window -x W -y H`) the frame's bottom border is on the last terminal row; with a short table the panel sits at the bottom with blank rows above it, and at 120×40 and larger the history under the message fills the panel, newest first, ending in a `…` row when it does not fit. A picker (e.g. `Snapshots…`) without the details panel still opens right under the table.

## Unified outbox: isolated inspection and deletion

These checks must use a disposable fixture or an explicitly approved,
isolated nested Incus rig, never real postbox entries. Do not start system
services or create a rig implicitly. Record PTY and rig results
separately; mocked tests alone do not verify real terminal navigation or
container ownership. No recipe in this section authorizes a GitHub write,
`jb pr push`, push, or a real-display GUI launch. The older publication smoke
tests above require separate explicit authorization before their write steps.
Even `outbox apply --dry-run` may read GitHub: use mocked publication
preflight for the freshness check below.

### Disposable fixture

In an approved disposable container named `smoke`, or in the fixture's
container-home directory, stage these files. The fixture's Incus wrapper
must read only those temporary files, and its journal/state DB must also
live under the fixture root. The fake repository/PR/head below are suitable
for local inspection, not publication.

```bash
# Inside the disposable container, as its normal dev user only:
# Proposals are staged through the broker into the host store (not as
# files): two sharing one body, and one with a dependent comment.
python3 - <<'PY'
from jailbee.container_outbox import broker

shared = {"shared.md": "Shared proposal body.\n"}
for slug, ref, title in (("shared-a", "a", "Disposable A"), ("shared-b", "b", "Disposable B")):
    action = {"type": "create", "repo": ".", "ref": ref, "title": title, "body_file": "shared.md"}
    broker.put("issue", slug, {"version": 1, "actions": [action]}, shared)
broker.put("issue", "dependent", {"version": 1, "actions": [
    {"type": "create", "repo": ".", "ref": "new", "title": "Disposable dependency", "body": "Do not publish."},
    {"type": "comment", "repo": ".", "issue_ref": "new", "body": "Dependent comment."},
]}, {})
PY
# And one PR review proposal with two inline comments, staged the same way.
python3 - <<'PY'
from jailbee.container_outbox import broker

review = {"type": "review", "event": "COMMENT", "body": "Do not publish.", "comments": [
    {"path": "sample.txt", "line": 1, "side": "RIGHT", "body": "First disposable comment."},
    {"path": "sample.txt", "line": 2, "side": "RIGHT", "body": "Second disposable comment."},
]}
broker.put("pr", "review", {"version": 1, "repo": "example/disposable", "pr": 1,
    "head_sha": "a" * 40, "actions": [review]}, {})
PY
```

From the fixture CLI or the host controlling only that approved rig:

```bash
jb outbox ls smoke -o json
jb outbox show smoke pr/<review-proposal>.json
jb outbox drop smoke pr/<review-proposal>.json --action 0 --comment 1
jb outbox show smoke pr/<review-proposal>.json -o json
jb outbox drop smoke issue/001-shared-a.json
jb outbox drop smoke issue/002-shared-b.json
jb outbox drop smoke issue/<dependent-proposal>.json --action 0
jb outbox drop smoke issue/<dependent-proposal>.json --action 0 --with-dependents
```

Confirm each exact deletion scope. After the comment deletion, action 0
remains with only comment 0, its original body and envelope values unchanged.
After deleting shared A, `shared.md` and shared B remain intact; after deleting
B, the now-unreferenced body is removed. Deleting the create alone refuses
because action 1 depends on it; `--with-dependents` previews removal of both
and deletes the empty manifest only after consent. Re-inspect after every
mutation; indices are not stable across edits.

### Blocked progress and changed-body refusal (injected fixture only)

Re-seed the review proposal in the temporary fixture, then inject a
publication journal for it into the host outbox store (`publication_db`): action 0
applied with its receipt URL
(`https://github.com/example/disposable/pull/1#pullrequestreview-1`).
`show` must display applied action 0 and its receipt; selective deletion must
refuse. For a genuinely **partial** example, first append a second PR
`comment` action (`{"type":"comment","body":"Still pending."}`) to the
fixture proposal before injecting the journal. Action 0 is applied, action 1
pending, and neither child nor whole PR deletion may discard that evidence.
An injected **uncertain** entry for action 1 must keep `outbox clear` from
deleting the proposal until
`jb outbox resolve smoke pr/<review-proposal>.json 1 --retry` settles it. For issues,
inject a settled journal into the same store: a
create applied with its number/receipt and its dependent comment pending.
Selective deletion refuses. First run `jb outbox show smoke
issue/<dependent-proposal>.json` in the injected fixture and inspect the applied
create's receipt and pending comment. Only then approve whole-manifest
`outbox drop smoke issue/<dependent-proposal>.json --archive-journal`: direct drop
previews deletion scope, not receipts or pending content. Injecting an
uncertain record must refuse that escape.
Never fabricate journals or progress in real stores, and never call a real
publication command to manufacture this state.

Re-seed shared A/B. Copy A's revision token from `show`, change only
`shared.md` in the fixture, then invoke `drop` with that old `--revision`.
Expect a refresh-required refusal with both manifests/body unchanged. The
injected `apply` path with mocked domain preflight must likewise refuse the
old token before any mocked publisher runs. Refresh, read the new body and
obtain a new token; do not automatically retry approval. Exercise an agent
change while the deletion confirmation is open too: accepting the stale
scope must refuse. Check raw survivor JSON, not just displayed text.

### Terminal PTY lifetimes

Drive `outbox browse smoke` through a real PTY with the injected fixture:
select proposal, action 0, comment 1; Back returns one level at a time.
Delete that comment after confirmation, Refresh, and verify it is absent.
Decline dependent-create cascade consent and verify no change; accept it on
a fresh attempt and verify the exact displayed scope. While a child is
selected, change its referenced body through the fixture and Refresh: the
proposal may remain selected, but stale action/comment selections must reset.
Exit/cancel must return without recursion or a hanging prompt. Off-TTY
`outbox smoke` prints the overview, not an interactive picker. Exercise
`outbox browse ls` with a disposable container named `ls`.

Over a separately approved disposable SSH fixture, browsing must expose no
mutation callbacks even under full policy. Check shorthand routes to
`outbox browse`, and explicit `outbox drop`/`apply` independently honor
command and host-protection policy. Mock publication; do not test by posting.

### Nested Incus ownership and unavailable containers (separate gate)

Only after the controller approves the rig, use an already available daemon
and isolated disposable repo/config/state. Create new containers with
`--no-clone --no-autostart`; inspect both fixed directories with `stat` as
the normal container user. They must be user-owned, writable and not
symlinks, before any agent runs. Repeat the disposable inspection/deletion
recipes only; no publication, remote writes or real postbox entries.

Stop only that disposable container. `outbox ls smoke -o json` must include
an unavailable record/error (exit 2), not an empty queue; `outbox show` and
`drop` refuse without auto-starting it. In a disposable older-container
fixture with absent stores, inspection reports absence without creating
directories. Idempotent user `mkdir -p` can then stage proposals. Destroy only
resources created by this approved rig. If the daemon, PTY
or approved rig is unavailable, report the exact omitted check as pending,
not verified. Real-display and live GitHub publication remain separate,
explicitly authorized checks.

## LiteLLM live reload (host-unverified)

1. `jailbee litellm up`, then `jailbee apply` in a repo with `litellm.enabled`.
2. In a container start a long `claude-jb` turn.
3. Edit `litellm.routes.<name>.context_window` (or an `effort`) in `global.yaml`; run `jailbee apply`.
   Expect: "Reloaded the routes of LiteLLM instance(s) default without a restart."; the turn finishes.
4. `incus exec jailbee-litellm -- cat /var/lib/jailbee-litellm/default/applied.json`
   Expect `"error": null` and a `hot_digest` equal to `sha256sum` of the neighbouring `hot.json`.
5. Rotate an API key a route uses in `secrets.env` and `apply`: expect a reload message, no restart; `systemctl show -p ExecMainStartTimestamp jailbee-litellm@<account>` inside `jailbee-litellm` is unchanged, and the next request uses the new key.
6. Break the reload on purpose: `incus exec jailbee-litellm -- sh -c 'rm /var/lib/jailbee-litellm/default/applied.json && mkdir /var/lib/jailbee-litellm/default/applied.json'`
   (the callback's `os.replace` of a file onto a directory fails, so no acknowledgement arrives).
   Edit a route and run `jailbee apply`: expect "could not reload live (the proxy did not
   acknowledge the new routes in time); restarted it.". Undo with
   `incus exec jailbee-litellm -- rmdir /var/lib/jailbee-litellm/default/applied.json`.
   Even after the restart the callback cannot write its acknowledgement until the
   directory is gone, so undo this before the next recipe step.

## Remote GUI over SSH (shared RDP display)

Host-only checks; they need a real Incus daemon, the SSH service with
`remote.ssh.rdp: true`, and an RDP client. Background:
[Remote GUI over SSH](remote-gui.md).

1. `jb display up` from cold (no `jailbee-display` container). Expected: the
   image is pulled, weston installed, the service reported active, and the
   connection recipe printed. With `remote.ssh.rdp` off it also warns that SSH sessions cannot use
   the display.
2. `jb display status`. Expected: running, plus the same recipe. Then, with
   nothing launched yet, open the tunnel and connect the RDP client. Expected:
   accepted, the empty weston desktop shows; disconnect again.
3. In an SSH session, run `jb chrome` against a running container, with no
   RDP client connected. Expected: the recipe is printed, "Waiting for an RDP
   client..." and the launch waits (up to 120 s).
4. While it waits, open the tunnel (`ssh -N -L 3389:127.0.0.1:13389 -p <port>
   jailbee@<host>`) and connect an RDP client to `localhost:3389`, Windows App
   on macOS included, entering any login if asked. Expected: the forward is
   accepted, a weston desktop with a panel appears, and a few seconds later the
   launch proceeds and a Chrome window shows on the RDP desktop.
5. Do the same from a second container. Expected: its window lands on the
   same screen.
6. In the remote dashboard, choose a launch. Expected: with no client
   connected the recipe is printed and the launch waits; connecting a client
   lets it proceed.
7. `jb display down`, then connect the RDP client through the tunnel again.
   Expected: the forward opens, but the RDP client fails to connect (nothing
   listens on `127.0.0.1:13389`).
8. Set `remote.ssh.rdp: false` (no service restart), run `jb chrome` over SSH.
   Expected: refused, and a new forward is refused too.
9. From the host and from a sibling container, `nc -vz <display container
   bridge address> 3389`. Expected: refused in both cases.
10. In a client container, `rm /run/jailbee-display/wayland-0` and `touch
    /run/jailbee-display/x`. Expected: both fail with "Read-only file system",
    while connecting to the socket (an app launch) still works.
11. With `remote.ssh.rdp: false`, restart a client container. Expected: no
    `display-socket` device (`incus config device show`), even though
    `jb display up` was run earlier.
12. In an SSH session with `rdp` on, `jb exec <name> -d -- sleep 1`. Expected: runs at
    once, with no display start and no wait. `jb exec <name> -d --gui --
    xterm` goes through the display as in step 3.

Not yet verified on a real host: whether the few-second settle delay is long
enough for an RDP seat to exist; the TCP forward through asyncssh with a real
RDP client; and the remote dashboard menu in a pty. The display container
image is `images:ubuntu/26.04/cloud` (weston 14.0.2 there; the original spike
used Ubuntu 24.04 with weston 13): confirm the `--rdp-tls-key`, `--rdp-tls-cert`
and `--shell=desktop` flags in the unit work with it.

Found on a real host: a `disk` device in the display container's own config is
mounted by Incus before systemd puts a fresh tmpfs over `/run`, which hides it.
The display container therefore mounts the shared directory at
`/srv/jailbee-display` (not under `/run`); client containers get theirs
attached after boot and keep `/run/jailbee-display`.

## Remote GUI over waypipe (Linux laptop)

Host-only checks. The host needs the SSH service running (`remote.ssh.waypipe`
is on by default, so no GUI setting is required) and `jb display up` done; the laptop is Linux with a Wayland session
and waypipe 0.10 or newer. Background:
[Native windows with waypipe](remote-gui.md#native-windows-with-waypipe).

1. `waypipe ssh -t -p <port> jailbee@<host> dashboard`. From the menu launch
   Chrome in container A and a terminal in container B. Expected: both windows
   open on the laptop, titled `[<A>] ...` and `[<B>] ...`.
2. Close the SSH session. Expected: both windows close, and `incus exec
   jailbee-display -- systemctl list-units 'jailbee-wp-*'` lists nothing.
3. `waypipe ssh -p <port> jailbee@<host> --repo <prefix> chrome <container>`.
   Expected: Chrome opens, and the command stays open until Chrome is closed.
4. `waypipe --compress zstd ssh ...` as in step 3. Expected: works.
5. With `remote.ssh.waypipe: false`, repeat step 3. Expected: refused, with
   `remote.ssh.waypipe` named.
6. Open a session as in step 1, then `jb remote ssh restart`. Expected: no
   `jailbee-wp-*` unit survives (the listing from step 2 is empty).
7. Record the client waypipe version tested. 0.8 and 0.9 clients are
   untested.

### Per-container waypipe isolation and the RDP opt-in

Host-only. Run with the default config (`rdp` off, `waypipe` on); the host has
two running containers A and B and a Linux laptop with waypipe.

1. Open `waypipe ssh` sessions into both A and B (launch an app from each).
   Inside A, `ls /run/jailbee-waypipe`. Expected: only A's `wp-*.sock` files;
   none of B's. Connecting to B's socket path from A is impossible (there is
   no such path in A).
2. Inside A, `ls /run/jailbee-display`. Expected: absent, since `rdp` is off
   and no shared display directory was mounted. `incus config device show <A>`
   lists `waypipe-socket` but no `display-socket`.
3. On the host, `ls state/waypipe-servers/`. Expected: one directory per
   container, mode `0700`, with that container's sockets in it.
4. `ssh -N -L 3389:127.0.0.1:13389 -p <port> jailbee@<host>`, then connect
   to the local port. Expected: the forward is refused
   (`administratively prohibited`).
5. Stop and start A. Expected: `waypipe-socket` is gone from its devices until
   the next waypipe launch.
6. Set `remote.ssh.rdp: true`, restart container A, run `jb display up` and
   repeat the RDP recipe from [Remote GUI over SSH (shared RDP
   display)](#remote-gui-over-ssh-shared-rdp-display). Expected: the forward
   opens, `/run/jailbee-display/wayland-0` appears in A, and the RDP flow works
   as before. Inside A, `/run/jailbee-waypipe` still holds only A's sockets.

## macOS client

Needs a real Mac with Windows App, and a Linux host for setup A or Colima for
setup B. Background: [Using JailBee from a Mac](macos.md). Record each
deviation; the setup B results decide whether its "experimental" banner goes.

### Setup A: Linux host, Mac as client

1. On the host: `uv tool install 'jailbee[ssh]'`, `jb remote ssh key add`
   (paste the Mac's public key), `jb remote ssh enable`, set
   `remote.ssh.rdp: true` (`files` is on by default under `commands.mode: full`), `jb remote ssh restart`,
   `jb display up`. Expected: `jb remote ssh status` shows the service active.
2. On the Mac, add the `Host jb` entry from the guide (with `ProxyJump` and
   `LocalForward 3389 127.0.0.1:13389`), then `ssh jb help`. Expected: a
   host-key prompt naming `jailbee-devbox`, then the enabled entry points.
3. `ssh -t jb dashboard`. Expected: the remote dashboard, registered repos
   only; arrow keys and quit work from the macOS terminal.
4. `ssh -t jb console`, pick a repo, run `ls`. Then `ssh -t jb -- --repo
   PREFIX shell <container>`. Expected: a shell inside the container.
5. With an `ssh jb` session open, Windows App → Add PC `localhost:3389`,
   connect, accept the certificate. Expected: the empty weston desktop.
6. `ssh jb -- --repo PREFIX chrome <container> https://example.com`.
   Expected: a Chrome window on the Windows App desktop.
7. `ssh jb -- --repo PREFIX ide <container>`. Expected: the JetBrains IDE
   opens on the display and is usable (typing, menus, scrolling).
8. Copy text in macOS and paste it into the container's Chrome; copy from the
   container and paste in macOS. Expected: both directions work.
9. Close every SSH session, reopen one, run step 6 before connecting Windows
   App. Expected: the recipe is printed and the launch waits; connecting
   Windows App lets it proceed.
10. Open two `ssh jb` sessions. Expected: the second warns that local port
    3389 is in use and otherwise works; Windows App stays connected.
11. `sftp jb`, `ls`, `cd <container>`, `put` a file, `get` it back; then
    `scp ./x jb:/<container>/x`. Expected: the top level lists running
    containers; the file lands in the container's repo directory, owned by
    the dev user.
12. Windows App display settings: try Retina / scaled resolution and a full
    screen window. Note what looks sharp and what is slow.
13. Native windows: install Cocoa-Way and waypipe-darwin, start
    `COCOA_WAY_PRESENTATION=rootless cocoa-way` and add the `cwaypipe`
    function, all as in the guide's step 4. Then `cwaypipe -t jb dashboard`
    and launch Chrome from the menu. Expected: Chrome opens as a macOS window
    of its own (not inside a Cocoa-Way window), titled `[<container>] ...`.
14. `cwaypipe jb --repo PREFIX chrome <container>`. Expected: Chrome opens as
    in step 13, and the command stays open until Chrome is closed.
15. Close the session from step 13. Expected: its windows close.
16. Record the Cocoa-Way, waypipe-darwin and macOS versions tested.

### Setup B: Colima VM on the Mac

1. `jailbee version` on macOS with the VM stopped → prints the "VM not running"
   remediation and exits non-zero.
2. `colima start …` (as in the guide), then `jailbee mac bootstrap` → installs
   JailBee in the VM.
3. `jailbee version` → prints the in-VM version (delegated).
4. `jailbee mac doctor` → all checks OK.
5. In a repo under `$HOME`: `jailbee doctor`, then `jailbee new feat/smoke`, then
   `jailbee shell feat-smoke` → interactive shell works (a pty is requested by
   default, i.e. `tty_flag: ['-t']`; if your colima/ssh version rejects `-t`,
   disable it with `tty_flag: []` in `~/.config/jailbee/macos.yaml`).
6. From a directory OUTSIDE `$HOME` → `jailbee` prints the "must live under" error.
7. In the container, create a file in the repo; on macOS, `ls -ln` it.
   Expected: owned by your macOS user. Record any `jailbee doctor` idmap
   warning.
8. `jailbee chrome feat-smoke` through the bridge. Expected (documented gap):
   no window anywhere. Record the actual output.
9. Inside the VM (`colima ssh`): `uv tool install --force 'jailbee[ssh]'`,
   then setup A step 1. Record whether `jb remote ssh enable` works there and
   whether `loginctl enable-linger` was needed.
10. On the Mac, `ssh -p 8022 jailbee@127.0.0.1 help` with no `ProxyJump`.
    Record whether Lima's port forwarding makes it reachable. If not, try the
    `ProxyJump colima` route from the guide.
11. Repeat setup A steps 5–8 against the VM.

## Wildcard egress through the proxy

Needs a real Incus host (host-unverified until run). Image pull and `apt install
squid` need egress.

1. In a repo with `egress_allow: ["*.githubusercontent.com"]`, run `jb apply`.
   Expected: the `jailbee-egress-proxy` container comes up, `jb net status`
   prints `Egress proxy: running (incusbr0 <ip>, ...)`, and
   `incus network acl show jailbee-services` has a `jailbee egress proxy` rule
   per proxy address on port 3128.
2. In a **new** strict container shell:
   - `env | grep -i proxy` shows `HTTP_PROXY`/`HTTPS_PROXY` pointing at the
     proxy.
   - `curl -sI https://raw.githubusercontent.com` succeeds.
   - `curl -sI https://example.com` fails with a 403 / `CONNECT` refused.
   - `curl --noproxy '*' -sI https://raw.githubusercontent.com` fails: the
     direct path is blocked by the NIC ACL. Use a wildcard-only host that
     shares no IP address with any plain entry: the NIC ACL matches addresses,
     so with `github.com:443` listed, `gist.github.com` still passes directly
     because both resolve to the same IPs. The same goes for the
     `api.github.com` auto-entry, which exists only when the GitHub
     integration is enabled.
3. With the work network (`jb net migrate`), add `jb egress add '*.example.org'
   <container-B>`. Expected: reachable from B, 403 from container A of the
   same repo. On a legacy-network container the same command exits 2.
4. On a legacy-network container (or with `egress_proxy_always: false`),
   `jb net loose <container>`, then a new shell. Expected: `env | grep -i
   proxy` is empty. On the work network the variables stay (see below).
5. `incus exec jailbee-egress-proxy -- tail /var/log/squid/access.log`.
   Expected: the source addresses are the containers' own, not a bridge
   gateway.
6. `incus exec jailbee-egress-proxy -- squid -v` shows the Squid version. With
   both `*.vendor.com` and `api.vendor.com` in `egress_allow`, the generated
   fragment in `/etc/squid/jailbee.d/` should list only `.vendor.com`, and
   `squid -k parse` should report no "already covered" warning.
7. `jb egress ls` shows a `VIA` column; `jb doctor` shows `egress proxy:
   status: running`. Stop the proxy (`incus stop jailbee-egress-proxy`) and
   re-run both: `stopped`, with a `run 'jailbee apply'` hint.

### Always-on (work network)

Needs the work network (`jb net migrate --yes`) and a repo with
`egress_allow: ["example.com:443"]` and no wildcards.

1. `jb apply`. Expected: `jailbee-egress-proxy` is created although no entry
   is a wildcard.
2. `jb new t1` (strict), then in `jb shell t1`: `env | grep -i proxy` shows the
   variables; `curl -sI https://example.com` succeeds through Squid;
   `curl -sI https://www.iana.org` gets a Squid 403;
   `curl --noproxy '*' -sI https://www.iana.org` is rejected by the NIC ACL.
3. In the same shell, run `jb net egress add '*.iana.org' t1` on the host, then
   `curl -sI https://www.iana.org`. Expected: it succeeds with no new shell,
   and the `add` output has no "open a new shell" line.
4. `jb net egress add 1.1.1.1:443 t1`. Expected: `env | grep -i no_proxy` is
   unchanged and `curl -sI https://1.1.1.1` succeeds through the proxy
   (a `dst` rule; check `access.log`).
5. `jb net loose t1`. Expected: the same shell reaches an arbitrary host
   through Squid and the environment is unchanged. `jb net strict t1` brings
   back the 403, environment still unchanged.
6. Claude Code started in step 2 keeps working across steps 3-5.
7. `incus stop jailbee-egress-proxy`. Expected: `jb doctor` and `jb net status`
   report `stopped` (check this before restarting anything). Then
   `jb restart t1`. Expected: the proxy is running again, `env | grep -i proxy`
   in a fresh `jb shell t1` is unchanged, and `curl -sI https://example.com`
   works. `jb apply` also restores a stopped proxy.
8. `jb net egress rm '*.iana.org' t1`, set `egress_proxy_always: false` and run
   `jb apply`. Expected: t1's proxy variables are cleared.

## Dashboard bulk actions

Needs a repo with at least four containers (two of them clone-mode, for the
push step). Run `jb dashboard`.

1. Press `Space` on three containers. Expected: each shows `●`, the frame
   counts three, and the cursor moves down after every mark. On a repo header,
   `Space` folds instead, and the folded header shows how many of its
   containers are marked.
2. Press Enter on a marked container. Expected: a *3 selected* menu with
   start, stop, restart, network, git push/pull, merge and destroy as far as at
   least one of them can take them. Choose stop. Expected: `⟳` on each marked
   row while it runs, then one notice at the end; succeeded rows are unmarked.
3. Mark the same three again and start them. Expected: the same `⟳` and single
   notice.
4. Mark two containers and press `D`. Expected: one confirmation listing both
   (the title names both; a container with something to lose also gets a risk line), "No" selected first. Answer No: nothing is
   destroyed and the marks stay. Press Esc to clear the marks.
5. Mark two clone containers and press `u`. Expected: one terminal run of
   `jailbee git push a b`, a single source/action question, then a pause before
   the dashboard returns.
6. `jb git push a b --pr` and `jb git push a b --force`. Expected: exit 2.
7. In a repo with an `optional_mounts:` kind (say `aws`), mount it on one
   container from its own `Mounts…`, then mark that one and another and press
   `o`. Expected: `○ aws — mount (1), renew TTL (1)` and `● aws — unmount (1)`.
   Choose the mount entry: one "No"-first question naming both, then one TTL
   picker; afterwards both rows' MOUNT column shows `●` with the new deadline.
   Mark both again, `o`, unmount: both detach, one notice.

## Outbox manager (dashboard box and `jailbee outbox`)

> **Status: not yet run — needs a rig with host `jb net loose` for image
> pulls.** The steps below are derived from the code
> (`dashboard/tui/outbox_box.py`, `outbox_app.py`, `dashboard/outbox.py`,
> `dashboard/outbox_flow.py`) and have not been driven in a pty. Real
> publication to GitHub is a host check: a container's `gh` is read-only, so
> the rig can only get as far as the plan and the cancel.

Needs a disposable Incus rig with two running containers, `a` and `b`, of one
repo, and the terminal dashboard. Drive it in tmux on a **private socket**
(`tmux -L outbox-rig`, size set with `new-session -x 140 -y 40`); never run
`tmux kill-server`, which would also kill the session you are working in.
Send arrow keys as `ESC [ B` (`tmux send-keys -H 1b 5b 42`), not `ESC O B`:
the dashboard's input routing does not read the application-mode form.

### Seed two containers

Stage proposals with the `jailbee-pr-review` and `jailbee-issue-management`
skills' commands (formats: `docs/skills/*/references/manifest-schema.md`),
run inside each container with `jailbee exec <container> -- sh`. Both kinds are
staged over the broker socket into the host outbox store.

1. In container `a`, stage a review with `jailbee pr review add <N> --file P
   --line L --body ...` twice, then `jailbee pr review submit <N>`: `<N>` is a
   real open PR of the origin. Add a reply with `jailbee pr reply <N> --to
   <comment_id> --body ...` (a real `comment_id`) and a general comment with
   `jailbee pr comment <N> --body ...`.
2. In container `b`, stage an issue proposal with `jailbee issue create` (`--title`,
   `--body`, `--label`) and a dependent comment on it. Add a second, independent
   `jailbee pr comment <N> --body ...` so `b` shows both kinds.
3. `jailbee outbox ls`. Expected: both containers, `a` with three PR
   proposals, `b` with one issue and one PR proposal.

### Dashboard box

Run `jb dashboard` (terminal at 140 columns).

1. Select `a`, press Enter. Expected: its menu has an `Outbox` entry (offered
   on running containers unless both outboxes are known empty). Choose it.
   Expected: a box titled `Outbox · a` with the proposal tree on the left and
   a preview on the right, side by side (content width at least
   `SIDE_BY_SIDE_MIN_COLS` = 110). The frame hint reads
   `↑/↓ move · Enter open · Space mark · d delete · p publish · X clear ·
   v view · f full screen · m manifest · r refresh · Esc close` (entries drop out
   for abilities the container lacks).
2. Move to `001-review.json` and press Enter (or Right). Expected: the review
   expands to its action and the two inline comments; the preview follows the
   cursor row (whole proposal, action, or one comment with its path and line).
   Left collapses. `m` swaps the preview to the raw manifest, `m` again back.
3. Narrow the terminal to 60 columns (`tmux resize-window -x 60`). Expected:
   the preview no longer sits beside the list. The list fills the box; `v`
   shows the preview in place of the list and `v` again brings the list back.
   Widen to 140 again and both panes return.
4. Expand the review, put the cursor on the first inline comment, press `d`.
   Expected: a question `Delete from the outbox?` in the preview area, its
   lines naming the comment, choices `No` (selected) and `Yes, delete`. Down,
   Enter on `Yes, delete`. Expected: the status line reads `Deleted 1 from the
   outbox.`, the review now has one comment, and `jailbee outbox show a
   pr/001-review.json` agrees.
5. `Space` on `002-reply.json` and on `003-general.json` (a mark shows on the
   row; the cursor moves down), press `d`. Expected: one question covering
   both proposals. Choose `Yes, delete`. Expected: both vanish from the tree
   and from `jailbee outbox ls a`.
6. Put the cursor on the remaining review and press `p`. Expected: a
   `Publish 001-review.json?` question whose lines are the plan (target PR,
   the action list), with choices `Publish`, `Publish as draft review — only
   you see it until you submit it on GitHub`, and `Cancel` (the last is the
   default; the draft choice only appears when the plan says it is
   draftable). Choose `Cancel`. Expected: the question closes, nothing is
   posted, the proposal is still listed. **Do not choose Publish in the rig**:
   the container's `gh` is read-only and publication is a host check.
7. Press `X` on a row of `a` (needs an available container). Expected: a
   `Clear the outbox of a?` question listing what would be deleted, choices
   `No` (selected) and `Yes, clear N`. Choose `No`. Expected: nothing
   deleted.
8. `Esc` closes the box and returns to the dashboard rows. Esc inside an open
   question cancels the question only.

### `jailbee outbox`

1. Run `jailbee outbox` from the repo (140 columns). Expected: the box fills
   the screen with `a` and `b` and their proposals in one tree; the bottom
   hint reads `q quit  Space mark  d delete  p publish  X clear
   v view  f full  m raw  a all repos  r refresh`. `Space`, `d`, `v`, `m` and `p`
   behave as in the dashboard; `f` opens the preview full screen (scroll with
   the arrows/PageUp/PageDown, `f` or Esc returns with the cursor kept).
2. Press `a`. Expected: the scope widens to every registered repo (`a all
   repos` toggles), the list reloads; press `a` again to return to this
   repo. With a named container (`jailbee outbox a`), `a` toggles between
   that container and the repo.
3. Press `r`: the listing reloads. Press `q`: the app exits 0 (Ctrl-C does
   too, unless a question is open, in which case it cancels the question).
4. Read-only over SSH: from a client of the remote SSH service run
   `ssh <host> outbox`. Expected: a yellow line `Read-only over SSH: use
   explicit `jailbee outbox drop` / `outbox apply` commands.`; the
   mutation keys do nothing but a message, and listing still works (`r`).
   `--all-repos` is refused read-only.

### Cleanup

```bash
jailbee destroy a --force; jailbee destroy b --force   # rig containers
tmux -L outbox-rig list-sessions 2>/dev/null           # then kill only that session
tmux -L outbox-rig kill-session -t <name>
sudo systemctl stop incus incus.socket
pgrep -a tmux                                          # no stray -L outbox-rig server
```

Never `tmux kill-server`. The private socket vanishes with its last session.

## Web dashboard browser tests

The browser gate runs from the checkout, without Incus or live agents:

```bash
make web-test        # the browser app's Vitest suite
make web-e2e         # builds the app, then drives the real server in Chrome
```

Expected: both pass; `make web-e2e` ends with a `N passed` line. Failure
traces and screenshots land in `_build/e2e-results/`. The suite logs in with a
PIN and with a virtual FIDO2 key (no physical key needed), walks the front
page, sessions, transcripts, settings, the e-ink profile and the recorded
corpus, and fails on any console error, page error or CSP violation. The
separate **Web dashboard** GitHub Actions workflow runs both on web-related
pull requests and `main`/`dev` pushes (or manual dispatch) and uploads browser
failure evidence. See the
[testing guide](web-dashboard.md#testing-from-a-checkout).

To render your own Claude sessions and get a report of what breaks, run
`make web-e2e-sweep CLAUDE_HOME=~/.claude` on the host; see
[Sweeping your own sessions](web-dashboard.md#sweeping-your-own-sessions).
The report lands under `.local/web-e2e-sweep/`.

## Re-recording the web transcript corpus

`tests/fixtures/transcripts/claude-corpus/` is a fixture Claude home of
genuine Claude Code sessions, recorded on a toy repository. Re-record it when
Claude Code's transcript format changes. Needs a logged-in `claude`, and
spends a little quota (haiku):

```bash
make web-corpus
git diff --stat tests/fixtures/transcripts/claude-corpus/
```

Expected: one `  <session>: <prompt>` line per scripted step, then
`corpus written to ...`. A `shapes not captured:` line names the shapes
(tool call, failing tool call, long output, Markdown, subagent, thinking,
interruption, compaction) this Claude version did not produce; `corpus.json`
lists them under `missing_shapes`. The recorder uses a temporary HOME while
sharing the logged-in Claude config directory. It deletes its raw sessions,
project entry in `$CLAUDE_CONFIG_DIR/.claude.json` (or `~/.claude.json`
without an override), and shell snapshots attributable to its session ids or
temporary recording directory (its no-op hook directory is on the snapshot's
`PATH`), including after a failed run. Other sessions' snapshots are
left alone. Config cleanup re-reads the latest file and replaces it atomically;
unrelated settings are kept. Cleanup errors are reported after attempting the
remaining actions, without replacing an original recording error.

The normaliser keeps only known nested transcript fields (including common tool
inputs) and redacts effective git author/committer identities as complete names
(including environment and system config), short (under five characters) user
and host names in identity, home-path, shell-prompt (`user@host:~`, `host:~`)
and `ssh host` contexts, and credential-shaped strings. Paths under the temporary
HOME become `/home/user`. Words in a name are not individually redacted:
`Will Read` must not erase the `Read` tool, nor `dev` erase `/dev/null` or
`npm run dev`. The leak gate is stricter than the normaliser: it finds every
host, user, container and account name of five or more characters anywhere,
even inside another word (`claude-<user>-1000`), and each git name word of five
or more characters that is not a tool or command name; short names also in any
`@host`, `user@` or `host:` form. A hit stops the
recording; edit the prompts or the identity rather than loosening the gate.
The leak gate allows `/work/toy`, `/home/user`,
`/work/claude-tmp`, system executable directories and `/dev/null`; HTTP(S) URLs
are not host paths. Other absolute paths, Windows drive/UNC paths and named
homes (`~name/`) are rejected. Identity fields must use toy placeholders;
`cwd` may name a subdirectory of `/work/toy`, and standard Claude co-author
trailers with `noreply@anthropic.com` are allowed. Generic hex blobs of 40 or more
characters and base64 blobs of 48 or more characters are treated as secrets.
The ordinary suite applies the same fixed deny list without needing the
recording host's identity. Still read the diff before committing: it is public,
and a shape scan cannot identify an arbitrary person's name in prose without
an identity field. `uv run pytest tests/test_web_corpus.py` checks the committed
files again.

## Orchestration broker (real host)

Use a disposable rig, a registered repo, a running container `<c>`, and an
optional mount `<m>` declared in the repo config. Upgrade only with no
orchestration in progress; old file waiters and unread messages are not carried
over. These socket-based steps replace the earlier file-transport test.

On the host grant `<c>` one child slot and check the broker:

```bash
jb orchestrate grant <c> --children 1 --mount <m> --allow destroy
jb orchestrate show <c>
systemctl --user status jailbee-broker
```

Inside `<c>`, check `jailbee inbox grant`, then spawn two children using
`jailbee inbox send spawn --branch child-a --mount <m> --text "Create and commit hello-a.txt"`
and `jailbee inbox send spawn --branch child-b --new --text "Create and commit hello-b.txt"`.
Use `jailbee inbox ls` and `read <id>` to check that the first starts and the
second queues. On the host `jb ls` should show only the first child. Stop it
with `jailbee inbox send stop --child child-a --wait` and verify the second
starts. Spawn against a nonexistent base with `--new --base no-such-branch`
and verify refusal and no new container. Check an ungranted mount, an existing
branch, a non-child stop and a restart of a running child are refused.

If `child-a` has unimported commits, `jailbee inbox send destroy --child child-a
--wait` is refused; `--force` permits destruction. In `child-b`, send a question
with `jailbee inbox send message --kind question --text "which file name?"`.
In `<c>`, use `jailbee inbox wait`, `ls`, and `read <id>`, then reply with
`jailbee inbox send message --to child-b --reply-to <id> --text "hello-b.txt"`.
Verify the child receives the reply and its `in_reply_to` points to the question.
With no unread messages, leave a child `jailbee inbox wait --timeout none`
running for over 10 minutes, send it a message, and verify prompt wakeup. After
Ctrl-C, a new waiter must not exit 2.

Have the child commit and send `jailbee inbox send message --kind done --text
"finished" --wait`. Verify the orchestrator receives the done report with the
imported ref and SHA. Test explicit `jailbee inbox send import --child child-b
--wait`, then stop and destroy the child without force. Inspect broker logs for
tracebacks, revoke the grant and destroy the disposable containers.

## Claude inbox follower plugin (real host)

This checks the packaged Claude Code monitor and managed-settings mount on a
real host. Use a disposable registered repo, an orchestrator container `<o>`
with a grant and a child `<c>` spawned from it, Claude Code installed in the
child, and a private tmux server (never interact with the user's ordinary tmux
server). Use a fake inbox message for delivery checks. A Haiku interactive smoke
session may incur normal API usage; avoid live paid task work. The spike has
passed the >30-minute follower runtime check, and the packaged monitor has
passed idle wake, mid-turn delivery, resume and Stop-hook checks using
`--plugin-dir` in `.local/spikes/inbox-follower-135-live/RESULTS.md`. The managed
mount, empty shared Claude directory and trust-mode startup checks remain owed
on the host.

1. **Apply and inspect mounts.** Run `jb apply` and restart `<c>` if prompted.
   On the host, inspect `incus config device show <c>`: expect a read-only
   `claude-managed-settings` mount at
   `/etc/claude-code/managed-settings.d`, independent of whether
   `agent_instructions` is enabled. Inside `<c>`, confirm the directory contains
   `50-jailbee.json`, the marketplace path points to
   `/opt/jailbee/app/current/jailbee/claude_marketplace`, and the package holds
   `jailbee/.claude-plugin/plugin.json`, `jailbee/monitors/monitors.json` and
   `jailbee/hooks/hooks.json`.
2. **Fresh Claude state.** Start an empty shared Claude directory for the
   container and launch Claude Code interactively in the private tmux session.
   Do not use `-p`, headless mode, or a permission-bypass flag. The JailBee
   marketplace and plugin should load from managed settings without a user
   `claude plugin install` step. Check that Claude starts normally under
   workspace trust. Also test with host `agent_instructions: false` in
   `global.yaml`: the managed plugin remains available without the separate
   global-agent instructions mount.
3. **Idle and mid-turn delivery.** Have the child wait for inbox messages. Send
   a fake message from its orchestrator. Expect one short `JailBee inbox`
   notification while Claude is idle, then check `jailbee inbox ls`: the item
   remains unread until explicitly handled with `jailbee inbox read <id>`. Send
   another message while Claude is in a safe, non-mutating tool call; expect it
   to arrive when the call returns. Confirm the notification names the id,
   sender and kind, contains only a short excerpt, and includes the read command.
   Leave the packaged monitor running for at least 30 minutes and confirm it
   stays connected without duplicate noise.
4. **Stop safety net.** With the monitor present in Claude's background task
   list, ending a Child turn is allowed. In a controlled test, stop the follower
   and end a Child turn: the Stop hook should block once and direct the agent to
   arm `jailbee inbox wait --timeout none` with `run_in_background`. A second
   stop attempt must not loop. Missing task-list input and an Orchestrator role
   should not block.
5. **Resume after container restart.** Start a monitored session, restart the
   child through `jailbee inbox send restart --child <c> --resume last`, and
   resume it. Expect the SessionStart context to explain that pre-restart
   background processes are gone and the follower restarted; send a message
   while it was down and verify the unread message is announced after resume.
6. **Cleanup and host follow-up.** End the session and remove only the private
   tmux server/session and disposable Claude data. Do not touch the user's
   Claude configuration. Record whether the managed drop-in loaded, whether the
   empty shared directory worked on first start, and whether trust-mode startup
   worked without bypass permissions.

## Background work across /compact (live Claude Code)

Which background work survives a same-session `/compact`, and what the harness
writes while it happens. The results decide what the
[compact idle guard](orchestration.md#background-work-during-a-checkpoint) allows
([issue 282](https://github.com/VRTFinland/jailbee/issues/282),
[issue 283](https://github.com/VRTFinland/jailbee/issues/283)). Repeat the
experiment when a new Claude Code version changes its transcript, and refresh
the fixtures in `tests/fixtures/transcripts/claude-compact-survival/`, which
`tests/test_claude_compact_survival.py` replays.

### Recipe

It needs a logged-in Claude Code and costs model calls: use Haiku.

1. **Isolate the session.** Create a throwaway directory outside any repo. Start
   Claude from a clean environment (`env -i` plus `HOME`, `TERM`, `PATH` and the
   proxy variables) with `CLAUDE_CONFIG_DIR` set to an empty directory and
   `CLAUDE_SECURESTORAGE_CONFIG_DIR` to the real login. The session is then
   absent from the shared `~/.claude`, so the broker does not see a second
   session in the container.
2. **Neutralise JailBee.** Managed settings load the JailBee plugin whatever the
   config directory. Put a stub `jailbee` first on `PATH`: `inbox follow` runs
   `tail -n0 -F <file>` and everything else exits 0. The session then has a live
   monitor, as a real child does, but cannot reach the inbox.
3. **Use a private tmux server**, and end it with
   `tmux -L compact-probe kill-server`. Never omit `-L compact-probe`.

   ```bash
   tmux -L compact-probe new-session -d -s p -x 160 -y 50 \
     'claude --model haiku --dangerously-skip-permissions'
   ```

   Send input as the broker does: `load-buffer`, `paste-buffer -pr`, then
   `send-keys Enter`.
4. **Make the work controllable.** The background command prints a value nobody
   else knows, once released:

   ```bash
   #!/bin/bash
   # hold.sh <key>
   n=$(od -An -N4 -tx1 /dev/urandom | tr -d ' ')
   until [ -e "state/$1.go" ]; do sleep 0.1; done
   echo "RESULT-$1-$n"
   ```

   Ask for `bash hold.sh B` through Bash with `run_in_background`, for a
   background subagent that runs `bash hold.sh S` in its foreground, or both.
   Ask Claude to end its turn without waiting. For a subagent that makes several
   tool calls, list `bash hold.sh S1`, `S2` and so on as separate steps, and
   optionally a Write after each. Release one step at a time, or one every two
   seconds, but hold the last until the continuation has been answered.
5. **Record** `sessions/<pid>.json`, the transcripts (a subagent has its own
   under `subagents/`), the process tree and `capture-pane` against one clock,
   at least every 100 ms.
6. **Run each case** after one long answer, so there is something to compact:
   - *After:* submit `/compact`, wait for `compact_boundary`, send a
     continuation while the work still runs, release the work, wait for its
     notification, then send another continuation.
   - *During:* release the work about 1.5 s into the compaction. Send the
     continuation after the woken turn, and in a second run (*race*) as soon as
     the boundary appears.
7. **Check delivery in the transcript**, not in the model's answer: exactly one
   `<task-notification>` per `tool-use-id`, in the session that started the task.

### Results: Claude Code 2.1.357, Haiku, 2026-12-24

Twenty-four sessions held 28 background tasks. All 28 finished and notified the
session that started them exactly once. The session ID and process never changed.

| Case | Completes | Runs | Retained fixture | Work survived | Notified | Continuation without wake-up | Continuation after wake-up | Verdict |
|---|---|---|---|---|---|---|---|---|
| Idle control (monitor only) | n/a | 1 | `idle` | n/a | n/a | yes | n/a | safe |
| Background Bash | after | 2 | `bash-after` | yes | yes | yes | yes | safe |
| Background Bash | during | 2 | `bash-during`, `race` | yes | yes | race | yes | safe, but yield to the woken turn |
| Background subagent | after | 2 | `subagent-after` | yes | yes | yes | yes | safe |
| Background subagent | during | 3 | `subagent-during` | yes | yes | race | yes | safe, but yield to the woken turn |
| Subagent, more tool calls after the boundary; with a Bash in two runs | after | 5 | `subagent-steps`, `subagent-stream`, `both-steps`, `both-stream` | yes | yes | yes | yes, in the four retained runs | safe |
| Both | after | 2 | `both-after` | yes | yes | yes | yes | safe |
| Both | during | 3 | `both-during` | yes | yes | race | yes | safe, but yield to the woken turn |
| Monitor event (inbox stub) | during | 1 | none | yes | yes | not run | yes | unverified |
| Both, automatic compaction in a turn | after three; the subagent during a fourth | 1 | `automatic`, cut short | yes | yes | not run | not run | unverified |

Two more sessions, without background work, covered queued input
(`queued-input`) and `/compact` typed into an active turn (`compact-in-turn`).

**What the repository can prove.** Fifteen of the 24 sessions are retained,
one per fixture named above. The other nine are gone. The totals in this section
(24 sessions, 28 of 28 tasks, 15 of 23 compactions, 1 of 3 races) and every
"yes" or "race" without a fixture (only the Bash race is retained) are what was
noted during the experiment; they cannot be checked from the repository. The same goes for
every count over real transcripts below, such as the 1,477 transcripts, their 13,067 to 13,116
turn ends and 745 snapshot repeats, and the 5,951 notifications: they come from private
sessions, and only the numbers were kept. A
single run without a fixture is therefore unverified, whatever its outcome.

"Safe" means that `/compact` submitted **at a safe main prompt** does not stop
the work or lose its notification, under the conditions tested here; see the
limitations and the uncovered conditions. The guard allows a background Bash and a
background subagent, and nothing else that runs.

**A subagent that keeps working.** Four runs were made for this case, all four
are retained, and they agree. The fifth, an earlier one, has no fixture. In the
`steps` runs the subagent made two Bash calls before `/compact` and two after
the boundary. It was waiting inside a call during the compaction and while the
continuation was answered. In the `stream` runs it alternated Bash and Write, 32
calls in all, and did not pause: 23 and 21 of them came after the boundary, and
one and two during the turn that answered `CONTINUED-1`. Every call got its
result, and the subagent then finished and notified the session once. The Bash
also notified once: in `both-steps` its notification was folded into the turn
that the subagent's had started, and in `both-stream` it started a turn while
the subagent was still working. What the calls do to the main transcript is
described under the limitations.

When work finishes during the compaction, its notification starts a turn right
after the boundary, so a continuation without a wake-up cannot be tested there.
*Race* means the continuation was
sent at the boundary while the notification was starting a turn. Nothing was
lost, but the continuation was queued. In one of three runs it got its own turn
afterwards. In the other two it was folded into the woken turn, and the model
answered the continuation rather than the notification. `race.jsonl` is one of
those two: the continuation is enqueued, removed as `absorbed_mid_turn` and
attached to the woken turn, whose only answer is `CONTINUED-1`.

**Yield to the woken turn.** If a notification was enqueued after the last turn
end, even if it has been dequeued since, a woken turn is coming. The broker then
sends no continuation at all, also not after that turn: the agent is already working. An empty queue at the boundary is not enough: in every *during* fixture
the `dequeue` comes before the boundary and the notification's `user` record
some time after it. In between, no turn is visible, `latest_compaction` can
already confirm the compaction, and `subagent-during` had status `shell`. A
continuation sent earlier is not lost, but it can replace the answer to the
finished work, and it may never get a turn of its own to wait for.

In one *both, during* run without a race, both notifications arrived but the
model answered only the Bash one. Delivery is safe; acting on every notification
is up to the model.

The automatic case is unverified because it is a single run with an artificially
low limit, which also made Claude Code stop the turn for repeated compaction.
`automatic.jsonl` ends just after the second boundary, where
`task_status` still lists both tasks as `running`. It shows that they outlived
two compactions, not that they completed or notified the session.

### What the fixtures keep

Sanitizing cut the records down to what today's parsers read:

- Prompts, answers, tool output and summaries are `[redacted]`, except fixed
  markers such as `CONTINUED-1`. Tool inputs keep at most `run_in_background`.
- `api-request*` and `tools-used` records keep little more than their type:
  `sessionId`, and in some a time and version.
- Attachments keep only their type, except `task_status` and `queued_command`.
- `<case>.agent.jsonl` is the subagent's own transcript, kept only for the
  `steps` and `stream` cases. It also keeps `agentId` and `stop_reason`, and
  `agent_records` in `observations.json` counts its records at each moment.
- In the same cases a `file-history-snapshot` keeps `hasUntrackedChanges` if it
  had it. The older fixtures lost that field.
- Notifications keep four tags: `task-id`, `tool-use-id`, `status` and a redacted
  `summary`.

The fixtures therefore prove which records come in which order and how they link.
They do not prove that a parser tolerates the full payloads, their size or their
other fields.

### What each state looks like

| State | Transcript | Session `status` | Pane |
|---|---|---|---|
| Safe main prompt | Last turn's `system/turn_duration`, then only metadata. Necessary, not sufficient: see the queued `/compact` below. A working subagent can add a `file-history-snapshot`. `pendingBackgroundAgentCount` counts running subagents; a background Bash is not counted | `shell` with a Bash or monitor, `idle` with neither (seen only before the first prompt); **`busy` while a subagent runs** | Prompt without a spinner. `1 shell, 1 monitor still running` with a Bash, `Waiting for 1 background agent to finish` with a subagent. The box may show a suggested prompt that nobody typed |
| Active turn | `user` or `assistant` records after the last `turn_duration` | `busy` | Spinner; `esc to interrupt` in the footer, but not while the input box holds text |
| Queued user input | `queue-operation` `enqueue`. Then `remove` and a `queued_command` attachment if folded into the running turn, or `dequeue` and a `user` record with `promptSource: queued` if it gets its own | `busy` | `Queued` under the message |
| Delivered notification | `enqueue`, `dequeue`, then a `user` record with `origin.kind: task-notification`; `remove` and `queued_command` if folded | `busy` | `Background command ... completed`, `Agent ... finished` |
| Compaction started | Only a `file-history-snapshot`; no record names the compaction | `busy` | `Compacting conversation…` |
| Compaction completed | `system/compact_boundary`, summary, command echo, attachments. `task_status` attachments list running tasks, and a subagent that just finished as `completed` | Its value before the compaction if nothing was queued. With something queued it can differ: `shell` before and `busy` after in `bash-during`, `race` and `queued-input`, `busy` before and `shell` after in `subagent-during`. In `race` and `queued-input` the next turn had already begun | `Compacted` |
| Manual | `compactMetadata.trigger: manual`, with the `/compact` echo | as above | `❯ /compact` |
| Automatic | `trigger: auto`, no echo; the turn goes on | stays `busy` | No `/compact` line |

`/compact` typed into an active turn is queued and runs when that turn ends.
Between the two, `status` was `shell` for about half a second.

**That queued `/compact` can look like a safe prompt.** In `compact-in-turn.jsonl`
it is enqueued (record 9) and dequeued (record 15) before the `turn_duration`
(record 17), so no queue record follows the turn end. Given the first 17 records
and status `shell`, nothing after the turn end refuses. At 18 records the
`file-history-snapshot` does. It was not observed
whether the disk and the status were ever in the 17-record state together: the
first sample with status `shell` already held 18.

- **The guards read the queue before the turn end** (`input_pending`). They refuse if
  an `enqueue` in the last turn is
  unsettled, or if a `dequeue` has no `user` record between it and the turn end; a
  tool result does not count as one. A completed `/compact` settles its own `dequeue`.
  Among the retained turn ends only this one has such a `dequeue`; the woken
  turns also begin with one, but their `user` record follows it. Use file order:
  the `dequeue` carries a later timestamp than the `turn_duration` after it.
- **Only the last turn counts.** Claude Code loses removal records, so a count
  over the whole session would block for ever. Of 13,067 turn ends in 1,477 real
  transcripts (2026-12) the check refuses 385. In 342 the next turn began within
  5 seconds. The other 43 (0.3%) were false refusals, which lasted until the next turn
  end: 2.5 minutes in the median, 38 minutes at most.
- **Input queued two turns back is not seen.** If two inputs were queued in one turn and the
  first has just had its own turn, the second is unknown until its `dequeue` is on
  disk. Beside a subagent the `busy` status does not reveal it either, so `/compact` can
  be typed then and run after that input. Of 13,112 real turn ends, none was such a case.
- **The compact guard reads the whole last turn**, up to 16 MiB, and refuses a longer
  one. Of 13,116 real turns 579 exceeded 1 MiB and 7 exceeded 16 MiB. The restart check
  reads 1 MiB at most and accepts a longer turn.

### Limitations and findings for the guards

- **2.1.357 writes an `api-request-route` record at rest.** It followed 15 of
  the 23 manual compactions, including every one with nothing queued, and
  can follow a turn end. `TRAILING_METADATA_TYPES` lists it, so that
  `latest_compaction` finds those compactions. An unlisted record type after a turn
  end or a compaction hides it until the type is classified.
- **`status` cannot prove a safe prompt.** It is `busy` both in an active turn
  and at a prompt with a running subagent. The transcript's turn end tells them
  apart.
- **A turn end can hide a `/compact` that is about to run**; only the queue records
  before it show that, as described above.
- **The turn end does not count a background Bash.** The process tree and the
  pane show it, as does `task_status` after a compaction.
- **The pane is not proof either.** An empty-looking prompt can hold a suggested
  prompt, and typed text hides `esc to interrupt`. It does tell what the input box
  holds: see [below](#what-the-input-box-shows).
- **A subagent's own tool call can append a `file-history-snapshot`** after the
  main turn end. The same record opens a prompt or a compaction, so alone it is
  read as unknown. It came at two points while the main prompt was at rest:
  - *After the turn end*, before `/compact`, in `subagent-steps` and
    `subagent-stream`. In the two runs with a Bash the snapshot had been repeated
    before the turn end.
  - *After the finished compaction* in both `steps` runs, from the first call after
    the boundary. In the `stream` runs it came during the compaction.
- **Such a snapshot repeats an earlier one.** In the four retained runs with a
  working subagent, each prompt that ran while tools were called (the task, the
  `/compact` and the continuation) got exactly one repeat. In the two runs
  with a Bash, the task's repeat came before the turn end, so the session's own
  call may have caused it. The repeat has the `messageId` of that
  prompt's first snapshot and `hasUntrackedChanges: true`. After a turn end or a
  finished compaction, that `messageId` names a record already in the transcript.
  A snapshot that opened a prompt or a compaction named one not yet there. The
  repeat *during* a compaction also names a record not yet there.
- **The compact guard passes over a proven repeat only** (`SnapshotRepeats`): the
  message and an earlier snapshot of it are in the transcript, `hasUntrackedChanges` is
  true, and the last turn end counts a running subagent. In 1,477 real transcripts all
  745 repeats had these marks and no opening snapshot did. A repeat without the
  field refuses; a working tree without untracked changes was not tested. The restart
  check passes over none. In the turn that sends a checkpoint the first tool call, often the
  checkpoint itself, writes the same repeat; there it needs no running subagent.
  The only other record type added at rest while a subagent worked was `tools-used`, which
  `TRAILING_METADATA_TYPES` lists.
- **An idle status is not enough, before or after the boundary.** With work that finished
  during the compaction, `status` was once seen as `shell` for about 250 ms
  before the queued notification started its turn. An `enqueue` between the turn end and
  the boundary reveals it.
- **A finishing subagent can look idle before it notifies.** In both `stream`
  runs one sample had status `shell` while the subagent's last record and its
  notification were not on disk yet; the samples before and after it, 80 to
  140 ms away, were `busy`. The guard therefore requires
  `busy` with a positive `pendingBackgroundAgentCount`, and treats `shell` with one as a
  turn about to start.
- **The subagent's own transcript shows that it has finished** before the status
  does: its last record is an answer, not a tool call or a result. Across 5,951 real
  notifications the `enqueue` came 52 ms after it in the median, 222 ms at the 90th
  percentile and over 60 s at the 99th. The guard refuses then. The moment between its
  last read and the Enter key stays open.
- **The records name every running subagent.** At 5,944 real turn ends with a
  count, the launches without a notification were as many in 98%, fewer in the rest and
  never more. The guard refuses when they differ.
- **A command shell's output file is named by its task id**: `/proc/<pid>/fd/1` of a
  Bash command is `.../tasks/<id>.output`, and a background command's record has that id. A
  command that a subagent waits for has such a file too, but no record names it. A
  Monitor's output goes to a socket. Seen on 2.1.357; the guard matches shells to
  records this way.
- **Completion evidence is short-lived.** `latest_compaction` reads nothing once
  the next turn has begun, so a woken turn can hide a compaction that did finish.
- **Conditions not covered, which a guard must not assume safe:**
  - work that completes between the guard's check and the paste of `/compact`, or
    right at the boundary;
  - work that completes at any other point of the compaction than the one tested:
    it was always released about 1.5 s in;
  - `/compact` queued into an active turn while background work runs:
    `compact-in-turn` had none.
- Also not covered: other models and versions, Workflows, remote tasks, teammates, background MCP calls, a subagent that compacts itself, and
  automatic compaction at a real context limit (the limit was lowered with
  `CLAUDE_CODE_AUTO_COMPACT_WINDOW` and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`).
- The monitor event has no fixture. Its records were noted to match the other
  notifications, which cannot be checked here.
- The stub replaced the JailBee monitor and hooks, so the real plugin was not
  exercised across a compaction.

### Failed compactions and local commands: Claude Code 2.1.358, Haiku, 2026-12-24

One more isolated session, without background work, recorded what `/compact` leaves behind
when it does not compact, and what other commands do around a compaction. The fixtures are
in `tests/fixtures/transcripts/claude-compact-commands/`; `tests/test_claude_submitted.py` reads them.

| Input | Records | Fixture |
|---|---|---|
| `/compact` in a new session, or right after a compaction: `Not enough messages to compact.` | caveat, `/compact` command, then `system/local_command` with `<local-command-stdout>`; no boundary | none, same shape as `canceled` |
| `/compact`, then Esc: `Compaction canceled.` | the same | `canceled` |
| `/compact` with the network cut: `Error during compaction: API Error: ...` | the same with `<local-command-stderr>` and `commandOutcome.kind: failed` | `error` |
| `/compact` that completes | boundary, summary, caveat, command, then a `user` record with `<local-command-stdout>` | `context-queued` |
| `/context` queued during the compaction | `enqueue` without its text, `dequeue`, the compaction, then command and output as `system/local_command`, and a `user` record with `isMeta` | `context-queued` |
| `/model haiku` at rest | caveat, command and output as `user` records | `context-queued` |
| `/model haiku` during the compaction | none | none |
| A message queued during the compaction, then taken back with Up | `enqueue`, `popAll`; the text is in the input box again | `taken-back` |

- **An output linked to its command by `parentUuid` proves that a command started no turn.** A command
  for the model (a skill) has no such record; its `user` record begins with
  `<command-message>`, and a turn follows.
- **The command record carries the time at which it was entered**, but is written with its output.
- To cut the network, let the session use a local relay in front of the proxy, set
  `CLAUDE_CODE_MAX_RETRIES=0`, and close the relay's connections about 1 s into the compaction.

### What the input box shows

Claude Code 2.1.358, Haiku, tmux 3.6, 2026-12-24

Text typed by the broker joins whatever the input box holds: with `please do not del` typed and
not sent, `/compact` arrived as the user message `please do not del/compact`. Two more
isolated sessions (the recipe above, `tmux -L draft-probe`), one with the default and one with
the `fullscreen` renderer, recorded how the box looks. The guard reads the same command
right before it types:

```bash
tmux -u display-message -p -t %1 '#{cursor_flag} #{cursor_x} #{cursor_y}' \; capture-pane -p -e -t %1
```

| Box | Captured | Verdict |
|---|---|---|
| Nothing typed | `❯`, a no-break space, nothing else; the cursor in column 2 of that row | empty |
| Suggested prompt or start-up hint that nobody typed | the same, then text that is wholly faint (SGR 2) | empty |
| Draft | text that is not faint, also with the cursor moved to its start | draft |
| Several lines, wrapped text, a paste shown as `[Pasted text #1 +3 lines]` | the same; more rows between the two borders | draft |
| Only spaces or blank lines | the cursor has moved, or there are more rows | draft |
| A draft too long for the box | its first rows are gone, and with them the `❯` | draft |
| Draft stashed with Ctrl+S | looks empty; `draft stashed` above the box. It returns after the next submitted input, `/compact` included | stashed |
| A subagent's view | looks empty, but input goes to the subagent; `◯ main` below the box | refused |
| Shell mode, focus on the footer, transcript view, `/btw` | no `❯` in the cursor's row, or no visible cursor | unknown |

A running subagent, a session name or colour, another permission mode, a lost terminal focus,
tmux copy mode, a pane of 24 by 12 and a finished `/compact` do not change what an empty box looks like.
The captures are in `tests/fixtures/claude_prompt_2_1_358.json`, cut to the box and what is
below it; `tests/test_claude_prompt.py` reads them.

Limits:

- **Without colours (`NO_COLOR`) a suggestion looks like a draft** with the cursor at its start,
  so the guard refuses while one is shown.
- **A stash is not seen in a pane too narrow** for the notice that names it.
- **Text typed between the look and the paste** is still joined: one `incus exec` lies between them.
  Before a restart the gap is longer, since the last checks of the transcript follow the look.
- **A message taken back with Up may leave no record.** One queued into a running turn and
  popped at once left neither `enqueue` nor `popAll`. The transcript alone is therefore no
  proof of an empty box.
- Other versions, terminals and a screen reader mode were not tried. An unknown appearance
  refuses.

## Orchestration over the broker socket (real host)

Needs a real host with the broker running (`systemctl --user status
jailbee-broker`) and a container `<o>` holding a grant (`jb orchestrate grant
<o>`) with one child `<k>` spawned from it. Containers talk to the
broker over a per-container socket mounted at `/opt/jailbee/orchestration/`
(see [the transport](orchestration.md#transport-a-per-container-socket)).

1. Device. On the host: `incus config device show <o>` and `... <k>`. Expect a
   `jailbee-orchestration` disk device in each: `source` under
   `~/.local/state/jailbee/orchestration/sock/<uuid>.<random>` (a container
   set up by an older broker moves off `sock/<uuid>`, which is removed), `path:
   /opt/jailbee/orchestration`, `readonly: "true"`, `required: "false"`.
   A container with no orchestration role has none.
2. Traffic. In `<k>`: `jailbee inbox send message --kind note --text hi --wait`
   (exit 0, a `done` status), then in `<o>`: `jailbee inbox ls`, `wait`, `read
   <id>`. Expect the message.
   On the host, `jb orchestrate messages <o>` lists it (unread), and with
   `--all` after `read` it shows as read.
3. Broker restart. `systemctl --user restart jailbee-broker` while `<o>` runs
   `jailbee inbox wait --timeout 10m`. Expect the wait to survive: it
   reconnects and still wakes on a message sent afterwards. `jailbee inbox ls`
   works again once the broker is back.
4. Broker stopped. `systemctl --user stop jailbee-broker`; in `<o>` run
   `jailbee inbox ls`. Expect "the host broker is not reachable" and exit 4
   (`echo $?`), not a hang. Start the broker again.
5. Copies. A raw `incus copy <k> probe` is not one of Jailbee's own copies, so
   it keeps the device until the broker's next round (about 60 s when idle).
   Wait about 60 s after the copy, then `incus config device show probe` should
   show no `jailbee-orchestration` device. Do not start `probe` before that: a
   started copy with the device still attached would reach `<k>`'s socket. Do
   not start it in this test. Delete the copy.
6. Copy that holds the directory. Run `jailbee inbox wait --timeout none` in
   `<k>`. On the host `incus copy <k> probe` and immediately `incus start probe`,
   then in `probe` `cd /opt/jailbee/orchestration` in a shell left open (so the
   mount is busy). After the next round expect: a broker log line "mounted the
   socket of ... moved it to ...", `incus config device show <k>` names a new
   `sock/<uuid>.<random>` source and the old directory is gone on the host;
   `jailbee inbox ls` in `probe` fails (no reachable broker) even if the device
   is still listed or the mount lingers; the wait in `<k>` reconnects and still
   wakes on a message sent afterwards. Delete `probe`.
7. Copy found after a broker restart. Repeat step 6, but stop the broker
   (`systemctl --user stop jailbee-broker`) before the copy and start it once
   `probe` holds the directory. Expect the broker to log "removed the socket
   directory ... a copy mounted", `<k>` to be served from a new directory, and
   `jailbee inbox ls` in `probe` to fail.
8. Long state path. On a host whose `$HOME` is long (the socket path exceeds
   107 bytes), confirm the socket still comes up (`jailbee inbox ls` works in
   `<o>`) and `incus config device show <o>` names the long directory.
9. Snapshot restore to an old generation. Use a disposable orchestrator `<o>`.
   Record `incus config device get <o> jailbee-orchestration source` as G, then
   `incus snapshot create <o> socket-generation`. Revoke its grant with
   `jb orchestrate revoke <o>`, wait for the broker to remove its socket, and
   re-grant it with `jb orchestrate grant <o>`. Wait until its device names a
   fresh generation H and `jailbee inbox ls` works inside it; confirm G is
   deleted on the host. Keep the broker running throughout the rest of this
   check. Run `incus snapshot restore <o> socket-generation` (stop/start the
   disposable container if Incus requires it). The restored snapshot carries
   the same uuid and grant but names G again. After the next active broker
   round (5 seconds plus the round's work), its device must name H again and
   `jailbee inbox ls` must work without restarting the broker. Confirm H did
   not rotate unnecessarily, then delete the test snapshot.
10. Container reboot. Record `<k>`'s device source and the broker's process ID.
    Restart `<k>` through `<o>` with `jailbee inbox send restart --child <k>
    --wait --until done`, then send a message from `<k>` to `<o>` and read it.
    Repeat with host-side `jb restart <o>` and `jb stop <o>` / `jb start <o>`;
    `jailbee inbox ls` must work after each boot without restarting the broker.
    Verify the device source and broker process ID did not change. In the
    container's `/proc/1/mountinfo`, the device is mounted under `/opt`, not
    hidden beneath `/run`'s tmpfs.
11. Legacy mount migration. On a disposable served container, set the device's
    `path` back to `/run/jailbee/orchestration` with `incus config device set
    <o> jailbee-orchestration path=/run/jailbee/orchestration`, leaving its
    `source` unchanged. After the next broker round, expect `path` to be
    `/opt/jailbee/orchestration` again with the same source and
    `jailbee inbox ls` working. Repeat with the legacy path set while the
    container is stopped, then start it and wait for the broker to migrate it.
    Neither test needs an image rebuild or `jb apply`.

### Broker state database migration (real host)

Run on a disposable host with legacy durable host state present and no
orchestration in progress. File-transport unread messages and waiters are not
imported. Do not
simulate corruption in valuable live state. Back up state before upgrading; the
first use of each state area lazily imports it into `broker.db`, so starting the
broker alone may not migrate every area.

```bash
state="${XDG_STATE_HOME:-$HOME/.local/state}/jailbee/orchestration"
backup="$(mktemp -d "${TMPDIR:-/tmp}/jailbee-state-backup.XXXXXX")"
systemctl --user stop jailbee-broker
mkdir -p "$backup"
tar -C "$state" --exclude='./sock' -cf "$backup/orchestration.tar" .
# Upgrade/install the new code, then start the broker.
systemctl --user start jailbee-broker
```

Exercise the queue, watch/supervision, journal and
publication paths that have legacy inputs, so each state area is accessed.
Then check the migrated state:

- Check the queue still contains the same spawn/restart requests and
  reservations; watched children remain supervised; and publication in-flight
  recovery, known/accepted request deduplication, hourly budget and results are
  unchanged. Use the normal orchestration status/messages and broker logs, plus
  inspect `broker.db` with SQLite read-only if needed.
- For each accessed legacy state area, confirm successfully imported inputs
  have a `.migrated` counterpart. Corrupt inputs are warned about and retained
  as `.corrupt`; unreadable inputs that cannot be read or renamed are warned
  about and retained for retry. Database write failures must fail closed.
  For the journal, valid entries before a torn final line are imported and the
  source is migrated with a warning; a wholly malformed journal is quarantined.
- Restart the broker again and repeat the checks. The `.migrated` inputs must
  not be imported a second time; no duplicate queued requests, watches,
  publication results or journal decisions should appear. `publish-log.jsonl`
  remains the audit log, and uncertain-publication review files remain available
  for human resolution.
- The socket and lock are not migrated. On a disposable rig, check host-only
  `pending/` entries for stopped and unlabelled recipients: the versioned
  envelope binds the recipient UUID and original item. Identity-free old
  entries and a namesake UUID mismatch are quarantined as `.bad`. Interrupt a
  completed finish after it is persisted and before store insertion; on retry
  verify its stable ID yields one delivered item.

Host-confirmation items from the design spike (only a real host settles these):

- Permissions under the real `raw.idmap`: the `sock/<uuid>.<random>` directory is 0700
  and `broker.sock` 0600, owned by your user, and the container's dev user can
  still connect.
- Another host user cannot connect to the socket or list the directory.
- Hot-plug: with `<o>` already running, grant it a role (or run `jb apply`) and
  confirm the device appears without a restart and `jailbee inbox ls` works.
- `required=false` with a missing source: remove `<o>`'s socket directory on
  the host, `incus restart <o>` must still succeed; after a broker restart it serves `<o>`
  from a fresh directory and re-attaches the device to it.
- Long poll: a `jailbee inbox wait --timeout none` held for over 30 minutes in
  an idle container still wakes on a later message.
- AppArmor: no denials in `journalctl -k | grep -i apparmor` for the socket
  during the steps above, with the default Incus profile.
