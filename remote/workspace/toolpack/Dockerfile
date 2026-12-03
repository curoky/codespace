# syntax=docker/dockerfile:1.9.0

# ---------------------------------- Binman ----------------------------------
FROM docker.io/debian:13 AS stage_bm
RUN apt-get update -y && apt-get install -y curl

# Binman currently resolves mutable OCI tags without a version/digest selector.
RUN curl -fsSL https://raw.githubusercontent.com/curoky/standalone-binaries/refs/heads/master/cmd/binman/install.sh \
    | bash -s -- --prefix /out

# ---------------------------- Binman packages -------------------------------
FROM stage_bm AS stage_sb
COPY remote/workspace/toolpack/binman.yaml /tmp/binman.yaml
WORKDIR /opt/toolpack/usr/local
RUN /out/bin/bm --prefix "$PWD" install --file /tmp/binman.yaml \
  && rm -f store/.lock \
  && find store -type d -exec chmod 0755 {} +

# ------------------------------ Build tools ---------------------------------
FROM stage_bm AS stage_uv
RUN /out/bin/bm --prefix /tmp/uv install --no-link uv \
  && install -m0755 /tmp/uv/store/uv/bin/uv /out/bin/uv \
  && rm -rf /tmp/uv

# ----------------------------------- LLVM -----------------------------------
FROM docker.io/debian:13 AS stage_llvm
RUN apt-get update -y \
  && apt-get install -y --no-install-recommends libatomic1 libncurses6 patchelf xz-utils
ADD --checksum=sha256:bd4d1c434ff69ef06d19e7934c04708da677e5f2eb51f5bcf052ab91818f0094 \
  https://github.com/llvm/llvm-project/releases/download/llvmorg-23.1.6/LLVM-23.1.6-Linux-X64.tar.xz \
  /tmp/llvm.tar.xz

# Match the CPython ABI required by liblldb, independently of stage_python.
ADD --checksum=sha256:5fb0ad8fb10728de5e0edc7d70b816263cbeed6760cea9d0bcd9846fd2039589 \
  https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.14.10%2B20261201-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz \
  /tmp/lldb-python.tar.gz

# Ship only the native C++ toolchain. LLDB resolves its bundled dependencies from lib/.
RUN sdk=/opt/toolpack/home/x/.local/opt/llvm/llvm23.1.6 \
  && mkdir -p "$sdk" \
  && tar -xJf /tmp/llvm.tar.xz -C "$sdk" --strip-components=1 --no-same-owner \
    --wildcards --anchored --no-wildcards-match-slash \
    --exclude='*/lib/clang/23/finclude' \
    --exclude='*/lib/clang/23/lib/*/libflang_rt.runtime.a' \
    '*/bin/clang' '*/bin/clang-23' '*/bin/clang++' '*/bin/clang-format' \
    '*/bin/lld' '*/bin/ld.lld' '*/bin/llvm-ar' '*/bin/llvm-ranlib' '*/bin/llvm-profdata' \
    '*/bin/llvm-symbolizer' '*/bin/llvm-addr2line' \
    '*/bin/lldb' '*/bin/lldb-server' '*/bin/lldb-dap' '*/bin/lldb-argdumper' \
    '*/lib/clang/23' '*/include/c++' '*/include/*unwind*' \
    '*/include/x86_64-unknown-linux-gnu' '*/lib/x86_64-unknown-linux-gnu' \
    '*/lib/liblldb.so*' '*/lib/python3.14/site-packages/lldb' '*/share/libc++' \
  && ln -s "${sdk##*/}" "${sdk%/*}/llvm23" \
  && tar -xzf /tmp/lldb-python.tar.gz -C "$sdk" --strip-components=1 --no-same-owner \
    --anchored --exclude=python/lib/python3.14/site-packages \
    --exclude=python/lib/python3.14/ensurepip --exclude=python/lib/python3.14/test \
    --exclude='python/lib/python3.14/lib-dynload/_tkinter*.so' \
    python/lib/libpython3.14.so.1.0 python/lib/python3.14 \
  && runtime="$sdk/lib/x86_64-unknown-linux-gnu" \
  && cp -L /usr/lib/x86_64-linux-gnu/libatomic.so.1 "$runtime/" \
  && patchelf --set-rpath '$ORIGIN' "$runtime/libc++.so.1.0" \
  && patchelf --set-rpath '$ORIGIN' "$runtime/libc++abi.so.1.0" \
  && for library in libform libncurses libpanel libtinfo; do \
    cp -L "/usr/lib/x86_64-linux-gnu/$library.so.6" "$sdk/lib/" || exit; \
  done \
  && for package in libatomic1 libncurses6 libtinfo6; do \
    install -Dm0644 "/usr/share/doc/$package/copyright" "$sdk/share/licenses/$package/copyright" || exit; \
  done

# ---------------------------------- Python ----------------------------------
FROM docker.io/debian:13 AS stage_python
COPY --from=stage_uv /out/bin/uv /usr/local/bin/uv
ENV UV_TOOL_DIR=/opt/toolpack/home/x/.local/opt/uv/tools \
  UV_TOOL_BIN_DIR=/opt/toolpack/home/x/.local/opt/uv/bin \
  UV_PYTHON_INSTALL_DIR=/opt/toolpack/home/x/.local/opt/uv/python \
  UV_PYTHON_BIN_DIR=/opt/toolpack/home/x/.local/opt/uv/bin
RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates \
  && uv python install --no-bin 3.9.25 3.10.22 3.11.18 3.12.16 3.13.18 3.14.10 3.15.2 \
  && uv tool install tensorboard==2.21.0 \
    --python /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.12.16-linux-x86_64-gnu/bin/python3.12 \
    --with tensorboard-plugin-profile==2.24.2 --with "setuptools==81.0.0"

# ----------------------------------- Java -----------------------------------
FROM docker.io/golang:1.27.4 AS stage_java_tool
WORKDIR /src
COPY tools/go.mod tools/go.sum ./
RUN go mod download
COPY tools/java-tool/ ./java-tool/
RUN CGO_ENABLED=0 go build -mod=readonly -trimpath -o /out/bin/java-tool ./java-tool

FROM docker.io/debian:13 AS stage_java
RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates
# java-tool validates the launcher runtime during installation; the JDK is not exported.
ADD --checksum=sha256:005e57ee860978acfeeff1be2b30f770664fe2b941e9b803c61c76992086d107 \
  https://github.com/adoptium/temurin27-binaries/releases/download/jdk-27.0.1.1%2B4/OpenJDK27U-jdk_x64_linux_hotspot_27.0.1.1_4.tar.gz \
  /tmp/openjdk27.tar.gz
RUN mkdir -p /home/x/.local/opt/java/openjdk27 \
  && tar -xzf /tmp/openjdk27.tar.gz --strip-components=1 -C /home/x/.local/opt/java/openjdk27

ADD --checksum=sha256:52005a6a0783dee2fd324aea1cc7cc29e6239a700f2eea94f9dd685d072e3491 \
  https://github.com/coursier/coursier/releases/download/v2.1.27/cs-x86_64-pc-linux-static.gz \
  /tmp/cs.gz
RUN gzip -dc /tmp/cs.gz > /usr/local/bin/cs \
  && chmod 0755 /usr/local/bin/cs

ENV HOME=/home/x
COPY --from=stage_java_tool /out/bin/java-tool /usr/local/bin/java-tool
ARG PREFER_IPV6=false
RUN java-tool \
    install ghidra@12.1.4 \
    https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.1.4_build/ghidra_12.1.4_PUBLIC_20260921.zip \
    --checksum sha256:ddac49f903da9d5bac833e5cc79395098b9c33cfd3279be5f31bd00387d2d4db \
    --root /opt/toolpack/home/x/.local/opt/java/tools \
    --extract --type zip --prefer-ipv6="$PREFER_IPV6" \
    --executable ghidra=ghidraRun --executable-dir ghidra-=support

# ---------------------------------- NVIDIA ----------------------------------
# CUDA 12.2 is the newest toolkit supported by the target Host's 535 driver.
FROM docker.io/nvidia/cuda:12.2.2-devel-ubuntu22.04 AS cuda_source
FROM nvcr.io/nvidia/devtools/nsight-systems-cli:2026.3.1-ubuntu22.04 AS nsys_source

# --------------------------------- Payload ----------------------------------
FROM docker.io/debian:13 AS payload
COPY --link --from=cuda_source /usr/local/cuda-12.2 /opt/toolpack/usr/local/cuda-12.2
COPY --link --from=cuda_source /opt/nvidia/nsight-compute /opt/toolpack/opt/nvidia/nsight-compute
COPY --link --from=nsys_source /opt/nvidia/nsight-systems-cli /opt/toolpack/opt/nvidia/nsight-systems-cli
COPY --link --from=stage_llvm /opt/toolpack/home/x/.local/opt/llvm /opt/toolpack/home/x/.local/opt/llvm
COPY --link --from=stage_sb /opt/toolpack/usr/local/bin /opt/toolpack/usr/local/bin
COPY --link --from=stage_sb /opt/toolpack/usr/local/store /opt/toolpack/usr/local/store
COPY --link --from=stage_sb /opt/toolpack/usr/local/profile /opt/toolpack/usr/local/profile
COPY --link --from=stage_java /opt/toolpack/home/x/.local/opt/java/tools /opt/toolpack/home/x/.local/opt/java/tools
COPY --link --from=stage_python /opt/toolpack/home/x/.local/opt/uv /opt/toolpack/home/x/.local/opt/uv

# ----------------------------------- Test -----------------------------------
FROM payload AS test
USER 5230:5230
RUN /opt/toolpack/home/x/.local/opt/llvm/llvm23/bin/clang --version \
  && test ! -e /opt/toolpack/home/x/.local/opt/go \
  && test ! -e /opt/toolpack/home/x/.local/opt/rust \
  && test ! -e /opt/toolpack/home/x/.local/opt/node \
  && test ! -e /opt/toolpack/home/x/.local/opt/java/openjdk8 \
  && test ! -e /opt/toolpack/home/x/.local/opt/java/openjdk27 \
  && test -x /opt/toolpack/usr/local/cuda-12.2/bin/nvcc \
  && test -x /opt/toolpack/opt/nvidia/nsight-compute/2023.2.2/ncu \
  && test -x /opt/toolpack/opt/nvidia/nsight-systems-cli/2026.3.1/bin/nsys \
  && test ! -e /opt/toolpack/usr/local/bin/bm \
  && test ! -e /opt/toolpack/usr/local/store/binman \
  && /opt/toolpack/usr/local/bin/radare2 -v \
  && /opt/toolpack/usr/local/bin/rizin -v \
  # && /opt/toolpack/usr/local/profile/clang-tools/bin/clang-format --version \
  # && /opt/toolpack/usr/local/profile/nodejs/bin/node --version \
  # && /opt/toolpack/usr/local/profile/protobuf/bin/protoc --version \
  # && /opt/toolpack/usr/local/profile/python/bin/python3 --version \
  && test -x /opt/toolpack/home/x/.local/opt/java/tools/bin/ghidra \
  && test -x /opt/toolpack/home/x/.local/opt/java/tools/envs/ghidra/payload/ghidraRun \
  && test ! -e /opt/toolpack/usr/local/bin/uv \
  && test ! -e /opt/toolpack/usr/local/bin/pnpm \
  && test ! -e /opt/toolpack/home/x/.local/opt/uv/bin/uv \
  && test ! -e /opt/toolpack/usr/local/store/uv \
  && test ! -e /opt/toolpack/usr/local/store/pnpm \
  && /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.9.25-linux-x86_64-gnu/bin/python3.9 --version \
  && /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.10.22-linux-x86_64-gnu/bin/python3.10 --version \
  && /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.11.18-linux-x86_64-gnu/bin/python3.11 --version \
  && /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.12.16-linux-x86_64-gnu/bin/python3.12 --version \
  && /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.13.18-linux-x86_64-gnu/bin/python3.13 --version \
  && /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.14.10-linux-x86_64-gnu/bin/python3.14 --version \
  && /opt/toolpack/home/x/.local/opt/uv/python/cpython-3.15.2-linux-x86_64-gnu/bin/python3.15 --version \
  && /opt/toolpack/home/x/.local/opt/uv/bin/tensorboard --version

# --------------------------------- Toolpack ---------------------------------
FROM test AS toolpack
USER root
