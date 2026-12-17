#!/usr/bin/env bash
# Phase 4 helper: run the SAME code path as the pipeline (validation, ssh shim, http backend with a
# per-deployment state) by hand, from the permanent runner host or an admin workstation.
#
#   cp scripts/poc.env.example poc.env      # *.env is git-ignored - edit it, never commit it
#   bash scripts/poc.sh plan
#   bash scripts/poc.sh apply               # creates a REAL runner (auto-approve)
#   bash scripts/poc.sh destroy
#
# The request-scoped variables (DEPLOYMENT_ID, SCOPE_*, RUNNER_TAGS ...) come from poc.env.
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
trap cleanup_workdir EXIT

cmd="${1:?usage: poc.sh plan|apply|destroy}"
POC_ENV="${POC_ENV:-${REPO_ROOT}/poc.env}"
[ -f "$POC_ENV" ] || die "create ${POC_ENV} from scripts/poc.env.example first"
# shellcheck disable=SC1090
source "$POC_ENV"

case "$cmd" in
  plan|apply) ACTION=apply load_inputs ;;
  destroy)    ACTION=destroy load_inputs --no-registry ;;
  *) die "unknown command ${cmd}" ;;
esac

common_tf_env
setup_ssh
setup_backend "$DEPLOYMENT_ID"
tf_init

case "$cmd" in
  plan)    tf plan -input=false -no-color ;;
  apply)   tf apply -input=false -no-color -auto-approve
           echo; tf output ;;
  destroy) tf destroy -input=false -no-color -auto-approve ;;
esac
