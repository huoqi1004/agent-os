---
name: office-automation
description: Office 办公自动化套件，覆盖 Word、Excel、邮件与日历的启动、编辑与格式化操作
license: MIT
compatibility: agent-os-win, agent-os-linux
allowed-tools: app_launch, input_type, input_click, input_hotkey
version: 0.1.0
author: Agent OS
tags: [office, word, excel, email, calendar, automation]
is_active: true
---

# Office 办公自动化技能

## 触发条件
用户提到"打开 Word"、"新建文档"、"Excel 录入数据"、"发送邮件"、"格式化文字"、"邮件合并"等时匹配此技能。

## 支持的应用
- Word: Windows=winword, Linux=libreoffice --writer
- Excel: Windows=excel, Linux=libreoffice --calc
- Outlook: Windows=outlook, Linux=thunderbird
- PowerPoint: Windows=powerpnt, Linux=libreoffice --impress

## 常用 UI 模式
### Word / Excel / PowerPoint 通用 Ribbon 结构
- 顶部选项卡（Tab）: 文件 | 开始 | 插入 | 页面布局/布局 | 公式 | 数据 | 审阅 | 视图
- "文件"菜单（File 菜单）位于最左侧，包含: 新建 | 打开 | 保存 | 另存为 | 打印 | 导出 | 选项
- 快速访问工具栏位于左上角: 保存( Ctrl+S ) | 撤销( Ctrl+Z ) | 恢复( Ctrl+Y )
- Excel 单元格编辑栏: 名称框（左）| 编辑栏（右），位于 Ribbon 下方
- 状态栏位于底部: 页码/单元格坐标 | 缩放滑块

### Outlook 界面结构
- 左侧栏: 邮件 | 日历 | 联系人 | 任务（底部切换图标）
- 中间列: 邮件/日历列表
- 右侧: 阅读窗格 / 日历详情

## 标准 SOP（标准操作流程）

### SOP-1: Word - 新建文档并录入保存
1. 启动 Word: 调用 app_launch，传入 `{"app": "winword"}`
2. 等待窗口出现（约 3 秒），确认空白文档已就绪
3. 点击编辑区域，使用 input_type 录入文本内容
4. 若需格式化文本:
   - 选中目标文本（鼠标拖选或 Shift+方向键）
   - 通过"开始"选项卡设置: 字体、字号、加粗( Ctrl+B )、斜体( Ctrl+I )、下划线( Ctrl+U )
   - 段落设置: 对齐方式、行距、项目符号
5. 保存文档: 按 Ctrl+S 或点击"文件"→"保存" / "另存为"
6. 在弹出的保存对话框中选择路径并输入文件名，点击"保存"

### SOP-2: Excel - 录入数据并格式化后另存
1. 启动 Excel: 调用 app_launch，传入 `{"app": "excel"}`
2. 等待空白工作簿加载完成
3. 单元格操作:
   - 选择单元格: 点击目标单元格或使用方向键导航
   - 录入数据: 选中单元格后直接输入，按 Enter 确认并下移
   - 编辑单元格: 双击单元格或按 F2 进入编辑模式
4. 格式化单元格:
   - 切换到"开始"选项卡
   - 设置数字格式（常规/数值/货币/日期）
   - 设置对齐方式（合并单元格、自动换行）
   - 设置边框、填充色
5. 调整列宽行高: 拖动列/行边界，或选中后使用"格式"→"自动调整列宽"
6. 另存为: 按 F12 或点击"文件"→"另存为"，选择路径与格式（.xlsx/.csv），点击保存

### SOP-3: 邮件合并（Mail Merge）概念流程
1. 准备主文档（Word）与数据源（Excel 或 CSV）
2. 在 Word 中切换到"邮件"选项卡
3. 点击"选择收件人"→"使用现有列表"，选择数据源文件
4. 插入合并域: 点击"插入合并域"，选择字段插入到文档对应位置
5. 预览结果: 点击"预览结果"检查合并效果
6. 完成合并: 点击"完成并合并"→"发送电子邮件"或"打印文档"

### SOP-4: Outlook 邮件发送
1. 启动 Outlook，切换到"邮件"视图
2. 点击"新建邮件"或按 Ctrl+N
3. 填写收件人、抄送、主题、正文
4. 如需附件: 点击"附加文件"或拖拽文件到正文区域
5. 点击"发送"或按 Alt+S

## 通用快捷键
- Ctrl+S 保存 | Ctrl+Z 撤销 | Ctrl+Y 恢复
- Ctrl+B 加粗 | Ctrl+I 斜体 | Ctrl+U 下划线
- Ctrl+C 复制 | Ctrl+V 粘贴 | Ctrl+X 剪切
- Ctrl+P 打印 | F12 另存为
- Excel: Ctrl+Home 回到 A1 | Ctrl+End 跳到数据末尾 | F2 编辑单元格

## 注意事项
- 首次启动 Office 应用可能较慢，建议超时设置为 5 秒
- 保存操作是敏感动作，若覆盖已有文件需用户确认
- 另存为时需注意文件格式选择（xlsx 与 csv 的差异）
- 邮件合并需要数据源字段与主文档占位符精确匹配
- 发送邮件前应检查收件人地址与附件，避免误发
- 在 Linux 上使用 LibreOffice 替代，快捷键与菜单结构有差异
