output "runner_id" {
  value = gitlab_user_runner.this.id
}

output "token" {
  description = "glrt- authentication token. Sensitive; never print or output it."
  value       = gitlab_user_runner.this.token
  sensitive   = true
}
