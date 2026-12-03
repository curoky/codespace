FROM docker.io/debian:trixie-slim

RUN apt-get update -y \
  && apt-get install -y --no-install-recommends ca-certificates curl tzdata \
  && useradd --create-home --uid 5230 --user-group x \
  && rm -rf /var/lib/apt/lists/*

RUN --mount=type=bind,source=remote/runtime/s6/binman.yaml,target=/tmp/binman.yaml \
    curl -fsSL https://raw.githubusercontent.com/curoky/standalone-binaries/refs/heads/master/cmd/binman/install.sh \
    | bash -s -- --prefix /usr/local \
  && /usr/local/bin/bm --prefix /usr/local install --file /tmp/binman.yaml \
  && find /usr/local/store -type d -exec chmod 0755 {} +

COPY remote/runtime/s6/shared/skel/ /etc/s6/skel/
# Service owns its rc.init and startup graph.
COPY remote/runtime/s6/rootfs/ /
COPY remote/runtime/s6/shared/services/miniserve-logs/ /etc/s6/s6-rc.d/miniserve-logs/
COPY remote/runtime/s6/shared/services/supercronic/ /etc/s6/s6-rc.d/supercronic/
COPY remote/runtime/s6/install-s6.sh /etc/s6/install-s6.sh

# Leaf images own cron policy; the shared base starts with no jobs.
RUN install -d /etc/supercronic \
  && touch /etc/supercronic/crontab \
  && /etc/s6/install-s6.sh /etc/s6/s6-rc.d

ENV MINISERVE_INTERFACES=0.0.0.0
ENTRYPOINT ["/etc/s6/init/bin/init"]
