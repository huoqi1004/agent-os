---
name: system-info
description: 查看系统信息（CPU、内存、磁盘、网络状态等）
license: MIT
compatibility: agent-os-win, agent-os-linux
allowed-tools: app_launch
version: 1.0.0
author: agent-os
---

# 系统信息技能

## 触发条件
用户提到"系统信息"、"CPU"、"内存"、"磁盘"、"网络状态"等时匹配。

## 执行步骤
1. 启动系统监控工具或终端
2. 执行相应命令获取信息
3. 解析并返回格式化结果

## Windows 命令
- 任务管理器: taskmgr
- 系统信息: msinfo32
- 命令行: systeminfo

## Linux 命令
- 系统监视器: gnome-system-monitor
- CPU: lscpu, top
- 内存: free -h
- 磁盘: df -h
