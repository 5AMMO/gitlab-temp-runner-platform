# Partial backend configuration. Every setting is injected by scripts/lib/common.sh
# through the documented TF_HTTP_* environment variables (address, lock_address,
# unlock_address, lock_method, unlock_method, username, password, retry_wait_min).
# Secrets are therefore never written to .terraform/ or to the command line.
#
# One state per deployment: state name = tmp-runner-<deployment_id>.
terraform {
  backend "http" {}
}
