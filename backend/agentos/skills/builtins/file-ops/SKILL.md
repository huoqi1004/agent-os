---
name: file-ops
description: 文件系统操作（创建、读取、移动、删除文件和目录）
license: MIT
compatibility: agent-os-win, agent-os-linux
allowed-tools: app_launch, input_type
version: 1.0.0
author: agent-os
---

# 文件操作技能

## 触发条件
用户提到"创建文件"、"打开文件"、"删除文件"、"移动文件"等时匹配此技能。

## 执行步骤
1. 打开文件管理器
2. 导航到目标目录
3. 执行文件操作

## 注意事项
- 删除操作是敏感动作，需要用户确认
- 移动文件前检查目标路径是否存在
- 创建文件时检查是否已存在同名文件
