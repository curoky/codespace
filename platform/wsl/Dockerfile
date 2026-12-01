FROM ghcr.io/curoky/codespace:workspace-ubuntu26.04

USER root

COPY platform/wsl/rootfs/ /

# WSL uses native Atuin login, not the Workspace's injected csecret key.
RUN rm /etc/s6/s6-rc.d/services/atuin-daemon/dependencies.d/atuin-login \
  && /usr/local/bin/s6-rc-compile /etc/s6/db.new \
    /etc/s6/s6-rc.d/init \
    /etc/s6/s6-rc.d/auth \
    /etc/s6/s6-rc.d/services \
    /etc/s6/s6-rc.d/bundles \
  && rm -rf /etc/s6/db \
  && mv /etc/s6/db.new /etc/s6/db
