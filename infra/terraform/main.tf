locals {
  apis = toset([
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "iam.googleapis.com",
  ])
}

resource "google_project_service" "enabled" {
  for_each           = local.apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "gateway" {
  #checkov:skip=CKV_GCP_84:Free-tier portfolio uses Google-managed encryption to avoid paid Cloud KMS key charges.
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_registry_repo
  description   = "Container images for Industrial-Energy-IOT-Apps-Collection Cloud Run gateway"
  format        = "DOCKER"

  cleanup_policies {
    id     = "keep-recent-3"
    action = "KEEP"
    most_recent_versions {
      keep_count = 3
    }
  }

  cleanup_policies {
    id     = "delete-stale-tags"
    action = "DELETE"
    condition {
      tag_state  = "ANY"
      older_than = "2592000s"
    }
  }

  depends_on = [google_project_service.enabled]
}

resource "google_service_account" "gateway_runner" {
  project      = var.project_id
  account_id   = "iot-gateway-runner"
  display_name = "Least-privilege runtime SA for Industrial Energy & OT Cloud Run gateway"

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret" "ai_api_key" {
  #checkov:skip=CKV_GCP_58:Optional AI secret uses Google-managed encryption to keep spend at $0/month.
  count     = var.create_ai_secret ? 1 : 0
  project   = var.project_id
  secret_id = "industrial-ot-ai-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_iam_member" "gateway_secret_accessor" {
  count     = var.create_ai_secret ? 1 : 0
  project   = var.project_id
  secret_id = google_secret_manager_secret.ai_api_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.gateway_runner.email}"
}

resource "google_cloud_run_v2_service" "gateway" {
  #checkov:skip=CKV_GCP_102:Public portfolio showcase API requires INGRESS_TRAFFIC_ALL for GitHub Pages clients.
  project             = var.project_id
  name                = var.service_name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account                  = google_service_account.gateway_runner.email
    timeout                          = "15s"
    max_instance_request_concurrency = 20

    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }

      env {
        name  = "ALLOWED_ORIGINS"
        value = var.allowed_origins
      }

      env {
        name  = "LLM_PROVIDER"
        value = var.llm_provider
      }

      env {
        name  = "AI_ALLOW_LIVE_CALLS"
        value = "false"
      }

      env {
        name  = "AI_DAILY_REQUEST_CAP"
        value = "100"
      }

      env {
        name  = "RATE_LIMIT_PER_IP_MAX"
        value = "60"
      }

      env {
        name  = "WRITE_RATE_LIMIT_MAX"
        value = "20"
      }

      startup_probe {
        http_get {
          path = "/healthz"
          port = 8080
        }
      }

      liveness_probe {
        http_get {
          path = "/healthz"
          port = 8080
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled,
    google_artifact_registry_repository.gateway,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  project  = var.project_id
  location = google_cloud_run_v2_service.gateway.location
  name     = google_cloud_run_v2_service.gateway.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}
