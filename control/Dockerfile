FROM docker.io/library/debian:13

RUN apt-get update && apt-get install -y --no-install-recommends openssh-client ca-certificates curl util-linux gpg jq \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0755 /home/x/.ssh

# Use the same s6 binaries as the Workspace image.
RUN bash -o pipefail -c 'curl -fsSL https://raw.githubusercontent.com/curoky/standalone-binaries/refs/heads/master/cmd/binman/install.sh \
    | bash -s -- --prefix /usr/local' \
    && bm --prefix /usr/local install s6 s6-rc s6-linux-init s6-linux-utils s6-portable-utils execline \
    && find /usr/local/store -type d -exec chmod 0755 {} +

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /opt/control
COPY control/.python-version control/pyproject.toml control/uv.lock ./
COPY control/src/ ./src/
COPY --chmod=0444 control/deployment.yaml.gpg ./deployment.yaml.gpg
COPY control/rootfs/ /
COPY remote/runtime/s6/shared/skel/ /etc/s6/skel/
RUN --mount=type=bind,source=remote/runtime/s6/install-s6.sh,target=/tmp/install-s6.sh \
    find /etc/s6 -type d -exec chmod 0755 {} + \
    && bash /tmp/install-s6.sh /etc/s6/s6-rc.d/init /etc/s6/s6-rc.d/services /etc/s6/s6-rc.d/bundles
ENV UV_PYTHON_INSTALL_DIR=/opt/control/python
RUN uv sync --managed-python --locked --no-dev --no-editable --no-cache

COPY --chmod=0755 tools/csecret/csecret.sh /opt/csecret/csecret.sh
COPY --chmod=0444 tools/csecret/secrets.json.gpg /opt/csecret/secrets.json.gpg
ENV HOME=/home/x PATH=/opt/control/.venv/bin:${PATH} PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENV KRB5CCNAME=FILE:/var/lib/codespace/krb5-source/krb5_ccache
EXPOSE 8003
USER 5230:5230
ENTRYPOINT ["/etc/s6/init/bin/init"]
