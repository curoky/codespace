FROM docker.io/library/python:3.15-slim-trixie AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /opt/control
COPY pyproject.toml uv.lock ./
COPY src/ src/
RUN uv sync --locked --no-dev --no-editable --python /usr/local/bin/python

FROM docker.io/library/python:3.15-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 5230 x && useradd --no-log-init -m -u 5230 -g x x \
    && install -d -o x -g x -m 0700 /home/x/.ssh
COPY --from=dependencies /opt/control/.venv /opt/control/.venv
COPY --chmod=0444 image/ports.py /opt/control/ports.py
ENV HOME=/home/x PATH=/opt/control/.venv/bin:${PATH} PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8003
USER x
ENTRYPOINT ["python", "-m", "control.web.app"]
