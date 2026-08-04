# Tailscale gateway prerequisites

Promotion must not be approved in the protected `otel-production` environment
until these external prerequisites are complete. This repository does not apply
Tailscale or Proxmox changes.

CT 100 currently advertises broad routes. It must be isolated as a deployment
gateway before enabling the workflow: do not treat its existing route behaviour
as authorization for CI access.

Configure the tailnet policy with these minimum concepts:

- `tagOwners` permits the responsible administrators to assign
  `tag:ci-otel-deployer` and `tag:otel-collector-gateway`.
- The GitHub OIDC federated identity may create ephemeral nodes only as
  `tag:ci-otel-deployer`; store only its client ID and audience as protected
  GitHub environment secrets `TS_OAUTH_CLIENT_ID` and `TS_AUDIENCE`.
- ACLs allow `tag:ci-otel-deployer` to reach only Tailscale SSH on CT 100
  (`100.83.92.121`), and do not grant it direct CT 124 or LAN access.
- Tailscale SSH rules restrict source identity, destination, and login user
  (`otel-deploy`). They do **not** restrict the SSH command; command enforcement
  belongs to CT 100's OS account configuration below.
- CT 100 is assigned `tag:otel-collector-gateway`; its local SSH configuration
  pins CT 124's host key. CT 124 separately forces and validates the Collector
  command for the gateway key as described below. The promotion job reads the
  Tailscale network map after OIDC login and fails closed unless exactly one
  online device at `100.83.92.121` has this tag. That preflight verifies the
  identity; it does not assign the tag or replace the ACL review.

## OS-level Tailscale SSH command boundary

Tailscale SSH does not consult OpenSSH `authorized_keys` forced-command
entries. On CT 100, set the `otel-deploy` account's login shell to the
versioned, root-owned `/usr/local/sbin/hevy-otel-gateway-shell` template in
this repository, installed with mode `0755`. Do not give that account an
interactive shell. Tailscale ACL
and SSH policy restrict the source tag, CT 100 destination, and `otel-deploy`
user; this login-shell wrapper is the command boundary for `tailscale ssh`.

Tailscale invokes that shell as `<shell> -c <command>`. The wrapper rejects
interactive/no-command and PTY requests, validates *exactly* those two
arguments and the command value, and only then executes the gateway updater:

```bash
#!/usr/bin/env bash
set -euo pipefail
[[ -z ${SSH_TTY:-} && $# == 2 && $1 == -c && -n ${2:-} ]] || exit 126
command=$2
if [[ $command =~ ^/usr/local/sbin/hevy-otel-gateway-update\ --version\ ((0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?)\ --sha256\ ([a-fA-F0-9]{64})$ ]]; then
  exec /usr/local/sbin/hevy-otel-gateway-update --version "${BASH_REMATCH[1]}" --sha256 "${BASH_REMATCH[7]}"
fi
exit 126
```

On CT 124, the gateway uses ordinary pinned-host-key OpenSSH. Install the
root-owned updater at
`/usr/local/sbin/hevy-otel-collector-update` and this repository's
root-owned forced-command wrapper at
`/usr/local/sbin/hevy-otel-collector-shell`, both with mode `0755`. The
gateway's pinned deployment key public material must have an entry like
this in CT 124's `otel-deploy` `authorized_keys` (replace only the key
material and comment):

```text
command="/usr/local/sbin/hevy-otel-collector-shell",no-agent-forwarding,no-port-forwarding,no-X11-forwarding,no-pty ssh-ed25519 <gateway-deployment-public-key> hevy-otel-gateway
```

The wrapper reads `SSH_ORIGINAL_COMMAND`, rejects an unset or empty command,
any `SSH_TTY` value, and every command other than exactly
`/usr/local/sbin/hevy-otel-collector-update --version <semver> --sha256
<64-hex>`. It then executes the root-owned updater with the parsed arguments;
the updater is reached through a `sudo -n` rule limited to that exact path.
The wrapper does not use `eval` or accept shell syntax. Limit the CT 124
`otel-deploy` sudoers entry to that updater and disable PTY, forwarding, and
interactive shell access for the key. The gateway must pin CT 124's ED25519
host key; CT 124 must pin the gateway deployment key. The OS shell wrapper on
CT 100 and the forced-command wrapper on CT 124, not the Tailscale policy,
enforce their respective single-command boundaries.

The updater is the release bootstrap boundary. Before the first release that
contains a bundled updater, install this repository's updater once through the
existing privileged maintenance path and verify its checksum and mode. Future
verified bundles carry the updater payload and atomically update it before
configuration activation, so updater changes do not require a new SSH command,
new key, or broader gateway privilege.

The workflow uses workload identity federation (`id-token: write`) and never a
long-lived Tailscale auth key. It pins `tailscale/github-action` at audited v4
commit `306e68a486fd2350f2bfc3b19fcd143891a4a2d8`.
