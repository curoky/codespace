# CI publication uses one solver so all variants share the same software stages.
group "default" {
  targets = ["workspace"]
}

target "workspace" {
  # Bake target names cannot contain dots; published image/cache tags remain unchanged.
  name = "workspace-${replace(image.tag, ".", "-")}"
  matrix = {
    image = [
      { base = "debian:10", tag = "debian10" },
      { base = "debian:13", tag = "debian13" },
      { base = "ubuntu:26.04", tag = "ubuntu26.04" },
    ]
  }
  context    = "."
  dockerfile = "platform/container/workspace/Dockerfile"
  target     = "workspace"
  platforms  = ["linux/amd64"]
  args = {
    BASE_IMAGE = image.base
  }
  network = "host"
  tags    = ["ghcr.io/curoky/codespace:workspace-${image.tag}"]
  # Distinct exporters must not race to overwrite the same registry cache manifest.
  cache-from = ["type=registry,ref=ghcr.io/curoky/codespace-cache:workspace-${image.tag}-amd64"]
  cache-to   = ["type=registry,ref=ghcr.io/curoky/codespace-cache:workspace-${image.tag}-amd64,mode=max,oci-mediatypes=true,compression=zstd,compression-level=3"]
  output     = ["type=image,push=true,oci-mediatypes=true,compression=zstd,compression-level=3"]
}
