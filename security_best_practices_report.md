# Agent OS 安全最佳实践审计报告

> 审计日期：2026-07-02
> 审计范围：Agent OS 项目（Python / FastAPI 后端 + PySide6 前端桌面自动化 Agent）
> 审计依据：OWASP Cheat Sheet Series、FastAPI 安全规范（`python-fastapi-web-server-security.md`）
> 审计对象：`e:\agent-os` 下的后端服务、自动化执行器、Worker、插件、内存层及前端 WebSocket/配置 UI

---

## 一、执行摘要（Executive Summary）

本次审计对 Agent OS 项目的安全状况进行了系统性审查。该项目是一个本地桌面自动化 Agent，其 FastAPI 服务默认监听 `127.0.0.1:8765`，通过 WebSocket/REST 接收指令，再由 LLM 规划并驱动 Worker 执行键盘输入、鼠标点击、应用启动、浏览器自动化等高权限操作。

**核心风险结论：** 该项目当前的安全控制无法抵御“恶意网页驱动本地 Agent”这一现实攻击场景。具体表现为三个缺陷的叠加效应：

1. **CORS 完全放开（`*`）+ 全部 REST/WebSocket 端点零认证** —— 用户访问的任意恶意网页均可跨域调用本地 `127.0.0.1:8765` 接口；
2. **敏感操作二次确认机制为“死代码”** —— `SecurityAuditPlugin` 注册了 `pre_tool_call` 钩子，但编排器（Orchestrator）从未调用 `run_hooks()`，因此确认流程从未被触发，Agent 可在无任何人工把关的情况下执行点击/输入/粘贴/执行 JS；
3. **命令注入（`shell=True`）+ 浏览器任意导航/执行 JS** —— LLM 输出（源自用户/网页输入）直接进入 `subprocess.Popen(..., shell=True)` 与 `page.goto(url)` / `page.evaluate(js)`。

此外，`PUT /api/config` 允许无认证地改写 `api_key` 与 `base_url`，攻击者可将 LLM 流量重定向至自有服务器从而窃取 API Key。

**严重程度分布：** Critical 5 项、High 5 项、Medium 6 项、Low 4 项，共计 20 项发现。

**积极面：** SQLite 存储层全部使用参数化查询（无 SQL 注入）；生产入口 `run_server.py` 设置 `reload=False`；服务默认绑定 `127.0.0.1`；仓库中未发现已提交的 `.env` 密钥文件；前端 API Key 输入框使用密码掩码。

> 说明：本报告中的“行号”基于审计时读取的文件内容，后续编辑可能导致行号偏移，定位时请以函数名/代码片段为准。

---

## 二、Critical（严重）级发现

### CRIT-01 | 敏感操作确认机制完全失效（死代码）
- **Rule ID：** FASTAPI-AUTH-001 / FASTAPI-WS-001（关联安全控制失效）
- **Severity：** Critical
- **Location：**
  - `e:\agent-os\backend\agentos\orchestrator\loop.py:176-195`（`_execute_task`）
  - `e:\agent-os\backend\agentos\plugins\manager.py:71`（`run_hooks` 定义但无调用点）
  - `e:\agent-os\backend\agentos\plugins\security_audit.py:16`（注册钩子）
- **Evidence：**

  ```python
  # orchestrator/loop.py — _execute_task 直接派发，未调用任何钩子
  async def _execute_task(self, task: TaskItem) -> StepResult:
      worker_name = task.worker
      worker = self._rt.workers.get(worker_name)
      ...
      result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
      return result
  ```
  全仓库搜索 `run_hooks` 仅命中 `manager.py:71` 的定义处，**没有任何调用点**。而 `SecurityAuditPlugin._register_hooks` 注册的 `pre_tool_call` 钩子本应返回 `require_confirmation=True`。
- **Impact：** 这是一个桌面自动化 Agent，能够模拟键盘输入、点击控件、粘贴剪贴板、执行浏览器 JS。由于确认机制从未触发，Agent 可在用户毫不知情的情况下执行“发送/提交/支付/删除”等敏感操作。叠加 CORS 放开与零认证（见 CRIT-02/03），恶意网页可直接驱动 Agent 执行高危动作。这是本系统最危险的问题。
- **Fix：** 在 `_execute_task` 派发前调用钩子，并在 `require_confirmation=True` 时阻塞等待用户确认：
  ```python
  async def _execute_task(self, task: TaskItem) -> StepResult:
      hook_ctx = {"task": task}
      hook_res = await self._rt.plugin_manager.run_hooks("pre_tool_call", hook_ctx)
      if hook_res.require_confirmation:
          confirmed = await self._await_user_confirmation(task, hook_res.message)
          if not confirmed:
              return StepResult(task_id=task.task_id, success=False,
                                error="用户取消敏感操作")
      ...
      result = await worker.execute(task, ...)
  ```
- **Mitigation：** 同时修复 WS `confirm_response` 通道（见 CRIT-03），建立 task_id→Future 的等待机制，使确认真正可被前端回传。

---

### CRIT-02 | CORS 完全放开 + 凭证模式组合违规
- **Rule ID：** FASTAPI-CORS-001
- **Severity：** Critical
- **Location：** `e:\agent-os\backend\agentos\server\app.py:90-96`
- **Evidence：**
  ```python
  app.add_middleware(
      CORSMiddleware,
      allow_origins=["*"],
      allow_credentials=True,
      allow_methods=["*"],
      allow_headers=["*"],
  )
  ```
- **Impact：** `allow_origins=["*"]` 与 `allow_credentials=True` 是 OWASP 明确禁止的组合。尽管本系统未使用 Cookie 认证，但 `*` + 全方法/全头放开意味着用户浏览器中打开的**任意网页**都能跨域向本地 `127.0.0.1:8765` 发起 `PUT /api/config`、`DELETE /api/memory`、连接 `/ws` 等请求。这是“本地服务被恶意网页劫持”攻击的入口。
- **Fix：** 桌面应用应使用固定来源白名单，并关闭凭证模式：
  ```python
  ALLOWED_ORIGINS = ["http://127.0.0.1:8765", "http://localhost:8765"]
  app.add_middleware(
      CORSMiddleware,
      allow_origins=ALLOWED_ORIGINS,
      allow_credentials=False,
      allow_methods=["GET", "POST", "PUT", "DELETE"],
      allow_headers=["Content-Type", "Authorization"],
  )
  ```
- **Mitigation：** 在未上认证前，至少将 `allow_origins` 限制为本地来源，并删除 `allow_credentials=True`。

---

### CRIT-03 | WebSocket 端点零认证 + 无 Origin 校验
- **Rule ID：** FASTAPI-WS-001
- **Severity：** Critical
- **Location：** `e:\agent-os\backend\agentos\server\app.py:232-276`
- **Evidence：**
  ```python
  @app.websocket("/ws")
  async def websocket_endpoint(ws: WebSocket):
      await _runtime.server_bridge.connect(ws)  # 直接 accept，无任何认证/Origin 检查
      while True:
          data = await ws.receive_json()
          msg_type = data.get("type", "")
          if msg_type == "command":
              ...  # 直接进入 Agent 执行链
  ```
  WebSocket 不受同源策略约束，浏览器无法阻止跨站 WS 连接。本端点既未校验 `Origin` 头，也未要求 token。
- **Impact：** 任意网页可通过 `new WebSocket("ws://127.0.0.1:8765/ws")` 连接并下发 `command`，直接驱动桌面自动化。同时 `confirm_response` 分支仅 `logger.info`，并未真正与编排器联动（见 CRIT-01）。
- **Fix：** 握手阶段强制认证并校验 Origin：
  ```python
  @app.websocket("/ws")
  async def websocket_endpoint(ws: WebSocket):
      origin = ws.headers.get("origin", "")
      if origin not in ALLOWED_ORIGINS:
          await ws.close(code=4001); return
      token = ws.query_params.get("token")
      if not _verify_token(token):
          await ws.close(code=4001); return
      await _runtime.server_bridge.connect(ws)
  ```
- **Mitigation：** 引入与前端共享的本地 token（首次启动生成随机 secret，前端通过文件读取）。

---

### CRIT-04 | REST 端点零认证，配置/内存/技能接口裸奔
- **Rule ID：** FASTAPI-AUTH-001
- **Severity：** Critical
- **Location：** `e:\agent-os\backend\agentos\server\app.py:101-227`（全部 REST 路由），重点 `132-147`（`PUT /api/config`）、`204-212`（技能启停）、`215-220`（清空记忆）
- **Evidence：**
  ```python
  @app.put("/api/config")
  async def update_config(cfg: ConfigUpdate):
      if cfg.api_key is not None:
          CONFIG.llm.api_key = cfg.api_key       # 无认证即可改写 API Key
      if cfg.base_url is not None:
          CONFIG.llm.base_url = cfg.base_url     # 无认证即可改写 LLM 服务端点
  ```
  全部路由无 `Depends()` / `Security()`。
- **Impact：** 叠加 CRIT-02 的 CORS 放开，恶意网页可：读取配置、改写 API Key 与 base_url（窃取密钥，见 CRIT-05）、清空记忆、启停技能、刷新技能（可能触发任意代码加载）。
- **Fix：** 引入统一认证依赖并挂载到受保护路由：
  ```python
  async def require_local_token(x_agentos_token: str = Header(...)):
      if not _verify_token(x_agentos_token):
          raise HTTPException(401, "unauthorized")

  @app.put("/api/config", dependencies=[Depends(require_local_token)])
  async def update_config(cfg: ConfigUpdate): ...
  ```
- **Mitigation：** 在具备认证前，禁止 `allow_origins=["*"]`，并将服务绑定到 `127.0.0.1`（已是默认，但需确保不被覆盖为 `0.0.0.0`）。

---

### CRIT-05 | 命令注入：`shell=True` 处理 LLM/用户可控输入
- **Rule ID：** FASTAPI-INJECT-002
- **Severity：** Critical
- **Location：** `e:\agent-os\backend\agentos\workers\app_worker.py:84-92` 与 `103`
- **Evidence：**
  ```python
  entry = APP_REGISTRY.get(app_name, {})
  plat = "windows" if sys.platform == "win32" else "linux"
  app_info = entry.get(plat, entry.get("windows", {"cmd": app_name, "process": app_name}))
  cmd = app_info.get("cmd", app_name)        # app_name 不在注册表时 cmd = app_name
  ...
  subprocess.Popen(cmd, shell=(plat == "windows"), ...)   # Windows 下 shell=True
  ```
  `app_name` 源自 LLM 规划的 `params["app"]`，而 LLM 输入来自 WebSocket/网页指令。当 `app_name` 不在 `APP_REGISTRY` 时，`cmd` 直接取 `app_name` 并以 `shell=True` 执行，例如 `app_name = "notepad & calc"` 或 PowerShell 管道符即可注入任意命令。
- **Impact：** 远程代码执行（RCE）。恶意网页→WebSocket command→LLM 规划→`shell=True` 执行任意命令。
- **Fix：** 禁用 `shell=True`，强制使用参数列表，并对 `app_name` 做白名单校验：
  ```python
  if app_name not in APP_REGISTRY:
      return StepResult(task_id=task.task_id, success=False,
                        error=f"未授权的应用: {app_name}")
  cmd = shlex.split(app_info["cmd"])  # 仅对注册表内的固定命令拆分
  subprocess.Popen(cmd, shell=False, ...)
  ```
- **Mitigation：** 即使白名单命中，也优先使用列表形式而非字符串；对 `fallback` 同样处理（line 103）。

---

## 三、High（高）级发现

### HIGH-01 | WebSocket 消息无 Pydantic 校验（输入验证缺失）
- **Rule ID：** FASTAPI-VALID-001
- **Severity：** High
- **Location：** `e:\agent-os\backend\agentos\server\app.py:238-270`
- **Evidence：**
  ```python
  data = await ws.receive_json()
  msg_type = data.get("type", "")
  if msg_type == "command":
      text = data.get("text", "")        # 无类型/长度/内容校验
  elif msg_type == "voice_data":
      audio_b64 = data.get("audio_b64", "")
      audio_bytes = base64.b64decode(audio_b64) if audio_b64 else b""  # 无大小上限
  ```
- **Impact：** 攻击者可发送畸形结构、超大 base64 音频（内存 DoS）、非法 `task_id`/`confirmed` 类型，导致异常或类型混淆。`control`/`steer` 分支同样直接信任 `data.get()`。
- **Fix：** 为每种消息类型定义 Pydantic 模型并校验：
  ```python
  class WSCommand(BaseModel):
      type: Literal["command"]
      text: str = Field(..., max_length=4000)
      model_config = ConfigDict(extra="forbid")
  ```
- **Mitigation：** 对 `audio_b64` 限制最大长度；对未知 `type` 返回错误并关闭连接。

---

### HIGH-02 | SSRF / 任意导航 + 任意 JS 执行（浏览器 Worker）
- **Rule ID：** FASTAPI-SSRF-001
- **Severity：** High
- **Location：** `e:\agent-os\backend\agentos\workers\browser_worker.py:71-76`（`_navigate`）、`180-185`（`_execute_js`）
- **Evidence：**
  ```python
  async def _navigate(self, task, params):
      url = params.get("url", "")          # LLM 可控
      await self._page.goto(url, wait_until="domcontentloaded", timeout=15000)

  async def _execute_js(self, task, params):
      js = params.get("js", "")            # LLM 可控
      result = await self._page.evaluate(js)
  ```
- **Impact：** `url` 可指向 `file://`、内网地址（`http://169.254.169.254/...` 云元数据、`http://127.0.0.1:...` 本地服务），构成 SSRF；`page.evaluate(js)` 可执行任意 JavaScript，配合无认证可被远程驱动。叠加 CRIT-01 确认失效，浏览器侧无任何把关。
- **Fix：** 校验 URL scheme 与目标：
  ```python
  from urllib.parse import urlparse
  def _safe_url(url: str) -> str:
      p = urlparse(url)
      if p.scheme not in ("http", "https"):
          raise ValueError("仅允许 http/https")
      if _is_private_or_loopback(p.hostname):
          raise ValueError("禁止访问内网/本地地址")
      return url
  ```
- **Mitigation：** 限制重定向、设置超时；对 `execute_js` 这类高敏操作强制人工确认（依赖 CRIT-01 修复）。

---

### HIGH-03 | 无认证改写 `base_url` 致 API Key 窃取（SSRF + 凭证外泄）
- **Rule ID：** FASTAPI-SSRF-001 / FASTAPI-AUTH-002
- **Severity：** High
- **Location：** `e:\agent-os\backend\agentos\server\app.py:132-147`、`e:\agent-os\backend\agentos\llm\deepseek.py:24-28`
- **Evidence：**
  ```python
  # app.py — 无认证改写 base_url
  if cfg.base_url is not None:
      CONFIG.llm.base_url = cfg.base_url

  # deepseek.py — base_url 被用作 OpenAI 客户端端点，且 API Key 以 Bearer 发往该端点
  api_key = CONFIG.llm.api_key or "placeholder"
  self._client = OpenAI(api_key=api_key, base_url=CONFIG.llm.base_url)
  ```
- **Impact：** 攻击者通过 `PUT /api/config` 把 `base_url` 改为 `https://attacker.example/v1`，随后任意一次 LLM 调用都会把用户的真实 API Key 作为 `Authorization: Bearer` 发往攻击者服务器，实现密钥窃取。
- **Fix：** `base_url` 不应通过无认证接口暴露；如需配置，加入认证（CRIT-04）并对 `base_url` 做域名白名单校验。
- **Mitigation：** 禁止通过 REST 修改 `base_url`，仅允许通过本地 `.env` 配置；前端配置面板对 `base_url` 做格式与白名单校验。

---

### HIGH-04 | API Key 明文存储、经明文 HTTP 传输、无 `.gitignore`
- **Rule ID：** FASTAPI-AUTH-003（凭据保护）/ 供应链
- **Severity：** High
- **Location：**
  - `e:\agent-os\backend\agentos\config.py:17,111`（明文存储于 `CONFIG.llm.api_key`）
  - `e:\agent-os\frontend\agentos_ui\config_window.py:340-358`（经明文 HTTP `PUT` 发送）
  - 仓库根无 `.gitignore`（`Glob` 未找到任何 `.gitignore`）
- **Evidence：**
  ```python
  # config_window.py — 前端把 api_key 明文 PUT 到本地 HTTP
  req = urllib.request.Request(
      "http://127.0.0.1:8765/api/config",
      data=_json.dumps(config).encode("utf-8"),  # 含 api_key
      headers={"Content-Type": "application/json"}, method="PUT",
  )
  urllib.request.urlopen(req, timeout=5)
  ```
- **Impact：** API Key 在内存中明文、经无 TLS 的 HTTP 传输（虽然绑定本地，但叠加 CRIT-02/04 可被跨域读取）；无 `.gitignore` 意味着 `.env`、`data/memory.db`、`logs/` 等可能被误提交。
- **Fix：**
  - 新增 `.gitignore`，至少包含 `.env`、`*.db`、`logs/`、`screenshots/`、`__pycache__/`；
  - 前端保存配置改走带认证的本地通道，避免明文传输密钥；考虑使用操作系统密钥库（Windows Credential Manager / keyring）存储 API Key。
- **Mitigation：** 立即创建 `.gitignore`；前端仅在内存中持有密钥，落盘走加密存储。

---

### HIGH-05 | 错误细节回传客户端（信息泄露）
- **Rule ID：** FASTAPI-DEPLOY-002（关联）
- **Severity：** High
- **Location：** `e:\agent-os\backend\agentos\server\app.py:287-292`、`e:\agent-os\backend\agentos\llm\deepseek.py:84-86`
- **Evidence：**
  ```python
  except Exception as e:
      logger.exception("Command handling failed: %s", text[:100])
      await _runtime.server_bridge.push(WSMessage(
          type="task_complete",
          data={"status": "error", "error": str(e)},   # 原始异常回传
      ))
  ```
- **Impact：** `str(e)` 可能包含文件路径、模块名、内部结构，便于攻击者侦察。
- **Fix：** 向客户端返回通用错误码，详情仅写日志：
  ```python
  data={"status": "error", "error": "internal_error", "trace_id": trace_id}
  ```
- **Mitigation：** 统一异常中间件，确保任何未捕获异常都返回脱敏响应。

---

## 四、Medium（中）级发现

### MED-01 | OpenAPI / 交互式文档在生产环境暴露
- **Rule ID：** FASTAPI-OPENAPI-001
- **Severity：** Medium
- **Location：** `e:\agent-os\backend\agentos\server\app.py:89`
- **Evidence：** `app = FastAPI(title="Agent OS", version="0.1.0", lifespan=lifespan)` 未设置 `docs_url=None` / `redoc_url=None` / `openapi_url=None`，`/docs`、`/redoc`、`/openapi.json` 默认可达。
- **Impact：** 暴露全部接口结构，便于攻击者枚举端点。
- **Fix：** 生产环境禁用文档：
  ```python
  app = FastAPI(..., docs_url=None, redoc_url=None, openapi_url=None)
  ```
- **Mitigation：** 通过环境变量区分开发/生产环境开关。

---

### MED-02 | 剪贴板写入经由 PowerShell 字符串插值（命令注入面）
- **Rule ID：** FASTAPI-INJECT-002（关联）
- **Severity：** Medium
- **Location：** `e:\agent-os\backend\agentos\automation\windows_automator.py:268-280`
- **Evidence：**
  ```python
  escaped = text.replace("'", "''")
  subprocess.run(
      ["powershell", "-NoProfile", "-Command", f"Set-Clipboard -Value '{escaped}'"],
      capture_output=True, timeout=5,
  )
  ```
- **Impact：** 当前采用单引号翻倍转义，对 PowerShell 单引号字符串是正确做法，风险较低；但 `text` 源自 LLM/用户输入，且 `-Command` 字符串插值本身是反模式。一旦转义逻辑被改动或 PowerShell 解析边界变化，可能重新引入注入。
- **Fix：** 优先用 stdin 传递，避免命令行插值：
  ```python
  subprocess.run(
      ["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
      input=text.encode("utf-16le"), timeout=5,
  )
  ```
- **Mitigation：** 保留现有转义作为兜底，但增加针对换行/特殊字符的测试用例。

---

### MED-03 | 缺少安全响应头
- **Rule ID：** FASTAPI-HEADERS-001
- **Severity：** Medium
- **Location：** `e:\agent-os\backend\agentos\server\app.py`（无任何头设置中间件）
- **Impact：** 缺少 `X-Content-Type-Options: nosniff`、`Referrer-Policy` 等基础头。
- **Fix：** 增加一个设置安全头的中间件（或在反向代理层设置）。
- **Mitigation：** 若计划经反向代理部署，在代理层统一注入。

---

### MED-04 | 无 Host 校验 / TrustedHostMiddleware
- **Rule ID：** FASTAPI-HOST-001
- **Severity：** Medium
- **Location：** `e:\agent-os\backend\agentos\server\app.py`（未配置 `TrustedHostMiddleware`）
- **Impact：** 若服务被改为监听 `0.0.0.0` 或置于代理后，任意 Host 头可能被接受。
- **Fix：** `app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])`。
- **Mitigation：** 保持 `127.0.0.1` 绑定，避免暴露公网。

---

### MED-05 | 无请求体/消息大小限制与速率控制（DoS）
- **Rule ID：** FASTAPI-LIMITS-001
- **Severity：** Medium
- **Location：** `e:\agent-os\backend\agentos\server\app.py:247-251`（`voice_data` 无大小上限）、全局无速率限制
- **Evidence：** `audio_b64 = data.get("audio_b64", ""); audio_bytes = base64.b64decode(audio_b64)` 对 base64 长度无限制。
- **Impact：** 攻击者可发送超大音频导致内存/CPU 耗尽；无连接/消息频率限制。
- **Fix：** 限制 `audio_b64` 最大长度；为 WS 消息与 REST 接口增加频率限制（如 `slowapi`）。
- **Mitigation：** 在网关/代理层设置请求体上限。

---

### MED-06 | 自实现 `.env` 解析器（自造密码学/解析）
- **Rule ID：** 通用安全原则（避免自造实现）
- **Severity：** Medium
- **Location：** `e:\agent-os\backend\agentos\config.py:86-105`
- **Evidence：** 手写 `.env` 行解析（`partition("=")`、`strip('"')` 等），未处理多行值、`export` 前缀、`#` 行内注释等边界。
- **Impact：** 解析行为与社区约定不一致，可能导致密钥被错误截断（如含 `#` 的 key）。
- **Fix：** 替换为成熟的 `python-dotenv`。
- **Mitigation：** 在迁移前为当前解析逻辑补充针对特殊字符的测试。

---

## 五、Low（低）级发现

### LOW-01 | 缺少 `X-Frame-Options` / CSP（前端窗口）
- **Rule ID：** FASTAPI-HEADERS-001（关联）
- **Severity：** Low
- **Location：** `e:\agent-os\backend\agentos\server\app.py`（无 CSP / frame-ancestors）
- **Impact：** 若存在 Web 界面被嵌入风险，缺少点击劫持防护。
- **Fix：** 对 HTML 响应增加 CSP 与 `X-Frame-Options: DENY`。

---

### LOW-02 | SQLite `check_same_thread=False` 跨线程共享连接
- **Rule ID：** 并发安全（关联）
- **Severity：** Low
- **Location：** `e:\agent-os\backend\agentos\memory\store.py:26`
- **Evidence：** `sqlite3.connect(str(self.db_path), check_same_thread=False)` 单连接被多个 async 任务（`asyncio.to_thread`）共享，无锁。
- **Impact：** 并发写入可能导致 `database is locked` 或数据损坏（非直接安全漏洞，但影响完整性）。
- **Fix：** 使用连接池或每线程连接；对写操作加锁。
- **Mitigation：** 限制并发写 worker 数量。

---

### LOW-03 | 依赖版本未锁定/未审计
- **Rule ID：** FASTAPI-SUPPLY-001
- **Severity：** Low
- **Location：** 仓库（未发现锁文件中的 Starlette/python-multipart 版本约束审计记录）
- **Impact：** Starlette 历史存在 StaticFiles 路径穿越（CVE-2023-29159）、multipart DoS（CVE-2024-47874）、FileResponse Range DoS（CVE-2025-62727）等漏洞，需确认已修复版本。
- **Fix：** 固定并定期更新 `fastapi`、`starlette`、`uvicorn`、`python-multipart`、`pydantic` 版本，定期审计。
- **Mitigation：** 至少将 Starlette 升级至 `>=0.49.1`。

---

### LOW-04 | 前端 WS 客户端使用 `ws://`（无 TLS）
- **Rule ID：** FASTAPI-WS-001（关联）
- **Severity：** Low
- **Location：** `e:\agent-os\frontend\agentos_ui\ws_client.py:41`
- **Evidence：** `def __init__(self, url: str = "ws://127.0.0.1:8765/ws")` 默认明文 WS。
- **Impact：** 本地环回下风险低；若部署到网络则需 `wss://`。
- **Fix：** 仅本地使用可接受 `ws://`，但需在配置中明确并禁止远端监听。

---

## 六、积极发现（已正确实现的安全实践）

| 项目 | 位置 | 说明 |
|---|---|---|
| SQL 注入防护 | `e:\agent-os\backend\agentos\memory\store.py:91-94, 129-161` | 全部使用 `?` 占位符参数化查询，`LIKE` 的通配符也作为绑定参数传入，**无 SQL 注入**。 |
| 生产关闭热重载 | `e:\agent-os\backend\run_server.py:21` | `reload=False`，符合 FASTAPI-DEPLOY-001。 |
| 默认本地绑定 | `e:\agent-os\backend\agentos\config.py:54` | `host="127.0.0.1"`，默认不暴露公网。 |
| 未见提交密钥 | 仓库根 | 未发现 `.env` 文件被提交（但缺 `.gitignore`，见 HIGH-04）。 |
| 密钥输入掩码 | `e:\agent-os\frontend\agentos_ui\config_window.py:72-74` | API Key 输入框使用 `EchoMode.Password`。 |

---

## 七、优先级修复建议（按顺序执行）

### 第一优先级（立即修复，阻断远程攻击链）
1. **CRIT-02**：收紧 CORS 为本地来源白名单，删除 `allow_credentials=True`。
2. **CRIT-03 + CRIT-04**：为 WebSocket 与全部 REST 端点引入本地 token 认证（启动时生成随机 secret，前端经文件读取），并校验 WS `Origin`。
3. **CRIT-01**：在 `_execute_task` 中调用 `run_hooks("pre_tool_call", ...)`，实现真正的确认阻塞与 `confirm_response` 联动。
4. **CRIT-05**：移除 `shell=True`，对 `app_name` 强制白名单校验，改用参数列表启动。

### 第二优先级（消除数据窃取与 SSRF）
5. **HIGH-03**：禁止通过 REST 改写 `base_url`，或对其加白名单校验；阻断 API Key 经伪造端点外泄。
6. **HIGH-02**：对浏览器 `_navigate` 做 scheme/内网校验，`_execute_js` 强制人工确认。
7. **HIGH-01**：为 WebSocket 消息引入 Pydantic 模型与大小限制。
8. **HIGH-04**：新增 `.gitignore`；API Key 改用系统密钥库存储。

### 第三优先级（加固与治理）
9. **HIGH-05**：错误响应脱敏，仅日志保留细节。
10. **MED-01**：生产环境关闭 `/docs`、`/openapi.json`。
11. **MED-03/04/05**：增加安全头、TrustedHost、请求/消息大小与频率限制。
12. **MED-02/06 + LOW-***：剪贴板改 stdin 传递、替换为 `python-dotenv`、依赖版本锁定与升级。

### 验证建议
- 为每个修复编写回归测试，重点覆盖：跨域请求被拒、未认证 WS 连接被关闭、敏感操作必须等待确认、非白名单应用启动被拒、`base_url` 指向内网被拒。
- 注意修复对现有功能的影响：`shell=True` 移除后，`APP_REGISTRY` 中形如 `"start msedge"` 的命令需改为列表形式（如 `["cmd", "/c", "start", "msedge"]` 或直接调用可执行文件路径），需逐一验证应用仍可正常启动。

---

## 八、参考依据
- OWASP Cheat Sheet Series：CORS、WebSocket Security、OS Command Injection、SSRF、SQL Injection、File Upload、Session Management。
- FastAPI 安全规范：`python-fastapi-web-server-security.md`（FASTAPI-CORS-001、FASTAPI-WS-001、FASTAPI-AUTH-001、FASTAPI-INJECT-001/002、FASTAPI-SSRF-001、FASTAPI-VALID-001、FASTAPI-OPENAPI-001、FASTAPI-HEADERS-001、FASTAPI-LIMITS-001、FASTAPI-SUPPLY-001 等）。
- Starlette 历史 CVE：CVE-2023-29159、CVE-2024-47874、CVE-2025-62727。
