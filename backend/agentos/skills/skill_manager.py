"""Skill Manager — CRUD operations for user-defined skills.

Extends the existing SkillRegistry with create/delete/update operations.
Users can create custom skills from the UI by providing name, description,
and body content (markdown), or by uploading .md / .zip files.

File upload support:
  - .md  : Parsed as a single SKILL.md (frontmatter + body).
  - .zip : Extracted into the skills directory. If the zip contains a
           SKILL.md at the top level or in a single sub-directory, it
           becomes a new skill. Otherwise each .md file becomes a skill.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from agentos.skills.registry import SkillRegistry

logger = logging.getLogger(__name__)


def _safe_extract_zip(zf: "zipfile.ZipFile", dest: Path) -> None:
    """Extract a zip archive, rejecting entries that escape ``dest``.

    Prevents Zip Slip / path traversal (e.g. members named ``../../evil``
    or absolute paths) by validating each resolved target stays inside the
    destination directory. Symlink members are also skipped.
    """
    dest = dest.resolve()
    for member in zf.infolist():
        name = member.filename
        # Reject absolute paths and drive-relative names outright.
        if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
            raise ValueError(f"Unsafe path in archive: {name!r}")
        target = (dest / name).resolve()
        if target != dest and dest not in target.parents:
            raise ValueError(f"Unsafe path in archive: {name!r}")
        # Skip symlinks (mode high bits 0xA000 == symlink).
        if (member.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError(f"Symlink not allowed in archive: {name!r}")
    zf.extractall(str(dest))


class SkillManager:
    """Manages creation, deletion, and updates of custom skills."""

    def __init__(self, registry: SkillRegistry) -> None:
        self._registry = registry
        self._skills_dir = registry._skills_dir  # type: ignore[attr-defined]

    # ── Create ────────────────────────────────────────────────

    def create_skill(
        self,
        name: str,
        description: str,
        body: str,
        version: str = "1.0.0",
        author: str = "user",
    ) -> dict:
        """Create a new custom skill as SKILL.md in the skills directory.

        Args:
            name: Skill name (alphanumeric + hyphens only).
            description: Short description.
            body: Markdown body content (instructions for the LLM).
            version: Semantic version.
            author: Author name.

        Returns:
            dict with success status and skill info.
        """
        # Validate name
        safe_name = self._sanitize_name(name)
        if not safe_name:
            return {"error": "Invalid skill name. Use only letters, numbers, and hyphens."}

        skill_dir = self._skills_dir / safe_name
        if skill_dir.exists():
            return {"error": f"Skill '{safe_name}' already exists"}

        skill_dir.mkdir(parents=True)

        skill_md = skill_dir / "SKILL.md"
        content = self._build_skill_md(
            name=safe_name,
            description=description,
            body=body,
            version=version,
            author=author,
        )
        skill_md.write_text(content, encoding="utf-8")

        # Refresh registry to pick up the new skill
        self._registry.refresh()

        logger.info("Created skill: %s", safe_name)
        return {
            "status": "created",
            "name": safe_name,
            "description": description,
            "path": str(skill_dir),
        }

    # ── Update ────────────────────────────────────────────────

    def update_skill(
        self,
        name: str,
        description: str | None = None,
        body: str | None = None,
        version: str | None = None,
    ) -> dict:
        """Update an existing skill's content."""
        safe_name = self._sanitize_name(name)
        skill_dir = self._skills_dir / safe_name
        skill_md = skill_dir / "SKILL.md"

        if not skill_md.exists():
            return {"error": f"Skill '{safe_name}' not found"}

        existing = skill_md.read_text(encoding="utf-8")
        frontmatter, old_body = self._parse_skill_md(existing)

        # Merge updates
        if description is not None:
            frontmatter["description"] = description
        if version is not None:
            frontmatter["version"] = version
        new_body = body if body is not None else old_body

        content = self._build_skill_md(
            name=frontmatter.get("name", safe_name),
            description=frontmatter.get("description", ""),
            body=new_body,
            version=frontmatter.get("version", "1.0.0"),
            author=frontmatter.get("author", "user"),
        )
        skill_md.write_text(content, encoding="utf-8")

        # Refresh registry
        self._registry.refresh()

        logger.info("Updated skill: %s", safe_name)
        return {
            "status": "updated",
            "name": safe_name,
        }

    # ── Delete ────────────────────────────────────────────────

    def delete_skill(self, name: str) -> dict:
        """Delete a custom skill directory."""
        safe_name = self._sanitize_name(name)
        skill_dir = self._skills_dir / safe_name

        if not skill_dir.exists():
            return {"error": f"Skill '{safe_name}' not found"}

        # Don't allow deleting builtin skills
        builtin_marker = skill_dir / ".builtin"
        if builtin_marker.exists():
            return {"error": f"Cannot delete built-in skill '{safe_name}'"}

        shutil.rmtree(str(skill_dir))

        # Refresh registry
        self._registry.refresh()

        logger.info("Deleted skill: %s", safe_name)
        return {"status": "deleted", "name": safe_name}

    # ── Get body ──────────────────────────────────────────────

    def get_skill_body(self, name: str) -> dict:
        """Get the full body content of a skill."""
        body = self._registry.get_skill_body(name)
        if body is None:
            return {"error": f"Skill '{name}' not found or has no body"}
        return {"name": name, "body": body}

    # ── List with details ────────────────────────────────────

    def list_skills_detailed(self) -> list[dict]:
        """List all skills with detailed info for management UI."""
        skills = self._registry.get_all()
        result = []
        for skill in skills:
            is_builtin = (Path(skill.folder_path) / ".builtin").exists() if skill.folder_path else False
            result.append({
                "name": skill.name,
                "description": skill.description,
                "version": skill.version,
                "author": skill.author,
                "is_active": skill.is_active,
                "is_builtin": is_builtin,
                "has_scripts": skill.has_scripts,
                "has_references": skill.has_references,
            })
        return result

    # ── Helpers ───────────────────────────────────────────────

    @staticmethod
    def _sanitize_name(name: str) -> str:
        """Convert a skill name to a safe directory name."""
        # Replace spaces and underscores with hyphens
        safe = re.sub(r'[\s_]+', '-', name.strip().lower())
        # Remove invalid characters
        safe = re.sub(r'[^a-z0-9\-]', '', safe)
        # Remove leading/trailing hyphens
        safe = safe.strip('-')
        return safe

    @staticmethod
    def _build_skill_md(
        name: str,
        description: str,
        body: str,
        version: str = "1.0.0",
        author: str = "user",
    ) -> str:
        """Build SKILL.md content from components."""
        return f"""---
name: {name}
description: {description}
license: MIT
compatibility: agent-os-win, agent-os-linux
version: {version}
author: {author}
---

{body}
"""

    @staticmethod
    def _parse_skill_md(content: str) -> tuple[dict, str]:
        """Parse SKILL.md into frontmatter dict and body string."""
        if not content.startswith("---"):
            return {}, content

        parts = content.split("---", 2)
        if len(parts) < 3:
            return {}, content

        frontmatter: dict[str, str] = {}
        for line in parts[1].strip().splitlines():
            if ":" in line:
                key, _, value = line.partition(":")
                frontmatter[key.strip()] = value.strip()

        body = parts[2].strip()
        return frontmatter, body

    # ── File upload import ───────────────────────────────────

    def import_file(self, filename: str, file_data: bytes) -> dict:
        """Import a skill from an uploaded file.

        Supports .md and .zip formats.

        Args:
            filename: Original filename (e.g. "my-skill.md" or "skills.zip").
            file_data: Raw file bytes.

        Returns:
            dict with import results.
        """
        ext = Path(filename).suffix.lower()

        if ext == ".md":
            return self._import_markdown(filename, file_data)
        elif ext == ".zip":
            return self._import_zip(filename, file_data)
        else:
            return {"error": f"Unsupported file type: {ext}. Use .md or .zip"}

    def _import_markdown(self, filename: str, file_data: bytes) -> dict:
        """Import a single .md file as a skill."""
        try:
            content = file_data.decode("utf-8")
        except UnicodeDecodeError:
            content = file_data.decode("gbk", errors="replace")

        # Parse frontmatter and body
        frontmatter, body = self._parse_skill_md(content)

        # Extract name from frontmatter or filename
        name = frontmatter.get("name", "")
        if not name:
            name = Path(filename).stem
        safe_name = self._sanitize_name(name)
        if not safe_name:
            return {"error": f"Invalid skill name derived from: {filename}"}

        description = frontmatter.get("description", "")
        version = frontmatter.get("version", "1.0.0")
        author = frontmatter.get("author", "upload")

        # If the .md already has valid frontmatter, use it as-is
        if content.startswith("---"):
            skill_dir = self._skills_dir / safe_name
            if skill_dir.exists():
                return {"error": f"Skill '{safe_name}' already exists"}

            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
            self._registry.refresh()

            logger.info("Imported skill from .md: %s", safe_name)
            return {
                "status": "imported",
                "format": "md",
                "skills": [{"name": safe_name, "description": description}],
                "count": 1,
            }
        else:
            # No frontmatter — build one
            result = self.create_skill(
                name=safe_name, description=description or f"Imported from {filename}",
                body=body or content, version=version, author=author,
            )
            if "error" in result:
                return result
            result["format"] = "md"
            result["count"] = 1
            return result

    def _import_zip(self, filename: str, file_data: bytes) -> dict:
        """Import skills from a .zip archive.

        The zip can contain:
        1. A single skill directory with SKILL.md inside.
        2. Multiple skill directories, each with their own SKILL.md.
        3. Loose .md files at the root (each becomes a skill).
        """
        tmpdir = tempfile.mkdtemp(prefix="agentos_skill_import_")
        try:
            # Write zip to temp file
            tmp_zip = Path(tmpdir) / "upload.zip"
            tmp_zip.write_bytes(file_data)

            # Extract
            extract_dir = Path(tmpdir) / "extracted"
            extract_dir.mkdir()
            with zipfile.ZipFile(str(tmp_zip), "r") as zf:
                _safe_extract_zip(zf, extract_dir)

            # Find all SKILL.md files and .md files
            skill_md_files = list(extract_dir.rglob("SKILL.md"))
            md_files = [f for f in extract_dir.rglob("*.md") if f.name != "SKILL.md"]
            imported_skills: list[dict] = []
            errors: list[str] = []

            # Case 1 & 2: Directories with SKILL.md
            for skill_md_path in skill_md_files:
                skill_dir_in_zip = skill_md_path.parent
                skill_name = self._sanitize_name(skill_dir_in_zip.name)

                # If it's at the root (no parent dir), use zip filename
                if not skill_name or skill_dir_in_zip == extract_dir:
                    skill_name = self._sanitize_name(Path(filename).stem)

                if not skill_name:
                    errors.append(f"Could not derive name for {skill_md_path}")
                    continue

                target_dir = self._skills_dir / skill_name
                if target_dir.exists():
                    errors.append(f"Skill '{skill_name}' already exists, skipped")
                    continue

                # Copy the entire skill directory
                shutil.copytree(str(skill_dir_in_zip), str(target_dir))

                # Read description from SKILL.md
                content = skill_md_path.read_text(encoding="utf-8", errors="replace")
                fm, _ = self._parse_skill_md(content)
                imported_skills.append({
                    "name": skill_name,
                    "description": fm.get("description", ""),
                })

            # Case 3: Loose .md files
            for md_path in md_files:
                content = md_path.read_text(encoding="utf-8", errors="replace")
                fm, body = self._parse_skill_md(content)
                skill_name = self._sanitize_name(fm.get("name", md_path.stem))

                if not skill_name:
                    continue

                target_dir = self._skills_dir / skill_name
                if target_dir.exists():
                    errors.append(f"Skill '{skill_name}' already exists, skipped")
                    continue

                target_dir.mkdir(parents=True)
                full_md = self._build_skill_md(
                    name=skill_name,
                    description=fm.get("description", ""),
                    body=body or content,
                    version=fm.get("version", "1.0.0"),
                    author=fm.get("author", "upload"),
                )
                (target_dir / "SKILL.md").write_text(full_md, encoding="utf-8")
                imported_skills.append({
                    "name": skill_name,
                    "description": fm.get("description", ""),
                })

            # Refresh registry
            if imported_skills:
                self._registry.refresh()

            logger.info("Imported %d skills from zip: %s", len(imported_skills), filename)

            return {
                "status": "imported" if imported_skills else "no_skills_found",
                "format": "zip",
                "skills": imported_skills,
                "count": len(imported_skills),
                "errors": errors,
            }

        except zipfile.BadZipFile:
            return {"error": "Invalid or corrupted ZIP file"}
        except Exception as e:
            logger.error("Failed to import zip: %s", e)
            return {"error": f"Import failed: {str(e)}"}
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
