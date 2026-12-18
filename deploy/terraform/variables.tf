variable "cluster_name" {
  type    = string
  default = "antifraud"
}

variable "node_image" {
  type    = string
  default = "kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
}

variable "compose_network" {
  description = "Docker network of the compose infra (Kafka, ClickHouse, Postgres, Redis, Keycloak) the pods reach by name"
  type        = string
  default     = "antifraud_default"
}

variable "namespace" {
  type    = string
  default = "antifraud"
}

variable "port_mappings" {
  description = "Host port (on 127.0.0.1) for each NodePort"
  type        = map(number)
  default = {
    "30080" = 8080
    "30173" = 5173
  }
}
