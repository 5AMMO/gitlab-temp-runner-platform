locals {
  is_project = var.scope_type == "project"
}

# Creates a runner "linked to a user" via POST /user/runners (GitLab runner authentication-token
# workflow). The API returns the glrt- token exactly once; Terraform keeps it in state as a
# sensitive attribute. Destroying the resource calls the runner delete API, which is the
# supported way to unregister the runner from GitLab - no `gitlab-runner unregister` needed.
resource "gitlab_user_runner" "this" {
  runner_type = local.is_project ? "project_type" : "group_type"
  project_id  = local.is_project ? var.scope_id : null
  group_id    = local.is_project ? null : var.scope_id

  description      = var.description
  tag_list         = toset(var.tags)
  untagged         = var.run_untagged
  paused           = false
  access_level     = var.access_level
  maximum_timeout  = var.maximum_job_timeout
  maintenance_note = var.maintenance_note

  # "locked" only applies to project runners (locks the runner to its project).
  locked = local.is_project ? true : null
}
