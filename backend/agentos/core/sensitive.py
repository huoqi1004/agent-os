"""Sensitive action rules for Agent OS."""

from __future__ import annotations

from agentos.core.models import TaskItem
from agentos.config import CONFIG

# Actions considered sensitive and requiring user confirmation
SENSITIVE_PATTERNS = {
    "input": {
        "actions": {"press_enter", "press_keys", "paste"},
        "keywords": {"发送", "提交", "send", "submit", "reply", "reply_to",
                     "支付", "付款", "删除", "delete", "购买", "purchase"},
    },
    "uia": {
        "actions": {"click_element", "invoke", "check", "uncheck"},
        "keywords": {"发送", "提交", "支付", "删除", "确认", "确定", "购买",
                      "Send", "Submit", "Pay", "Delete", "Confirm", "Purchase"},
    },
    "browser": {
        "actions": {"submit_form"},
        "keywords": {"支付", "提交订单", "确认购买", "付款", "Send", "Submit", "Buy Now"},
    },
}


def is_sensitive(task: TaskItem) -> bool:
    """Check if a task item requires user confirmation."""
    if not CONFIG.automation.enable_confirmations:
        return False

    worker = task.worker
    action = task.action
    params = task.params or {}
    description = task.description or ""
    text_content = params.get("text", "") + " " + description

    rules = SENSITIVE_PATTERNS.get(worker)
    if not rules:
        return False

    # Check action match
    if action in rules["actions"]:
        return True

    # Check keyword match in description or params text
    for kw in rules["keywords"]:
        if kw in text_content:
            return True

    return False


def get_sensitive_reason(task: TaskItem) -> str:
    """Return a human-readable reason why this action is sensitive."""
    if not is_sensitive(task):
        return ""

    worker = task.worker
    action = task.action
    params = task.params or {}
    description = task.description or ""

    if action == "type_text":
        text = params.get("text", "")
        return f"将输入文本: {text[:100]}"
    elif action == "press_enter" or action == "press_keys":
        keys = params.get("keys", "")
        return f"将按下快捷键: {keys}"
    elif action in ("click_element", "invoke"):
        return f"将执行 UI 操作: {description}"
    elif action == "click":
        return f"将在浏览器中点击: {description}"
    elif action == "paste":
        text = params.get("text", "")
        return f"将粘贴剪贴板内容: {text[:100]}"
    elif action == "delete":
        return f"将执行删除操作: {description}"
    return f"将执行 {worker}.{action} 操作"
