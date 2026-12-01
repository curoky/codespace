# Shared publication settings; the Workspace runtime base varies by matrix entry.
group "default" {
  targets = ["workspace"]
}

target "_publication" {
  context   = "."
  platforms = ["linux/amd64"]
  network   = "host"
  output = ["type=image,push=true,oci-mediatypes=true,compression=zstd,compression-level=3"]
}

target "workspace" {
  inherits = ["_publication"]
  # Bake target names cannot contain dots; published image/cache tags remain unchanged.
  name = "workspace-${replace(image.tag, ".", "-")}"
  matrix = {
    image = [
      { base = "docker.io/debian:10", tag = "debian10" },
      { base = "docker.io/debian:13", tag = "debian13" },
      { base = "docker.io/ubuntu:26.04", tag = "ubuntu26.04" },
    ]
  }
  dockerfile = "platform/container/workspace/Dockerfile"
  target     = "workspace"
  args = {
    BASE_IMAGE = image.base
  }
  tags    = ["ghcr.io/curoky/codespace:workspace-${image.tag}"]
  # Distinct exporters must not race to overwrite the same registry cache manifest.
  cache-from = ["type=registry,ref=ghcr.io/curoky/codespace-cache:workspace-${image.tag}-amd64"]
  cache-to   = ["type=registry,ref=ghcr.io/curoky/codespace-cache:workspace-${image.tag}-amd64,mode=max,oci-mediatypes=true,compression=zstd,compression-level=3"]
}

target "resource" {
  inherits   = ["_publication"]
  dockerfile = "platform/container/workspace/resource.Dockerfile"
  target     = "resource"
  tags       = ["ghcr.io/curoky/codespace:workspace-resource"]
  cache-from = ["type=registry,ref=ghcr.io/curoky/codespace-cache:workspace-resource-amd64"]
  cache-to   = ["type=registry,ref=ghcr.io/curoky/codespace-cache:workspace-resource-amd64,mode=max,oci-mediatypes=true,compression=zstd,compression-level=3"]
}
