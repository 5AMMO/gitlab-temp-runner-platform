#!/usr/bin/env bash
# Stage "rollback" (when: on_failure): remove whatever a failed provisioning created.
# SAFETY: only acts when the registry record was created by THIS pipeline. A request that failed
# validation (e.g. duplicate deployment id) must never destroy somebody else's deployment.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
trap cleanup_workdir EXIT

dep="${DEPLOYMENT_ID:-}"
[[ "$dep" =~ ^tr-[a-f0-9]{8}$ ]] || { echo "no valid DEPLOYMENT_ID - nothing to roll back"; exit 0; }

record="$(glr registry-get "$dep" 2>/dev/null || true)"
owner_pipeline="$(printf '%s' "$record" | python3 -c "import json,sys
try: print(json.load(sys.stdin).get('pipeline_id',''))
except Exception: print('')")"

if [ "$owner_pipeline" != "${CI_PIPELINE_ID}" ]; then
  echo "Record for ${dep} was not created by this pipeline - leaving everything untouched."
  exit 0
fi

glr registry-update "$dep" --status failed --set "last_error=provisioning pipeline ${CI_PIPELINE_ID} failed" || true
glr audit "$dep" provision_failed --detail "pipeline ${CI_PIPELINE_ID}" || true
glr notify "provisioning of ${dep} failed - rolling back (${CI_PIPELINE_URL:-})" || true

# Reuse the destroy flow; mark the reason as rollback.
export ACTION=destroy DESTROY_REASON=rollback REQUESTER=system
exec bash "${REPO_ROOT}/scripts/pipeline/destroy.sh"
