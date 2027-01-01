# Workspace 镜像权限

## s6 执行身份

```text
s6
├── 监督进程                                  root
│   ├── s6-svscan                             root
│   ├── s6-supervise                          root
│   ├── s6-linux-init-shutdownd               root
│   └── s6rc-oneshot-runner                   root
└── /etc/s6/s6-rc.d/                          root · x
    ├── auth/                                 root · x
    │   ├── antigravity-login/                x
    │   ├── atuin-login/                      x
    │   ├── claude-login/                     x
    │   ├── codex-llmbox-init/                root → x
    │   ├── colab-login/                      x
    │   ├── gh-login/                         x
    │   └── ssh-deploy-key-init/              x
    ├── init/                                 root · x
    │   ├── data-init/                        root → x
    │   ├── extra-init/                       root → x（手动）
    │   └── hosts-init/                       root
    └── services/                             root · x
        ├── atop/                             root
        ├── atuin-daemon/                     x
        ├── gocryptfs-workspace/              root（初始化／发布／清理） · x（加密进程／访问探针）
        ├── miniserve-logs/                   x
        ├── nixcache/                         x
        ├── osqueryd/                         x
        ├── podman/                           root → x
        ├── rclone-http/                      x
        ├── rclone-webdav/                    x
        ├── secret-mount/                     root → x
        ├── sshd/                             root（监听） · x（探针／会话）
        ├── supercronic/                      x
        └── t3code/                           root → x
```

## 文件树（Debian 13 明文实例）

```text
/                                             root:root    0755
├── bin → usr/bin                             root:root    0777
├── boot/                                     root:root    0755
├── data/                                     x:x          0700
├── dev/                                      root:root    0755
│   ├── fuse                                  root:root    0666
│   └── net/                                  root:root    0755
│       └── tun                               root:root    0666
├── etc/                                      root:root    0755
│   ├── containers/                           root:root    0755
│   ├── group                                 root:root    0644
│   ├── hosts                                 root:root    0644
│   ├── hosts.bk                              root:root    0600
│   ├── krb5.conf                             root:root    0644  （只读 bind）
│   ├── osquery/                              root:root    0755
│   │   └── osquery.conf                      root:root    0644
│   ├── passwd                                root:root    0644
│   ├── s6/                                   root:root    0755
│   │   ├── db/                               root:root    0755
│   │   ├── init/                             root:root    0755
│   │   │   └── bin/init                      root:root    0755
│   │   └── s6-rc.d/                          root:root    0755
│   │       ├── auth/codex-llmbox-init/
│   │       │   └── llmbox-init.sh            root:root    0644
│   │       ├── init/extra-init/
│   │       │   └── extra-init.sh             root:root    0644  （手动）
│   │       └── init/hosts-init/
│   │           └── hosts.txt                 root:root    0600
│   ├── shadow                                root:shadow  0640
│   ├── ssh/                                  root:root    0755
│   │   ├── authorized_keys/                  root:root    0755
│   │   │   └── x                             root:root    0644
│   │   └── workspace/                        root:x       0750
│   │       ├── ssh_host_ed25519_key          root:root    0600
│   │       └── ssh_host_ed25519_key.pub      root:root    0644
│   ├── subgid                                root:root    0644
│   ├── subuid                                root:root    0644
│   ├── sudoers                               root:root    0440
│   └── t3code/                               root:root    0755
│       └── policy.json                       root:root    0644
├── home/                                     x:x          0755
│   └── x/                                    x:x          0755
│       ├── .claude/                          x:x          0755
│       │   └── projects、file-history、plans、tasks、agent-memory → /data/.claude/ 下的同名目录
│       ├── .codex/                           x:x          0700
│       │   ├── llmbox.auth.json              x:x          0600
│       │   └── llmbox.config.toml            x:x          0600
│       ├── .codex-profile-llmbox/            x:x          0700
│       │   └── archived_sessions、sessions、sqlite → /data/.codex-profile-llmbox/ 下的同名目录
│       ├── .local/                           x:x          0755
│       │   ├── opt/                          x:x          0755
│       │   └── state/                        x:x          0755
│       │       └── osquery/                  x:x          0700
│       │           └── osqueryd.results.log  x:x          0600
│       ├── .ssh/                             x:x          0700
│       │   ├── git_deploy_key_ed25519        x:x          0600
│       │   └── git_deploy_key_ed25519.pub    x:x          0644
│       ├── .t3 → /data/.t3                   x:x          0777
│       ├── .trae/                            x:x          0755
│       ├── .trae-cn/                         x:x          0755
│       ├── .trae-cn-server/                  x:x          0755
│       │   └── ai-agent → /data/.trae-cn-server/ai-agent
│       ├── .trae-server/                     x:x          0755
│       └── .vscode-server/                   x:x          0755
├── lib → usr/lib                             root:root    0777
├── lib64 → usr/lib64                         root:root    0777
├── mnt/                                      root:root    0755
├── nix/                                      x:x          0755
│   ├── store/                                x:x          0755
│   └── var/nix/profiles/
│       └── default → default-1-link          x:x          0777
├── opt/                                      root:root    0755
│   ├── codespace/                            root:root    0755
│   │   └── bin/                              root:root    0755
│   ├── csecret/                              root:root    0755
│   ├── nvidia/                               root:root    0755
│   │   └── nvidia-container-toolkit/         root:root    0755
│   ├── podman/                               root:root    0755
│   │   ├── bin/                              root:root    0755
│   │   │   └── podman                        root:root    0755
│   │   ├── data/                             x:x          0700
│   │   │   └── graphroot/                    x:x          0700
│   │   └── network/                          x:x          0700
│   ├── secret/                               x:x          0700（镜像） · 0755（FUSE）
│   ├── toolpack/                             root:root    0755  （只读挂载）
│   └── wsl/                                  root:root    0755
├── proc/                                     root:root    0555
├── root/                                     root:root    0700
├── run/                                      root:root    0755
│   ├── cdi/                                  root:root    0755  （GPU）
│   │   └── nvidia.yaml                       root:root    0444  （GPU）
│   ├── gocryptfs-workspace/                   x:x          0700（加密模式，临时挂载点）
│   ├── s6/                                   root:root    0755
│   │   └── container_environment/            root:x       0710
│   │       └── CODESPACE_WORKSPACE_ENCRYPT   root:root    0644
│   ├── secrets/                              root:root    0755
│   │   └── codespace_workspace_key           x:x          0400（Podman） · root:x 0640（WSL）
│   ├── service/                              root:root    0755
│   │   └── t3code → s6-rc servicedir         root:root    0777
│   │       ├── event/                        root:root    3730
│   │       └── supervise/                    root:x       0710
│   │           ├── control                   root:root    0600
│   │           └── status                    root:root    0644
│   ├── sshd/                                 200:65534    0700
│   └── user/                                 root:root    0755
│       └── 5230/                             x:x          0700
│           └── podman/                       x:x          0700
│               └── podman.sock               x:x          0600
├── sbin → usr/sbin                           root:root    0777
├── srv/                                      root:root    0755
├── sys/                                      root:root    0555
├── tmp/                                      root:root    1777
├── usr/                                      root:root    0755
│   ├── bin/                                  root:root    0755
│   │   └── su                                root:root    4755
│   ├── lib/                                  root:root    0755
│   └── local/                                root:root    0755
│       ├── bin/                              root:root    0755
│       ├── sbin/                             root:root    0755
│       └── store/                            root:root    0755
│           ├── fuse3/bin/fusermount3         root:root    4755
│           ├── shadow/bin/newgidmap          root:root    4755
│           ├── shadow/bin/newuidmap          root:root    4755
│           └── sudo/bin/sudo                 root:root    4755
├── var/                                      root:root    0755
│   ├── log/                                  root:root    0755
│   │   ├── atop/                             root:root    0755
│   │   │   └── atop_YYYYMMDD                 root:root    0644
│   │   ├── s6.<job>.log                      root:root    0644
│   │   └── sudo/                             root:root    0700
│   └── run → /run                            root:root    0777
├── workspace
│   ├── 明文 → /workspace.plain               root:root    0777
│   ├── 加密挂载点                            root:root    0000（底层） · x:x 0700（FUSE）
│   └── 本地目录                              x:x          0700
├── workspace.enc/                            1001:1001    0755（明文实测） · x:x 0700（加密）
└── workspace.plain/                          x:x          0700  （明文）
```
