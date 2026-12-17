#!/usr/bin/env bash
# Destroy one deployment. Used by: user-requested deletion, expiry, reconcile, rollback.
# Idempotent: re-running after a partial failure continues where it stopped.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
trap cleanup_workdir EXIT

ACTION=destroy load_inputs
common_tf_env
dep="$DEPLOYMENT_ID"
reason="$GLR_DESTROY_REASON"

record="$(glr registry-get "$dep" 2>/dev/null || true)"
status="$(printf '%s' "$record" | python3 -c "import json,sys
try: print(json.load(sys.stdin).get('status',''))
except Exception: print('')")"

if [ "$status" = "destroyed" ]; then
  echo "Deployment ${dep} is already destroyed - nothing to do."
  exit 0
fi

# Guard rails per reason ------------------------------------------------------
case "$reason" in
  expired)
    expires="$(printf '%s' "$record" | python3 -c "import json,sys; print(json.load(sys.stdin).get('expires_at',''))")"
    [ "$status" = "active" ] || die "refusing expiry destroy: status is '${status}'"
    python3 - "$expires" "${REPO_ROOT}/scripts" <<'PY' || die "refusing expiry destroy: not expired yet"
import sys
sys.path.insert(0, sys.argv[2])
import glrunner
sys.exit(0 if glrunner.parse_time(sys.argv[1]) <= glrunner.utcnow() else 1)
PY
    ;;
  user)
    owner="$(printf '%s' "$record" | python3 -c "import json,sys; print(json.load(sys.stdin).get('requester',''))")"
    if [ -n "$owner" ] && [ "$owner" != "${GLR_DESTROY_REQUESTER}" ]; then
      die "user ${GLR_DESTROY_REQUESTER} is not the owner of ${dep} (use reason=admin for operator deletions)"
    fi
    ;;
esac

on_failure() {
  local rc=$?
  trap - ERR
  glr registry-update "$dep" --status destroy_failed \
    --set "last_error=destroy failed in pipeline ${CI_PIPELINE_ID:-?} (see job log)" || true
  glr audit "$dep" destroy_failed --detail "reason=${reason}" || true
  glr notify "destroy of ${dep} FAILED (reason=${reason}) ${CI_PIPELINE_URL:-}" || true
  cleanup_workdir
  exit "$rc"
}
trap on_failure ERR

# ---------------------------------------------------------------------------
if [ -n "$record" ] && [ "$record" != "{}" ]; then
  glr registry-update "$dep" --status destroying \
    --set "destroy_reason=${reason}" --set "destroy_requested_by=${GLR_DESTROY_REQUESTER}"
fi
glr audit "$dep" destroy_started --detail "reason=${reason}; by=${GLR_DESTROY_REQUESTER}" || true

setup_ssh
setup_backend "$dep"
tf_init

# 1st attempt. The usual failure is the per-runner network still having job containers attached
# (orphans of jobs that were running while the manager was stopped).
#   (a command used as an `if` condition does not trigger the ERR trap)
if ! tf destroy -input=false -no-color -auto-approve -lock-timeout=120s; then
  echo "terraform destroy failed - removing orphaned job containers and retrying once"
  bash "${REPO_ROOT}/scripts/cleanup-orphans.sh" "$dep"
  tf destroy -input=false -no-color -auto-approve -lock-timeout=120s
fi

# Best effort: leftover job containers / volumes labelled for this deployment.
bash "${REPO_ROOT}/scripts/cleanup-orphans.sh" "$dep" || echo "WARNING: orphan cleanup reported problems"

remaining="$(tf state list 2>/dev/null | wc -l | tr -d ' ')"
[ "$remaining" = "0" ] || die "state still tracks ${remaining} resource(s) after destroy"

glr delete-state "$dep"
if [ -n "$record" ] && [ "$record" != "{}" ]; then
  glr registry-update "$dep" --status destroyed --set "destroyed_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
fi
glr audit "$dep" destroyed --detail "reason=${reason}" || true
trap - ERR
echo "Deployment ${dep} destroyed (reason=${reason})."
