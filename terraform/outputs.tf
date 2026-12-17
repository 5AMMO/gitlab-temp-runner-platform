# IMPORTANT: no output may ever expose the runner token. `terraform output -json`
# prints sensitive outputs in clear text, and glrunner.py copies these outputs into
# the (non-secret) deployment record.

output "deployment_id" {
  value = var.deployment_id
}

output "runner_id" {
  description = "GitLab runner id (numeric)."
  value       = module.runner_identity.runner_id
}

output "runner_description" {
  value = local.runner_description
}

output "scope_type" {
  value = var.scope_type
}

output "scope_id" {
  value = var.scope_id
}

output "tags" {
  value = var.runner_tags
}

output "container_name" {
  value = module.runner_container.container_name
}

output "network_name" {
  value = module.runner_container.network_name
}

output "provisioned_at" {
  description = "RFC3339 timestamp taken after the runner container became healthy."
  value       = module.lifetime.provisioned_at
}

output "expires_at" {
  description = "RFC3339 timestamp: provisioned_at + lifetime_days."
  value       = module.lifetime.expires_at
}
