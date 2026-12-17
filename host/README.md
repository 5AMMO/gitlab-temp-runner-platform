# host/ - RHEL container host

| File | Purpose |
|---|---|
| `rhel-bootstrap.sh` | One-shot, idempotent-ish setup: Docker CE, `daemon.json`, restricted SSH account, sshd drop-in, firewalld rich rule |
| `daemon.json` | Log rotation, live-restore, and a **large default address pool** so hundreds of per-runner networks fit |

## Why `default-address-pools` matters
Each temporary runner gets its own bridge network. Docker's default pool is carved into /16 blocks
(roughly 30 networks) and then fails with "all predefined address pools have been fully subnetted".
`172.24.0.0/14` split into /24s gives 1024 networks. **Choose a range that does not overlap your
corporate network** and change it in `daemon.json` before running the bootstrap.

## Forced-command SSH key
`authorized_keys` line created by the script:

```
from="<permanent-runner-ip>",restrict,command="docker system dial-stdio" ssh-ed25519 AAAA...
```

The Docker CLI and the Terraform docker provider (`host = "ssh://user@host"`) both open the
connection by running `docker system dial-stdio` on the remote side, so the key can do nothing else.
If your Docker version differs and the connection fails, test with `ssh -vvv` and see
docs/RUNBOOK.md ("Docker over SSH fails"); relaxing the forced command is the **fallback**, not the default.

## Alternative: mTLS on TCP 2376
Use only if SSH is not possible. Follow Docker's "Protect the Docker daemon socket" guide (CA, server cert with SAN,
client cert with `clientAuth`), run `dockerd --tlsverify ... -H=0.0.0.0:2376` and open only that port to the
permanent runner. With systemd, do not put `hosts` in `daemon.json` while the unit also passes `-H fd://`
(they conflict) - use a drop-in. Keys must be provided to Terraform as files (not `key_material`, which is stored in state).
