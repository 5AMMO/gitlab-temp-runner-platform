terraform {
  required_version = ">= 1.5.0"

  required_providers {
    # Provider versions verified 2026-12-17:
    #   gitlabhq/gitlab    v19.6.0  (resource gitlab_user_runner, token is Sensitive)
    #   kreuzwerker/docker v4.7.0
    # The GitLab provider docs state that compatibility with a given GitLab server
    # version "cannot be inferred from the release version". If your GitLab server is
    # on an older major version, pin the matching provider major (see docs/ASSUMPTIONS-AND-LIMITATIONS.md).
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "~> 19.6"
    }
    docker = {
      source  = "kreuzwerker/docker"
      version = "~> 4.7"
    }
    time = {
      source  = "hashicorp/time"
      version = ">= 0.12.0, < 1.0.0"
    }
  }
}
