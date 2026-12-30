FROM docker.io/library/debian:13

RUN apt-get update && apt-get install -y --no-install-recommends openssh-client ca-certificates s6 util-linux gpg jq \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0755 /home/x/.ssh

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /opt/control
COPY control/ ./
COPY control/rootfs/ /
ENV UV_PYTHON_INSTALL_DIR=/opt/control/python
RUN uv sync --managed-python --locked --no-dev --no-editable --no-cache \
    && chmod 0444 config.yaml.gpg

COPY --chmod=0755 tools/csecret/csecret.sh /opt/csecret/csecret.sh
COPY --chmod=0444 tools/csecret/secrets.json.gpg /opt/csecret/secrets.json.gpg
ENV HOME=/home/x PATH=/opt/control/.venv/bin:${PATH} PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENV KRB5CCNAME=FILE:/var/lib/codespace/krb5-source/krb5_ccache
EXPOSE 8003
USER 5230:5230
ENTRYPOINT ["/opt/control/init.sh"]
