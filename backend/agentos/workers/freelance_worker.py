"""Freelance Worker: scan job boards and analyze opportunities.

Scans freelance platforms, remote job boards, and project marketplaces
for monetization opportunities. Matches user skills to relevant gigs.

Actions:
- scan_jobs: Scan freelance platforms for job opportunities
- analyze_rate: Analyze market rates for a skill/service
- find_clients: Search for potential clients hiring in a niche
- price_service: Suggest pricing strategy for services
- skill_demand: Analyze demand for specific skills
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import quote_plus

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


class FreelanceWorker(BaseWorker):
    """Freelance opportunity scanner and analyzer.

    Uses web search + LLM analysis to find and evaluate monetization opportunities.
    """

    name = "freelance"
    capabilities = [
        "scan_jobs", "analyze_rate", "find_clients",
        "price_service", "skill_demand",
    ]

    def __init__(self, runtime=None) -> None:
        self._runtime = runtime
        self._session = None

    def set_runtime(self, runtime) -> None:
        self._runtime = runtime

    async def _get_session(self):
        if self._session is None:
            import aiohttp
            self._session = aiohttp.ClientSession(
                headers=_HEADERS,
                timeout=aiohttp.ClientTimeout(total=15),
            )
        return self._session

    async def execute(self, task: TaskItem, automator: object,
                      input_engine: object) -> StepResult:
        action = task.action
        params = task.params or {}

        try:
            if action == "scan_jobs":
                return await self._scan_jobs(task, params)
            elif action == "analyze_rate":
                return await self._analyze_rate(task, params)
            elif action == "find_clients":
                return await self._find_clients(task, params)
            elif action == "price_service":
                return await self._price_service(task, params)
            elif action == "skill_demand":
                return await self._skill_demand(task, params)
            else:
                return StepResult(
                    task_id=task.task_id, success=False,
                    error=f"Unknown freelance action: {action}",
                )
        except Exception as e:
            logger.exception("FreelanceWorker %s failed", action)
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description, error=str(e),
            )

    def is_sensitive(self, task: TaskItem) -> bool:
        return False

    def _get_llm(self):
        if self._runtime and hasattr(self._runtime, "llm"):
            return self._runtime.llm
        from agentos.llm.deepseek import DeepSeekClient
        return DeepSeekClient()

    async def _generate(self, system_prompt: str, user_prompt: str,
                        max_tokens: int = 1500) -> str:
        llm = self._get_llm()
        result = await asyncio.to_thread(
            llm.chat_completion,
            [{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=0.7,
        )
        if isinstance(result, dict) and "error" in result:
            return f"分析失败: {result['error']}"
        return result if isinstance(result, str) else str(result)

    async def _web_search(self, query: str, max_results: int = 8) -> list[dict]:
        """Use WebWorker for searching."""
        if self._runtime and "web" in self._runtime.workers:
            web_worker = self._runtime.workers["web"]
            task = TaskItem(
                task_id=0, worker="web", action="search",
                params={"query": query, "max_results": max_results},
                description="Freelance search",
            )
            result = await web_worker.execute(task, None, None)
            if result.success and result.data:
                return result.data.get("results", [])
        return []

    # ── Scan Jobs ────────────────────────────────────────────────

    async def _scan_jobs(self, task: TaskItem, params: dict) -> StepResult:
        """Scan multiple platforms for freelance job opportunities."""
        skills = params.get("skills", "")
        platforms = params.get("platforms", ["v2ex", "elecfans", "zhipin"])
        max_results = params.get("max_results", 10)

        if not skills:
            return StepResult(task_id=task.task_id, success=False,
                              error="No skills provided")

        all_jobs = []

        # Search each platform
        for platform in platforms:
            queries = [
                f"{platform} site:{self._get_platform_domain(platform)} {skills} 招聘",
                f"{skills} freelance {platform} 外包 项目",
                f"{skills} 兼职 接单 {platform}",
            ]

            for q in queries[:2]:  # Limit to 2 queries per platform
                results = await self._web_search(q, max_results)
                for r in results:
                    r["platform"] = platform
                    all_jobs.append(r)

        # Deduplicate by URL
        seen_urls = set()
        unique_jobs = []
        for job in all_jobs:
            url = job.get("url", "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                unique_jobs.append(job)

        # Use LLM to analyze and rank opportunities
        if unique_jobs:
            analysis = await self._analyze_jobs(skills, unique_jobs[:max_results])
        else:
            analysis = "未找到匹配的外包机会。建议尝试不同的关键词或平台。"

        # Format output
        lines = [f"💼 外包机会扫描: {skills}", ""]
        for i, job in enumerate(unique_jobs[:max_results], 1):
            title = job.get("title", "无标题")
            url = job.get("url", "")
            snippet = job.get("snippet", "")[:100]
            platform = job.get("platform", "")
            lines.append(f"{i}. [{platform}] {title}")
            if snippet:
                lines.append(f"   {snippet}")
            lines.append(f"   {url}")
            lines.append("")

        lines.append("📊 AI分析:")
        lines.append(analysis)

        return StepResult(
            task_id=task.task_id, success=bool(unique_jobs),
            description=f"外包扫描: {len(unique_jobs)} 条 ({skills[:30]})",
            data={
                "jobs": unique_jobs[:max_results],
                "analysis": analysis,
                "count": len(unique_jobs),
                "text": "\n".join(lines),
            },
        )

    def _get_platform_domain(self, platform: str) -> str:
        domains = {
            "v2ex": "v2ex.com",
            "zhipin": "zhipin.com",
            "lagou": "lagou.com",
            "upwork": "upwork.com",
            "freelancer": "freelancer.com",
            "fiverr": "fiverr.com",
            "elecfans": "elecfans.com",
            "csdn": "csdn.net",
            "juejin": "juejin.cn",
            "gitee": "gitee.com",
        }
        return domains.get(platform, platform)

    async def _analyze_jobs(self, skills: str, jobs: list[dict]) -> str:
        """Use LLM to analyze and rank job opportunities."""
        jobs_text = "\n".join(
            f"{i+1}. {j.get('title','')} - {j.get('snippet','')[:80]}"
            for i, j in enumerate(jobs)
        )

        system = (
            "你是一位自由职业顾问，擅长分析外包项目机会。"
            "请根据用户技能和项目信息，评估匹配度和收益潜力。"
        )
        user = (
            f"用户技能: {skills}\n\n"
            f"扫描到的项目:\n{jobs_text}\n\n"
            f"请分析：1) 最匹配的3个项目 2) 预估报价范围 3) 接单建议"
        )

        return await self._generate(system, user, max_tokens=1000)

    # ── Analyze Rate ──────────────────────────────────────────────

    async def _analyze_rate(self, task: TaskItem, params: dict) -> StepResult:
        """Analyze market rates for a skill/service."""
        skill = params.get("skill", "")
        level = params.get("level", "intermediate")  # junior, intermediate, senior
        region = params.get("region", "china")

        if not skill:
            return StepResult(task_id=task.task_id, success=False,
                              error="No skill provided")

        # Search for rate information
        results = await self._web_search(
            f"{skill} {level} freelance rate 报酬 时薪 2024 2025", 8
        )

        # LLM analysis
        search_text = "\n".join(
            f"- {r.get('title','')}: {r.get('snippet','')[:80]}"
            for r in results
        )

        system = (
            "你是一位自由职业市场分析专家。请根据搜索结果和市场知识，"
            "分析特定技能的市场报酬水平。"
        )
        user = (
            f"技能: {skill}\n"
            f"级别: {level}\n"
            f"地区: {region}\n\n"
            f"搜索结果:\n{search_text}\n\n"
            f"请提供：1) 时薪范围（低/中/高）2) 项目报价范围 "
            f"3) 月收入潜力 4) 市场趋势分析 5) 提价建议"
        )

        analysis = await self._generate(system, user, max_tokens=1500)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"报酬分析: {skill} ({level})",
            data={
                "skill": skill, "level": level,
                "search_results": results,
                "analysis": analysis, "text": analysis,
            },
        )

    # ── Find Clients ─────────────────────────────────────────────

    async def _find_clients(self, task: TaskItem, params: dict) -> StepResult:
        """Search for potential clients hiring in a niche."""
        niche = params.get("niche", "")
        services = params.get("services", "")

        if not niche:
            return StepResult(task_id=task.task_id, success=False,
                              error="No niche provided")

        # Search for companies/people hiring
        queries = [
            f"{niche} 招聘 兼职 外包 合作",
            f"{services or niche} 寻找服务商 合作",
            f"{niche} 创业公司 招聘 远程",
        ]

        all_results = []
        for q in queries:
            results = await self._web_search(q, 5)
            all_results.extend(results)

        # Deduplicate
        seen = set()
        unique = []
        for r in all_results:
            url = r.get("url", "")
            if url not in seen:
                seen.add(url)
                unique.append(r)

        # LLM analysis
        results_text = "\n".join(
            f"- {r.get('title','')}: {r.get('snippet','')[:80]}"
            for r in unique[:10]
        )

        system = "你是一位商务拓展专家，擅长寻找和分析潜在客户。"
        user = (
            f"领域: {niche}\n"
            f"服务: {services or niche}\n\n"
            f"搜索到的潜在客户线索:\n{results_text}\n\n"
            f"请分析：1) 最有潜力的3个客户类型 2) 联系策略 3) 服务方案建议"
        )

        analysis = await self._generate(system, user, max_tokens=1000)

        lines = [f"🎯 潜在客户搜索: {niche}", ""]
        for i, r in enumerate(unique[:10], 1):
            lines.append(f"{i}. {r.get('title','')}")
            lines.append(f"   {r.get('url','')}")
            if r.get("snippet"):
                lines.append(f"   {r['snippet'][:100]}")
            lines.append("")

        lines.append("📊 策略分析:")
        lines.append(analysis)

        return StepResult(
            task_id=task.task_id, success=bool(unique),
            description=f"客户搜索: {len(unique)} 条线索",
            data={
                "results": unique[:10],
                "analysis": analysis,
                "text": "\n".join(lines),
            },
        )

    # ── Price Service ────────────────────────────────────────────

    async def _price_service(self, task: TaskItem, params: dict) -> StepResult:
        """Suggest pricing strategy for services."""
        service = params.get("service", "")
        experience = params.get("experience", "3年")
        deliverables = params.get("deliverables", "")
        market = params.get("market", "china")

        if not service:
            return StepResult(task_id=task.task_id, success=False,
                              error="No service provided")

        system = (
            "你是一位定价策略专家。请根据服务类型、经验水平和市场情况，"
            "制定最优定价策略。考虑：成本、价值、竞争、心理定价等因素。"
        )
        user = (
            f"服务: {service}\n"
            f"经验: {experience}\n"
            f"交付物: {deliverables or '标准交付'}\n"
            f"市场: {market}\n\n"
            f"请提供：1) 3档定价方案（入门/标准/高级）2) 每档包含内容 "
            f"3) 报价话术 4) 谈判底线 5) 价值包装建议"
        )

        analysis = await self._generate(system, user, max_tokens=1500)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"定价策略: {service[:30]}",
            data={"service": service, "analysis": analysis, "text": analysis},
        )

    # ── Skill Demand ─────────────────────────────────────────────

    async def _skill_demand(self, task: TaskItem, params: dict) -> StepResult:
        """Analyze demand for specific skills in the market."""
        skill = params.get("skill", "")
        timeframe = params.get("timeframe", "2024")

        if not skill:
            return StepResult(task_id=task.task_id, success=False,
                              error="No skill provided")

        # Search for demand signals
        results = await self._web_search(
            f"{skill} 人才需求 招聘趋势 {timeframe} 薪资", 8
        )

        search_text = "\n".join(
            f"- {r.get('title','')}: {r.get('snippet','')[:80]}"
            for r in results
        )

        system = (
            "你是一位人才市场分析专家。请分析特定技能的市场需求趋势，"
            "包括招聘量、薪资水平、技能要求和未来展望。"
        )
        user = (
            f"技能: {skill}\n"
            f"时间范围: {timeframe}\n\n"
            f"搜索结果:\n{search_text}\n\n"
            f"请分析：1) 需求趋势（上升/稳定/下降）2) 薪资范围 "
            f"3) 热门行业 4) 必备技能组合 5) 学习建议 6) 变现路径"
        )

        analysis = await self._generate(system, user, max_tokens=1500)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"技能需求: {skill}",
            data={
                "skill": skill, "search_results": results,
                "analysis": analysis, "text": analysis,
            },
        )

    async def close(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
