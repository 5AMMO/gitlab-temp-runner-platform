#!/usr/bin/env bash
# MR / push validation: formatting, static validation (no backend, no secrets) and unit tests.
source "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"

echo "== python unit tests"
python3 -I -m unittest discover -s "${REPO_ROOT}/scripts/tests"

echo "== JSON config files"
python3 -c "import json,sys; [json.load(open(p)) for p in sys.argv[1:]]" \
  "${REPO_ROOT}/config/platform.json" "${REPO_ROOT}/config/allowed-scopes.json"

echo "== terraform fmt"
terraform -chdir="$TF_DIR" fmt -check -recursive -diff || {
  echo "Run 'terraform fmt -recursive' in terraform/ and commit the result." >&2
  exit 1
}

echo "== terraform validate (no backend)"
terraform -chdir="$TF_DIR" init -backend=false -input=false -no-color >/dev/null
terraform -chdir="$TF_DIR" validate -no-color
