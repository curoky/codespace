FROM ghcr.io/curoky/codespace:service-s6

RUN /usr/local/bin/bm --prefix /usr/local install rclone \
  && find /usr/local/store -type d -exec chmod 0755 {} +

COPY remote/support/credential-share/rootfs/ /
RUN s6-setuidgid x mkdir /home/x/credentials \
  && /etc/s6/install-s6.sh /etc/s6/s6-rc.d
