terraform {
  required_version = ">= 1.9"

  required_providers {
    kind = {
      source  = "tehcyx/kind"
      version = "= 0.13.0"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "= 3.6.0"
    }
    null = {
      source  = "hashicorp/null"
      version = "= 3.3.2"
    }
  }
}
