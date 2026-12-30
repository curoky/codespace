FROM docker.io/library/python:3.15-slim-trixie AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /opt/control
COPY control/pyproject.toml control/uv.lock ./
COPY control/src/ src/
RUN uv sync --locked --no-dev --no-editable --python /usr/local/bin/python

FROM docker.io/library/python:3.15-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client ca-certificates s6 util-linux gpg jq \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0755 /home/x/.ssh
COPY --from=dependencies /opt/control/.venv /opt/control/.venv
COPY --chmod=0444 control/image/ports.py control/config.yaml.gpg /opt/control/
COPY --chmod=0755 control/image/init.sh /opt/control/init.sh
COPY --chmod=0755 control/image/services/ /opt/control/services/
COPY --chmod=0755 tools/csecret/csecret.sh /opt/csecret/csecret.sh
COPY --chmod=0444 tools/csecret/secrets.json.gpg /opt/csecret/secrets.json.gpg
ENV HOME=/home/x PATH=/opt/control/.venv/bin:${PATH} PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8003
USER 5230:5230
ENTRYPOINT ["/opt/control/init.sh"]
