provider "gitlab" {
  # The provider requires the trailing slash and the /api/v4/ suffix.
  base_url = "${trimsuffix(var.gitlab_url, "/")}/api/v4/"
  token    = var.gitlab_token

  # The default early auth check performs a "current user" request. A PAT limited to
  # create_runner + manage_runner may not be allowed to call it, so it is disabled.
  early_auth_check = false

  # Path to a PEM bundle when GitLab uses an internal CA. Leave empty to use the OS trust store.
  cacert_file = var.gitlab_cacert_file == "" ? null : var.gitlab_cacert_file
}

provider "docker" {
  # ssh://<user>@<rhel-host>:22  (recommended)  or  tcp://<rhel-host>:2376 with mTLS.
  # With ssh:// the provider shells out to the local `ssh` binary. scripts/lib/common.sh
  # puts a per-job `ssh` shim first in PATH that pins key, known_hosts and strict host key checking.
  host     = var.docker_host
  ssh_opts = var.docker_ssh_opts
}
