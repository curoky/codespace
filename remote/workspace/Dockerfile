# syntax=docker/dockerfile:1.9.0
# Bake selects the runtime base; fixed build-stage images are declared inline.
ARG BASE_IMAGE

# --------------------------- Standalone binaries ----------------------------
FROM docker.io/debian:13 AS stage_sb
RUN apt-get update -y && apt-get install -y curl \
  && rm -rf /var/lib/apt/lists/*

COPY remote/workspace/config/binman.yaml /tmp/binman.yaml
# Binman currently resolves mutable OCI tags without a version/digest selector.
# Some packages expose sbin as a symlink to bin; preserve Debian's real directory after linking.
RUN rmdir /usr/local/sbin \
  && curl -fsSL https://raw.githubusercontent.com/curoky/standalone-binaries/refs/heads/master/cmd/binman/install.sh \
    | bash -s -- --prefix /usr/local \
  && /usr/local/bin/bm --prefix /usr/local install --file /tmp/binman.yaml \
  && rm -f /usr/local/sbin \
  && install -d /usr/local/sbin \
  && ln -s -r /usr/local/bin/bazelisk /usr/local/bin/bazel \
  && rm -rf /usr/local/store/nettools/bin/hostname \
  && rm -rf /usr/local/store/bazelisk/bin/sha256sum \
  && find /usr/local/store -type d -exec chmod 0755 {} +

# ---------------------------------- Conda -----------------------------------
FROM docker.io/debian:13 AS stage_conda

ADD --checksum=sha256:76cf791877078e74410f64e5c2ef7da4e217fd7a433c2c3674c9d9695225c3bb \
  https://repo.anaconda.com/miniconda/Miniconda3-py314_26.9.4-1-Linux-x86_64.sh \
  /tmp/miniconda.sh

RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates \
  && rm -rf /var/lib/apt/lists/* \
  && bash /tmp/miniconda.sh -b -u -p /home/x/.local/opt/conda \
  && rm /tmp/miniconda.sh \
  && /home/x/.local/opt/conda/bin/conda clean -afy

COPY remote/workspace/scripts/install-conda-environment.sh /home/x/.local/opt/conda/condabin/install-conda-environment

# ----------------------------------- Rust -----------------------------------
FROM docker.io/debian:13 AS stage_rust
ENV CARGO_HOME=/home/x/.local/opt/rust/cargo RUSTUP_HOME=/home/x/.local/opt/rust/rustup
ENV PATH=/home/x/.local/opt/rust/cargo/bin:${PATH}
ADD --checksum=sha256:b1c8cb14e30889e7e2999e6b69e62d9e9b9ffc0f4df8180564d306d9680e6c55 \
  https://static.rust-lang.org/rustup/archive/1.29.3/x86_64-unknown-linux-gnu/rustup-init \
  /tmp/rustup-init
# rustc and llvm-tools ship the same shared library in two locations. Keep both paths.
RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates curl \
  && rm -rf /var/lib/apt/lists/* \
  && chmod 0755 /tmp/rustup-init \
  && /tmp/rustup-init -y --profile minimal --no-modify-path --default-toolchain 1.100.1 \
  && rm /tmp/rustup-init \
  && rustup component add clippy rustfmt rust-src rust-analyzer llvm-tools \
  && rust_lib="$(rustc --print sysroot)/lib" \
  && rust_target_lib="$(rustc --print target-libdir)" \
  && for llvm in "$rust_lib"/libLLVM.so.*; do \
    duplicate="$rust_target_lib/${llvm##*/}"; \
    cmp -- "$llvm" "$duplicate" && ln -fT -- "$llvm" "$duplicate" || exit 1; \
  done

# ------------------------------------ Go ------------------------------------
FROM docker.io/debian:13 AS stage_go
ADD --checksum=sha256:7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840 \
  https://go.dev/dl/go1.27.4.linux-amd64.tar.gz \
  /tmp/go.tar.gz
RUN mkdir -p /home/x/.local/opt/go/go1.27.4 \
  && tar -xzf /tmp/go.tar.gz --strip-components=1 -C /home/x/.local/opt/go/go1.27.4 \
  && ln -s go1.27.4 /home/x/.local/opt/go/go1.27

# --------------------------- Workspace executables --------------------------
FROM docker.io/golang:1.27.4 AS stage_workspace_tools
ENV CGO_ENABLED=0
WORKDIR /src
COPY tools/go.mod tools/go.sum ./
# Cache mounts stay out of registry exports; builds also work when these mounts are empty.
RUN --mount=type=cache,target=/go/pkg/mod go mod download
COPY tools/node-tool/ ./node-tool/
COPY tools/java-tool/ ./java-tool/
COPY tools/codex-llmbox/ ./codex-llmbox/
RUN --mount=type=cache,target=/go/pkg/mod \
  --mount=type=cache,target=/root/.cache/go-build \
  go build -mod=readonly -trimpath -o /out/node-tool ./node-tool \
  && go build -mod=readonly -trimpath -o /out/java-tool ./java-tool \
  && go build -mod=readonly -trimpath -o /out/codex-llmbox ./codex-llmbox

FROM docker.io/golang:1.27.4 AS stage_workspace_agent
ENV CGO_ENABLED=0
WORKDIR /src
COPY remote/workspace/agent/ ./
RUN --mount=type=cache,target=/go/pkg/mod \
  --mount=type=cache,target=/root/.cache/go-build \
  go build -mod=readonly -trimpath -o /out/workspace-agent .

# ----------------------------------- Java -----------------------------------
FROM docker.io/debian:13 AS stage_java
RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates \
  && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:27eda854481d20806d918b30cdd417c6bed4fd15882e24f3595dc8ae7fb5d095 \
  https://github.com/adoptium/temurin8-binaries/releases/download/jdk8u514-b01/OpenJDK8U-jdk_x64_linux_hotspot_8u514b01.tar.gz \
  /tmp/openjdk8.tar.gz
ADD --checksum=sha256:005e57ee860978acfeeff1be2b30f770664fe2b941e9b803c61c76992086d107 \
  https://github.com/adoptium/temurin27-binaries/releases/download/jdk-27.0.1.1%2B4/OpenJDK27U-jdk_x64_linux_hotspot_27.0.1.1_4.tar.gz \
  /tmp/openjdk27.tar.gz
RUN mkdir -p /home/x/.local/opt/java/openjdk8 /home/x/.local/opt/java/openjdk27 \
  && tar -xzf /tmp/openjdk8.tar.gz --strip-components=1 -C /home/x/.local/opt/java/openjdk8 \
  && tar -xzf /tmp/openjdk27.tar.gz --strip-components=1 -C /home/x/.local/opt/java/openjdk27

ADD --checksum=sha256:52005a6a0783dee2fd324aea1cc7cc29e6239a700f2eea94f9dd685d072e3491 \
  https://github.com/coursier/coursier/releases/download/v2.1.27/cs-x86_64-pc-linux-static.gz \
  /tmp/cs.gz
RUN gzip -dc /tmp/cs.gz > /home/x/.local/opt/java/cs \
  && chmod 0755 /home/x/.local/opt/java/cs

ENV HOME=/home/x PATH=/home/x/.local/opt/java:${PATH} \
  COURSIER_CACHE=/home/x/.cache/coursier/v1
COPY --from=stage_workspace_tools /out/java-tool /home/x/.local/opt/java/java-tool
# IPv6-only local builds opt in; CI and installed Java tools keep their defaults.
ARG PREFER_IPV6=false
RUN --mount=type=cache,target=/home/x/.cache/coursier \
  java-tool \
    install maven@3.9.16 org.apache.maven:apache-maven:3.9.16 \
    --extract --type zip --classifier bin --prefer-ipv6="$PREFER_IPV6" \
    --executable mvn=bin/mvn --executable mvnDebug=bin/mvnDebug \
    --executable mvnyjp=bin/mvnyjp --inherit-java \
  && java-tool \
    install lemminx@0.40.0 org.eclipse.lemminx:org.eclipse.lemminx:0.40.0 \
    --prefer-ipv6="$PREFER_IPV6" \
    --repository https://repo.eclipse.org/content/repositories/lemminx-releases/ \
    --main lemminx=org.eclipse.lemminx.XMLServerLauncher

# ---------------------------------- Python ----------------------------------
FROM docker.io/debian:13 AS stage_python
COPY --from=stage_sb /usr/local/store/uv/bin/uv /usr/local/bin/uv
ENV UV_TOOL_DIR=/home/x/.local/opt/uv/tools \
  UV_TOOL_BIN_DIR=/home/x/.local/opt/uv/bin \
  UV_PYTHON_INSTALL_DIR=/home/x/.local/opt/uv/python \
  UV_PYTHON_BIN_DIR=/home/x/.local/opt/uv/bin \
  UV_LINK_MODE=copy
RUN --mount=type=cache,target=/root/.cache/uv \
  apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates \
  && rm -rf /var/lib/apt/lists/* \
  && uv python install --default 3.15.2 \
  && uv tool install copyparty==1.20.29 --python "$UV_PYTHON_BIN_DIR/python3.15" \
  && uv tool install licenseheaders==0.8.8 --python "$UV_PYTHON_BIN_DIR/python3.15" \
  && uv tool install netron==9.3.9 --python "$UV_PYTHON_BIN_DIR/python3.15" \
  && uv tool install mitmproxy==12.3.1 --python "$UV_PYTHON_BIN_DIR/python3.15" \
  && uv tool install git-filter-repo==2.47.0 --python "$UV_PYTHON_BIN_DIR/python3.15" \
  && uv tool install google-colab-cli==0.8.1 --python "$UV_PYTHON_BIN_DIR/python3.15" \
  && uv tool install dool==1.3.8 --python "$UV_PYTHON_BIN_DIR/python3.15"

# ---------------------------------- Node.js ---------------------------------
FROM stage_python AS stage_node
RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates libatomic1 patchelf xz-utils \
  && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:2fc22187ff0f84142061112bb34fa8e1f5161172f0735b8aa98ba45917fa2369 \
  https://nodejs.org/dist/v24.23.0/node-v24.23.0-linux-x64.tar.xz \
  /tmp/node24.tar.xz
ADD --checksum=sha256:9d71dc178e15eb59247e7acfc863b1ad501d0c8feffbec81ff775d43cfb0e8f1 \
  https://nodejs.org/dist/v26.14.0/node-v26.14.0-linux-x64.tar.xz \
  /tmp/node26.tar.xz
RUN mkdir -p /home/x/.local/opt/node/nodejs24 /home/x/.local/opt/node/nodejs26/lib /home/x/.local/opt/node/tools/bin \
  && tar -xJf /tmp/node24.tar.xz --strip-components=1 -C /home/x/.local/opt/node/nodejs24 \
  && tar -xJf /tmp/node26.tar.xz --strip-components=1 -C /home/x/.local/opt/node/nodejs26 \
  && cp -L /usr/lib/x86_64-linux-gnu/libatomic.so.1 /home/x/.local/opt/node/nodejs26/lib/ \
  && patchelf --set-rpath '$ORIGIN/../lib' /home/x/.local/opt/node/nodejs26/bin/node

COPY --from=stage_sb /usr/local/store/pnpm/bin/pnpm /usr/local/bin/pnpm
ENV HOME=/home/x PATH=/home/x/.local/opt/node:${PATH}
COPY --from=stage_workspace_tools /out/node-tool /home/x/.local/opt/node/node-tool
RUN node-tool install defuddle@0.19.13 \
  && node-tool install markdownlint-cli2@0.24.2 \
  && node-tool install prettier@3.10.2 \
  && node-tool install @getpaseo/cli@0.19.2 \
    --allow-build node-pty --allow-build esbuild --allow-build msgpackr-extract

# --------------------------------- T3 Code ----------------------------------
FROM docker.io/debian:13 AS stage_t3code
ADD --checksum=sha256:fa7dac81fc43fe23a0fca9aff1dfbbd3aee1c34de8081a5c3055246153ced0d2 \
  https://github.com/pingdotgg/t3code/releases/download/v0.1.14/t3-0.1.14-linux-x64.tar.gz \
  /tmp/t3code.tar.gz
RUN mkdir -p /home/x/.local/opt/t3code \
  && tar -xzf /tmp/t3code.tar.gz --strip-components=1 -C /home/x/.local/opt/t3code \
  && rm /tmp/t3code.tar.gz

# ------------------------- NVIDIA Container Toolkit ------------------------
FROM docker.io/debian:13 AS stage_nvidia_container_toolkit
ADD --checksum=sha256:8faf7f3abbd13606d7a8519cec00f49fba407e136328850453ac1f0f94a0652f \
  https://github.com/NVIDIA/nvidia-container-toolkit/releases/download/v1.20.2/nvidia-container-toolkit_1.20.2_deb_amd64.tar.gz \
  /tmp/nvidia-container-toolkit.tar.gz
RUN tar -xzf /tmp/nvidia-container-toolkit.tar.gz -C /tmp \
  && install -d /opt/nvidia-container-toolkit \
  && dpkg-deb --fsys-tarfile \
    /tmp/release-v1.20.2-stable/packages/ubuntu18.04/amd64/nvidia-container-toolkit-base_1.20.2-1_amd64.deb \
    | tar -x -C /opt/nvidia-container-toolkit --strip-components=3 \
      ./usr/bin/nvidia-ctk \
      ./usr/bin/nvidia-cdi-hook

# ----------------------------------- Nix ------------------------------------
FROM docker.io/debian:13 AS stage_nix
RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates curl xz-utils \
  && rm -rf /var/lib/apt/lists/* \
  && useradd --create-home --uid 5230 --user-group x

RUN mkdir -m 0755 /nix && chown 5230:5230 /nix

COPY --chown=5230:5230 remote/workspace/rootfs/home/x/.config/nixpkgs/config.nix /home/x/.config/nixpkgs/config.nix

USER x
ENV PATH=${PATH}:/nix/var/nix/profiles/default/bin:/home/x/.nix-profile/bin
RUN export NIX_CONFIG='filter-syscalls = false' \
  && curl -fsSL https://nixos.org/nix/install | sh -s -- --no-daemon \
  && nix-channel --add https://nixos.org/channels/nixpkgs-unstable nixpkgs \
  && nix-channel --update \
  && nix-env -iA \
    nixpkgs.codex nixpkgs.claude-code nixpkgs.antigravity-cli \
    nixpkgs.xvfb nixpkgs.xvfb-run nixpkgs.bun nixpkgs.gcc16 \
    -p /nix/var/nix/profiles/default \
  && nix-collect-garbage -d \
  && nix-store --optimise

# --------------------------------- Runtime ----------------------------------
FROM ${BASE_IMAGE} AS workspace

COPY --link remote/workspace/rootfs/etc/ /etc/
COPY --link remote/runtime/s6/shared/skel/ /etc/s6/skel/
COPY --link remote/runtime/s6/shared/services/ /etc/s6/s6-rc.d/services/
COPY --link remote/workspace/rootfs/opt/ /opt/
COPY --link remote/workspace/rootfs/usr/ /usr/
COPY --link --chown=5230:5230 remote/workspace/rootfs/home/x/ /home/x/

COPY --link --from=stage_sb /usr/local /usr/local

# sshd and the unprivileged jobs share this root-owned installation.
COPY --link tools/csecret/ /opt/csecret/
RUN chmod 0755 /opt/csecret /opt/csecret/csecret.sh \
  && chmod 0644 /opt/csecret/secrets.json.gpg /opt/csecret/startup.sh.gpg

# Configure only rootfs and standalone tools; later SDK layers stay lazy on cache hits.
RUN --mount=type=bind,source=remote/workspace/scripts/configure-system.sh,target=/tmp/configure-system.sh \
  --mount=type=bind,source=remote/runtime/s6/install-s6.sh,target=/tmp/install-s6.sh \
  bash /tmp/configure-system.sh \
  && bash /tmp/install-s6.sh \
    /etc/s6/s6-rc.d/init \
    /etc/s6/s6-rc.d/auth \
    /etc/s6/s6-rc.d/services \
    /etc/s6/s6-rc.d/bundles

COPY --link --chown=5230:5230 --from=stage_workspace_agent /out/workspace-agent /opt/workspace-agent
COPY --link --from=stage_nvidia_container_toolkit /opt/nvidia-container-toolkit/ /opt/nvidia/nvidia-container-toolkit/

COPY --link --chown=5230:5230 --from=stage_nix /nix /nix
COPY --link --chown=5230:5230 --from=stage_nix /home/x/.nix-defexpr /home/x/.nix-defexpr
COPY --link --chown=5230:5230 --from=stage_nix /home/x/.nix-channels /home/x/.nix-channels
COPY --link --chown=5230:5230 --from=stage_nix /home/x/.local/state/nix /home/x/.local/state/nix
COPY --link --chown=5230:5230 --from=stage_python /home/x/.local/opt/uv /home/x/.local/opt/uv
COPY --link --chown=5230:5230 --from=stage_conda /home/x/.local/opt/conda /home/x/.local/opt/conda
COPY --link --chown=5230:5230 --from=stage_node /home/x/.local/opt/node /home/x/.local/opt/node
COPY --link --chown=5230:5230 --from=stage_t3code /home/x/.local/opt/t3code /home/x/.local/opt/t3code
COPY --link --chown=5230:5230 --from=stage_go /home/x/.local/opt/go /home/x/.local/opt/go
COPY --link --chown=5230:5230 --from=stage_rust /home/x/.local/opt/rust /home/x/.local/opt/rust
COPY --link --chown=5230:5230 --from=stage_java /home/x/.local/opt/java /home/x/.local/opt/java
COPY --link --chown=5230:5230 --from=stage_workspace_tools /out/codex-llmbox /home/x/.local/opt/codex-llmbox/bin/codex-llmbox

USER root
ENTRYPOINT ["/etc/s6/init/bin/init"]
