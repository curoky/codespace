---
name: import-macos-config
description: 在 macOS 本机把实际配置收回本仓库：同步受管 Home 配置和 app 偏好设置的改动，并盘点尚未纳管、值得持久化的 app 配置。用户要求同步、回收、导入 macOS 配置，或检查哪些 Mac app 配置还没进仓库时使用；不用于安装软件、装配配置或 Workspace 容器。
---

# Import macOS Config

先读 [macOS 约定](../../../macos/AGENTS.md)。受管配置的来源与本机路径的对应关系以
[home-links.sh](../../../macos/maintenance/home-links.sh) 和
[app-preferences.sh](../../../macos/maintenance/app-preferences.sh) 为准。本 skill 把本机改动反向收回仓库，
分两步：先同步受管配置，再盘点未纳管的配置。

默认两步都做。受管配置中来源明确的改动直接写回；新增纳管先列出候选，用户确认后再写入。
用户只要求查看时不改仓库。只修改仓库声明，不重新装配，不提交。通过 symlink 装配的文件就是仓库源文件，
编辑或还原会立即影响正在使用的 app。

## 凭据边界

看内容前先判断文件是否含凭据：

- 私钥、token/auth 文件、cookie、keyring、license、会话和历史只看路径，不读内容。
- JSON/TOML/plist 等可能混有凭据的文件先只列 key，再比较确认安全的字段；不直接 `diff` 或 `cat` 整个文件，
  也不输出整个 `defaults export`。
- 写回时只改需要的字段，不先整份复制再删凭据。
- 不运行 `security`，也不运行会读写钥匙串的 app 命令。

## 1. 同步受管配置

从仓库根目录运行，以下命令只读，只输出状态、路径或 key：

```bash
git status --short -- macos/home remote/workspace/rootfs/home/x
macos/maintenance/home-links.sh --check
macos/maintenance/app-preferences.sh --check
```

### 已写进 checkout 的改动

app 通过 symlink 写入的改动直接出现在 `git status` 中，链接目录（例如 VS Code `snippets`）里新建的文件
显示为未跟踪。它们可能与用户或其他 agent 正在进行的编辑混在一起，不还原，只判断并报告：

- 用户偏好保留。
- 工具自动重写、设备状态和疑似凭据单独列出，由用户决定是否还原。先看该文件的提交历史和
  `home-links.sh` 中的注释：有些状态是有意随偏好一起保存的，例如 T3 client settings。

### 未写进 checkout 的改动

| 状态 | 含义 | 处理 |
| --- | --- | --- |
| `CHANGED` | 复制文件的内容从未在来源路径提交过，或偏好设置的值不同 | 判断来源，见下 |
| `OUTDATED` | 复制文件等于来源的某个历史版本 | 通常是仓库更新后没有重新装配，保留仓库版本；可能是用户有意改回旧值时，请用户决定 |
| `REPLACED` | 应为 symlink 或文件的位置被其他类型占用 | app 保存时可能把 symlink 换成了普通文件，比较内容并写回有意的改动 |
| `LINK` | symlink 指向其他位置，或复制目标变成了 symlink | 查明是谁改的，不读取或覆盖它指向的内容 |
| `MISSING` | 本机没有该文件或 key | 可能从未装配，或 app 已重置；不因此删除仓库声明 |

逐个判断 `CHANGED` 和 `REPLACED` 的来源：

- **用户有意修改**：写回。本机副本可能比仓库旧，用 `git log -p -- <来源>` 对照，只取本机的改动，
  不覆盖仓库中更新的内容，也不覆盖未提交的编辑。
- **登录、信任和本机状态**：这正是这些文件采用复制的原因，见 `home-links.sh` 的注释，不写回。
- **工具自动重写**：字段重排、补全默认值、迁移标记、版本记录不写回。

偏好设置只检查已声明的 key。确认某个 key 不敏感后再单独看它的值。部分 app 退出时才保存设置，
用户说改过却没有差异时，请用户退出 app 后再检查。

保留仓库文件原有的注释和格式。来源判断不了就列出差异请用户决定。

## 2. 盘点未纳管的配置

从实际安装和使用的 app 出发，人工查看它们的配置，不机械列出所有多余文件：

1. 对照 [Brewfile](../../../macos/Brewfile)、[binman.yaml](../../../macos/binman.yaml) 和 `/Applications`，
   查看 `~`、`~/.config`、`~/Library/Application Support` 中各 app 的配置，只看路径和大小。
   跳过 cache、日志、数据库、会话、SDK 和 package store。
2. 对使用 `defaults` 保存设置的 app，只列 key，再挑出有意义的设置。已纳管 domain 中未声明的 key 也要看。
   窗口位置、最近文件、更新检查和 license 不是偏好。

   ```bash
   defaults export <domain> - |
     python3 -c 'import plistlib, sys; print(*sorted(plistlib.loads(sys.stdin.buffer.read())), sep="\n")'
   ```

3. `~/Library/Containers` 和 `~/Library/Group Containers` 会触发系统授权提示，`com.apple.*` 系统设置
   大多是状态；两者只在用户点名时查看。
4. 对候选的仓库路径运行 `git log -- <路径>`，并查看 `home-links.sh` 的提交历史和注释。以前有意删除或
   有意不分发的不再作为候选。

只有同时满足这些条件才值得纳管：体现用户的实际偏好，不含凭据，不绑定当前设备或项目，
且重装 Mac 后也需要。工具自动生成的完整默认配置、只有默认值的文件不纳管。

向用户列出候选：app、当前路径或 domain、有意义的设置、建议位置和装配方式，以及是否影响 Workspace。
没有候选就直接说明，不凑数。

## 写入仓库

- **选择位置**：macOS 专属配置放 `macos/home/`；Workspace 也需要的放 `remote/workspace/rootfs/home/x/`，
  它会随镜像发布，`/Users/x`、`/opt/homebrew` 等平台专属的值不写进去。配置归属遵循根
  [AGENTS.md](../../../AGENTS.md#key-contracts) 的“配置优先”。
- **选择装配方式**：app 能直接读取 checkout 时不装配。普通配置在 `home-links.sh` 中声明 link；
  app 会把凭据或本机状态写进同一文件时声明 copy，并注释原因。
- **偏好设置**：XML plist 放 `macos/home/Library/Preferences/<domain>.plist`，只保留有意义的 key，
  在 `app-preferences.sh` 中声明。不链接 `~/Library/Preferences` 中由 `cfprefsd` 管理的 plist。
- 同一来源可能装配到多个 app，例如 VS Code 与 Trae。写回前在 `home-links.sh` 中搜索来源路径，
  确认改动适用于所有目标。
- 只保留有意义的设置，不复制默认值。

## 收尾

检查 `git diff` 和新增文件，确认没有凭据、设备标识和无关改动。修改了 plist 时运行 `plutil -lint`，
再重新运行两个 `--check`：完整写回的复制文件和偏好设置不应再出现；只取了部分改动的、需要恢复 symlink 的和
新声明但未装配的仍会列出。

报告已写回的改动、等待确认的候选、有意不写回的差异及原因，以及未检查的路径。
恢复 symlink 或应用新声明由 [manage-macos-environment](../manage-macos-environment/SKILL.md) 负责；
`home-links.sh` 会覆盖所有复制文件，包括其中的登录和信任状态，需要时先向用户说明。
