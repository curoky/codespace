#!/usr/bin/env bash
set -xeuo pipefail

userdel ubuntu -r || echo "ignore userdel failed"

usermod --lock root
useradd --no-create-home --uid 5230 --user-group --shell /usr/local/store/zsh/bin/zsh x
passwd -d x
# usermod -aG sudo x

useradd --uid 200 -g 65534 --home-dir /run/sshd --create-home --shell /usr/sbin/nologin sshd
mkdir -p /var/empty

chmod 4755 \
  /usr/local/store/fuse3/bin/fusermount3 \
  /usr/local/store/shadow/bin/newgidmap \
  /usr/local/store/shadow/bin/newuidmap \
  /usr/local/store/sudo/bin/sudo
rm -f /usr/local/bin/su /usr/local/sbin/su

install -d -o 5230 -g 5230 -m 0700 /opt/secret
chmod 0700 /home/x/.ssh
chmod 0755 /etc/ssh/authorized_keys
chmod 0644 /etc/ssh/authorized_keys/x
chmod 0440 /etc/sudoers
install -d -o 0 -g 0 -m 0700 /var/log/sudo
chmod 0755 /etc/fonts /etc/fonts/conf.d
chmod 0644 /etc/fonts/conf.d/60-bm-dejavu.conf /etc/fonts/conf.d/99-reject-type1.conf
chmod 0755 /etc/osquery
chmod 0644 /etc/osquery/osquery.conf
chmod -R u=rwX,go=rX /opt/csecret

# Let x reach its root-owned startup scripts, independent of checkout umask.
chmod a+x /etc/s6 /etc/s6/s6-rc.d{,/init,/init/extra-init,/auth,/auth/codex-llmbox-init,/auth/colab-login}
chmod a+r /etc/s6/s6-rc.d/auth/colab-login/seed.py

# Keep shared service history only in the Workspace image.
sed -i 's|^redirfd -w 1 /var/log/s6\.|redirfd -a 1 /var/log/s6.|' \
  /etc/s6/s6-rc.d/services/{miniserve-logs,supercronic}/run
