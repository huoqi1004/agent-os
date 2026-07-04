"""Knowledge Worker: RAG (Retrieval-Augmented Generation) knowledge base.

Provides document storage and keyword-based search for building a local
knowledge base. Uses SQLite for persistent storage with no external
vector dependencies.

Actions:
- add_document: Store a document in the knowledge base
- search: Search the knowledge base using keyword matching
- list_docs: List all documents or filter by category
- delete_doc: Delete a document by ID
- import_url: Fetch URL content and store in KB
- import_file: Read a text/markdown file and store in KB
"""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Generator

from agentos.config import CONFIG
from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    category TEXT DEFAULT 'general',
    source TEXT DEFAULT '',
    created_at TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_category ON documents(category);
"""

# Common browser-like headers for URL fetching
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# Supported file extensions for import_file
_TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".text", ".rst", ".log", ""}


class KnowledgeWorker(BaseWorker):
    """RAG knowledge base worker with SQLite storage and keyword search.

    Stores documents in a local SQLite database and provides keyword-based
    retrieval without any external vector/embedding dependencies. Designed
    for lightweight RAG workflows.
    """

    name = "knowledge"
    capabilities = [
        "add_document", "search", "list_docs", "delete_doc",
        "import_url", "import_file",
    ]

    def __init__(self) -> None:
        self._db_path = CONFIG.data_dir / "knowledge_base.db"
        self._session = None
        self._init_db()

    # ── Database Helpers ─────────────────────────────────────────

    def _init_db(self) -> None:
        """Initialize the SQLite database and create tables."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path))
        try:
            conn.executescript(_SCHEMA)
            conn.commit()
        finally:
            conn.close()

    @contextmanager
    def _db(self) -> Generator[sqlite3.Connection, None, None]:
        """Yield a SQLite connection that auto-commits and closes."""
        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ── Public API ────────────────────────────────────────────────

    async def execute(
        self,
        task: TaskItem,
        automator: object,
        input_engine: object,
    ) -> StepResult:
        action = task.action
        params = task.params or {}

        try:
            if action == "add_document":
                return await self._add_document(task, params)
            elif action == "search":
                return await self._search(task, params)
            elif action == "list_docs":
                return await self._list_docs(task, params)
            elif action == "delete_doc":
                return await self._delete_doc(task, params)
            elif action == "import_url":
                return await self._import_url(task, params)
            elif action == "import_file":
                return await self._import_file(task, params)
            else:
                return StepResult(
                    task_id=task.task_id, success=False,
                    error=f"Unknown knowledge action: {action}",
                )
        except Exception as e:
            logger.exception("KnowledgeWorker %s failed", action)
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description, error=str(e),
            )

    def is_sensitive(self, task: TaskItem) -> bool:
        return False

    # ── add_document ─────────────────────────────────────────────

    async def _add_document(self, task: TaskItem, params: dict) -> StepResult:
        title = params.get("title", "").strip()
        content = params.get("content", "").strip()
        category = params.get("category", "general") or "general"
        source = params.get("source", "")

        if not title or not content:
            return StepResult(
                task_id=task.task_id, success=False,
                error="Title and content are required",
            )

        now = datetime.now().isoformat()
        with self._db() as conn:
            cur = conn.execute(
                "INSERT INTO documents "
                "(title, content, category, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (title, content, category, source, now, now),
            )
            doc_id = cur.lastrowid

        text = f"已添加文档 [ID:{doc_id}] 「{title}」到分类「{category}」"
        return StepResult(
            task_id=task.task_id, success=True,
            description=f"Add document: {title[:50]}",
            data={
                "text": text,
                "doc_id": doc_id,
                "title": title,
                "category": category,
                "content_length": len(content),
            },
        )

    # ── search ───────────────────────────────────────────────────

    async def _search(self, task: TaskItem, params: dict) -> StepResult:
        query = params.get("query", "").strip()
        top_k = int(params.get("top_k", 5))

        if not query:
            return StepResult(
                task_id=task.task_id, success=False,
                error="No search query provided",
            )

        tokens = self._tokenize(query)
        if not tokens:
            return StepResult(
                task_id=task.task_id, success=True,
                description="Search: no valid tokens",
                data={"text": "未找到有效搜索词", "results": [], "count": 0},
            )

        # Load all documents and score them
        with self._db() as conn:
            rows = conn.execute(
                "SELECT id, title, content, category, source, created_at "
                "FROM documents"
            ).fetchall()

        scored: list[dict[str, Any]] = []
        for row in rows:
            title = row["title"]
            content = row["content"]
            score = self._score_document(title, content, tokens)
            if score > 0:
                scored.append({
                    "doc_id": row["id"],
                    "title": title,
                    "content": content,
                    "category": row["category"],
                    "source": row["source"],
                    "created_at": row["created_at"],
                    "score": score,
                })

        # Sort by relevance score (descending), then by recency
        scored.sort(key=lambda x: x["score"], reverse=True)
        results = scored[:top_k]

        # Format readable output
        formatted = []
        for i, r in enumerate(results, 1):
            preview = r["content"][:300]
            if len(r["content"]) > 300:
                preview += "..."
            formatted.append(
                f"{i}. [ID:{r['doc_id']}] {r['title']} "
                f"(score: {r['score']}, cat: {r['category']})\n"
                f"   {preview}"
            )

        text = "\n\n".join(formatted) if formatted else "未找到匹配文档。"

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"Search '{query[:30]}': {len(results)} results",
            data={
                "text": text,
                "results": results,
                "query": query,
                "count": len(results),
            },
        )

    def _tokenize(self, text: str) -> list[str]:
        """Split text into search tokens.

        ASCII runs (words/numbers) and CJK character runs are extracted as
        separate tokens. This handles mixed Chinese/English text well.
        """
        text = text.lower()
        tokens = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text)
        # De-duplicate while preserving order
        seen: set[str] = set()
        unique: list[str] = []
        for t in tokens:
            if t not in seen:
                seen.add(t)
                unique.append(t)
        return unique

    def _score_document(
        self, title: str, content: str, tokens: list[str]
    ) -> int:
        """Compute a relevance score for a document against query tokens.

        Title matches are weighted 2x higher than content matches.
        """
        title_lower = title.lower()
        content_lower = content.lower()
        score = 0
        for token in tokens:
            # Title matches weighted higher
            score += title_lower.count(token) * 2
            score += content_lower.count(token)
        return score

    # ── list_docs ────────────────────────────────────────────────

    async def _list_docs(self, task: TaskItem, params: dict) -> StepResult:
        category = params.get("category")

        with self._db() as conn:
            if category:
                rows = conn.execute(
                    "SELECT id, title, content, category, source, created_at "
                    "FROM documents WHERE category = ? ORDER BY id DESC",
                    (category,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, title, content, category, source, created_at "
                    "FROM documents ORDER BY id DESC"
                ).fetchall()

        docs = []
        for row in rows:
            docs.append({
                "doc_id": row["id"],
                "id": row["id"],  # alias for frontend compatibility
                "title": row["title"],
                "content": row["content"][:500],  # full content for frontend display
                "content_preview": row["content"][:200],
                "content_length": len(row["content"]),
                "category": row["category"],
                "source": row["source"],
                "created_at": row["created_at"],
                "created": row["created_at"],  # alias
            })

        header = f"共 {len(docs)} 篇文档"
        if category:
            header += f" (分类: {category})"

        formatted = []
        for d in docs:
            preview = d["content_preview"][:100]
            if len(d["content_preview"]) > 100:
                preview += "..."
            formatted.append(
                f"[ID:{d['doc_id']}] {d['title']} "
                f"(cat: {d['category']}, {d['content_length']} chars)\n"
                f"   {preview}"
            )

        if docs:
            text = header + "\n\n" + "\n".join(formatted)
        else:
            text = header + "\n无文档。"

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"List docs: {len(docs)} (cat={category})",
            data={
                "text": text,
                "documents": docs,  # primary key for frontend
                "docs": docs,       # backward compatibility
                "count": len(docs),
                "category": category,
            },
        )

    # ── delete_doc ───────────────────────────────────────────────

    async def _delete_doc(self, task: TaskItem, params: dict) -> StepResult:
        doc_id = params.get("doc_id")
        if doc_id is None:
            return StepResult(
                task_id=task.task_id, success=False,
                error="doc_id is required",
            )

        with self._db() as conn:
            cur = conn.execute(
                "DELETE FROM documents WHERE id = ?", (doc_id,)
            )
            deleted = cur.rowcount

        if deleted:
            text = f"已删除文档 [ID:{doc_id}]"
            return StepResult(
                task_id=task.task_id, success=True,
                description=f"Delete doc {doc_id}",
                data={"text": text, "doc_id": doc_id, "deleted": True},
            )
        else:
            return StepResult(
                task_id=task.task_id, success=False,
                error=f"Document not found: ID {doc_id}",
                data={
                    "text": f"未找到文档 [ID:{doc_id}]",
                    "doc_id": doc_id, "deleted": False,
                },
            )

    # ── import_url ───────────────────────────────────────────────

    async def _get_session(self):
        """Lazy-init aiohttp session for URL fetching."""
        if self._session is None:
            import aiohttp
            self._session = aiohttp.ClientSession(
                headers=_BROWSER_HEADERS,
                timeout=aiohttp.ClientTimeout(total=20),
            )
        return self._session

    async def _import_url(self, task: TaskItem, params: dict) -> StepResult:
        url = params.get("url", "").strip()
        category = params.get("category", "web") or "web"

        if not url:
            return StepResult(
                task_id=task.task_id, success=False,
                error="No URL provided",
            )

        session = await self._get_session()
        try:
            async with session.get(url, allow_redirects=True) as resp:
                if resp.status != 200:
                    return StepResult(
                        task_id=task.task_id, success=False,
                        error=f"HTTP {resp.status}: {resp.reason}",
                    )
                html = await resp.text(errors="ignore")
        except Exception as e:
            return StepResult(
                task_id=task.task_id, success=False,
                description=f"Import URL: {url[:60]}",
                error=str(e),
            )

        title, content = self._extract_text(html)
        if not content.strip():
            return StepResult(
                task_id=task.task_id, success=False,
                error="No readable content extracted from URL",
            )

        # Store in knowledge base
        now = datetime.now().isoformat()
        with self._db() as conn:
            cur = conn.execute(
                "INSERT INTO documents "
                "(title, content, category, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (title or url, content, category, url, now, now),
            )
            doc_id = cur.lastrowid

        text = (
            f"已从URL导入文档 [ID:{doc_id}] "
            f"「{title or url}」({len(content)} chars)"
        )
        return StepResult(
            task_id=task.task_id, success=True,
            description=f"Import URL: {url[:60]}",
            data={
                "text": text,
                "doc_id": doc_id,
                "title": title or url,
                "url": url,
                "content_length": len(content),
                "content_preview": content[:500],
            },
        )

    def _extract_text(self, html: str) -> tuple[str, str]:
        """Extract title and clean text from HTML.

        Uses BeautifulSoup when available; falls back to regex.
        Returns (title, content).
        """
        title = ""
        content = ""
        try:
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(html, "html.parser")

            # Page title
            title_el = soup.find("title")
            if title_el:
                title = title_el.get_text(strip=True)

            # Remove noise elements
            for tag in soup.find_all(
                ["script", "style", "nav", "footer", "header",
                 "aside", "noscript", "iframe", "form"]
            ):
                tag.decompose()

            # Try to find the main content area
            main = (
                soup.find("article")
                or soup.find("main")
                or soup.find(
                    "div",
                    class_=re.compile(r"(content|article|post|entry)", re.I),
                )
                or soup.find("body")
                or soup
            )

            content = main.get_text(separator="\n", strip=True)
            # Collapse excessive blank lines
            lines = [line.strip() for line in content.split("\n") if line.strip()]
            content = "\n".join(lines)
        except ImportError:
            logger.warning("beautifulsoup4 not installed, using regex fallback")
            content = self._regex_extract(html)

        return title, content

    def _regex_extract(self, html: str) -> str:
        """Fallback text extraction using regex (no external deps)."""
        html = re.sub(
            r"<script[^>]*>.*?</script>", "", html,
            flags=re.DOTALL | re.IGNORECASE,
        )
        html = re.sub(
            r"<style[^>]*>.*?</style>", "", html,
            flags=re.DOTALL | re.IGNORECASE,
        )
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    # ── import_file ──────────────────────────────────────────────

    async def _import_file(self, task: TaskItem, params: dict) -> StepResult:
        file_path = params.get("file_path", "").strip()
        category = params.get("category", "file") or "file"

        if not file_path:
            return StepResult(
                task_id=task.task_id, success=False,
                error="No file path provided",
            )

        path = Path(file_path)
        if not path.exists():
            return StepResult(
                task_id=task.task_id, success=False,
                error=f"File not found: {file_path}",
            )

        ext = path.suffix.lower()
        if ext not in _TEXT_EXTENSIONS:
            logger.warning(
                "Unexpected file type '%s', attempting to read as text", ext
            )

        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except Exception as e:
            return StepResult(
                task_id=task.task_id, success=False,
                error=f"Failed to read file: {e}",
            )

        if not content.strip():
            return StepResult(
                task_id=task.task_id, success=False,
                error="File is empty",
            )

        # Use filename (without extension) as the document title
        title = path.stem

        # Store in knowledge base
        now = datetime.now().isoformat()
        with self._db() as conn:
            cur = conn.execute(
                "INSERT INTO documents "
                "(title, content, category, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (title, content, category, str(path.resolve()), now, now),
            )
            doc_id = cur.lastrowid

        text = (
            f"已从文件导入文档 [ID:{doc_id}] "
            f"「{title}」({len(content)} chars)"
        )
        return StepResult(
            task_id=task.task_id, success=True,
            description=f"Import file: {file_path[:60]}",
            data={
                "text": text,
                "doc_id": doc_id,
                "title": title,
                "file_path": str(path.resolve()),
                "content_length": len(content),
                "content_preview": content[:500],
            },
        )

    # ── Cleanup ───────────────────────────────────────────────────

    async def close(self) -> None:
        """Close the HTTP session."""
        if self._session:
            await self._session.close()
            self._session = None
