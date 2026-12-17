#!/usr/bin/env bash
# Imperative step that Terraform cannot express: remove job containers (and their volumes) that the
# docker executor created for ONE deployment and that outlived the runner manager.
#
# Justification: job containers are created by the runner at run time, not by Terraform, so they are
# not in the state. They block removal of the per-runner network and could keep consuming resources.
# Selection is strictly by the deployment's network / label, never by name patterns or prune.
#
# Requires the docker CLI (client only, docker-ce-cli) on the permanent runner. Talks to the RHEL
# daemon via DOCKER_HOST=ssh://... set up by setup_ssh.
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
dep="${1:-}"
[[ "$dep" =~ ^tr-[a-f0-9]{8}$ ]] || die "usage: cleanup-orphans.sh tr-xxxxxxxx"

command -v docker >/dev/null || { echo "docker CLI not installed - skipping orphan cleanup"; exit 0; }
[ -d "$SSH_DIR" ] || setup_ssh

network="gl-runner-${dep}-jobs"
label="tmp-runner.deployment-id=${dep}"

ids="$( { docker ps -aq --filter "network=${network}"; docker ps -aq --filter "label=${label}"; } 2>/dev/null | sort -u )"
if [ -n "$ids" ]; then
  echo "removing orphaned containers: $(echo "$ids" | tr '\n' ' ')"
  # shellcheck disable=SC2086
  docker rm -f -v $ids >/dev/null
fi

vols="$(docker volume ls -q --filter "label=${label}" 2>/dev/null || true)"
# The manager's own config volume is destroyed by Terraform; remove only what is still left.
if [ -n "$vols" ]; then
  echo "removing labelled volumes: $(echo "$vols" | tr '\n' ' ')"
  # shellcheck disable=SC2086
  docker volume rm -f $vols >/dev/null 2>&1 || true
fi
exit 0
