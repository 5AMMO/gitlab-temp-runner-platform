variable "scope_type" {
  type = string
}

variable "scope_id" {
  type = number
}

variable "description" {
  type = string
}

variable "tags" {
  type = list(string)
}

variable "run_untagged" {
  type = bool
}

variable "access_level" {
  type = string
}

variable "maximum_job_timeout" {
  type = number
}

variable "maintenance_note" {
  type = string
}
