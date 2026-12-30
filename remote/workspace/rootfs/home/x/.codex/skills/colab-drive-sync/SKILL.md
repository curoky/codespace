---
name: colab-drive-sync
description: 通过本机 `colab ssh --proxy-mode` 与 `rsync` 在已挂载 Google Drive 的 Colab 会话和本机之间增量拉取、推送及校验文件。用于在 macOS/Linux 与 Google Drive 之间同步目录或文件及断点续传，不用于管理 Colab 认证或本机应用安装。
---

# Colab Drive Sync

通过 `colab ssh --proxy-mode`（OpenSSH `ProxyCommand`）配合 `rsync`，在已挂载 Google Drive（默认 `/content/drive/MyDrive`）的 Google Colab 会话与本机之间进行断点续传、增量同步与校验。

## 前置核查

1. 确认 `colab`、`rsync`、`ssh` 可用，且本机已有 `~/.ssh/id_ed25519` 或 `id_ecdsa`（含 `.pub`）；若均不存在，用 `ssh-keygen -t ed25519 -N ""` 生成临时密钥，分别通过 `ssh -i <priv>` 与 `colab ssh --proxy-mode -i <pub>` 传入，结束后清理。
2. 运行 `colab sessions` 检查活跃会话；无可用会话时执行 `colab new -s <session>`。
3. **挂载 Google Drive 必须由用户在终端交互完成**：不要由 agent 直接执行 `colab drivemount`（需 TTY，会挂起）。若尚未挂载，请用户运行 `colab drivemount -s <session>`（或 `colab url -s <session> --open` 在浏览器挂载），确认目标路径可见后再继续。
4. 拉取大目录前先用 `df -h` 检查本机目标磁盘剩余空间。

## 同步与校验

复用 SSH 通道（Colab 内置 `sshd` 限制 `MaxStartups 1`，**禁止并发运行多个 `rsync`/`ssh` 进程**；异常断连后重连报 HTTP 429 时，在 `ProxyCommand` 中加 `--force` 清理旧连接）：

```bash
RSH="ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o BatchMode=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=6 -o ProxyCommand='colab ssh --proxy-mode -s <session>'"
```

- **拉取（Google Drive → 本机）**：先加 `-n` 预演，核对清单后再正式执行；目录路径末尾带 `/` 同步内容（避免多套一层），单文件去掉末尾 `/`：
  ```bash
  rsync -avh --partial --progress -s -e "$RSH" \
    "root@colab:/content/drive/MyDrive/<src>/" "<local-dst>/"
  ```
- **推送（本机 → Google Drive）**：先 `-n` 预演；目标目录不存在时先执行 `colab ssh -s <session> -- mkdir -p "/content/drive/MyDrive/<dst>"`，传输完成后执行 `colab ssh -s <session> -- sync` 刷新 Drive 挂载缓存：
  ```bash
  rsync -avh --partial --progress -s -e "$RSH" \
    "<local-src>/" "root@colab:/content/drive/MyDrive/<dst>/"
  ```
- **常用选项**：按需追加 `--exclude '*.gdoc' --exclude '*.gsheet' --exclude '*.gslides'`（在线文档快捷方式无法离线打开）、`--bwlimit <KB/s>`、`--delete`（镜像删除，谨慎开启）。
- **验收**：运行 `rsync -avhn --itemize-changes -s -e "$RSH"` 核对差异为 0（需要逐字节内容校验时追加 `-c`）。Linux 与 macOS APFS 的 `du -sh` 因块分配可能有 1–2% 差异，以 `rsync` 差异和校验和为准。
- **收尾**：确认传输与验收无误且无需继续使用该会话时，执行 `colab stop -s <session>` 释放 VM。

## 常见排查

- **HTTP 429**：确认无其他并发 SSH/`rsync` 连接后，在 `ProxyCommand` 中追加 `--force`（`colab ssh --proxy-mode --force -s <session>`）重试。
- **`rsync` 返回 23 且提示 `No such file or directory`**：通常为 Drive 未挂载或远端路径变更，确认已执行 `colab drivemount -s <session>` 并核对路径。
