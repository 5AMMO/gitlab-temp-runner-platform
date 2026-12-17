variable "deployment_id" {
  type = string
}

variable "gitlab_url" {
  type = string
}

variable "runner_name" {
  type = string
}

variable "runner_token" {
  type      = string
  sensitive = true
}

variable "runner_image_repository" {
  type = string
}

variable "runner_image_tag" {
  type = string
}

variable "docker_socket_path" {
  type = string
}

variable "manager_memory_mb" {
  type = number
}

variable "manager_cpus" {
  type = string
}

variable "manager_security_opts" {
  type = list(string)
}

variable "manager_cap_drop" {
  type = list(string)
}

variable "manager_cap_add" {
  type = list(string)
}

variable "job_concurrency" {
  type = number
}

variable "default_job_image" {
  type = string
}

variable "job_memory" {
  type = string
}

variable "job_memory_swap" {
  type = string
}

variable "job_cpus" {
  type = string
}

variable "job_pull_policy" {
  type = list(string)
}

variable "job_allowed_images" {
  type = list(string)
}

variable "job_cap_drop" {
  type = list(string)
}

variable "job_security_opt" {
  type = list(string)
}

variable "extra_labels" {
  type    = map(string)
  default = {}
}
