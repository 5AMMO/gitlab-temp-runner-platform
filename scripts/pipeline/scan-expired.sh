#!/usr/bin/env bash
# Scheduled pipeline, stage "expire": find expired / stuck / failed deployments and generate a child
# pipeline (generated/children.yml) with one destroy job per deployment.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
mkdir -p "${WORK_DIR}/generated"
glr scan-expired --out "${WORK_DIR}/generated/children.yml"
cat "${WORK_DIR}/generated/children.yml"
