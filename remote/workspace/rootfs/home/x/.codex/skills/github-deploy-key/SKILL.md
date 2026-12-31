---
name: github-deploy-key
description: 拉取 GitHub 仓库并在其 `.git` 目录下配置独立 SSH deploy key（`core.sshCommand` + GitHub read-write deploy key 登记），或为已有本地 checkout 补配/轮换 `.git/deploy-key`。不用于远端 Workspace 容器全局 deploy key（由 Control 管理）。
---

# GitHub Deploy Key

为本机仓库按仓库粒度配置独立 `.git/deploy-key`，避免全局 SSH 私钥扩散，并通过 `git rev-parse --git-common-dir` 兼容 `git worktree`。

## 约定

- **路径与仓库**：默认克隆到 `$HOME/workspace/<repo>`；省略 owner 时默认 `curoky/<repo>`。
- **密钥文件**：`<git-common-dir>/deploy-key`（Ed25519、空口令、`0600`）与 `deploy-key.pub`（`-C "deploy-key:<repo>"`、`0644`）。
- **Git 本地配置**：
  - `remote.origin.url`：`git@github.com:<owner>/<repo>.git`
  - `core.sshCommand`：`ssh -i "$(git rev-parse --git-common-dir)/deploy-key" -o IdentitiesOnly=yes -o IdentityAgent=none -o ControlMaster=no -o ControlPath=none`
  - 本地未设 `user.name`/`user.email` 时补 `curoky` / `cccuroky@gmail.com`（全局 `.gitconfig` 启用 `useConfigOnly = true`）。
- **GitHub 登记**：
  - 用 `csecret.sh get codespace_github_token`（macOS 路径未在 `PATH` 时用 `~/workspace/codespace/tools/csecret/csecret.sh`），仅以单次命令的 `GH_TOKEN` 传给 `gh`；禁止触碰钥匙串、输出 token/私钥或开启 `set -x`。
  - 标题：`<owner>/<repo> local checkout (<machine_id>)`（macOS 取 `ioreg -rd1 -c IOPlatformExpertDevice | awk -F'"' '/IOPlatformSerialNumber/{print $4; exit}'`，Linux 取 `hostname -s`）。
  - 默认注册为 read-write（`-w`）；同名旧 key 若公钥不同先删再建，一致则跳过。

## 标准流程

### 1. 拉取新仓库（公/私有通用）

先在临时目录生成密钥并登记到 GitHub，再用该密钥直接 SSH clone，最后将密钥移入 `<git-common-dir>` 并写入本地配置：

```bash
set -euo pipefail
owner="curoky"; repo="<repo>"; dir="$HOME/workspace/$repo"
[[ ! -e "$dir" ]] || { printf 'target already exists: %s\n' "$dir" >&2; exit 1; }
csecret_bin="$(command -v csecret.sh || printf '%s' "$HOME/workspace/codespace/tools/csecret/csecret.sh")"
token="$("$csecret_bin" get codespace_github_token)"
[[ -n "$token" ]]
serial="$(ioreg -rd1 -c IOPlatformExpertDevice 2>/dev/null | awk -F'"' '/IOPlatformSerialNumber/{print $4; exit}' || true)"
title="${owner}/${repo} local checkout (${serial:-$(hostname -s)})"
stale_ids="$(GH_TOKEN="$token" gh api --paginate "repos/${owner}/${repo}/keys" | jq -r --arg t "$title" '.[] | select(.title == $t) | .id')"
tmp="$(mktemp -d)" && trap 'rm -rf "$tmp"' EXIT
ssh-keygen -q -t ed25519 -N "" -C "deploy-key:${repo}" -f "$tmp/deploy-key" && chmod 600 "$tmp/deploy-key"
while IFS= read -r id; do
  [[ -n "$id" ]] || continue
  GH_TOKEN="$token" gh api --method DELETE "repos/${owner}/${repo}/keys/$id"
done <<<"$stale_ids"
GH_TOKEN="$token" gh repo deploy-key add "$tmp/deploy-key.pub" -R "${owner}/${repo}" -t "$title" -w
GIT_SSH_COMMAND="ssh -i '$tmp/deploy-key' -o IdentitiesOnly=yes -o IdentityAgent=none -o ControlMaster=no -o ControlPath=none" \
  git clone "git@github.com:${owner}/${repo}.git" "$dir"
common_dir="$(cd "$dir" && cd "$(git rev-parse --git-common-dir)" && pwd -P)"
mv "$tmp/deploy-key" "$common_dir/deploy-key" && mv "$tmp/deploy-key.pub" "$common_dir/deploy-key.pub"
chmod 600 "$common_dir/deploy-key" && chmod 644 "$common_dir/deploy-key.pub"
git -C "$dir" config --local core.sshCommand 'ssh -i "$(git rev-parse --git-common-dir)/deploy-key" -o IdentitiesOnly=yes -o IdentityAgent=none -o ControlMaster=no -o ControlPath=none'
git -C "$dir" config --local user.name "curoky"
git -C "$dir" config --local user.email "cccuroky@gmail.com"
```

### 2. 已有本地仓库补配或轮换

- 从 `git -C "$dir" remote get-url origin` 推断 `owner/repo`；若缺失 `.git/deploy-key` 或明确要求轮换，先在临时目录生成新密钥并替换 GitHub 同名 key，再覆盖 `<git-common-dir>/deploy-key{,.pub}`。
- 将 `origin` 改为 `git@github.com:<owner>/<repo>.git`，按上述约定写入 `core.sshCommand`（保留已有本地 `user.*`）。

## 验收

执行 `git -C "$dir" ls-remote origin HEAD`，确认仅凭 `.git/deploy-key` 认证成功；若新拉取阶段 clone 失败，顺手删除本次新建的 GitHub deploy key 并清理临时目录。
