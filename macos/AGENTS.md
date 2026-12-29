# macOS Development Environment

## Scope

从 `~/workspace/codespace` 装配本机工具、Home、SSH client 与用户服务。
软件声明见 [Brewfile](Brewfile) 和 [binman.yaml](binman.yaml)，应用流程见
[manage-macos-environment](../.agents/skills/manage-macos-environment/SKILL.md)。App 行为由各自项目维护。

## Key Contracts

- [Workspace Home](../remote/workspace/rootfs/home/x/) 是共享基线，[macOS Home](home/)
  只放平台专属配置。优先原生读取；需装配发现入口时由 [home-links.sh](maintenance/home-links.sh) 链接，
  混写凭据或本机状态的文件按声明复制。写入链接可回写 checkout；重新装配会替换声明目标
  （含已存在的目录或本机副本），不清理父目录或自动迁移撤销项。
- Home 装配提供 SSH 配置与外部 Git 主机信任；Workspace 实例公钥和动态 SSH route 归
  [Control](../control/AGENTS.md)。GUI/LaunchAgent 不继承交互 Shell 环境，plist 不展开路径。
  Control 分别挂载 SSH 路由和公钥登记的两个输出目录。Home 装配按当前用户的绝对路径写入 Kerberos
  FILE cache 配置，供 Mac 签发票据和 Control 重连读取。见 [Mounts and file access](../control/DESIGN.md#mounts-and-file-access)。
- 安装、装配、登录和服务启用单独执行，脚本不互调。完整 Homebrew 收敛会清理未声明软件；
  失败保留现场，不做整套回滚。改 CLI binding 时重装对应工具，不以 PATH 切换替代。
  安装器接口读 [node-tool](../tools/node-tool/AGENTS.md) / [java-tool](../tools/java-tool/AGENTS.md)，
  预编译工具来自 [macOS 产物发布](../.github/workflows/publish-macos-cli-artifacts.yaml)。

## Validation

[macOS CI](../.github/workflows/validate-macos-environment.yaml) 在 PR 检查脚本、plist、
[装配行为](tests/) 与 Screen Task 构建；安装 smoke test 在 CLI 产物发布成功后、定时或手动运行。
GUI 加载、个人登录和真实事件另在本机验证。
