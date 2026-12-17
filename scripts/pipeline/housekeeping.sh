#!/usr/bin/env bash
# Delete stopped (destroyed) registry entries older than registry_retention_days.
# The audit trail lives on in the generic package registry (tmp-runner-audit) and job artifacts.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
glr housekeeping
