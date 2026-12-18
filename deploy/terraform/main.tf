resource "kind_cluster" "this" {
  name           = var.cluster_name
  node_image     = var.node_image
  wait_for_ready = true

  kind_config {
    kind        = "Cluster"
    api_version = "kind.x-k8s.io/v1alpha4"

    node {
      role = "control-plane"

      dynamic "extra_port_mappings" {
        for_each = var.port_mappings
        content {
          container_port = tonumber(extra_port_mappings.key)
          host_port      = extra_port_mappings.value
          listen_address = "127.0.0.1"
          protocol       = "TCP"
        }
      }
    }
  }
}

resource "null_resource" "compose_network" {
  triggers = {
    cluster = kind_cluster.this.id
    node    = "${kind_cluster.this.name}-control-plane"
    network = var.compose_network
  }

  provisioner "local-exec" {
    command = "docker network inspect ${self.triggers.network} -f '{{range .Containers}}{{.Name}} {{end}}' | grep -qw ${self.triggers.node} || docker network connect ${self.triggers.network} ${self.triggers.node}"
  }
}

provider "kubernetes" {
  host                   = kind_cluster.this.endpoint
  cluster_ca_certificate = kind_cluster.this.cluster_ca_certificate
  client_certificate     = kind_cluster.this.client_certificate
  client_key             = kind_cluster.this.client_key
}

resource "kubernetes_namespace_v1" "app" {
  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of"          = "antifraud"
      "pod-security.kubernetes.io/enforce" = "restricted"
      "pod-security.kubernetes.io/warn"    = "restricted"
    }
  }

  depends_on = [null_resource.compose_network]
}

resource "kubernetes_resource_quota_v1" "app" {
  metadata {
    name      = "antifraud"
    namespace = kubernetes_namespace_v1.app.metadata[0].name
  }

  spec {
    hard = {
      "requests.cpu"    = "2"
      "requests.memory" = "2Gi"
      "limits.cpu"      = "6"
      "limits.memory"   = "4Gi"
      pods              = "20"
    }
  }
}
