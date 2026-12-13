variable "project_id" {
  description = "GCP Project ID hosting the scale-to-zero showcase gateway."
  type        = string
}

variable "region" {
  description = "GCP region for Cloud Run and Artifact Registry (us-central1 Free Tier or australia-southeast1)."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run v2 service name."
  type        = string
  default     = "industrial-energy-iot-gateway"
}

variable "artifact_registry_repo" {
  description = "Artifact Registry Docker repository ID."
  type        = string
  default     = "showcase-apps"
}

variable "container_image" {
  description = "Container image URI pushed to Artifact Registry."
  type        = string
}

variable "allowed_origins" {
  description = "Comma-separated CORS origins allowed to query the gateway."
  type        = string
  default     = "https://allen5288.github.io"
}

variable "llm_provider" {
  description = "AI provider mode ('sample' keeps external API spend at $0.00)."
  type        = string
  default     = "sample"
}

variable "create_ai_secret" {
  description = "Whether to provision an optional Secret Manager slot for future Gemini/OpenAI keys."
  type        = bool
  default     = false
}
