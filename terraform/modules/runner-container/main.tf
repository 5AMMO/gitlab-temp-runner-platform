locals {
  name_prefix = "gl-runner-${var.deployment_id}"

  manager_labels = merge(
    {
      "tmp-runner.managed"       = "true"
      "tmp-runner.deployment-id" = var.deployment_id
      "tmp-runner.component"     = "manager"
    },
    var.extra_labels,
  )

  # Labels the docker executor puts on the *job* containers it spawns (config.toml container_labels).
  job_labels = {
    "tmp-runner.managed"       = "true"
    "tmp-runner.deployment-id" = var.deployment_id
    "tmp-runner.component"     = "job"
  }

  # The rendered file contains the runner token => the value is marked sensitive by Terraform
  # because it is derived from a sensitive input. It is stored in state (sensitive) and is
  # uploaded to the container filesystem, never passed through `env` (visible via docker inspect).
  config_toml = templatefile("${path.module}/templates/config.toml.tftpl", {
    concurrent       = var.job_concurrency
    runner_name      = var.runner_name
    gitlab_url       = var.gitlab_url
    runner_token     = var.runner_token
    default_image    = var.default_job_image
    network_mode     = docker_network.jobs.name
    pull_policy      = var.job_pull_policy
    job_memory       = var.job_memory
    job_memory_swap  = var.job_memory_swap
    job_cpus         = var.job_cpus
    allowed_images   = var.job_allowed_images
    cap_drop         = var.job_cap_drop
    security_opt     = var.job_security_opt
    container_labels = local.job_labels
  })
}

# Dedicated bridge network per runner: job containers of different runners cannot share an L2 segment.
resource "docker_network" "jobs" {
  name   = "${local.name_prefix}-jobs"
  driver = "bridge"

  dynamic "labels" {
    for_each = local.job_labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}

# Persistent runner configuration directory (/etc/gitlab-runner) - survives container restarts/replacement.
resource "docker_volume" "config" {
  name = "${local.name_prefix}-config"

  dynamic "labels" {
    for_each = local.manager_labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}

# keep_locally = true: the image is shared by every temporary runner on the host,
# destroying one deployment must never delete it.
resource "docker_image" "runner" {
  name         = "${var.runner_image_repository}:${var.runner_image_tag}"
  keep_locally = true
}

# The runner MANAGER. It only polls GitLab and asks the host Docker daemon (through the mounted
# socket) to start sibling JOB containers. Jobs never run inside this container.
resource "docker_container" "runner" {
  name  = local.name_prefix
  image = docker_image.runner.image_id

  restart  = "unless-stopped"
  must_run = true

  # Block until the healthcheck passes so that "provisioned" really means "healthy".
  wait         = true
  wait_timeout = 90

  memory                = var.manager_memory_mb
  memory_swap           = var.manager_memory_mb
  cpus                  = var.manager_cpus
  security_opts         = var.manager_security_opts
  stop_timeout          = 60
  destroy_grace_seconds = 30

  log_driver = "json-file"
  log_opts = {
    "max-size" = "10m"
    "max-file" = "3"
  }

  # Persistent config directory.
  volumes {
    volume_name    = docker_volume.config.name
    container_path = "/etc/gitlab-runner"
  }

  # Docker socket of the host: gives the manager root-equivalent control over the daemon.
  # See docs/ARCHITECTURE.md (trust boundaries) - the host must be dedicated to this purpose.
  volumes {
    host_path      = var.docker_socket_path
    container_path = "/var/run/docker.sock"
  }

  # config.toml is uploaded into the container (before start) instead of being injected via env.
  upload {
    file        = "/etc/gitlab-runner/config.toml"
    content     = local.config_toml
    permissions = "0600"
  }

  dynamic "capabilities" {
    for_each = (length(var.manager_cap_drop) + length(var.manager_cap_add)) > 0 ? [1] : []
    content {
      drop = toset(var.manager_cap_drop)
      add  = toset(var.manager_cap_add)
    }
  }

  healthcheck {
    # `gitlab-runner list` parses config.toml and exits 0 when it is valid. It does not call GitLab.
    test         = ["CMD", "gitlab-runner", "list"]
    interval     = "30s"
    timeout      = "10s"
    start_period = "10s"
    retries      = 3
  }

  dynamic "labels" {
    for_each = local.manager_labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}
