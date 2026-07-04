"""Web Worker: lightweight HTTP-based web search and content fetching.

Provides web search and page content extraction WITHOUT requiring Playwright.
Uses aiohttp + BeautifulSoup for fast, headless web operations.

Capabilities:
- search: Search the web (Bing/Google) and return result titles + URLs + snippets
- fetch: Fetch a URL and extract clean text content
- fetch_structured: Fetch a URL and extract structured data (links, images, headings)
- news: Search for recent news articles
- translate: Look up word/phrase translation (via web dictionary)
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import quote_plus, urljoin

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

logger = logging.getLogger(__name__)

# Common headers to mimic a real browser
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


class WebWorker(BaseWorker):
    """Lightweight web search and content fetching worker.

    No browser dependency — uses pure HTTP requests + HTML parsing.
    Much faster than BrowserWorker for search and content extraction.
    """

    name = "web"
    capabilities = ["search", "fetch", "fetch_structured", "news", "summary"]

    def __init__(self) -> None:
        self._session = None

    async def _get_session(self):
        """Lazy-init aiohttp session."""
        if self._session is None:
            import aiohttp
            self._session = aiohttp.ClientSession(
                headers=_BROWSER_HEADERS,
                timeout=aiohttp.ClientTimeout(total=15),
            )
        return self._session

    async def execute(self, task: TaskItem, automator: object,
                      input_engine: object) -> StepResult:
        action = task.action
        params = task.params or {}

        try:
            if action == "search":
                return await self._search(task, params)
            elif action == "fetch":
                return await self._fetch(task, params)
            elif action == "fetch_structured":
                return await self._fetch_structured(task, params)
            elif action == "news":
                return await self._search_news(task, params)
            elif action == "summary":
                return await self._fetch_summary(task, params)
            else:
                return StepResult(
                    task_id=task.task_id, success=False,
                    error=f"Unknown web action: {action}",
                )
        except Exception as e:
            logger.exception("WebWorker %s failed", action)
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description, error=str(e),
            )

    def is_sensitive(self, task: TaskItem) -> bool:
        """Web operations are read-only, not sensitive."""
        return False

    # ── Web Search ──────────────────────────────────────────────

    async def _search(self, task: TaskItem, params: dict) -> StepResult:
        """Search the web and return result titles, URLs, and snippets.

        Uses Bing search (better accessibility for scraping).
        Returns up to `max_results` results.
        """
        query = params.get("query", "")
        max_results = params.get("max_results", 8)
        engine = params.get("engine", "bing")
        description = task.description or f"搜索: {query[:50]}"

        if not query:
            return StepResult(task_id=task.task_id, success=False,
                              error="No search query provided")

        results = await self._do_web_search(query, max_results, engine)

        # Format results for LLM consumption
        formatted = []
        for i, r in enumerate(results[:max_results], 1):
            formatted.append(f"{i}. {r['title']}\n   URL: {r['url']}\n   {r['snippet']}")

        text = "\n\n".join(formatted) if formatted else "No results found."

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"{description} ({len(results)} results)",
            data={
                "results": results[:max_results],
                "text": text,
                "query": query,
                "count": len(results),
            },
        )

    async def _do_web_search(self, query: str, max_results: int,
                             engine: str = "bing") -> list[dict]:
        """Execute a web search and parse results."""
        session = await self._get_session()

        if engine == "google":
            url = f"https://www.google.com/search?q={quote_plus(query)}&num={max_results}&hl=zh-CN"
        else:
            url = f"https://www.bing.com/search?q={quote_plus(query)}&count={max_results}"

        try:
            async with session.get(url) as resp:
                html = await resp.text(errors="ignore")
        except Exception as e:
            logger.warning("Search request failed: %s, trying fallback", e)
            # Fallback to DuckDuckGo HTML
            url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
            async with session.get(url) as resp:
                html = await resp.text(errors="ignore")

        return self._parse_search_results(html, engine, max_results)

    def _parse_search_results(self, html: str, engine: str, max_results: int = 10) -> list[dict]:
        """Parse search results from HTML using BeautifulSoup."""
        results = []
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")

            if engine == "google":
                # Google search results
                for item in soup.select("div.g, div.tF2Cxc"):
                    title_el = item.select_one("h3")
                    link_el = item.select_one("a[href]")
                    snippet_el = item.select_one("div.VwiC3b, div.IsZvec, span.aCOpRe")
                    if title_el and link_el:
                        title = title_el.get_text(strip=True)
                        url = link_el.get("href", "")
                        snippet = snippet_el.get_text(strip=True) if snippet_el else ""
                        if url.startswith("/url?q="):
                            url = url.split("/url?q=")[1].split("&")[0]
                        if title and url:
                            results.append({"title": title, "url": url, "snippet": snippet})

            else:  # bing
                # Bing search results
                for item in soup.select("li.b_algo"):
                    title_el = item.select_one("h2 a")
                    snippet_el = item.select_one("p, div.b_caption p")
                    if title_el:
                        title = title_el.get_text(strip=True)
                        url = title_el.get("href", "")
                        snippet = snippet_el.get_text(strip=True) if snippet_el else ""
                        if title and url:
                            results.append({"title": title, "url": url, "snippet": snippet})

            # Fallback: try generic parsing if structured parsing fails
            if not results:
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    title = a.get_text(strip=True)
                    if title and href.startswith("http") and self._is_valid_news_result(title, href, ""):
                        results.append({"title": title, "url": href, "snippet": ""})
                    if len(results) >= max_results:
                        break

        except ImportError:
            logger.warning("beautifulsoup4 not installed, using regex fallback")
            # Regex fallback
            results = self._parse_search_regex(html)
        except Exception as e:
            logger.warning("Search result parsing failed: %s", e)
            results = self._parse_search_regex(html)

        return results[:max_results] if results else []

    def _parse_search_regex(self, html: str) -> list[dict]:
        """Fallback regex-based result parsing."""
        results = []
        # Match <a href="http...">title</a>
        for match in re.finditer(r'<a[^>]+href="(https?://[^"]+)"[^>]*>([^<]+)</a>', html):
            url, title = match.group(1), match.group(2).strip()
            if title and len(title) > 5 and "google" not in url.lower() and "bing" not in url.lower():
                results.append({"title": title, "url": url, "snippet": ""})
        return results[:10]

    # ── Fetch URL Content ───────────────────────────────────────

    async def _fetch(self, task: TaskItem, params: dict) -> StepResult:
        """Fetch a URL and extract clean text content.

        Strips navigation, ads, scripts, and other noise.
        Returns readable text content.
        """
        url = params.get("url", "")
        max_chars = params.get("max_chars", 8000)
        description = task.description or f"获取网页内容: {url[:60]}"

        if not url:
            return StepResult(task_id=task.task_id, success=False,
                              error="No URL provided")

        content = await self._fetch_url_content(url, max_chars)

        return StepResult(
            task_id=task.task_id, success=bool(content),
            description=description,
            data={
                "url": url,
                "text": content[:max_chars],
                "length": len(content),
            },
        )

    async def _fetch_url_content(self, url: str, max_chars: int = 8000) -> str:
        """Fetch and extract clean text from a URL."""
        session = await self._get_session()

        try:
            async with session.get(url, allow_redirects=True) as resp:
                if resp.status != 200:
                    return f"HTTP {resp.status}: {resp.reason}"
                html = await resp.text(errors="ignore")
        except Exception as e:
            logger.warning("Fetch failed for %s: %s", url, e)
            return f"Fetch error: {e}"

        return self._extract_clean_text(html, max_chars)

    def _extract_clean_text(self, html: str, max_chars: int = 8000) -> str:
        """Extract readable text from HTML, removing noise."""
        try:
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(html, "html.parser")

            # Remove noise elements
            for tag in soup.find_all(["script", "style", "nav", "footer",
                                       "header", "aside", "noscript",
                                       "iframe", "form"]):
                tag.decompose()

            # Remove common ad/nav class patterns
            for el in soup.find_all(class_=re.compile(r"(ad|banner|nav|sidebar|menu|cookie|popup)", re.I)):
                el.decompose()

            # Try to find main content area
            main = (
                soup.find("article")
                or soup.find("main")
                or soup.find("div", class_=re.compile(r"(content|article|post|entry)", re.I))
                or soup.find("body")
                or soup
            )

            text = main.get_text(separator="\n", strip=True)

            # Clean up excessive blank lines
            lines = [line.strip() for line in text.split("\n") if line.strip()]
            text = "\n".join(lines)

            return text[:max_chars]

        except ImportError:
            # Regex fallback if bs4 not available
            # Remove scripts and styles
            html = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)
            html = re.sub(r"<style[^>]*>.*?</style>", "", html, flags=re.DOTALL | re.IGNORECASE)
            # Remove tags
            text = re.sub(r"<[^>]+>", " ", html)
            # Clean whitespace
            text = re.sub(r"\s+", " ", text).strip()
            return text[:max_chars]

    # ── Structured Fetch ────────────────────────────────────────

    async def _fetch_structured(self, task: TaskItem, params: dict) -> StepResult:
        """Fetch a URL and extract structured data: title, links, headings, images."""
        url = params.get("url", "")
        description = task.description or f"结构化提取: {url[:60]}"

        if not url:
            return StepResult(task_id=task.task_id, success=False,
                              error="No URL provided")

        session = await self._get_session()

        try:
            async with session.get(url, allow_redirects=True) as resp:
                html = await resp.text(errors="ignore")
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False,
                              description=description, error=str(e))

        structured = self._extract_structured(html, url)

        return StepResult(
            task_id=task.task_id, success=True,
            description=description,
            data=structured,
        )

    def _extract_structured(self, html: str, base_url: str) -> dict:
        """Extract structured data from HTML."""
        result = {"title": "", "headings": [], "links": [], "images": [], "text_preview": ""}

        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")

            # Title
            title_el = soup.find("title")
            result["title"] = title_el.get_text(strip=True) if title_el else ""

            # Headings
            for h in soup.find_all(["h1", "h2", "h3"]):
                text = h.get_text(strip=True)
                if text:
                    result["headings"].append({"level": h.name, "text": text[:200]})

            # Links (resolve relative URLs)
            for a in soup.find_all("a", href=True):
                href = urljoin(base_url, a["href"])
                text = a.get_text(strip=True)
                if href.startswith("http") and text:
                    result["links"].append({"text": text[:100], "url": href})

            # Images
            for img in soup.find_all("img", src=True):
                src = urljoin(base_url, img["src"])
                alt = img.get("alt", "")
                result["images"].append({"src": src, "alt": alt})

            # Text preview
            result["text_preview"] = self._extract_clean_text(html, 2000)

        except ImportError:
            result["text_preview"] = self._extract_clean_text(html, 2000)

        # Limit sizes
        result["links"] = result["links"][:30]
        result["images"] = result["images"][:10]
        result["headings"] = result["headings"][:20]

        return result

    # ── News Search ─────────────────────────────────────────────

    async def _search_news(self, task: TaskItem, params: dict) -> StepResult:
        """Search for recent news articles.

        Tries multiple news sources in order: Bing News, DuckDuckGo, regular search.
        """
        query = params.get("query", "")
        max_results = params.get("max_results", 8)
        description = task.description or f"搜索新闻: {query[:50]}"

        if not query:
            return StepResult(task_id=task.task_id, success=False,
                              error="No news query provided")

        session = await self._get_session()

        # Strategy 1: Bing News search with improved selectors
        results = []
        url = f"https://www.bing.com/news/search?q={quote_plus(query)}&count=20&qft=interval%3d%227%22&form=PTFNR"
        try:
            async with session.get(url) as resp:
                html = await resp.text(errors="ignore")
            results = self._parse_news_results(html)
        except Exception as e:
            logger.warning("Bing news search failed: %s", e)

        # Strategy 2: Fallback to DuckDuckGo HTML search
        if len(results) < 3:
            try:
                ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query + ' news 今日')}"
                async with session.get(ddg_url) as resp:
                    ddg_html = await resp.text(errors="ignore")
                ddg_results = self._parse_ddg_results(ddg_html)
                # Merge, avoiding duplicates
                existing_urls = {r["url"] for r in results}
                for r in ddg_results:
                    if r["url"] not in existing_urls:
                        results.append(r)
                        existing_urls.add(r["url"])
            except Exception as e:
                logger.warning("DuckDuckGo news fallback failed: %s", e)

        # Strategy 3: Fallback to regular web search
        if len(results) < 3:
            try:
                search_results = await self._do_web_search(query, max_results * 2, "bing")
                results = search_results  # Already filtered
            except Exception as e:
                logger.warning("Regular search fallback failed: %s", e)

        results = results[:max_results]
        formatted = []
        for i, r in enumerate(results):
            line = f"{i+1}. {r['title']}"
            if r.get("snippet"):
                line += f"\n   {r['snippet']}"
            if r.get("url"):
                line += f"\n   URL: {r['url']}"
            formatted.append(line)

        return StepResult(
            task_id=task.task_id, success=bool(results),
            description=f"{description} ({len(results)} results)",
            data={
                "results": results,
                "text": "\n\n".join(formatted) if formatted else "No news found.",
                "query": query,
                "count": len(results),
            },
        )

    def _parse_news_results(self, html: str) -> list[dict]:
        """Parse Bing news search results with improved selectors."""
        results = []
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")

            # Remove noise elements first
            for tag in soup.find_all(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            # Remove elements with nav/footer class
            for el in soup.find_all(class_=re.compile(r"(footer|b_footer|b_caption|sb_|b_scope)", re.I)):
                el.decompose()

            # Strategy 1: Bing news card selectors (multiple variations)
            news_selectors = [
                "div.news-card",
                "div.itn > div",
                "div.b_caption",
                "div.t_t",
                "div.newsitem",
                "div.newscard",
                "div[data-author]",
            ]
            seen_urls = set()
            for selector in news_selectors:
                for item in soup.select(selector):
                    title_el = item.select_one("a.title, a[data-superset-click], a.tilk, a h2, h2 a, a")
                    snippet_el = item.select_one("div.snippet, p, div.b_caption p, .news_snippet")
                    source_el = item.select_one("span.source, .source, .b_attribution")

                    if title_el:
                        title = title_el.get_text(strip=True)
                        url = title_el.get("href", "")
                        snippet = snippet_el.get_text(strip=True) if snippet_el else ""
                        source = source_el.get_text(strip=True) if source_el else ""

                        # Filter out non-news results
                        if self._is_valid_news_result(title, url, snippet):
                            if url not in seen_urls:
                                results.append({
                                    "title": title[:200],
                                    "url": url,
                                    "snippet": snippet[:300],
                                    "source": source[:100],
                                    "date": "",
                                })
                                seen_urls.add(url)

                if len(results) >= 10:
                    break

            # Strategy 2: Look for all links with news-like content
            if len(results) < 3:
                for a in soup.find_all("a", href=True):
                    href = a.get("href", "")
                    title = a.get_text(strip=True)
                    if self._is_valid_news_result(title, href, ""):
                        if href not in seen_urls and len(title) > 10:
                            results.append({
                                "title": title[:200],
                                "url": href,
                                "snippet": "",
                                "source": "",
                                "date": "",
                            })
                            seen_urls.add(href)
                    if len(results) >= 10:
                        break

        except ImportError:
            results = self._parse_search_regex(html)
        except Exception as e:
            logger.warning("News result parsing failed: %s", e)
            results = self._parse_search_regex(html)

        return results

    def _is_valid_news_result(self, title: str, url: str, snippet: str) -> bool:
        """Check if a result is a valid news article, not noise."""
        if not title or len(title) < 8:
            return False
        if not url or not url.startswith("http"):
            return False

        # Exclude Bing/Microsoft internal pages
        noise_domains = ["bing.com", "microsoft.com", "msn.com", "duckduckgo.com",
                         "google.com", "baidu.com"]
        for domain in noise_domains:
            if domain in url.lower():
                return False

        # Exclude filing/license/ICP results
        noise_patterns = [
            "ICP备", "增值电信", "公网安备", "经营许可证",
            "备案", "miit.gov", "beian.", "mps.gov",
            "隐私政策", "使用条款", "关于我们", "联系方式",
            "cookie", "隐私", "条款",
        ]
        combined = (title + url + snippet).lower()
        for pattern in noise_patterns:
            if pattern.lower() in combined:
                return False

        return True

    def _parse_ddg_results(self, html: str) -> list[dict]:
        """Parse DuckDuckGo HTML search results."""
        results = []
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")

            # DuckDuckGo HTML results
            for item in soup.select("div.result, div.web-result, div.results_links"):
                title_el = item.select_one("a.result__a, a.result-link")
                snippet_el = item.select_one("a.result__snippet, div.result__snippet, .snippet")

                if title_el:
                    title = title_el.get_text(strip=True)
                    url = title_el.get("href", "")
                    # DDG wraps URLs in a redirect
                    if "duckduckgo.com" in url and "uddg=" in url:
                        from urllib.parse import parse_qs, urlparse
                        parsed = urlparse(url)
                        params = parse_qs(parsed.query)
                        url = params.get("uddg", [url])[0]
                    snippet = snippet_el.get_text(strip=True) if snippet_el else ""

                    if self._is_valid_news_result(title, url, snippet):
                        results.append({"title": title, "url": url, "snippet": snippet,
                                       "source": "", "date": ""})

            # Fallback: any result-like links
            if len(results) < 3:
                for a in soup.find_all("a", class_="result__a"):
                    title = a.get_text(strip=True)
                    url = a.get("href", "")
                    if self._is_valid_news_result(title, url, ""):
                        results.append({"title": title, "url": url, "snippet": "",
                                       "source": "", "date": ""})

        except Exception as e:
            logger.warning("DDG parsing failed: %s", e)
            results = self._parse_search_regex(html)

        return results

    # ── URL Summary ─────────────────────────────────────────────

    async def _fetch_summary(self, task: TaskItem, params: dict) -> StepResult:
        """Fetch a URL and return a brief summary (first few paragraphs)."""
        url = params.get("url", "")
        max_chars = params.get("max_chars", 2000)
        description = task.description or f"网页摘要: {url[:60]}"

        if not url:
            return StepResult(task_id=task.task_id, success=False,
                              error="No URL provided")

        content = await self._fetch_url_content(url, max_chars * 2)

        # Extract first few meaningful paragraphs as summary
        lines = [l.strip() for l in content.split("\n") if l.strip() and len(l.strip()) > 20]
        summary = "\n".join(lines[:10])[:max_chars]

        return StepResult(
            task_id=task.task_id, success=bool(summary),
            description=description,
            data={"url": url, "summary": summary, "length": len(summary)},
        )

    # ── Cleanup ──────────────────────────────────────────────────

    async def close(self) -> None:
        """Close the HTTP session."""
        if self._session:
            await self._session.close()
            self._session = None
