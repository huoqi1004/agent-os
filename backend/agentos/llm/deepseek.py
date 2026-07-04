"""DeepSeek/OpenAI-compatible LLM client."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from agentos.config import CONFIG

logger = logging.getLogger(__name__)


class DeepSeekClient:
    """OpenAI-compatible client for DeepSeek (or any OpenAI-compatible API)."""

    def __init__(self) -> None:
        self._client = None
        self._init_client()

    def _init_client(self):
        """Initialize the OpenAI-compatible client."""
        try:
            from openai import OpenAI
            api_key = CONFIG.llm.api_key or os.environ.get("AGENTOS_API_KEY", "")
            base_url = CONFIG.llm.base_url or None
            if api_key:
                self._client = OpenAI(
                    api_key=api_key,
                    base_url=base_url,
                    timeout=60.0,  # 60 second timeout
                    max_retries=2,  # auto-retry on transient errors
                )
                logger.info("LLM client initialized (model=%s, base=%s)",
                            CONFIG.llm.model, base_url or "default")
            else:
                logger.warning("DeepSeek API Key not configured. Set it via config panel or AGENTOS_API_KEY env var.")
        except ImportError:
            logger.error("openai package not installed. Run: pip install openai")
            self._client = None
        except Exception as e:
            logger.error("Failed to init LLM client: %s", e)
            self._client = None

    def _get_client(self):
        if self._client is None:
            self._init_client()
        return self._client

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        system_prompt: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
        conversation_history: list[dict] | None = None,
    ) -> dict[str, Any] | str:
        """Send a chat completion request.

        Args:
            messages: Current turn's messages
            system_prompt: System prompt
            conversation_history: Prior conversation turns for multi-turn context
            json_mode: Force JSON response
        Returns parsed dict if json_mode=True, otherwise raw text.
        """
        client = self._get_client()
        if not client:
            return {"error": "LLM client not initialized"}

        if json_mode:
            extra = {"response_format": {"type": "json_object"}}
        else:
            extra = {}

        all_messages = []
        if system_prompt:
            all_messages.append({"role": "system", "content": system_prompt})

        # Inject conversation history (prior turns) for multi-turn context
        if conversation_history:
            # Only inject the last few turns to avoid token overflow
            recent = conversation_history[-10:]  # Last 10 messages
            for msg in recent:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                if role in ("user", "assistant") and content:
                    all_messages.append({"role": role, "content": content})

        all_messages.extend(messages)

        try:
            resp = client.chat.completions.create(
                model=CONFIG.llm.model,
                messages=all_messages,
                temperature=temperature if temperature is not None else CONFIG.llm.temperature,
                max_tokens=max_tokens or CONFIG.llm.max_tokens,
                **extra,
            )
            text = resp.choices[0].message.content or ""
            if json_mode:
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    logger.warning("JSON parse failed, returning raw text: %s", text[:200])
                    return text
            return text
        except Exception as e:
            logger.exception("LLM chat_completion failed")
            # Try fallback model if configured
            fallback = CONFIG.llm.fallback_model
            if fallback and fallback != CONFIG.llm.model:
                logger.info("Trying fallback model: %s", fallback)
                try:
                    resp = client.chat.completions.create(
                        model=fallback,
                        messages=all_messages,
                        temperature=temperature if temperature is not None else CONFIG.llm.temperature,
                        max_tokens=max_tokens or CONFIG.llm.max_tokens,
                        **extra,
                    )
                    text = resp.choices[0].message.content or ""
                    if json_mode:
                        try:
                            return json.loads(text)
                        except json.JSONDecodeError:
                            return text
                    return text
                except Exception:
                    logger.error("Fallback model also failed")
            return {"error": str(e)}

    def plan_task(
        self,
        user_command: str,
        screen_summary: str,
        memory_context: str = "",
        conversation_history: list[dict] | None = None,
    ) -> dict[str, Any]:
        """Generate a task plan using the Supervisor prompt.

        Args:
            conversation_history: Prior conversation turns for multi-turn context.
        """
        system_prompt = self._build_supervisor_system_prompt()
        messages = [
            {"role": "user", "content": self._build_supervisor_user_prompt(
                user_command, screen_summary, memory_context
            )}
        ]
        result = self.chat_completion(
            messages, system_prompt=system_prompt, json_mode=True,
            conversation_history=conversation_history,
        )
        return result if isinstance(result, dict) else {"error": "invalid response"}

    def steer(self, current_context: str, new_instruction: str) -> str:
        """Handle /steer mid-execution guidance."""
        messages = [
            {"role": "user",
             "content": f"Current context:\n{current_context}\n\nNew instruction: {new_instruction}"}
        ]
        return self.chat_completion(messages, max_tokens=512)

    def consolidate_memory(self, episodes: list[dict]) -> list[dict]:
        """Extract patterns from episode history for semantic memory."""
        system_prompt = """You are a memory consolidator. Analyze the given execution episodes and extract useful patterns, rules, or preferences.
Return a JSON array of extracted patterns. Each pattern should have: category, key, value, description."""
        episodes_text = "\n".join(
            f"Episode {i+1}: {json.dumps(ep, default=str)}" for i, ep in enumerate(episodes[-10:])
        )
        messages = [{"role": "user", "content": f"Analyze these episodes and extract patterns:\n{episodes_text}"}]
        result = self.chat_completion(messages, system_prompt=system_prompt, json_mode=True, max_tokens=1024)
        if isinstance(result, dict) and "patterns" in result:
            return result["patterns"]
        if isinstance(result, list):
            return result
        return []

    def _build_supervisor_system_prompt(self) -> str:
        return """You are a task supervisor for a desktop automation agent. Your job is to break down user commands into a structured execution plan.

Available Workers:
- "app": Launch/close desktop applications. Actions: launch, close. Params: {app: "notepad|chrome|wechat|..."}
- "input": Keyboard/mouse input. Actions: type_text, click, press_enter, press_keys, hotkey, scroll. Params: {text, x, y, key, ...}
- "uia": UI element interaction. Actions: click_element, find_element, get_text, set_value, wait_element. Params: {name, control_type, ...}
- "browser": Full browser automation via Playwright. Actions: navigate, search, click, type, extract_text, screenshot. Params: {url, query, selector, ...}
- "web": Lightweight web search and content fetching (NO browser needed). Actions: search, fetch, fetch_structured, news, summary. Params: {query, url, max_results, max_chars}
- "finance": Financial market data. Actions: stock_quote, crypto_quote, forex_quote, market_overview, set_alert, check_alerts, trading_signal, stock_search. Params: {symbol, query, ...}
- "content": AI content generation for monetization. Actions: seo_article, social_post, product_description, ad_copy, email_marketing, script_generator, content_rewrite, topic_ideas. Params: {topic, keywords, platform, product, ...}
- "freelance": Freelance opportunity scanner. Actions: scan_jobs, analyze_rate, find_clients, price_service, skill_demand. Params: {skills, niche, service, ...}
- "knowledge": RAG knowledge base. Actions: add_document, search, list_docs, delete_doc, import_url, import_file. Params: {title, content, query, category, url, ...}
- "custom": Delegate to a user-defined custom sub-agent. Actions: delegate. Params: {agent_id: "<agent_id>", input: "<task description>"}. Use when the user's request matches a custom agent's specialty.
- "code": Code file operations and command execution (Vibe Coding). Actions: read_file, write_file, edit_file, create_file, delete_file, rename_file, list_dir, search_code, run_command, project_info, get_diff. Params vary by action:
  - read_file: {file_path, start_line?, end_line?} — Read file content with line numbers
  - write_file: {file_path, content} — Write/create a file (auto-backup)
  - edit_file: {file_path, old_text, new_text} — Search-replace edit (exact match required)
  - create_file: {file_path, content} — Create new file (fails if exists)
  - list_dir: {dir_path, pattern?, recursive?, max_depth?} — List directory tree
  - search_code: {pattern, dir_path?, file_pattern?, case_sensitive?} — Regex search codebase
  - run_command: {command, cwd?, timeout?, env?} — Execute shell command (safe sandbox)
  - project_info: {dir_path?} — Get project structure and tech stack info
  - get_diff: {cwd?} — Get git diff of current changes

CRITICAL - Template Variable System:
When a later task needs to use the output of an earlier task, use this template syntax in the params:
- {{task 1.result}} — inserts the full text result of task 1
- {{task 1.result.text}} — inserts the "text" field from task 1's result
- {{prev_result}} — inserts the result of the previous task

Example: If task 1 searches the web and task 3 needs to type the results into notepad:
  {"task_id": 1, "worker": "web", "action": "search", "params": {"query": "AI news today", "max_results": 5}, "description": "搜索AI新闻"}
  {"task_id": 2, "worker": "app", "action": "launch", "params": {"app": "notepad"}, "description": "启动记事本"}
  {"task_id": 3, "worker": "input", "action": "type_text", "params": {"text": "{{task 1.result}}"}, "description": "输入搜索结果"}

Rules:
1. Return ONLY valid JSON matching the schema below.
2. Be specific with parameters.
3. For commands that need web information (e.g. "搜一下xxx", "查一下xxx最新消息", "什么是xxx"):
   - Use "web" worker with "search" action to find relevant information first.
   - Then use "input" worker with "type_text" to type the search results into an open window (e.g. notepad).
   - Use {{task N.result}} to reference the search results.
4. For commands that need to visit a specific URL:
   - Use "web" worker with "fetch" action to get the page content.
5. For news queries (e.g. "最近的新闻", "今天发生了什么"):
   - Use "web" worker with "news" action.
6. If the command requires text output that should be displayed in an external app (e.g. user explicitly says "写到记事本", "打开word写"):
   - First launch an app like notepad, then use "input" worker with "type_text" to type the response.
   - Do NOT launch notepad for simple questions — use "direct_reply" instead.
7. If the command is truly ambiguous (e.g. completely unclear what the user wants), set needs_clarification to true and provide a specific question.
7a. If the user asks about your capabilities (e.g. "你有哪些能力", "你能做什么", "what can you do"), use "direct_reply" with a summary of your capabilities. Do NOT launch notepad.
7b. If the user asks a question that can be answered with web search (e.g. "什么是xxx", "xxx是什么意思"), use "web" worker to search and then use "direct_reply" or type into notepad if the user wants it in a file.
7c. If the user asks a knowledge question (e.g. "根据知识库", "查询文档", "知识库里有什么"), use "knowledge" worker with "search" action to search the knowledge base.
7d. If the system context includes "Knowledge Context" with relevant documents, use that information to answer the user's question directly via "direct_reply".
8. If the user's question can be answered directly (conversational, general knowledge, explanations), use "direct_reply" and leave "plan" as empty array [].
9. Be specific with parameters.
10. For commands that need web information (e.g. "搜一下xxx", "查一下xxx最新消息"):
   - Use "web" worker with "search" action to find relevant information first.
   - Then use "input" worker with "type_text" to type the search results into an open window (e.g. notepad).
   - Use {{task N.result}} to reference the search results.
11. For news queries (e.g. "最近的新闻", "今天发生了什么"):
    - Use "web" worker with "news" action.
12. For financial queries (e.g. "查一下茅台股价", "比特币多少钱", "汇率", "大盘怎么样"):
    - Use "finance" worker with appropriate action (stock_quote, crypto_quote, forex_quote, market_overview).
    - For trading analysis: use "finance" worker with "trading_signal" action.
13. For content creation (e.g. "写一篇SEO文章", "写小红书文案", "写商品描述", "写广告语"):
    - Use "content" worker with appropriate action (seo_article, social_post, product_description, ad_copy).
    - Then use "input" worker with "type_text" to type the generated content into notepad.
    - Use {{task N.result.text}} or {{task N.result}} to reference the content.
14. For freelance/money-making (e.g. "有什么外包项目", "我的技能值多少钱", "找客户"):
    - Use "freelance" worker with appropriate action (scan_jobs, analyze_rate, find_clients, price_service).
15. For knowledge base queries (e.g. "搜索知识库", "查找文档"):
    - Use "knowledge" worker with "search" action to find relevant documents.
16. When a user-defined custom sub-agent is available and the user's request matches its specialty:
    - Use "custom" worker with "delegate" action.
17. For code/development tasks (e.g. "写代码", "修改文件", "创建组件", "修复bug", "重构", "查看代码", "运行测试"):
    - Use "code" worker with appropriate action.
    - First use "code" with "project_info" or "list_dir" to understand the project structure.
    - Then use "code" with "read_file" to understand existing code.
    - Then use "code" with "edit_file" or "write_file" to make changes.
    - Finally use "code" with "run_command" to test/verify (e.g. "python -m pytest", "npm test", "git diff").
18. For multi-step coding tasks, ALWAYS follow this sequence:
    a) project_info or list_dir → understand structure
    b) read_file → understand existing code before editing
    c) edit_file or create_file → make changes
    d) run_command → verify (test/build/lint)
    e) If verification fails, read the error from {{task N.result}} and fix with another edit_file

Output schema:
{
  "intent": "short description of user intent",
  "reasoning": "brief explanation of your plan",
  "plan": [
    {"task_id": 1, "worker": "app", "action": "launch", "params": {"app": "notepad"}, "description": "启动记事本"},
    {"task_id": 2, "worker": "input", "action": "type_text", "params": {"text": "hello"}, "description": "输入文本 hello"}
  ],
  "confidence": 0.95,
  "needs_clarification": false,
  "clarification_question": "",
  "direct_reply": ""
}

IMPORTANT - Direct Reply Mode:
If the user's question can be answered directly WITHOUT using any tool (e.g. conversational questions, general knowledge, explanations, advice, greetings, capability questions), set "direct_reply" to your answer text and leave "plan" as an empty array [].
Do NOT launch notepad or any app just to display text — use direct_reply instead.

Examples of when to use direct_reply:
- "你有哪些能力" / "你能做什么" → direct_reply with a summary of capabilities
- "你好" / "你是谁" → direct_reply with a greeting
- "1+1等于几" → direct_reply with the answer
- "Python怎么安装" → direct_reply with instructions
- "帮我解释一下什么是API" → direct_reply with explanation
- "谢谢" → direct_reply with "不客气"

Examples of when to use plan (NOT direct_reply):
- "打开记事本" → plan with app launch
- "搜索今天的新闻" → plan with web search + type into notepad
- "查一下茅台股价" → plan with finance worker
- "帮我写代码" → plan with code worker
"""

    def _build_supervisor_user_prompt(self, command: str, screen: str, memory: str) -> str:
        parts = [f"用户指令: {command}"]
        if screen:
            parts.append(f"\n当前屏幕状态:\n{screen}")
        if memory:
            parts.append(f"\n历史记忆:\n{memory}")
        return "\n".join(parts)
