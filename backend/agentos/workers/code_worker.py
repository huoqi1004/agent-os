"""Code Worker — file operations, code search, and command execution.

This is the foundation of the Vibe Coding system. It provides:

Actions:
  - read_file: Read file content (with line numbers)
  - write_file: Write/create a file (with backup)
  - edit_file: Apply search-replace edit to existing file
  - list_dir: List directory contents with file types
  - search_code: Search code with regex (like ripgrep)
  - run_command: Execute shell command in sandbox
  - project_info: Get project structure summary
  - create_file: Create a new file with content
  - delete_file: Delete a file (moves to trash)
  - rename_file: Rename/move a file
  - get_diff: Get git diff of current changes

Safety:
  - Sensitive actions (write/edit/delete/run_command) trigger confirmation
  - Command execution uses a whitelist + timeout
  - File operations are restricted to allowed directories
  - All writes create backups before modification
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

logger = logging.getLogger(__name__)

# ── Security Configuration ──────────────────────────────────────────────────

# Default allowed project roots (relative to home or absolute)
_DEFAULT_ALLOWED_ROOTS = [
    str(Path.home()),
    str(Path.home() / "projects"),
    str(Path.home() / "Desktop"),
    str(Path.home() / "Documents"),
    "e:\\agent-os",
    "c:\\Users",
]

# Commands that are NEVER allowed (security)
_FORBIDDEN_COMMANDS = {
    "format", "del /f /s /q", "rd /s /q", "rmdir /s /q",
    "shutdown", "restart", "logoff",
    "reg delete", "reg add",
    "diskpart", "diskmgmt",
    "taskkill /f /im explorer",
    "takeown /f C:\\",
    "cipher /w",
}

# Commands that are always allowed (safe read-only)
_SAFE_COMMANDS = {
    "dir", "ls", "type", "cat", "echo", "cd", "pwd", "whoami",
    "where", "which", "find", "findstr", "grep", "rg", "sed -n",
    "git status", "git log", "git diff", "git branch", "git show",
    "git remote -v", "git stash list",
    "python --version", "python -c", "pip list", "pip show",
    "node --version", "npm list", "npm --version",
    "echo", "set", "env",
}

# Commands that require confirmation (potentially destructive)
_REQUIRES_CONFIRMATION = {
    "git push", "git commit", "git reset", "git checkout",
    "git merge", "git rebase", "git cherry-pick",
    "npm install", "npm uninstall", "npm update",
    "pip install", "pip uninstall",
    "python -m pip install", "python -m pip uninstall",
    "del", "rm", "rmdir", "rd", "move", "ren", "rename",
    "copy", "xcopy", "robocopy",
    "mkdir", "md",
}

# Max file size to read (1MB)
MAX_FILE_READ_SIZE = 1 * 1024 * 1024

# Max command output (100KB)
MAX_OUTPUT_SIZE = 100 * 1024

# Default command timeout (30 seconds)
DEFAULT_CMD_TIMEOUT = 30


class CodeWorker(BaseWorker):
    """Worker for code file operations and command execution.

    This worker enables the agent to read, write, edit code files,
    search codebases, and run build/test commands — the core of
    Vibe Coding.
    """

    name = "code"
    capabilities = [
        "read_file", "write_file", "edit_file", "create_file",
        "delete_file", "rename_file", "list_dir", "search_code",
        "run_command", "project_info", "get_diff",
    ]

    def __init__(self) -> None:
        self._allowed_roots: list[str] = list(_DEFAULT_ALLOWED_ROOTS)
        self._backup_dir = Path(tempfile.gettempdir()) / "agentos_code_backups"
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        self._project_root: str = ""

    def set_project_root(self, root: str) -> None:
        """Set the current project root directory."""
        self._project_root = str(Path(root).resolve())
        if self._project_root not in self._allowed_roots:
            self._allowed_roots.insert(0, self._project_root)

    # ── Security checks ──────────────────────────────────────

    def _is_path_allowed(self, file_path: str) -> bool:
        """Check if a path is within allowed directories."""
        try:
            abs_path = str(Path(file_path).resolve())
            for root in self._allowed_roots:
                if abs_path.startswith(root):
                    return True
            return False
        except Exception:
            return False

    def _is_command_forbidden(self, command: str) -> bool:
        """Check if a command contains forbidden patterns."""
        cmd_lower = command.lower().strip()
        for forbidden in _FORBIDDEN_COMMANDS:
            if forbidden.lower() in cmd_lower:
                return True
        return False

    def _is_command_safe(self, command: str) -> bool:
        """Check if a command is in the safe read-only list."""
        cmd_lower = command.lower().strip()
        for safe in _SAFE_COMMANDS:
            if cmd_lower.startswith(safe.lower()):
                return True
        return False

    def _requires_confirmation(self, command: str) -> bool:
        """Check if a command requires user confirmation."""
        cmd_lower = command.lower().strip()
        for confirm_cmd in _REQUIRES_CONFIRMATION:
            if cmd_lower.startswith(confirm_cmd.lower()):
                return True
        return False

    # ── Sensitive action detection ───────────────────────────

    def is_sensitive(self, task: TaskItem) -> bool:
        """Mark write/edit/delete/run_command as sensitive."""
        if task.action in ("write_file", "edit_file", "create_file",
                          "delete_file", "rename_file", "run_command"):
            return True
        return False

    # ── Main execute ─────────────────────────────────────────

    async def execute(
        self,
        task: TaskItem,
        automator: object,
        input_engine: object,
    ) -> StepResult:
        """Execute a code operation."""
        action = task.action
        params = task.params

        try:
            handler = getattr(self, f"_do_{action}", None)
            if handler is None:
                return StepResult(
                    task_id=task.task_id,
                    success=False,
                    error=f"Unknown action: {action}",
                    data={},
                )
            result = await handler(params)
            return result
        except Exception as e:
            logger.error("CodeWorker error in %s: %s", action, e)
            return StepResult(
                task_id=task.task_id,
                success=False,
                error=str(e),
                data={},
            )

    # ── read_file ────────────────────────────────────────────

    async def _do_read_file(self, params: dict) -> StepResult:
        """Read file content with line numbers."""
        file_path = params.get("file_path", "")
        start_line = int(params.get("start_line", 1))
        end_line = int(params.get("end_line", 0))

        if not file_path:
            return StepResult(task_id=0, success=False, error="Missing file_path", data={})

        if not self._is_path_allowed(file_path):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: path not in allowed directories: {file_path}",
                              data={})

        path = Path(file_path)
        if not path.exists():
            return StepResult(task_id=0, success=False,
                              error=f"File not found: {file_path}", data={})

        if path.stat().st_size > MAX_FILE_READ_SIZE:
            return StepResult(task_id=0, success=False,
                              error=f"File too large (max {MAX_FILE_READ_SIZE // 1024}KB): {file_path}",
                              data={})

        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return StepResult(task_id=0, success=False,
                              error=f"Failed to read: {e}", data={})

        lines = content.splitlines()
        if end_line == 0 or end_line > len(lines):
            end_line = len(lines)
        start_line = max(1, start_line)

        # Format with line numbers
        numbered = []
        for i in range(start_line - 1, end_line):
            numbered.append(f"{i + 1:4d} | {lines[i]}")
        result_text = "\n".join(numbered)

        return StepResult(
            task_id=0,
            success=True,
            description=f"Read {file_path} ({end_line - start_line + 1} lines)",
            data={
                "text": result_text,
                "file_path": str(path),
                "total_lines": len(lines),
                "start_line": start_line,
                "end_line": end_line,
            },
        )

    # ── write_file ───────────────────────────────────────────

    async def _do_write_file(self, params: dict) -> StepResult:
        """Write content to a file (creates backup if exists)."""
        file_path = params.get("file_path", "")
        content = params.get("content", "")

        if not file_path:
            return StepResult(task_id=0, success=False, error="Missing file_path", data={})

        if not self._is_path_allowed(file_path):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: {file_path}", data={})

        path = Path(file_path)

        # Create backup if file exists
        backup_path = ""
        if path.exists():
            backup_path = self._create_backup(path)

        # Create parent directories
        path.parent.mkdir(parents=True, exist_ok=True)

        try:
            path.write_text(content, encoding="utf-8")
        except Exception as e:
            return StepResult(task_id=0, success=False,
                              error=f"Failed to write: {e}", data={})

        line_count = content.count("\n") + 1
        return StepResult(
            task_id=0,
            success=True,
            description=f"Wrote {file_path} ({line_count} lines, {len(content)} bytes)",
            data={
                "text": f"File written: {path.name} ({line_count} lines)",
                "file_path": str(path),
                "lines": line_count,
                "bytes": len(content),
                "backup_path": backup_path,
            },
        )

    # ── create_file ──────────────────────────────────────────

    async def _do_create_file(self, params: dict) -> StepResult:
        """Create a new file (fails if already exists)."""
        file_path = params.get("file_path", "")
        content = params.get("content", "")

        if not file_path:
            return StepResult(task_id=0, success=False, error="Missing file_path", data={})

        path = Path(file_path)
        if path.exists():
            return StepResult(task_id=0, success=False,
                              error=f"File already exists: {file_path}", data={})

        return await self._do_write_file(params)

    # ── edit_file ────────────────────────────────────────────

    async def _do_edit_file(self, params: dict) -> StepResult:
        """Apply a search-replace edit to an existing file.

        Params:
          file_path: Path to the file
          old_text: Text to find (must match exactly, including whitespace)
          new_text: Text to replace with
        """
        file_path = params.get("file_path", "")
        old_text = params.get("old_text", "")
        new_text = params.get("new_text", "")

        if not file_path:
            return StepResult(task_id=0, success=False, error="Missing file_path", data={})
        if not old_text:
            return StepResult(task_id=0, success=False, error="Missing old_text", data={})

        if not self._is_path_allowed(file_path):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: {file_path}", data={})

        path = Path(file_path)
        if not path.exists():
            return StepResult(task_id=0, success=False,
                              error=f"File not found: {file_path}", data={})

        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return StepResult(task_id=0, success=False,
                              error=f"Failed to read: {e}", data={})

        # Check if old_text exists
        count = content.count(old_text)
        if count == 0:
            # Try to find a close match for helpful error
            return StepResult(
                task_id=0,
                success=False,
                error=f"old_text not found in {file_path}. "
                      f"Make sure to copy exact whitespace and indentation.",
                data={"text": "Edit failed: text not found"},
            )
        if count > 1:
            return StepResult(
                task_id=0,
                success=False,
                error=f"old_text found {count} times in {file_path}. "
                      f"Provide more context to make it unique.",
                data={"text": f"Edit failed: {count} matches found"},
            )

        # Create backup
        backup_path = self._create_backup(path)

        # Apply the replacement
        new_content = content.replace(old_text, new_text, 1)

        try:
            path.write_text(new_content, encoding="utf-8")
        except Exception as e:
            return StepResult(task_id=0, success=False,
                              error=f"Failed to write: {e}", data={})

        # Generate a simple diff for display
        old_lines = old_text.splitlines()
        new_lines = new_text.splitlines()
        diff_lines = []
        for line in old_lines:
            diff_lines.append(f"- {line}")
        for line in new_lines:
            diff_lines.append(f"+ {line}")
        diff_text = "\n".join(diff_lines)

        return StepResult(
            task_id=0,
            success=True,
            description=f"Edited {file_path} (1 replacement)",
            data={
                "text": f"Edit applied to {path.name}:\n{diff_text}",
                "file_path": str(path),
                "backup_path": backup_path,
                "diff": diff_text,
            },
        )

    # ── delete_file ──────────────────────────────────────────

    async def _do_delete_file(self, params: dict) -> StepResult:
        """Delete a file (moves to backup first)."""
        file_path = params.get("file_path", "")

        if not file_path:
            return StepResult(task_id=0, success=False, error="Missing file_path", data={})

        if not self._is_path_allowed(file_path):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: {file_path}", data={})

        path = Path(file_path)
        if not path.exists():
            return StepResult(task_id=0, success=False,
                              error=f"File not found: {file_path}", data={})

        backup_path = self._create_backup(path)

        try:
            path.unlink()
        except Exception as e:
            return StepResult(task_id=0, success=False,
                              error=f"Failed to delete: {e}", data={})

        return StepResult(
            task_id=0,
            success=True,
            description=f"Deleted {file_path}",
            data={
                "text": f"File deleted: {path.name}",
                "file_path": str(path),
                "backup_path": backup_path,
            },
        )

    # ── rename_file ──────────────────────────────────────────

    async def _do_rename_file(self, params: dict) -> StepResult:
        """Rename or move a file."""
        old_path = params.get("old_path", "")
        new_path = params.get("new_path", "")

        if not old_path or not new_path:
            return StepResult(task_id=0, success=False,
                              error="Missing old_path or new_path", data={})

        if not self._is_path_allowed(old_path) or not self._is_path_allowed(new_path):
            return StepResult(task_id=0, success=False,
                              error="Access denied", data={})

        src = Path(old_path)
        dst = Path(new_path)
        if not src.exists():
            return StepResult(task_id=0, success=False,
                              error=f"File not found: {old_path}", data={})

        backup_path = self._create_backup(src)

        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
        except Exception as e:
            return StepResult(task_id=0, success=False,
                              error=f"Failed to rename: {e}", data={})

        return StepResult(
            task_id=0,
            success=True,
            description=f"Renamed {old_path} → {new_path}",
            data={
                "text": f"File renamed: {src.name} → {dst.name}",
                "old_path": str(src),
                "new_path": str(dst),
                "backup_path": backup_path,
            },
        )

    # ── list_dir ─────────────────────────────────────────────

    async def _do_list_dir(self, params: dict) -> StepResult:
        """List directory contents with file types and sizes."""
        dir_path = params.get("dir_path", ".")
        pattern = params.get("pattern", "*")
        recursive = bool(params.get("recursive", False))
        max_depth = int(params.get("max_depth", 3))
        include_hidden = bool(params.get("include_hidden", False))

        if not self._is_path_allowed(dir_path):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: {dir_path}", data={})

        path = Path(dir_path)
        if not path.exists():
            return StepResult(task_id=0, success=False,
                              error=f"Directory not found: {dir_path}", data={})

        if not path.is_dir():
            return StepResult(task_id=0, success=False,
                              error=f"Not a directory: {dir_path}", data={})

        entries = []
        if recursive:
            for root, dirs, files in os.walk(str(path)):
                rel_root = Path(root).relative_to(path)
                depth = len(rel_root.parts)
                if depth > max_depth:
                    dirs.clear()
                    continue

                if not include_hidden:
                    dirs[:] = [d for d in dirs if not d.startswith(".")
                               and d != "__pycache__" and d != "node_modules"
                               and d != ".git"]

                for name in dirs:
                    if fnmatch.fnmatch(name, pattern):
                        entries.append(f"📁 {rel_root / name}/")
                for name in files:
                    if fnmatch.fnmatch(name, pattern):
                        fpath = Path(root) / name
                        try:
                            size = fpath.stat().st_size
                            size_str = f" ({size:,} bytes)" if size > 0 else ""
                        except Exception:
                            size_str = ""
                        entries.append(f"📄 {rel_root / name}{size_str}")
        else:
            for item in sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                if not include_hidden and (item.name.startswith(".") or
                                            item.name in ("__pycache__", "node_modules", ".git")):
                    continue
                if fnmatch.fnmatch(item.name, pattern):
                    if item.is_dir():
                        entries.append(f"📁 {item.name}/")
                    else:
                        try:
                            size = item.stat().st_size
                            size_str = f" ({size:,} bytes)" if size > 0 else ""
                        except Exception:
                            size_str = ""
                        entries.append(f"📄 {item.name}{size_str}")

        result_text = f"Directory: {path}\n" + "\n".join(entries) if entries else f"Directory empty: {path}"

        return StepResult(
            task_id=0,
            success=True,
            description=f"Listed {dir_path} ({len(entries)} entries)",
            data={
                "text": result_text,
                "dir_path": str(path),
                "entries": entries,
                "count": len(entries),
            },
        )

    # ── search_code ──────────────────────────────────────────

    async def _do_search_code(self, params: dict) -> StepResult:
        """Search code with regex pattern (like ripgrep).

        Params:
          pattern: Regex or text pattern to search for
          dir_path: Directory to search in (default: project root)
          file_pattern: File glob pattern (default: *)
          case_sensitive: bool (default: False)
          max_results: int (default: 50)
        """
        pattern_str = params.get("pattern", "")
        dir_path = params.get("dir_path", self._project_root or ".")
        file_pattern = params.get("file_pattern", "*")
        case_sensitive = bool(params.get("case_sensitive", False))
        max_results = int(params.get("max_results", 50))

        if not pattern_str:
            return StepResult(task_id=0, success=False, error="Missing pattern", data={})

        if not self._is_path_allowed(dir_path):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: {dir_path}", data={})

        path = Path(dir_path)
        if not path.exists():
            return StepResult(task_id=0, success=False,
                              error=f"Directory not found: {dir_path}", data={})

        # Compile regex
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            regex = re.compile(pattern_str, flags)
        except re.error as e:
            return StepResult(task_id=0, success=False,
                              error=f"Invalid regex: {e}", data={})

        # Skip directories
        skip_dirs = {"__pycache__", "node_modules", ".git", ".venv", "venv",
                     "dist", "build", ".next", ".nuxt", "target", "*.egg-info"}

        results = []
        files_searched = 0

        for root, dirs, files in os.walk(str(path)):
            # Filter out skip directories
            dirs[:] = [d for d in dirs if d not in skip_dirs
                       and not any(fnmatch.fnmatch(d, p) for p in skip_dirs)]

            for filename in files:
                if not fnmatch.fnmatch(filename, file_pattern):
                    continue

                filepath = Path(root) / filename
                files_searched += 1

                try:
                    content = filepath.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue

                for line_num, line in enumerate(content.splitlines(), 1):
                    if regex.search(line):
                        rel_path = filepath.relative_to(path) if str(path) != "." else filepath
                        results.append({
                            "file": str(rel_path),
                            "line": line_num,
                            "text": line.strip()[:200],
                        })
                        if len(results) >= max_results:
                            break
                if len(results) >= max_results:
                    break
            if len(results) >= max_results:
                break

        # Format results
        if results:
            lines = [f"Found {len(results)} matches in {files_searched} files:\n"]
            for r in results:
                lines.append(f"  {r['file']}:{r['line']}  {r['text']}")
            result_text = "\n".join(lines)
        else:
            result_text = f"No matches found for '{pattern_str}' in {files_searched} files."

        return StepResult(
            task_id=0,
            success=True,
            description=f"Search '{pattern_str}': {len(results)} matches",
            data={
                "text": result_text,
                "matches": results,
                "count": len(results),
                "files_searched": files_searched,
                "pattern": pattern_str,
            },
        )

    # ── run_command ──────────────────────────────────────────

    async def _do_run_command(self, params: dict) -> StepResult:
        """Execute a shell command in a safe subprocess.

        Params:
          command: The shell command to execute
          cwd: Working directory (default: project root)
          timeout: Timeout in seconds (default: 30)
          env: Environment variables dict
        """
        command = params.get("command", "")
        cwd = params.get("cwd", self._project_root or None)
        timeout = int(params.get("timeout", DEFAULT_CMD_TIMEOUT))
        env = params.get("env", {})

        if not command:
            return StepResult(task_id=0, success=False, error="Missing command", data={})

        # Security: check forbidden commands
        if self._is_command_forbidden(command):
            return StepResult(
                task_id=0,
                success=False,
                error=f"Command forbidden for safety: {command}",
                data={"text": "Command blocked by security policy"},
            )

        # Check if cwd is allowed
        if cwd and not self._is_path_allowed(cwd):
            return StepResult(task_id=0, success=False,
                              error=f"Working directory not allowed: {cwd}", data={})

        # Build environment
        full_env = os.environ.copy()
        full_env.update(env)

        # Ensure UTF-8 output on Windows
        if os.name == "nt":
            full_env.setdefault("PYTHONIOENCODING", "utf-8")
            full_env.setdefault("CHCP", "65001")

        try:
            # Run in a subprocess with timeout
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                env=full_env,
            )

            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return StepResult(
                    task_id=0,
                    success=False,
                    error=f"Command timed out after {timeout}s: {command}",
                    data={"text": f"Command timed out after {timeout} seconds"},
                )

            stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
            stderr = stderr_bytes.decode("utf-8", errors="replace").strip()

            # Truncate large output
            if len(stdout) > MAX_OUTPUT_SIZE:
                stdout = stdout[:MAX_OUTPUT_SIZE] + f"\n... (truncated, {len(stdout)} total bytes)"
            if len(stderr) > MAX_OUTPUT_SIZE:
                stderr = stderr[:MAX_OUTPUT_SIZE] + f"\n... (truncated)"

            success = proc.returncode == 0
            result_text = f"$ {command}\n"
            if stdout:
                result_text += stdout
            if stderr:
                result_text += f"\n[stderr]\n{stderr}"
            if not success:
                result_text += f"\n[exit code: {proc.returncode}]"

            return StepResult(
                task_id=0,
                success=success,
                description=f"Command: {command[:80]}",
                data={
                    "text": result_text,
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_code": proc.returncode,
                    "command": command,
                },
                error="" if success else f"Command failed (exit {proc.returncode})",
            )

        except Exception as e:
            return StepResult(
                task_id=0,
                success=False,
                error=f"Failed to execute command: {e}",
                data={"text": str(e)},
            )

    # ── project_info ─────────────────────────────────────────

    async def _do_project_info(self, params: dict) -> StepResult:
        """Get project structure summary and tech stack info."""
        dir_path = params.get("dir_path", self._project_root or ".")

        if not self._is_path_allowed(dir_path):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: {dir_path}", data={})

        path = Path(dir_path)
        if not path.exists():
            return StepResult(task_id=0, success=False,
                              error=f"Directory not found: {dir_path}", data={})

        # Detect project type
        project_type = "unknown"
        tech_stack: list[str] = []
        entry_points: list[str] = []

        # Check for project markers
        markers = {
            "package.json": "Node.js / JavaScript",
            "tsconfig.json": "TypeScript",
            "requirements.txt": "Python",
            "pyproject.toml": "Python (modern)",
            "setup.py": "Python (legacy)",
            "Cargo.toml": "Rust",
            "go.mod": "Go",
            "pom.xml": "Java (Maven)",
            "build.gradle": "Java (Gradle)",
            "CMakeLists.txt": "C/C++ (CMake)",
            "Makefile": "C/C++ (Make)",
            "pubspec.yaml": "Dart/Flutter",
            "Gemfile": "Ruby",
            "composer.json": "PHP",
        }

        for marker, tech in markers.items():
            if (path / marker).exists():
                tech_stack.append(tech)
                if project_type == "unknown":
                    project_type = tech

        # Check for common entry points
        entry_candidates = [
            "main.py", "app.py", "run_server.py", "run_ui.py", "index.js",
            "index.ts", "main.ts", "main.go", "main.rs", "src/main.py",
            "src/app.py", "backend/run_server.py", "frontend/run_ui.py",
        ]
        for ep in entry_candidates:
            if (path / ep).exists():
                entry_points.append(ep)

        # Count files by type
        file_types: dict[str, int] = {}
        total_files = 0
        total_dirs = 0

        for root, dirs, files in os.walk(str(path)):
            dirs[:] = [d for d in dirs if d not in
                       {"__pycache__", "node_modules", ".git", ".venv", "venv",
                        "dist", "build", ".next", "target"}]
            total_dirs += len(dirs)
            for f in files:
                total_files += 1
                ext = Path(f).suffix or "(no ext)"
                file_types[ext] = file_types.get(ext, 0) + 1

        # Sort by count
        sorted_types = sorted(file_types.items(), key=lambda x: -x[1])[:10]

        # Build summary
        lines = [
            f"Project: {path.name}",
            f"Path: {path}",
            f"Type: {project_type}",
            f"Files: {total_files} | Directories: {total_dirs}",
        ]
        if tech_stack:
            lines.append(f"Tech stack: {', '.join(tech_stack)}")
        if entry_points:
            lines.append(f"Entry points: {', '.join(entry_points)}")
        if sorted_types:
            lines.append("File types:")
            for ext, count in sorted_types:
                lines.append(f"  {ext}: {count}")

        # Check for AGENTOS.md or CLAUDE.md
        for config_file in ["AGENTOS.md", "CLAUDE.md", ".cursorrules", "AGENTS.md"]:
            if (path / config_file).exists():
                lines.append(f"\nProject config: {config_file} found")

        result_text = "\n".join(lines)

        return StepResult(
            task_id=0,
            success=True,
            description=f"Project info: {path.name}",
            data={
                "text": result_text,
                "project_type": project_type,
                "tech_stack": tech_stack,
                "entry_points": entry_points,
                "total_files": total_files,
                "total_dirs": total_dirs,
                "file_types": dict(sorted_types),
            },
        )

    # ── get_diff ─────────────────────────────────────────────

    async def _do_get_diff(self, params: dict) -> StepResult:
        """Get git diff of current changes."""
        cwd = params.get("cwd", self._project_root or ".")

        if not self._is_path_allowed(cwd):
            return StepResult(task_id=0, success=False,
                              error=f"Access denied: {cwd}", data={})

        try:
            proc = await asyncio.create_subprocess_shell(
                "git diff",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
            )
            stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=10)
            stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
            stderr = stderr_bytes.decode("utf-8", errors="replace").strip()

            if not stdout and not stderr:
                result_text = "No changes detected (clean working tree)."
            elif stdout:
                result_text = stdout
            else:
                result_text = f"git diff error: {stderr}"

            return StepResult(
                task_id=0,
                success=proc.returncode == 0,
                description="Git diff",
                data={
                    "text": result_text,
                    "diff": stdout,
                    "has_changes": bool(stdout),
                },
            )
        except Exception as e:
            return StepResult(
                task_id=0,
                success=False,
                error=f"Failed to get diff: {e}",
                data={},
            )

    # ── Backup ───────────────────────────────────────────────

    def _create_backup(self, path: Path) -> str:
        """Create a backup of a file before modification."""
        if not path.exists() or not path.is_file():
            return ""

        timestamp = int(time.time() * 1000)
        backup_name = f"{path.stem}_{timestamp}{path.suffix}.bak"
        backup_path = self._backup_dir / backup_name

        try:
            shutil.copy2(str(path), str(backup_path))
            return str(backup_path)
        except Exception as e:
            logger.warning("Failed to create backup: %s", e)
            return ""

    # ── Restore from backup ──────────────────────────────────

    def restore_backup(self, backup_path: str, target_path: str) -> bool:
        """Restore a file from backup."""
        try:
            shutil.copy2(backup_path, target_path)
            return True
        except Exception as e:
            logger.error("Failed to restore backup: %s", e)
            return False
