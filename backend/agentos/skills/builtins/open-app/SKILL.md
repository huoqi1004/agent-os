---
name: open-app
description: 启动常用 Windows/Linux 应用程序（记事本、计算器、浏览器等）
license: MIT
compatibility: agent-os-win, agent-os-linux
allowed-tools: app_launch
version: 1.0.0
author: agent-os
---

# 启动应用技能

## 触发条件
用户提到"打开"、"启动"、"运行"某个应用时匹配此技能。

## 支持的应用
- 记事本: Windows=notepad.exe, Linux=gedit
- 计算器: Windows=calc.exe, Linux=gnome-calculator
- 浏览器: Windows=msedge, Linux=firefox
- 文件管理器: Windows=explorer.exe, Linux=nautilus
- 终端: Windows=wt.exe, Linux=gnome-terminal
- 系统设置: Windows=ms-settings:, Linux=gnome-control-center

## 执行步骤
1. 使用 app worker 的 launch 动作
2. 传入 params: {"app": "应用名称"}
3. 等待窗口出现（通常 2 秒）
4. 如果启动失败，尝试 fallback 命令

## 注意事项
- 首次启动可能较慢，需要适当超时
- 在 Linux 上，应用名可能因桌面环境不同
- 如果应用已运行，应该聚焦窗口而非重新启动
