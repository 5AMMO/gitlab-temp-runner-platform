terraform {
  required_providers {
    time = {
      source = "hashicorp/time"
    }
  }
}

variable "lifetime_days" {
  type = number
}

# time_static records the apply time once and never changes it (no triggers), so a later
# container replacement does NOT restart the 30-day clock. The root module orders this
# module after the runner container with depends_on.
resource "time_static" "provisioned" {}

resource "time_offset" "expiry" {
  base_rfc3339 = time_static.provisioned.rfc3339
  offset_days  = var.lifetime_days
}

output "provisioned_at" {
  value = time_static.provisioned.rfc3339
}

output "expires_at" {
  value = time_offset.expiry.rfc3339
}
