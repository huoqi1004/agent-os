---
name: dev-assistant
description: 开发助手套件，覆盖 VSCode、Git、终端与浏览器开发者工具的启动与操作
license: MIT
compatibility: agent-os-win, agent-os-linux
allowed-tools: app_launch, input_type, input_click, input_hotkey, terminal_exec
version: 0.1.0
author: Agent OS
tags: [vscode, git, terminal, browser, devtools, development]
is_active: true
---

# 开发助手技能

## 触发条件
用户提到"打开 VSCode"、"编辑代码"、"Git 提交"、"终端运行命令"、"开发者工具"等时匹配此技能。

## 支持的应用
- VSCode: Windows=code, Linux=code
- Git 终端: Windows=wt.exe 或 Git Bash, Linux=gnome-terminal
- 浏览器开发者工具: Windows/Linux 均通过浏览器 F12 或 Ctrl+Shift+I 打开

## 标准 SOP（标准操作流程）

### SOP-1: VSCode - 打开项目并编辑保存后提交
1. 启动 VSCode:
   - 方式 A: 调用 app_launch，传入 `{"app": "code"}`
   - 方式 B: 在终端执行 `code <项目路径>` 直接打开项目文件夹
2. 等待窗口加载（约 3 秒），确认资源管理器侧边栏显示项目文件树
3. 打开文件:
   - 按 Ctrl+P，输入文件名快速打开
   - 或在资源管理器中点击文件
4. 编辑代码:
   - 在编辑区直接输入/修改
   - 保存: 按 Ctrl+S（或 Ctrl+K S 保存全部）
5. 打开集成终端: 按 Ctrl+` (反引号)
6. 在终端执行 Git 命令:
   - `git add .` 暂存所有更改
   - `git commit -m "提交信息"` 提交
   - 如需推送: `git push`
7. 关闭终端可再次按 Ctrl+`

### SOP-2: 终端 - 导航并执行命令
1. 启动终端:
   - Windows: 调用 app_launch，传入 `{"app": "wt.exe"}`
   - Linux: 调用 app_launch，传入 `{"app": "gnome-terminal"}`
2. 导航到目标目录: `cd <路径>`
3. 执行命令: 直接输入并按 Enter
4. 常用命令:
   - 查看目录: `ls` (Linux) / `dir` (Windows)
   - 查看当前路径: `pwd`
   - 创建目录: `mkdir <名称>`
   - 删除文件: `rm <文件>` / `del <文件>`
5. 命令执行完成后查看输出，确认结果

### SOP-3: 浏览器开发者工具调试
1. 确保浏览器已启动并打开目标页面
2. 打开开发者工具:
   - 按 F12 或 Ctrl+Shift+I
   - 或右键页面→"检查"
3. 常用面板:
   - Elements（元素）: 检查和编辑 DOM 与样式
   - Console（控制台）: 执行 JavaScript、查看日志
   - Network（网络）: 查看请求与响应
   - Sources（源代码）: 设置断点调试
4. 调试完成后按 F12 或 Ctrl+W 关闭开发者工具

## VSCode 常用快捷键
### 文件与导航
- Ctrl+P: 快速打开文件
- Ctrl+Shift+P: 打开命令面板
- Ctrl+`: 打开/关闭集成终端
- Ctrl+Shift+E: 显示资源管理器
- Ctrl+Shift+F: 全局搜索
- Ctrl+Shift+G: 显示源代码管理（Git）
- Ctrl+Shift+D: 显示运行与调试
- Ctrl+Shift+X: 显示扩展

### 编辑操作
- Ctrl+S: 保存文件
- Ctrl+K S: 保存全部文件
- Ctrl+Z: 撤销 | Ctrl+Y: 恢复
- Ctrl+/: 切换行注释
- Alt+Up/Down: 上下移动当前行
- Shift+Alt+Down: 向下复制当前行
- Ctrl+D: 选中下一个相同词
- Ctrl+F: 当前文件查找 | Ctrl+H: 查找替换

### 多光标与选择
- Alt+Click: 添加光标
- Ctrl+Alt+Up/Down: 添加光标到上下行
- Ctrl+Shift+L: 选中所有相同词

## Git 常用命令
- `git status`: 查看工作区状态
- `git add <文件>` / `git add .`: 暂存更改
- `git commit -m "信息"`: 提交
- `git push`: 推送到远程
- `git pull`: 拉取远程更新
- `git log --oneline -n 10`: 查看最近提交记录
- `git branch`: 查看分支
- `git checkout <分支>`: 切换分支
- `git merge <分支>`: 合并分支

## 注意事项
- Git 提交前应检查 `git status` 确认暂存内容，避免提交无关文件
- `git push --force` 为危险操作，必须经用户确认
- 终端执行命令时注意当前工作目录，避免误操作
- 开发者工具修改 DOM 为临时更改，刷新页面后失效
- VSCode 首次启动可能加载扩展较慢，建议超时 5 秒
- 在 Linux 上快捷键一致，但终端应用与文件路径分隔符不同
