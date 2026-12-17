#!/usr/bin/env bash
# Stage "plan": show what will be created. No plan file is kept as an artifact: plan files can
# contain provider configuration (including the PAT). The apply job re-plans against the same state.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
trap cleanup_workdir EXIT

ACTION=apply load_inputs
common_tf_env
setup_ssh
setup_backend "$DEPLOYMENT_ID"
tf_init
# Sensitive values are rendered as (sensitive value) by Terraform.
tf plan -input=false -no-color -lock-timeout=120s
