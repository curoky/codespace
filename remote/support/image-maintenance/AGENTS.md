# Host Image Maintenance

## Scope

[定时任务](rootfs/etc/supercronic/crontab) 预拉取 Workspace 镜像并清理 dangling images。
这是唯一挂载 Host rootful Podman socket 的 Service；不把此权限推广到其他容器。

任务写入的是 Host image store，而非容器内部。操作尽力执行，退出码不代表每项成功；
验证时核对 Podman API 响应和逐项日志，不在日常开发 Host 上尝试清理。部署输入归
[Control Plane](../../../control/AGENTS.md)。
