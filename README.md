# 智能体操作系统
# Agent OS - Cross-Platform Desktop Agent

基于 **Supervisor/Orchestrator-Worker** 架构和 **Hermes Agent** 持久化记忆机制的跨平台桌面自动化 Agent。

## 核心特性

- **跨平台**: Windows (UIA) + Linux (AT-SPI)，统一抽象层
- **Supervisor/Orchestrator-Worker**: DeepSeek 任务分解 + Hermes 风格 Agent Loop 编排
- **Hermes 记忆系统**: Working/Episodic/Semantic 三层记忆 + 向量检索 + 自动整合
- **Agent Skills**: 符合 agentskills.io 标准，SKILL.md + 统一 Skill Tool 聚合
- **Plugin/Hook**: pre/post_tool_call 钩子，安全审计 + 日志
- **语音交互**: 长按空格键语音输入 (faster-whisper STT + edge-tts TTS)
- **浏览器自动化**: Playwright 完整浏览器控制
- **执行透明度**: 步骤卡片实时渲染、暂停/继续/中断
- **敏感动作确认**: 独立确认弹窗，30秒超时自动拒绝

## 架构

```
agent-os/
├── backend/                         # FastAPI 后端
│   ├── agentos/
│   │   ├── config.py                # 全局配置
│   │   ├── platform.py              # 平台检测 + 工厂
│   │   ├── runtime.py               # 运行时单例
│   │   ├── core/                    # 数据模型/状态机/快照/敏感规则
│   │   ├── automation/              # 跨平台自动化 (Windows UIA + Linux AT-SPI)
│   │   ├── perception/              # 屏幕状态结构化 (UIA/AT-SPI → 文本)
│   │   ├── llm/                     # DeepSeek 客户端
│   │   ├── supervisor/              # Supervisor Agent (意图→任务分解)
│   │   ├── orchestrator/            # Hermes Agent Loop (编排引擎)
│   │   ├── workers/                 # Worker 池 (App/Input/UIA/Browser)
│   │   ├── skills/                  # Agent Skills 系统 (SKILL.md)
│   │   ├── memory/                  # Hermes 记忆 (SQLite + 向量检索)
│   │   ├── plugins/                 # Plugin/Hook 系统
│   │   ├── voice/                   # STT + TTS
│   │   ├── context/                 # SOUL.md / MEMORY.md / USER.md / AGENTS.md
│   │   └── server/                  # FastAPI (REST + WebSocket)
│   ├── requirements.txt
│   └── run_server.py
├── frontend/                        # PySide6 前端
│   ├── agentos_ui/
│   │   ├── overlay.py               # 主浮窗面板
│   │   ├── config_window.py         # 配置面板 (5 Tab)
│   │   ├── confirm_dialog.py        # 敏感确认弹窗
│   │   ├── history_panel.py         # 历史任务面板
│   │   ├── skill_manager.py         # Skill 管理面板
│   │   ├── tray.py                  # 系统托盘
│   │   ├── voice_bar.py             # 语音录制条
│   │   ├── hotkey.py                # 跨平台热键
│   │   ├── long_press_detector.py   # 长按空格检测器
│   │   ├── ws_client.py             # WebSocket 客户端
│   │   ├── theme.py                 # 深色主题
│   │   └── toast.py                 # 通知气泡
│   ├── requirements.txt
│   └── run_ui.py
├── tests/                           # 测试目录
├── docs/                            # 文档目录
└── README.md
```

## 快速开始

### 安装

```bash
# 克隆仓库
git clone https://github.com/yourusername/agent-os.git
cd agent-os

# 安装后端依赖
cd backend
pip install -r requirements.txt

# 安装前端依赖
cd ../frontend
pip install -r requirements.txt
```

### 运行

```bash
# 启动后端服务
cd backend
python run_server.py

# 在另一个终端启动前端
cd frontend
python run_ui.py
```

## 环境要求

- Windows 10/11 或 Linux (X11/Wayland)
- Python 3.10+
- DeepSeek API Key (`https://platform.deepseek.com`)

## 安装

```powershell
# 后端
cd e:\agent-os\backend
pip install -r requirements.txt
playwright install chromium

# 前端
cd e:\agent-os\frontend
pip install -r requirements.txt
```

## 运行

**第一步：启动后端**

```powershell
cd e:\agent-os\backend
python run_server.py
```
后端运行在 `http://127.0.0.1:8765`。

**第二步：启动前端**

```powershell
cd e:\agent-os\frontend
python run_ui.py
```
系统托盘出现 Agent OS 图标，浮窗自动弹出。

**第三步：配置 DeepSeek API Key**

在前端浮窗点击 ⚙ 配置 → LLM Tab → 填入 API Key → 保存。

**第四步：下达指令**

- 文字：在浮窗输入框输入指令，回车或点"▶"
- 语音：长按空格键（≥300ms）开始录音，松开后自动识别
- 快捷指令：点击常用应用按钮

示例指令：
```
打开记事本输入 hello world
打开计算器
打开浏览器搜索今天北京天气
```

## 全局热键

| 热键 | 功能 |
|------|------|
| Ctrl+Space | 呼出/隐藏浮窗面板 |
| 长按 Space (≥300ms) | 开始语音录音，松开停止 |
| Ctrl+Alt+V | 开始/停止语音录音 (备选) |
| Ctrl+Alt+P | 暂停/继续任务 |
| Ctrl+Alt+C | 取消当前任务 |

## Hermes Agent Loop

```
用户指令
    ↓ WebSocket
AgentOSRuntime.run_command()
    ↓
┌── Hermes Agent Loop ──────────────────────────┐
│                                                │
│ 1. PERCEIVE   感知屏幕状态 (UIA/AT-SPI → 文本) │
│ 2. BUILD      组装多层上下文 (SOUL/MEMORY/USER) │
│ 3. THINK      DeepSeek 规划 (JSON mode)         │
│ 4. ACT        Worker 执行 (App/Input/UIA/Browser)│
│ 5. OBSERVE    记录记忆 + 推送前端 + TTS          │
│ 6. CONSOLIDATE 压缩上下文 + 记忆整合            │
│                                                │
└────────────────────────────────────────────────┘
```

## 记忆系统

| 层 | 存储 | 用途 |
|----|------|------|
| WorkingMemory | 内存 | 当前任务上下文 |
| EpisodicMemory | SQLite | 执行轨迹记录 |
| SemanticMemory | SQLite + 向量 | 学到的模式和规则 |
| Consolidator | 后台任务 | Episodic → Semantic 压缩 |

## Agent Skills

符合 agentskills.io 标准：

```
skills/builtins/
├── open-app/SKILL.md       # 启动应用
├── web-search/SKILL.md     # 网页搜索
├── file-ops/SKILL.md       # 文件操作
└── system-info/SKILL.md    # 系统信息
```

- 所有 Skill 聚合为统一的 `Skill` Tool
- Progressive Disclosure: 列表 → 按需加载正文
- 支持热加载（放入文件夹即生效）

## 跨平台对照

| 维度 | Windows | Linux |
|------|---------|-------|
| 控件感知 | UIA (uiautomation) | AT-SPI (pyatspi2) |
| 窗口管理 | pywinauto | xdotool / wmctrl |
| 输入 | pyautogui + pyperclip | pyautogui + wtype |
| 热键 | keyboard 库 | pynput (X11) / Wayland 降级 |
| 浏览器 | Playwright | Playwright |
| 托盘 | QSystemTrayIcon (原生) | QSystemTrayIcon (需 DE 支持) |

## 安全

- 敏感动作（输入/发送/支付/删除）执行前弹独立确认窗
- 30秒倒计时自动拒绝
- 6层安全防御：输入净化 → 工具过滤 → 敏感确认 → 命令审批 → 执行隔离 → 审计追踪
- API Key 仅存在本地配置文件

## License

MIT
