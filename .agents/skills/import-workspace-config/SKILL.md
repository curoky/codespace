---
name: import-workspace-config
description: 在 Workspace 容器内把实际配置收回本仓库 rootfs：同步受管配置文件的改动，并盘点尚未纳管、值得持久化的 app 配置。用户要求同步、回收、导入容器配置，或检查哪些 app 配置还没进仓库时使用；不用于环境体检、安装软件或部署。
---

# Import Workspace Config

镜像构建时把 [rootfs](../../../remote/workspace/rootfs/) 复制到 `/`，之后在容器里改的配置不会回到
仓库，重建即丢失。本 skill 反向收回这些改动，分两步：先同步受管文件，再盘点未纳管的配置。

默认两步都做。受管文件中来源明确的改动直接写回；新增纳管先列出候选，用户确认后再复制。
用户只要求查看时不改仓库。只修改仓库声明，不改容器内的配置，不提交。

## 凭据边界

容器里的配置可能混有启动时注入的 token。看内容前先判断文件是否含凭据：

- 私钥、token/auth 文件、cookie、keyring、会话和历史只看路径，不读内容。
- JSON/TOML 等可能混有凭据的文件先只列 key，再比较确认安全的字段；不直接 `diff` 或 `cat` 整个文件。
- 写回时只改需要的字段，不先整份复制再删凭据。

## 1. 同步受管文件

从仓库根目录运行，脚本只读，只输出状态和路径：

```bash
bash .agents/skills/import-workspace-config/scripts/diff-rootfs.sh
```

| 状态 | 含义 | 处理 |
| --- | --- | --- |
| `CHANGED` | 内容从未在该路径提交过 | 判断来源，见下 |
| `OUTDATED` | 内容等于该路径的某个历史版本 | 通常是镜像较旧，保留仓库版本；mtime 晚于镜像中其他受管文件时，可能是用户有意改回旧值，请用户决定 |
| `LINK` | symlink 目标或文件类型不同 | 工具保存时可能把 symlink 换成了普通文件；有意的改动写回原目标，不把仓库的 symlink 改成文件 |
| `MOUNT` | 文件由 Host 单独挂载 | 归 Host 管理，不写回 |
| `MISSING` | 容器内没有，或无权查看 | 先查 `.dockerignore` 和较新的提交；不因此删除仓库文件 |
| `DELETED` | 工作树已删除但未提交 | 用户正在进行的改动，不恢复 |
| `UNREADABLE` | 当前用户无权读取 | 报告为未检查，不提权 |

逐个判断 `CHANGED` 的来源：

- **启动时生成**：在 `rootfs/etc/s6/s6-rc.d/` 中搜索相对 Home 的路径或文件名，脚本里常写成
  `$HOME/...`，搜绝对路径会漏掉。由 job 注入的字段（例如
  `claude-login` 写入的 token）不写回，只比较其余字段。
- **用户有意修改**：写回。镜像可能比仓库旧，用 `git log -p -- <file>` 对照，只取容器侧的改动，
  不覆盖仓库中更新的内容，也不覆盖未提交的编辑。
- **工具自动重写**：字段重排、补全默认值、迁移标记、版本记录不写回。

保留仓库文件原有的注释和格式。来源判断不了就列出差异请用户决定。

## 2. 盘点未纳管的配置

从实际安装和使用的 app 出发，人工查看它们的配置，不机械列出所有多余文件：

1. 列出 `~`、`~/.config`、`~/.local/share` 和各 app 目录中 rootfs 没有的文件，只看路径和大小。
   跳过 cache、日志、数据库、会话、SDK 和 package store。受管目录里新增的文件也要看，
   例如新建的 skill 或 alias 文件。
2. 检查 [data-init](../../../remote/workspace/rootfs/etc/s6/s6-rc.d/init/data-init/run.sh) 链接到 `/data`
   的目录，例如 T3 和 editor 的用户设置。它们重建后还在，但新 Workspace 没有。
3. 检查 `/etc` 中被修改的系统配置，排除发行版、安装脚本和启动 job 生成的文件。
4. 对候选路径运行 `git log -- <rootfs 路径>`。以前有意删除的不再作为候选。skill 或规则没有链接给某个
   agent 时，先查提交说明和 [home-links.sh](../../../macos/maintenance/home-links.sh) 的注释，可能是有意不分发。

只有同时满足这些条件才值得纳管：体现用户的实际偏好，不含凭据，不绑定当前设备或项目，
且新 Workspace 也需要。工具自动生成的完整默认配置、只有默认值的文件不纳管。

向用户列出候选：app、当前路径、有意义的设置、建议位置，以及是否影响 macOS。
没有候选就直接说明，不凑数。

## 写入仓库

- 普通文件放到 `remote/workspace/rootfs/` 下的同一路径，只保留有意义的设置，不复制默认值。
- 文件由模板生成时改模板，受管路径是 symlink 时改最终目标。
- `data-init` 持久化的目录可以放进 rootfs，但每次重建都会用镜像版本覆盖 `/data` 中的同名文件。用户会在
  界面里改的设置不要这样放，优先用 app 的系统级入口，例如 T3 的 `/etc/t3code/policy.json`、
  VS Code 的 `data/Machine/settings.json`；没有这类入口就说明覆盖行为，由用户决定，不自建同步机制。
  T3 遇到无效 policy 会拒绝启动，修改后运行 `t3 policy check <file>`。
- rootfs 的 Home 配置有一部分由 macOS 直接引用。修改前在 `macos/` 中搜索该路径；平台专属的值
  不写进共享文件。配置归属遵循根 [AGENTS.md](../../../AGENTS.md#key-contracts) 的“配置优先”。

## 收尾

检查 `git diff` 和新增文件，确认没有凭据、设备标识和无关改动，再重新运行脚本：直接写回的文件不应再出现；
只取了部分改动的仍会列出，改到其他入口（例如 T3 policy）的显示为 `OUTDATED`。

报告已写回的改动、等待确认的候选、有意不写回的差异及原因，以及未检查的路径。
说明改动在镜像重新构建并重建 Workspace 后才进入新容器。
