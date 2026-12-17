output "container_id" {
  value = docker_container.runner.id
}

output "container_name" {
  value = docker_container.runner.name
}

output "network_name" {
  value = docker_network.jobs.name
}

output "volume_name" {
  value = docker_volume.config.name
}
