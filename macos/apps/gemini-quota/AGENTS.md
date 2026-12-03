# Gemini Quota

## Scope

[macOS 额度浮窗](gemini-quota.swift)。认证由 Antigravity CLI 管理，打包和安装见 [Taskfile](Taskfile.yaml)。

## Key Contracts

- 显示剩余额度，缺失不当作零；浮窗不抢焦点、不加 Dock 或菜单栏图标。
  再次打开时恢复隐藏浮窗，或在已可见时提供 Hide/Quit；隐藏仍刷新。
- 查询失败保留上次成功数据并标记；Quit 取消并等待查询，不发布取消结果。

运行 `task gemini-quota:build`，发布前验证签名；查询改动用不继承 Shell PATH 的原生入口验证。
