# Gemini Quota

## Scope

macOS 透明置顶浮窗，显示 Gemini 周额度、5 小时额度及重置倒计时。
依赖已登录的 `~/.local/bin/agy`，通过 `/usage` JSON 查询额度；安装由
[Antigravity maintenance](../../maintenance/antigravity.sh) 负责，认证与网络请求由 CLI 拥有。

## Key Contracts

- 圆环与数字均表示剩余额度；缺失数据不视为零额度。界面使用英文短文案，浮窗可直接拖动且不抢焦点。
- 再次打开应用时，若浮窗可见则弹出 `Hide` / `Quit` 菜单，若已隐藏则恢复浮窗。隐藏时继续刷新。
- Quit 取消刷新并等待查询子进程结束后退出；取消不得发布结果，查询失败保留上次成功数据并标记错误。

## Build & Validation

从仓库根运行 `task gemini-quota:build`，构建并更新 `/Applications/Gemini Quota.app`。
签名验证通过后才替换同标识的旧应用。双击应用启动，无菜单栏和 Dock 图标。

应用改动需验证原生构建、无 Shell PATH 的启动、直接拖动、重复打开菜单与恢复浮窗及查询中 Quit；
查询逻辑覆盖失败与取消，布局覆盖满额数字、长倒计时和浅深背景。纯文档修改遵循上层检查要求。

## Architecture

- [gemini-quota.swift](gemini-quota.swift)：查询、状态、浮窗与应用生命周期，保持单文件实现。
- [Info.plist](Info.plist)：bundle 身份、最低系统版本与无 Dock 图标的应用声明。
- [AppIcon.icns](AppIcon.icns)：Finder 应用图标，随 bundle 签名。
- [Taskfile.yaml](Taskfile.yaml)：编译、打包与签名，由根 Taskfile 的 `gemini-quota` namespace 接入。
