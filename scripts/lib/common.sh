#!/usr/bin/env bash
# Sourced by every pipeline script. Runs on the PERMANENT runner only.
#
# Security rules enforced here:
#   * xtrace is always off (never `set -x` - it would print secrets)
#   * TF_LOG is unset (provider debug logs can contain tokens)
#   * secrets only travel through environment variables / 0600 files in a per-job dir
#   * the per-job dir is wiped on exit
set -Eeuo pipefail
set +x
unset TF_LOG TF_LOG_PATH TF_LOG_CORE TF_LOG_PROVIDER 2>/dev/null || true

export TF_IN_AUTOMATION=1
export TF_INPUT=0

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TF_DIR="${REPO_ROOT}/terraform"
WORK_DIR="${CI_PROJECT_DIR:-$REPO_ROOT}"
SSH_DIR="${WORK_DIR}/.ci-ssh"

glr() { python3 "${REPO_ROOT}/scripts/glrunner.py" "$@"; }

die() { echo "ERROR: $*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# Environment contract (set as CI/CD variables - see docs/IMPLEMENTATION-GUIDE.md phase 2)
#   TF_VAR_gitlab_token      masked + protected      PAT: create_runner, manage_runner
#   TF_VAR_runner_image_tag  plain                   pinned gitlab-runner image tag
#   DOCKER_HOST_URL          plain                   ssh://svc-tf-docker@rhel-docker-01.example.com:22
#   RHEL_SSH_PRIVATE_KEY     File, protected         private key of svc-tf-docker
#   RHEL_SSH_KNOWN_HOSTS     File, protected         known_hosts line(s) of the RHEL host
# ---------------------------------------------------------------------------
require_env() {
  local name
  for name in "$@"; do
    [ -n "${!name:-}" ] || die "required CI/CD variable ${name} is not set"
  done
}

# Accept either a File-type CI variable (value is a path) or a plain value.
write_secret() {
  local value="$1" dest="$2"
  if [ -f "$value" ]; then cp "$value" "$dest"; else printf '%s\n' "$value" > "$dest"; fi
  chmod 600 "$dest"
}

setup_ssh() {
  require_env RHEL_SSH_PRIVATE_KEY RHEL_SSH_KNOWN_HOSTS
  local real_ssh
  real_ssh="$(command -v ssh)" || die "ssh client not installed on the runner"
  rm -rf "$SSH_DIR"
  mkdir -p "$SSH_DIR/bin"
  chmod 700 "$SSH_DIR"
  write_secret "$RHEL_SSH_PRIVATE_KEY" "$SSH_DIR/id"
  write_secret "$RHEL_SSH_KNOWN_HOSTS" "$SSH_DIR/known_hosts"
  cat > "$SSH_DIR/config" <<EOF
Host *
  IdentityFile ${SSH_DIR}/id
  IdentitiesOnly yes
  UserKnownHostsFile ${SSH_DIR}/known_hosts
  StrictHostKeyChecking yes
  BatchMode yes
  ConnectTimeout 15
  ServerAliveInterval 20
  LogLevel ERROR
EOF
  # Shim: both the Terraform docker provider and the docker CLI execute `ssh` found on PATH.
  cat > "$SSH_DIR/bin/ssh" <<EOF
#!/bin/sh
exec "${real_ssh}" -F "${SSH_DIR}/config" "\$@"
EOF
  chmod 755 "$SSH_DIR/bin/ssh"
  export PATH="$SSH_DIR/bin:$PATH"
  export TF_VAR_docker_host="${DOCKER_HOST_URL:?DOCKER_HOST_URL not set}"
  export DOCKER_HOST="$TF_VAR_docker_host"
}

cleanup_workdir() {
  rm -rf "$SSH_DIR" "${TF_DIR}/outputs.json" 2>/dev/null || true
}

# One state per deployment. Credentials via TF_HTTP_* env vars (documented http-backend settings):
# nothing is stored in .terraform/ or on the command line.
setup_backend() {
  local dep="$1"
  require_env CI_API_V4_URL CI_PROJECT_ID
  # In pipelines the job token is used. For the manual proof of concept (scripts/poc.sh) a real
  # username + PAT can be supplied through TF_STATE_USER / TF_STATE_PASSWORD.
  [ -n "${TF_STATE_PASSWORD:-}" ] || require_env CI_JOB_TOKEN
  local addr="${CI_API_V4_URL}/projects/${CI_PROJECT_ID}/terraform/state/tmp-runner-${dep}"
  export TF_HTTP_ADDRESS="$addr"
  export TF_HTTP_LOCK_ADDRESS="${addr}/lock"
  export TF_HTTP_UNLOCK_ADDRESS="${addr}/lock"
  export TF_HTTP_LOCK_METHOD=POST
  export TF_HTTP_UNLOCK_METHOD=DELETE
  export TF_HTTP_USERNAME="${TF_STATE_USER:-gitlab-ci-token}"
  export TF_HTTP_PASSWORD="${TF_STATE_PASSWORD:-${CI_JOB_TOKEN:-}}"
  export TF_HTTP_RETRY_WAIT_MIN=5
}

common_tf_env() {
  require_env TF_VAR_gitlab_token TF_VAR_runner_image_tag CI_SERVER_URL
  export TF_VAR_gitlab_url="${CI_SERVER_URL}"
}

# Validate pipeline variables (never `eval` raw variables: glrunner prints shlex-quoted exports
# of values that already passed strict regexes / allow-lists).
load_inputs() {
  local exports
  # explicit `|| return 1`: must fail even when a caller runs us inside an `if` (where set -e is ignored)
  exports="$(glr env "$@")" || return 1
  eval "$exports"
}

tf() { terraform -chdir="$TF_DIR" "$@"; }

tf_init() {
  tf init -input=false -reconfigure -no-color >/dev/null
  echo "terraform init OK (state: ${TF_STATE_NAME})"
}
