#!/usr/bin/env bash
# Stage "register": validate the request and create the deployment record (status=provisioning).
# The record exists BEFORE any resource is created, so a half-finished provisioning is always
# discoverable by the expiry/reconcile pipeline.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
trap cleanup_workdir EXIT

[ "${ACTION:-}" = "apply" ] || die "ACTION must be apply"
glr registry-create          # validates all inputs, duplicate-id and quota checks
glr audit "$DEPLOYMENT_ID" requested --detail "requester=${REQUESTER}; request=${REQUEST_ID:-n/a}" || true
echo "Deployment ${DEPLOYMENT_ID} registered."
