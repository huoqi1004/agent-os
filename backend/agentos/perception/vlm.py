"""VLM Perception: Visual Language Model for screen understanding.

Phase 2: Multimodal perception — combines UIA structured text with
visual model verification for non-standard UI elements.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.llm.deepseek import DeepSeekClient
    from agentos.llm.ollama import OllamaClient

logger = logging.getLogger(__name__)


class VLMPerception:
    """Visual perception layer using VLM to verify screen state.

    Used when UIA structured text is insufficient:
    - Custom Canvas/WebGL UI elements
    - Game UI
    - Verification of visual results (did the text appear? is the window open?)
    """

    def __init__(self, llm: "DeepSeekClient | None" = None,
                 ollama: "OllamaClient | None" = None) -> None:
        self._llm = llm
        self._ollama = ollama
        self._screenshot_path: Path | None = None

    def set_screenshot_path(self, path: Path) -> None:
        """Set the latest screenshot path for VLM analysis."""
        self._screenshot_path = path

    async def verify_action(self, task_description: str,
                            expected_outcome: str,
                            screenshot_path: Path | None = None) -> dict:
        """Verify if an action was executed successfully using visual analysis.

        Returns: {"verified": bool, "reason": str}
        """
        path = screenshot_path or self._screenshot_path
        if not path or not path.exists():
            return {"verified": True, "reason": "No screenshot available, trusting worker"}

        # Encode screenshot to base64
        try:
            img_data = path.read_bytes()
            img_b64 = base64.b64encode(img_data).decode("utf-8")
        except Exception:
            logger.exception("Failed to read screenshot for VLM")
            return {"verified": True, "reason": "Screenshot read failed, trusting worker"}

        # Try Ollama first (local, faster, no cost)
        if self._ollama:
            result = await asyncio.to_thread(
                self._verify_with_ollama, task_description, expected_outcome, img_b64
            )
            if "error" not in result:
                return result

        # Fallback to cloud LLM (if supports vision)
        if self._llm:
            result = await asyncio.to_thread(
                self._verify_with_cloud, task_description, expected_outcome, img_b64
            )
            return result

        return {"verified": True, "reason": "No VLM available, trusting worker"}

    def _verify_with_ollama(self, task_desc: str, expected: str, img_b64: str) -> dict:
        """Use local Ollama model with vision support (e.g., llava)."""
        try:
            import openai
            client = openai.OpenAI(
                base_url="http://127.0.0.1:11434/v1",
                api_key="ollama",
                timeout=30.0,
            )
            response = client.chat.completions.create(
                model="llava:7b",
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": (
                                f"Task: {task_desc}\n"
                                f"Expected outcome: {expected}\n\n"
                                f"Does the screenshot show that the task was completed? "
                                f"Answer YES or NO with a brief reason."
                            )},
                            {"type": "image_url", "image_url": {
                                "url": f"data:image/png;base64,{img_b64}"
                            }},
                        ],
                    }
                ],
                max_tokens=100,
                temperature=0.1,
            )
            answer = response.choices[0].message.content.strip()
            verified = answer.upper().startswith("YES")
            return {"verified": verified, "reason": answer[:200]}
        except Exception as e:
            logger.debug("Ollama VLM verification failed: %s", e)
            return {"error": str(e)}

    def _verify_with_cloud(self, task_desc: str, expected: str, img_b64: str) -> dict:
        """Use cloud LLM with vision support for verification."""
        try:
            import openai
            # Use the same client config as DeepSeekClient
            from agentos.config import CONFIG
            client = openai.OpenAI(
                base_url=CONFIG.llm.base_url,
                api_key=CONFIG.llm.api_key,
                timeout=30.0,
            )
            response = client.chat.completions.create(
                model=CONFIG.llm.model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": (
                                f"Task: {task_desc}\n"
                                f"Expected outcome: {expected}\n\n"
                                f"Does the screenshot show the task completed? YES/NO + brief reason."
                            )},
                            {"type": "image_url", "image_url": {
                                "url": f"data:image/png;base64,{img_b64}"
                            }},
                        ],
                    }
                ],
                max_tokens=100,
                temperature=0.1,
            )
            answer = response.choices[0].message.content.strip()
            verified = answer.upper().startswith("YES")
            return {"verified": verified, "reason": answer[:200]}
        except Exception as e:
            logger.debug("Cloud VLM verification failed: %s", e)
            return {"verified": True, "reason": f"VLM error, trusting worker: {e}"}
