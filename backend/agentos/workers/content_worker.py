"""Content Worker: AI-powered content generation for monetization.

Generates SEO articles, social media posts, product descriptions, and
marketing copy using the DeepSeek LLM. Designed for bulk content production
to support content marketing, SEO, and e-commerce workflows.

Actions:
- seo_article: Generate SEO-optimized article with keywords
- social_post: Generate social media posts (WeChat/Xiaohongshu/Weibo style)
- product_description: Generate e-commerce product descriptions
- ad_copy: Generate advertising copy (Google Ads / social ads)
- email_marketing: Generate marketing email content
- script_generator: Generate short video scripts (Douyin/TikTok)
- content_rewrite: Rewrite existing content for uniqueness
- topic_ideas: Generate content topic ideas based on niche
"""

from __future__ import annotations

import logging
from typing import Any

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

logger = logging.getLogger(__name__)


class ContentWorker(BaseWorker):
    """AI content generation worker for monetization.

    Uses DeepSeek LLM to generate various types of content.
    """

    name = "content"
    capabilities = [
        "seo_article", "social_post", "product_description", "ad_copy",
        "email_marketing", "script_generator", "content_rewrite", "topic_ideas",
    ]

    def __init__(self, runtime=None) -> None:
        self._runtime = runtime

    def set_runtime(self, runtime) -> None:
        self._runtime = runtime

    async def execute(self, task: TaskItem, automator: object,
                      input_engine: object) -> StepResult:
        action = task.action
        params = task.params or {}

        try:
            if action == "seo_article":
                return await self._seo_article(task, params)
            elif action == "social_post":
                return await self._social_post(task, params)
            elif action == "product_description":
                return await self._product_description(task, params)
            elif action == "ad_copy":
                return await self._ad_copy(task, params)
            elif action == "email_marketing":
                return await self._email_marketing(task, params)
            elif action == "script_generator":
                return await self._script_generator(task, params)
            elif action == "content_rewrite":
                return await self._content_rewrite(task, params)
            elif action == "topic_ideas":
                return await self._topic_ideas(task, params)
            else:
                return StepResult(
                    task_id=task.task_id, success=False,
                    error=f"Unknown content action: {action}",
                )
        except Exception as e:
            logger.exception("ContentWorker %s failed", action)
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description, error=str(e),
            )

    def is_sensitive(self, task: TaskItem) -> bool:
        return False

    def _get_llm(self):
        """Get the LLM client from runtime."""
        if self._runtime and hasattr(self._runtime, "llm"):
            return self._runtime.llm
        # Fallback: create a standalone client
        from agentos.llm.deepseek import DeepSeekClient
        return DeepSeekClient()

    async def _generate(self, system_prompt: str, user_prompt: str,
                        max_tokens: int = 2000) -> str:
        """Call LLM to generate content."""
        import asyncio
        llm = self._get_llm()
        result = await asyncio.to_thread(
            llm.chat_completion,
            [{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=0.8,
        )
        if isinstance(result, dict) and "error" in result:
            return f"生成失败: {result['error']}"
        return result if isinstance(result, str) else str(result)

    # ── SEO Article ──────────────────────────────────────────────

    async def _seo_article(self, task: TaskItem, params: dict) -> StepResult:
        """Generate SEO-optimized article."""
        topic = params.get("topic", "")
        keywords = params.get("keywords", "")
        word_count = params.get("word_count", 1500)
        tone = params.get("tone", "professional")

        if not topic:
            return StepResult(task_id=task.task_id, success=False,
                              error="No topic provided")

        system = (
            "你是一位专业的SEO内容写手，擅长撰写搜索引擎优化文章。"
            "文章要求：1) 标题包含主关键词 2) 合理分布关键词（密度2-5%）"
            " 3) 结构清晰（H1/H2/H3标签） 4) 包含meta description"
            " 5) 内容原创、信息丰富 6) 包含行动号召（CTA）"
        )
        user = (
            f"请写一篇约{word_count}字的SEO优化文章。\n"
            f"主题: {topic}\n"
            f"关键词: {keywords}\n"
            f"风格: {tone}\n"
            f"输出格式:\n"
            f"# H1标题\n"
            f"## Meta Description\n"
            f"## 正文（含H2/H3小标题）\n"
            f"## 标签/Tags"
        )

        content = await self._generate(system, user, max_tokens=3000)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"SEO文章: {topic[:40]}",
            data={
                "topic": topic, "keywords": keywords,
                "content": content, "word_count": len(content),
                "text": content,
            },
        )

    # ── Social Media Post ────────────────────────────────────────

    async def _social_post(self, task: TaskItem, params: dict) -> StepResult:
        """Generate social media posts."""
        topic = params.get("topic", "")
        platform = params.get("platform", "xiaohongshu")  # xiaohongshu, wechat, weibo, douyin
        count = params.get("count", 1)
        include_emojis = params.get("emojis", True)

        if not topic:
            return StepResult(task_id=task.task_id, success=False,
                              error="No topic provided")

        platform_styles = {
            "xiaohongshu": "小红书风格：口语化、种草感、使用emoji、带话题标签#、标题吸引人、500-800字",
            "wechat": "公众号风格：专业深度、段落清晰、有观点、2000-3000字",
            "weibo": "微博风格：简洁有力、140字内、带话题#、适合传播",
            "douyin": "抖音文案风格：短平快、钩子开头、引导互动、100字内",
            "twitter": "Twitter风格：英文、280字符内、带hashtag",
        }
        style = platform_styles.get(platform, platform_styles["xiaohongshu"])

        system = "你是一位社交媒体营销专家，擅长为不同平台创作高互动内容。"
        user = (
            f"请为「{topic}」创作{count}条{platform}内容。\n"
            f"风格要求: {style}\n"
            f"{'使用emoji' if include_emojis else '不使用emoji'}\n"
            f"请确保内容有吸引力、能引发互动。"
        )

        content = await self._generate(system, user, max_tokens=2000)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"社媒文案: {platform} x{count}",
            data={
                "topic": topic, "platform": platform,
                "content": content, "text": content,
            },
        )

    # ── Product Description ──────────────────────────────────────

    async def _product_description(self, task: TaskItem, params: dict) -> StepResult:
        """Generate e-commerce product descriptions."""
        product = params.get("product", "")
        features = params.get("features", "")
        target_audience = params.get("target_audience", "")
        platform = params.get("platform", "taobao")  # taobao, jd, amazon, shopify

        if not product:
            return StepResult(task_id=task.task_id, success=False,
                              error="No product provided")

        system = (
            "你是一位电商文案专家，擅长撰写高转化率的产品描述。"
            "要求：1) 突出产品卖点 2) 激发购买欲望 3) 包含使用场景"
            " 4) 有FAQ部分 5) 符合平台规则"
        )
        user = (
            f"请为以下产品撰写{platform}平台的产品描述：\n"
            f"产品: {product}\n"
            f"特点: {features}\n"
            f"目标人群: {target_audience}\n"
            f"输出: 标题 + 主图文案 + 详情页文案 + FAQ"
        )

        content = await self._generate(system, user, max_tokens=2000)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"商品描述: {product[:40]}",
            data={
                "product": product, "platform": platform,
                "content": content, "text": content,
            },
        )

    # ── Ad Copy ──────────────────────────────────────────────────

    async def _ad_copy(self, task: TaskItem, params: dict) -> StepResult:
        """Generate advertising copy."""
        product = params.get("product", "")
        platform = params.get("platform", "google")  # google, facebook, douyin, bilibili
        count = params.get("count", 3)

        if not product:
            return StepResult(task_id=task.task_id, success=False,
                              error="No product provided")

        system = (
            "你是一位广告文案专家，擅长撰写高点击率、高转化的广告文案。"
            "了解不同平台的广告规则和受众特点。"
        )
        user = (
            f"请为「{product}」撰写{count}条{platform}广告文案。\n"
            f"每条包含：标题（吸引点击）+ 正文（激发行动）+ CTA\n"
            f"请提供不同风格的版本供A/B测试。"
        )

        content = await self._generate(system, user, max_tokens=1500)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"广告文案: {platform} x{count}",
            data={
                "product": product, "platform": platform,
                "content": content, "text": content,
            },
        )

    # ── Email Marketing ──────────────────────────────────────────

    async def _email_marketing(self, task: TaskItem, params: dict) -> StepResult:
        """Generate marketing email content."""
        subject = params.get("subject", "")
        purpose = params.get("purpose", "promotion")  # promotion, newsletter, reactivation
        product = params.get("product", "")
        audience = params.get("audience", "")

        system = "你是一位邮件营销专家，擅长撰写高打开率和高转化率的营销邮件。"
        user = (
            f"请撰写一封营销邮件。\n"
            f"主题: {subject}\n"
            f"目的: {purpose}\n"
            f"产品/服务: {product}\n"
            f"目标受众: {audience}\n"
            f"输出: 邮件标题(3个备选) + 邮件正文 + CTA按钮文案"
        )

        content = await self._generate(system, user, max_tokens=1500)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"营销邮件: {subject[:30]}",
            data={"subject": subject, "content": content, "text": content},
        )

    # ── Short Video Script ──────────────────────────────────────

    async def _script_generator(self, task: TaskItem, params: dict) -> StepResult:
        """Generate short video scripts for Douyin/TikTok."""
        topic = params.get("topic", "")
        duration = params.get("duration", 60)  # seconds
        style = params.get("style", "informative")  # informative, entertaining, tutorial

        if not topic:
            return StepResult(task_id=task.task_id, success=False,
                              error="No topic provided")

        system = (
            "你是一位短视频脚本编剧，擅长为抖音/TikTok创作高完播率的脚本。"
            "脚本结构：钩子(3秒) → 主体内容 → 互动引导 → 结尾CTA。"
        )
        user = (
            f"请为「{topic}」创作一个{duration}秒的短视频脚本。\n"
            f"风格: {style}\n"
            f"输出: 分镜表（时间 | 画面 | 台词 | 字幕）"
        )

        content = await self._generate(system, user, max_tokens=2000)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"短视频脚本: {topic[:40]}",
            data={
                "topic": topic, "duration": duration,
                "content": content, "text": content,
            },
        )

    # ── Content Rewrite ──────────────────────────────────────────

    async def _content_rewrite(self, task: TaskItem, params: dict) -> StepResult:
        """Rewrite existing content for uniqueness (anti-plagiarism)."""
        original = params.get("content", "")
        style = params.get("style", "professional")
        keep_keywords = params.get("keywords", "")

        if not original:
            return StepResult(task_id=task.task_id, success=False,
                              error="No content to rewrite")

        system = (
            "你是一位内容改写专家。改写要求：1) 保持原意 2) 改变句式和用词"
            " 3) 提高可读性 4) 确保原创性（通过查重）5) 保留关键SEO关键词"
        )
        user = (
            f"请改写以下内容，风格改为{style}：\n\n{original[:3000]}\n\n"
            f"保留关键词: {keep_keywords}"
        )

        content = await self._generate(system, user, max_tokens=len(original) + 500)

        return StepResult(
            task_id=task.task_id, success=True,
            description="内容改写完成",
            data={
                "original_length": len(original),
                "rewritten_length": len(content),
                "content": content, "text": content,
            },
        )

    # ── Topic Ideas ──────────────────────────────────────────────

    async def _topic_ideas(self, task: TaskItem, params: dict) -> StepResult:
        """Generate content topic ideas based on niche."""
        niche = params.get("niche", "")
        count = params.get("count", 10)
        platform = params.get("platform", "blog")  # blog, youtube, xiaohongshu

        if not niche:
            return StepResult(task_id=task.task_id, success=False,
                              error="No niche provided")

        system = (
            "你是一位内容策划专家，擅长根据行业趋势和受众需求生成内容选题。"
            "选题要求：1) 有搜索量 2) 有商业价值 3) 可执行 4) 有差异化角度"
        )
        user = (
            f"请为「{niche}」领域生成{count}个{platform}内容选题。\n"
            f"每个选题包含：标题 + 核心关键词 + 预估搜索量 + 变现方式"
        )

        content = await self._generate(system, user, max_tokens=1500)

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"选题建议: {niche[:30]} x{count}",
            data={
                "niche": niche, "platform": platform,
                "content": content, "text": content,
            },
        )
