#!/usr/bin/env bash
# Stage "apply": provision, verify the runner is online, flip the record to active.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
trap cleanup_workdir EXIT

ACTION=apply load_inputs
common_tf_env
setup_ssh
setup_backend "$DEPLOYMENT_ID"
tf_init

tf apply -input=false -no-color -auto-approve -lock-timeout=120s

# Only non-sensitive outputs exist (see terraform/outputs.tf).
tf output -json > "${TF_DIR}/outputs.json"
RUNNER_ID="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['runner_id']['value'])" "${TF_DIR}/outputs.json")"

# "Successfully provisioned" = container healthy (Terraform) AND runner reports online in GitLab.
glr verify-runner --runner-id "$RUNNER_ID" --timeout 180

glr registry-update "$DEPLOYMENT_ID" --status active --expect provisioning \
  --tf-output "${TF_DIR}/outputs.json" --set "pipeline_url=${CI_PIPELINE_URL:-}"
glr audit "$DEPLOYMENT_ID" provisioned --detail "runner_id=${RUNNER_ID}" || true
echo "Deployment ${DEPLOYMENT_ID} is active."
