terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }

  # Optional remote state backend for team environments:
  # backend "gcs" {
  #   bucket = "your-terraform-state-bucket"
  #   prefix = "industrial-energy-iot-apps-collection/gateway"
  # }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
