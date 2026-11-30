# Gemini Quota

## Scope

macOS 透明置顶浮窗，显示 Gemini 周额度、5 小时额度及重置倒计时。
依赖已登录的 Antigravity CLI，安装由 [Brewfile](../../Brewfile) 声明；
查询协议与调用路径以实现为准，认证由 CLI 拥有。

## Key Contracts

- 圆环与数字均表示剩余额度；缺失数据不视为零额度。界面使用英文短文案，浮窗可直接拖动且不抢焦点。
- 再次打开应用时，若浮窗可见则弹出 `Hide` / `Quit` 菜单，若已隐藏则恢复浮窗。隐藏时继续刷新。
- Quit 取消刷新并等待查询子进程结束后退出；取消不得发布结果，查询失败保留上次成功数据并标记错误。

## Build & Validation

从仓库根运行 `task gemini-quota:build`；打包与安装以 [Taskfile](Taskfile.yaml) 为准。
签名验证通过后才发布，无菜单栏和 Dock 图标。

修改按影响范围验证原生构建、无 Shell PATH 的查询和交互；查询变化覆盖失败与取消，
布局变化覆盖极值与浅深背景。纯文档修改遵循上层检查要求。

## Architecture

- [gemini-quota.swift](gemini-quota.swift)：查询、状态、浮窗与应用生命周期，保持单文件实现。
- [Info.plist](Info.plist)：应用声明；图标与打包输入由 Taskfile 拥有。
