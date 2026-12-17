locals {
  runner_description = "tmp-runner ${var.deployment_id} | ${var.runner_label}"

  # maintenance_note is limited to 1024 characters by GitLab.
  maintenance_note = join(" | ", [
    "Temporary runner managed by Terraform - do not modify manually",
    "deployment=${var.deployment_id}",
    "requester=${var.requester}",
    "request=${var.request_id}",
    "max-lifetime-days=${var.lifetime_days}",
  ])
}

# 1) Runner identity in GitLab (authentication-token workflow, not the legacy registration token).
module "runner_identity" {
  source = "./modules/runner-identity"

  scope_type          = var.scope_type
  scope_id            = var.scope_id
  description         = local.runner_description
  tags                = var.runner_tags
  run_untagged        = var.run_untagged
  access_level        = var.access_level
  maximum_job_timeout = var.maximum_job_timeout
  maintenance_note    = local.maintenance_note
}

# 2) Runner manager container + per-runner network/volume on the RHEL host.
module "runner_container" {
  source = "./modules/runner-container"

  deployment_id           = var.deployment_id
  gitlab_url              = trimsuffix(var.gitlab_url, "/")
  runner_name             = local.runner_description
  runner_token            = module.runner_identity.token
  runner_image_repository = var.runner_image_repository
  runner_image_tag        = var.runner_image_tag
  docker_socket_path      = var.docker_socket_path

  manager_memory_mb     = var.manager_memory_mb
  manager_cpus          = var.manager_cpus
  manager_security_opts = var.manager_security_opts
  manager_cap_drop      = var.manager_cap_drop
  manager_cap_add       = var.manager_cap_add

  job_concurrency    = var.job_concurrency
  default_job_image  = var.default_job_image
  job_memory         = var.job_memory
  job_memory_swap    = var.job_memory_swap
  job_cpus           = var.job_cpus
  job_pull_policy    = var.job_pull_policy
  job_allowed_images = var.job_allowed_images
  job_cap_drop       = var.job_cap_drop
  job_security_opt   = var.job_security_opt

  extra_labels = var.extra_labels
}

# 3) Expiry clock. Starts only after the container resource has completed
#    (healthy, because docker_container.wait = true). Never reset by container replacement.
module "lifetime" {
  source = "./modules/lifetime"

  lifetime_days = var.lifetime_days

  depends_on = [module.runner_container]
}
