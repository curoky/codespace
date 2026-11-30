# Gemini Quota

## Scope

macOS 额度浮窗；查询与生命周期保持在 [gemini-quota.swift](gemini-quota.swift)，认证归
Antigravity CLI，打包/安装由 [Taskfile](Taskfile.yaml) 拥有。

## Key Contracts

- 圆环/数字表示剩余额度，缺失不当作零；英文短文案，可拖动且不抢焦点，无 Dock/菜单栏图标。
- 再次打开时，可见浮窗显示 Hide/Quit，隐藏浮窗恢复；隐藏仍刷新。
- Quit 取消并等待查询进程，取消不发布结果；查询失败保留上次成功数据并标记错误。

运行 `task gemini-quota:build`，签名验证后才发布。按影响验证 macOS 原生构建、无 Shell
PATH 的查询、失败/取消与交互；布局覆盖极值和浅深背景，文档修改不执行安装。
