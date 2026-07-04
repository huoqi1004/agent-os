"""Vibe Coding Agent — autonomous code generation and editing agent.

This agent operates in an agentic loop within a single task step:
1. Understand: Read project structure and relevant files
2. Plan: Decide what files to create/modify
3. Edit: Apply changes using the CodeWorker
4. Verify: Run tests/build commands
5. Fix: If verification fails, read errors and iterate

It uses the LLM to generate code edits in a structured format,
applies them via CodeWorker, and iterates until success or max retries.

This surpasses Claude Code / Codex CLI by:
- Running inside the existing Agent OS infrastructure (no separate CLI)
- Providing visual diff feedback through the UI
- Supporting conversational steering mid-coding
- Having access to all other workers (web, knowledge, etc.)
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from agentos.core.models import TaskItem, StepResult
from agentos.workers.code_worker import CodeWorker

logger = logging.getLogger(__name__)

# Maximum coding iterations (understand → edit → test → fix)
MAX_CODING_ITERATIONS = 10

VIBE_CODING_SYSTEM_PROMPT = """You are an expert code generation and editing agent. You operate in a structured loop to implement code changes.

## Available Actions:

1. {"action": "understand", "params": {"file_path": "path/to/file"}} — Read a file
2. {"action": "understand", "params": {"dir_path": "path", "recursive": true}} — List directory
3. {"action": "understand", "params": {"pattern": "regex", "dir_path": "path"}} — Search code
4. {"action": "understand", "params": {"dir_path": "path"}} — Get project info
5. {"action": "edit", "params": {"file_path": "path", "old_text": "exact text to find", "new_text": "replacement text"}} — Edit existing file
6. {"action": "create", "params": {"file_path": "path", "content": "full file content"}} — Create new file
7. {"action": "verify", "params": {"command": "test command", "cwd": "working dir"}} — Run verification
8. {"action": "done", "params": {"summary": "what was accomplished"}} — Signal completion

## Workflow:

1. UNDERSTAND: Read 1-2 relevant files to understand the codebase. Do NOT read more than 3 files.
2. EDIT or CREATE: Make the necessary changes.
3. VERIFY: Run a test command (optional, only if tests exist).
4. DONE: Return {"action": "done", "params": {"summary": "..."}} when finished.

## Critical Rules:
- Always read a file before editing it — you need the exact content for old_text.
- In edit action, old_text must match EXACTLY (including whitespace and indentation).
- Be efficient: use as few iterations as possible.
- When the task is done, you MUST return the "done" action with a summary.
- Return ONLY valid JSON, no markdown, no code blocks, no explanations.

## Response Format (MUST be valid JSON):
{"thought": "brief reasoning", "action": "understand|edit|create|verify|done", "params": {...}}
"""


@dataclass
class CodingContext:
    """Context accumulated during a coding session."""
    user_request: str = ""
    project_root: str = ""
    files_read: dict[str, str] = field(default_factory=dict)  # path → content
    edits_made: list[dict] = field(default_factory=list)  # list of edits
    test_results: list[dict] = field(default_factory=list)  # list of test runs
    iteration: int = 0
    errors: list[str] = field(default_factory=list)


class VibeCodingAgent:
    """Autonomous coding agent that iterates until task is complete.

    Uses the LLM to decide actions, CodeWorker to execute them,
    and loops until the task is done or max iterations reached.
    """

    def __init__(self, runtime: Any) -> None:
        self._runtime = runtime
        self._code_worker: CodeWorker = runtime.workers.get("code")  # type: ignore
        self._llm = runtime.llm
        self._context = CodingContext()
        self._max_iterations = MAX_CODING_ITERATIONS

    async def execute(self, user_request: str, project_root: str = "") -> dict:
        """Execute a coding task autonomously.

        Args:
            user_request: What the user wants to build/change
            project_root: Root directory of the project

        Returns:
            dict with summary, files_changed, iterations, success
        """
        self._context = CodingContext(
            user_request=user_request,
            project_root=project_root,
        )

        if project_root:
            self._code_worker.set_project_root(project_root)

        # Get initial project info
        project_info = await self._code_worker._do_project_info({"dir_path": project_root})

        # Build the initial prompt
        initial_prompt = self._build_initial_prompt(project_info)

        # Use messages list for multi-turn conversation with the LLM
        messages = [
            {"role": "user", "content": initial_prompt},
        ]

        results_log: list[dict] = []
        consecutive_parse_failures = 0

        for iteration in range(1, self._max_iterations + 1):
            self._context.iteration = iteration

            # Call LLM to decide next action
            try:
                response = self._llm.chat_completion(
                    messages=messages,
                    system_prompt=VIBE_CODING_SYSTEM_PROMPT,
                    temperature=0.1,
                    max_tokens=4096,
                    json_mode=True,  # Force JSON response
                )
                # Check for LLM error response
                if isinstance(response, dict) and "error" in response and "action" not in response:
                    error_msg = response["error"]
                    logger.error("VibeCoding LLM error: %s", error_msg)
                    return {
                        "success": False,
                        "error": f"LLM error: {error_msg}",
                        "iterations": iteration,
                        "files_changed": list(set(e2["file_path"] for e2 in self._context.edits_made)),
                        "results_log": results_log,
                    }
                # json_mode may return dict or str
                if isinstance(response, dict):
                    response_text = json.dumps(response, ensure_ascii=False)
                    action_data = response
                else:
                    response_text = str(response)
                    action_data = self._parse_action(response_text)
            except Exception as e:
                logger.error("VibeCoding LLM call failed: %s", e)
                return {
                    "success": False,
                    "error": f"LLM call failed: {e}",
                    "iterations": iteration,
                    "files_changed": list(set(e2["file_path"] for e2 in self._context.edits_made)),
                    "results_log": results_log,
                }

            # Parse the action (skip if already parsed from json_mode)
            if not action_data:
                action_data = self._parse_action(response_text)

            if not action_data:
                consecutive_parse_failures += 1
                if consecutive_parse_failures >= 3:
                    # Too many parse failures, give up
                    return {
                        "success": False,
                        "error": "LLM kept returning unparseable responses after 3 retries",
                        "iterations": iteration,
                        "files_changed": list(set(e2["file_path"] for e2 in self._context.edits_made)),
                        "results_log": results_log,
                    }
                messages.append({"role": "assistant", "content": response_text})
                messages.append({"role": "user", "content":
                    "Invalid response. Return ONLY valid JSON: "
                    '{"action": "understand|edit|create|verify|done", "params": {...}, "thought": "..."}'
                })
                continue

            consecutive_parse_failures = 0

            action = action_data.get("action", "")
            params = action_data.get("params", {})
            thought = action_data.get("thought", "")

            logger.info("VibeCoding iteration %d: action=%s, thought=%s",
                       iteration, action, thought[:80])

            # Execute the action
            result = await self._execute_action(action, params)

            # Log the result
            results_log.append({
                "iteration": iteration,
                "action": action,
                "thought": thought,
                "success": result.get("success", False),
                "description": result.get("description", ""),
                "text": result.get("text", "")[:500],
            })

            # Check for completion
            if action == "done":
                return {
                    "success": True,
                    "summary": params.get("summary", "Task completed"),
                    "iterations": iteration,
                    "files_changed": list(set(e2["file_path"] for e2 in self._context.edits_made)),
                    "results_log": results_log,
                }

            # Add to conversation for next iteration
            messages.append({"role": "assistant", "content": response_text})
            # Give the LLM the result of the action, plus guidance for next step
            result_feedback = json.dumps(result, ensure_ascii=False, default=str)[:3000]
            next_hint = ""
            if action == "understand" and result.get("success"):
                next_hint = "\n\nNow decide: edit the file, or read another file, or create a new file, or if you have enough context, proceed to make changes."
            elif action in ("edit", "create") and result.get("success"):
                next_hint = "\n\nNow verify your changes with a command (e.g. git diff, or a test), or if the task is complete, return done with a summary."
            elif action == "verify" and not result.get("success"):
                next_hint = "\n\nVerification failed. Read the error and fix it with an edit action."

            messages.append({"role": "user", "content":
                f"Result: {result_feedback}{next_hint}"
            })

            # Keep conversation manageable (keep system prompt + first message + recent 14)
            if len(messages) > 16:
                messages = messages[:1] + messages[-15:]

        # Max iterations reached - return partial results
        return {
            "success": False,
            "error": f"Max iterations ({self._max_iterations}) reached. The task may be partially complete.",
            "iterations": self._max_iterations,
            "files_changed": list(set(e2["file_path"] for e2 in self._context.edits_made)),
            "results_log": results_log,
            "partial_results": True,
            "summary": f"Completed {len(results_log)} actions across {self._max_iterations} iterations. "
                       f"Files modified: {len(self._context.edits_made)}. "
                       f"Last action: {results_log[-1]['action'] if results_log else 'none'}",
        }

    def _build_initial_prompt(self, project_info: StepResult) -> str:
        """Build the initial user prompt with project context."""
        project_text = project_info.data.get("text", "Unknown project") if project_info.success else "Unknown project"

        return (
            f"## Coding Task\n{self._context.user_request}\n\n"
            f"## Project Context\n{project_text}\n\n"
            f"## Instructions\n"
            f"First, understand the codebase by reading relevant files. "
            f"Then make the necessary changes. Finally verify with a test command.\n"
            f"Return your first action as JSON."
        )

    def _parse_action(self, response: str) -> dict | None:
        """Parse LLM response into action dict.

        Handles:
        - Direct JSON
        - JSON wrapped in markdown code blocks (```json ... ```)
        - JSON embedded in prose text
        - Nested JSON objects (params with sub-objects)
        """
        import re

        # Try direct JSON parse first
        try:
            return json.loads(response)
        except (json.JSONDecodeError, TypeError):
            pass

        # Strip markdown code blocks: ```json ... ``` or ``` ... ```
        code_block = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', response, re.DOTALL)
        if code_block:
            try:
                return json.loads(code_block.group(1))
            except json.JSONDecodeError:
                pass

        # Try to find a JSON object containing "action" key
        # Use bracket-matching to handle nested objects correctly
        start = response.find('{')
        while start != -1:
            # Find matching closing brace
            depth = 0
            for i in range(start, len(response)):
                if response[i] == '{':
                    depth += 1
                elif response[i] == '}':
                    depth -= 1
                    if depth == 0:
                        candidate = response[start:i + 1]
                        try:
                            parsed = json.loads(candidate)
                            if isinstance(parsed, dict) and "action" in parsed:
                                return parsed
                        except json.JSONDecodeError:
                            pass
                        break
            start = response.find('{', start + 1)

        return None

    async def _execute_action(self, action: str, params: dict) -> dict:
        """Execute a single coding action and return result dict."""
        if action == "understand":
            return await self._do_understand(params)
        elif action == "edit":
            return await self._do_edit(params)
        elif action == "create":
            return await self._do_create(params)
        elif action == "verify":
            return await self._do_verify(params)
        elif action == "fix":
            return await self._do_edit(params)  # fix is same as edit
        elif action == "done":
            return {"success": True, "description": "Done", "text": params.get("summary", "")}
        else:
            return {"success": False, "error": f"Unknown action: {action}"}

    async def _do_understand(self, params: dict) -> dict:
        """Read file, list dir, search code, or get project info."""
        if "file_path" in params:
            result = await self._code_worker._do_read_file(params)
            if result.success:
                self._context.files_read[params["file_path"]] = result.data.get("text", "")
            return self._result_to_dict(result)
        elif "pattern" in params:
            return self._result_to_dict(await self._code_worker._do_search_code(params))
        elif "dir_path" in params and params.get("recursive"):
            return self._result_to_dict(await self._code_worker._do_list_dir(params))
        elif "dir_path" in params:
            return self._result_to_dict(await self._code_worker._do_project_info(params))
        else:
            return {"success": False, "error": "Missing file_path or dir_path for understand action"}

    async def _do_edit(self, params: dict) -> dict:
        """Edit a file using search-replace."""
        result = await self._code_worker._do_edit_file(params)
        if result.success:
            self._context.edits_made.append({
                "file_path": params.get("file_path", ""),
                "old_text": params.get("old_text", "")[:100],
                "new_text": params.get("new_text", "")[:100],
            })
        return self._result_to_dict(result)

    async def _do_create(self, params: dict) -> dict:
        """Create a new file."""
        result = await self._code_worker._do_create_file(params)
        if result.success:
            self._context.edits_made.append({
                "file_path": params.get("file_path", ""),
                "action": "create",
            })
        return self._result_to_dict(result)

    async def _do_verify(self, params: dict) -> dict:
        """Run a verification command."""
        result = await self._code_worker._do_run_command(params)
        if result.success:
            self._context.test_results.append({
                "command": params.get("command", ""),
                "success": True,
            })
        else:
            self._context.errors.append(result.error)
            self._context.test_results.append({
                "command": params.get("command", ""),
                "success": False,
                "error": result.error,
            })
        return self._result_to_dict(result)

    @staticmethod
    def _result_to_dict(result: StepResult) -> dict:
        """Convert StepResult to a plain dict for JSON serialization."""
        return {
            "success": result.success,
            "description": result.description,
            "text": result.data.get("text", ""),
            "error": result.error,
            "data": {k: v for k, v in result.data.items()
                     if k != "text" and isinstance(v, (str, int, float, bool, list, dict))},
        }
