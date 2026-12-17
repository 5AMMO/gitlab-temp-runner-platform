#!/usr/bin/env bash
# Phase 1: prepare the RHEL host that runs the temporary runner containers.
# Run ONCE as root on the RHEL host (RHEL 8, 9 or 10 - the versions Docker documents for Docker CE).
#
#   sudo PERM_RUNNER_IP=<ip of the permanent runner> \
#        SSH_PUBKEY="ssh-ed25519 AAAA... tf-lifecycle@permanent-runner" \
#        bash rhel-bootstrap.sh
#
# The host should be DEDICATED to this purpose: the runner managers mount the Docker socket, which is
# root-equivalent on the daemon. GitLab's own docs warn that isolation guarantees break if the daemon
# also runs other payloads.
set -Eeuo pipefail

: "${PERM_RUNNER_IP:?set PERM_RUNNER_IP to the source address allowed to use the Docker SSH account}"
: "${SSH_PUBKEY:?set SSH_PUBKEY to the public key of the permanent runner svc-tf-docker identity}"
DOCKER_USER="${DOCKER_USER:-svc-tf-docker}"

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

echo "== 1. Docker CE (official Docker repository for RHEL)"
dnf -y install dnf-plugins-core
# podman-docker ships a /usr/bin/docker shim that conflicts with docker-ce-cli.
dnf -y remove podman-docker 2>/dev/null || true
dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
dnf -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

echo "== 2. daemon.json"
install -d -m 755 /etc/docker
if [ -f /etc/docker/daemon.json ]; then cp -a /etc/docker/daemon.json "/etc/docker/daemon.json.bak.$(date +%s)"; fi
install -m 644 "$(dirname "$0")/daemon.json" /etc/docker/daemon.json
systemctl enable --now docker
docker version --format 'server {{.Server.Version}}'

echo "== 3. service account for remote Docker access over SSH"
id "$DOCKER_USER" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$DOCKER_USER"
passwd -l "$DOCKER_USER" >/dev/null
usermod -aG docker "$DOCKER_USER"    # docker group == root on this host: restrict the key below
install -d -m 700 -o "$DOCKER_USER" -g "$DOCKER_USER" "/home/$DOCKER_USER/.ssh"
# The key may ONLY come from the permanent runner and may ONLY run the Docker stdio proxy that the
# docker CLI / docker provider invoke over ssh:// ("docker system dial-stdio").
printf 'from="%s",restrict,command="docker system dial-stdio" %s\n' "$PERM_RUNNER_IP" "$SSH_PUBKEY" \
  > "/home/$DOCKER_USER/.ssh/authorized_keys"
chown "$DOCKER_USER:$DOCKER_USER" "/home/$DOCKER_USER/.ssh/authorized_keys"
chmod 600 "/home/$DOCKER_USER/.ssh/authorized_keys"

echo "== 4. sshd hardening for that account"
cat > /etc/ssh/sshd_config.d/50-tf-docker.conf <<EOF
Match User ${DOCKER_USER}
    PasswordAuthentication no
    AuthenticationMethods publickey
    PermitTTY no
    X11Forwarding no
    AllowAgentForwarding no
    AllowTcpForwarding no
    PermitTunnel no
EOF
sshd -t
systemctl reload sshd

echo "== 5. firewalld: SSH only from the permanent runner (additional to your admin access rules)"
if systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-rich-rule="rule family=\"ipv4\" source address=\"${PERM_RUNNER_IP}\" service name=\"ssh\" accept"
  firewall-cmd --reload
  echo "NOTE: also remove the generic 'ssh' service from the zone if your admin access allows it."
fi

echo "== 6. SELinux stays ENFORCING. If the runner manager cannot reach /var/run/docker.sock later:"
echo "   set manager_security_opts = [\"no-new-privileges:true\", \"label=type:container_runtime_t\"]"
echo "   (check: ausearch -m avc -ts recent | audit2why)"

echo "== done. Host key to pin in the RHEL_SSH_KNOWN_HOSTS CI variable:"
ssh-keyscan -t ed25519 "$(hostname -f)" 2>/dev/null || true
