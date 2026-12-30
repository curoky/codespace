---
name: use-github
description: 使用 gh CLI 与 GitHub API，包括按操作切换私有仓库读或 Actions 读写 token、触发 workflow 及排查认证与日志。
---

# Use GitHub

- 只读查询直接使用 `gh`，Workspace 由启动任务、macOS 由 `macos/maintenance/gh-login.sh`
  从 csecret 的 `github_token_public_read` 以 `--insecure-storage` 写入默认认证，不触发 macOS 钥匙串。
- 按操作选择 csecret key：
  `github_token_public_read` 用于公开仓库只读查询；`github_token_all_read` 用于私有仓库
  只读查询；`github_token_all_action_rw` 用于触发或管理 Actions、查看日志及其他需要
  Actions 写权限的操作。
- 用 `get KEY` 获取 token，只为目标命令设置 `GH_TOKEN`；用 `&&` 确保读取失败
  时不执行后续 API 请求。Workspace 示例如下；macOS 改用 `~/workspace/codespace/tools/csecret/csecret.sh`。

  ```bash
  token="$(csecret.sh get github_token_all_read)" && GH_TOKEN="$token" gh repo view OWNER/REPO
  ```

  ```bash
  token="$(csecret.sh get github_token_all_action_rw)" && GH_TOKEN="$token" gh run view --log-failed
  ```

- `get` 从安装的密文读取，输出原值且不追加换行；不要从 `/run/secrets/github_*`
  或维护明文取 token，不要为调试运行整文件 `decrypt`。
- token 仅作用于当前命令，不要全局 export、输出其内容或使用 `set -x`。读取失败先报告缺失
  key/密文/Workspace key，不自行生成或替换凭据；拥有写权限不代表用户授权执行写操作。
