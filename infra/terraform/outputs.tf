output "cloud_run_url" {
  description = "Live HTTPS URL of the scale-to-zero Industrial Energy & OT Cloud Run gateway."
  value       = google_cloud_run_v2_service.gateway.uri
}

output "artifact_registry_repository_url" {
  description = "Docker repository base path for gateway container builds."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.gateway.repository_id}"
}

output "runtime_service_account_email" {
  description = "Least-privilege service account email attached to the Cloud Run service."
  value       = google_service_account.gateway_runner.email
}
