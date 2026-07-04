"""Skill Marketplace: discover, install, and manage Skill packages.

Phase 4 (v2.0): Supports a local catalog and remote registry for
discovering and installing skill packages that follow the
agentskills.io SKILL.md standard.

Installation flow:
1. User searches marketplace for a skill
2. Marketplace downloads the skill package (zip/tar)
3. Package is extracted to skills_dir
4. SkillRegistry rescans to pick up the new skill
5. Skill is immediately available for use

Uninstallation:
1. User selects a skill to uninstall
2. Marketplace removes the skill directory
3. SkillRegistry rescans
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _safe_extract_zip(zf: "zipfile.ZipFile", dest: Path) -> None:
    """Extract a zip archive, rejecting entries that escape ``dest``.

    Guards against Zip Slip / path traversal and symlink members.
    """
    dest = dest.resolve()
    for member in zf.infolist():
        name = member.filename
        if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
            raise ValueError(f"Unsafe path in archive: {name!r}")
        target = (dest / name).resolve()
        if target != dest and dest not in target.parents:
            raise ValueError(f"Unsafe path in archive: {name!r}")
        if (member.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError(f"Symlink not allowed in archive: {name!r}")
    zf.extractall(str(dest))


@dataclass
class MarketEntry:
    """A skill available in the marketplace."""

    name: str = ""
    display_name: str = ""
    description: str = ""
    version: str = "1.0.0"
    author: str = ""
    license: str = "MIT"
    tags: list[str] = field(default_factory=list)
    download_url: str = ""
    homepage: str = ""
    installed: bool = False
    rating: float = 0.0
    downloads: int = 0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "description": self.description,
            "version": self.version,
            "author": self.author,
            "license": self.license,
            "tags": self.tags,
            "download_url": self.download_url,
            "homepage": self.homepage,
            "installed": self.installed,
            "rating": self.rating,
            "downloads": self.downloads,
        }


# Built-in catalog of known skills (simulated marketplace)
_DEFAULT_CATALOG: list[dict] = [
    {
        "name": "excel-automation",
        "display_name": "Excel 自动化",
        "description": "Excel 工作表操作：创建、编辑、公式、图表、数据透视表",
        "version": "2.1.0",
        "author": "agentos-community",
        "tags": ["office", "excel", "data"],
        "download_url": "",  # local: bundled with Agent OS
        "rating": 4.5,
        "downloads": 1200,
    },
    {
        "name": "email-assistant",
        "display_name": "邮件助手",
        "description": "Outlook/Thunderbird 邮件发送、读取、回复、搜索",
        "version": "1.3.0",
        "author": "agentos-community",
        "tags": ["office", "email", "communication"],
        "download_url": "",
        "rating": 4.2,
        "downloads": 850,
    },
    {
        "name": "pdf-tools",
        "display_name": "PDF 工具",
        "description": "PDF 读取、合并、拆分、水印、页码操作",
        "version": "1.0.0",
        "author": "agentos-community",
        "tags": ["document", "pdf"],
        "download_url": "",
        "rating": 4.0,
        "downloads": 600,
    },
    {
        "name": "calendar-manager",
        "display_name": "日历管理",
        "description": "Windows 日历应用：创建事件、查看日程、设置提醒",
        "version": "1.1.0",
        "author": "agentos-community",
        "tags": ["office", "calendar", "productivity"],
        "download_url": "",
        "rating": 3.8,
        "downloads": 420,
    },
    {
        "name": "code-reviewer",
        "display_name": "代码审查",
        "description": "VSCode 中运行 lint、格式化、代码审查并生成报告",
        "version": "2.0.0",
        "author": "agentos-community",
        "tags": ["dev", "code", "review"],
        "download_url": "",
        "rating": 4.7,
        "downloads": 2100,
    },
    {
        "name": "file-organizer",
        "display_name": "文件整理",
        "description": "自动整理下载文件夹：按类型、日期、项目分类",
        "version": "1.2.0",
        "author": "agentos-community",
        "tags": ["file", "organization", "automation"],
        "download_url": "",
        "rating": 4.3,
        "downloads": 1500,
    },
    {
        "name": "screen-recorder",
        "display_name": "屏幕录制",
        "description": "录制屏幕操作并生成 GIF/视频，带标注",
        "version": "1.0.0",
        "author": "agentos-community",
        "tags": ["media", "recording", "screenshot"],
        "download_url": "",
        "rating": 3.9,
        "downloads": 300,
    },
    {
        "name": "translation-helper",
        "display_name": "翻译助手",
        "description": "多语言翻译：选中文本自动翻译并替换或弹窗显示",
        "version": "1.4.0",
        "author": "agentos-community",
        "tags": ["language", "translation", "productivity"],
        "download_url": "",
        "rating": 4.6,
        "downloads": 1800,
    },
]


class SkillMarketplace:
    """Manages skill discovery, installation, and uninstallation.

    Supports both a local catalog (built-in) and a remote registry
    (configurable URL). Installation downloads and extracts skill
    packages to the skills directory.
    """

    def __init__(self, skills_dir: Path, registry_url: str = "") -> None:
        self._skills_dir = Path(skills_dir)
        self._registry_url = registry_url
        self._catalog: list[MarketEntry] = []
        self._installed_names: set[str] = set()
        self._refresh_installed()

    def _refresh_installed(self) -> None:
        """Check which skills are currently installed."""
        self._installed_names.clear()
        if self._skills_dir.exists():
            for item in self._skills_dir.iterdir():
                if item.is_dir() and (item / "SKILL.md").exists():
                    self._installed_names.add(item.name)

    def list_available(self, query: str = "", tag: str = "") -> list[MarketEntry]:
        """List all skills in the marketplace catalog."""
        # Load catalog if not loaded
        if not self._catalog:
            self._load_catalog()

        results = []
        for entry in self._catalog:
            # Check if installed
            entry.installed = entry.name in self._installed_names

            # Filter by query
            if query:
                q = query.lower()
                if (q not in entry.name.lower() and
                    q not in entry.display_name.lower() and
                    q not in entry.description.lower()):
                    continue

            # Filter by tag
            if tag and tag not in entry.tags:
                continue

            results.append(entry)

        return results

    def install(self, name: str) -> dict[str, Any]:
        """Install a skill from the marketplace.

        For local/bundled skills, creates the SKILL.md from the catalog entry.
        For remote skills, downloads and extracts the package.
        """
        self._refresh_installed()

        if name in self._installed_names:
            return {"status": "already_installed", "name": name}

        # Find in catalog
        entry = next((e for e in self._catalog if e.name == name), None)
        if not entry:
            return {"status": "error", "error": f"Skill '{name}' not found in marketplace"}

        skill_dir = self._skills_dir / name
        skill_dir.mkdir(parents=True, exist_ok=True)

        if entry.download_url:
            # Download from remote URL
            try:
                self._download_and_extract(entry.download_url, skill_dir)
                logger.info("Skill '%s' downloaded and installed", name)
            except Exception as e:
                shutil.rmtree(skill_dir, ignore_errors=True)
                return {"status": "error", "error": f"Download failed: {e}"}
        else:
            # Create from catalog (local skill template)
            self._create_skill_from_template(entry, skill_dir)
            logger.info("Skill '%s' installed from template", name)

        self._installed_names.add(name)
        return {
            "status": "installed",
            "name": name,
            "path": str(skill_dir),
            "version": entry.version,
        }

    def uninstall(self, name: str) -> dict[str, Any]:
        """Uninstall a skill by removing its directory."""
        self._refresh_installed()

        if name not in self._installed_names:
            return {"status": "not_installed", "name": name}

        skill_dir = self._skills_dir / name
        try:
            shutil.rmtree(skill_dir)
            self._installed_names.discard(name)
            logger.info("Skill '%s' uninstalled", name)
            return {"status": "uninstalled", "name": name}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def get_installed(self) -> list[str]:
        """Return list of installed skill names."""
        self._refresh_installed()
        return sorted(self._installed_names)

    def get_catalog_info(self) -> dict:
        """Return marketplace catalog metadata."""
        if not self._catalog:
            self._load_catalog()
        return {
            "total_skills": len(self._catalog),
            "installed": len(self._installed_names),
            "categories": sorted(set(
                tag for entry in self._catalog for tag in entry.tags
            )),
        }

    def _load_catalog(self) -> None:
        """Load the skill catalog from local defaults or remote registry."""
        if self._registry_url:
            try:
                req = urllib.request.Request(self._registry_url)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read())
                    self._catalog = [
                        MarketEntry(**item) for item in data.get("skills", [])
                    ]
                    logger.info("Loaded %d skills from remote registry", len(self._catalog))
                    return
            except Exception as e:
                logger.warning("Failed to load remote catalog: %s, using local", e)

        # Use local catalog
        self._catalog = [MarketEntry(**item) for item in _DEFAULT_CATALOG]
        logger.info("Loaded %d skills from local catalog", len(self._catalog))

    def _create_skill_from_template(self, entry: MarketEntry, skill_dir: Path) -> None:
        """Create a minimal SKILL.md from a catalog entry."""
        skill_md = f"""---
name: {entry.name}
version: "{entry.version}"
description: {entry.description}
author: {entry.author}
license: {entry.license}
tags: {entry.tags}
---

# {entry.display_name}

{entry.description}

## Capabilities

This skill provides automation patterns for {entry.display_name}.

## Usage

Invoke this skill by asking Agent OS to perform tasks related to {entry.display_name}.
"""
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")

    def _download_and_extract(self, url: str, target_dir: Path) -> None:
        """Download a zip file and extract it to the target directory."""
        zip_path = target_dir.parent / f"{target_dir.name}.zip"
        try:
            # Only allow http(s) downloads (avoid file://, ftp://, etc.).
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https"):
                raise ValueError(f"Unsupported download scheme: {parsed.scheme!r}")
            urllib.request.urlretrieve(url, str(zip_path))
            with zipfile.ZipFile(str(zip_path), 'r') as zf:
                _safe_extract_zip(zf, target_dir)
        finally:
            if zip_path.exists():
                zip_path.unlink()
