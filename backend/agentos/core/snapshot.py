"""Snapshot management for screen state."""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from agentos.config import CONFIG

if TYPE_CHECKING:
    from agentos.automation.base import BaseAutomator

logger = logging.getLogger(__name__)


class SnapshotManager:
    """Manages screenshots and structured screen state."""

    def __init__(self, automator: BaseAutomator) -> None:
        self._auto = automator

    def take_screenshot(self, region: tuple[int, int, int, int] | None = None) -> bytes | None:
        """Capture screenshot. Returns PNG bytes or None on failure."""
        try:
            img_bytes = self._auto.screenshot(region)
            if img_bytes:
                # Save screenshot if configured
                if CONFIG.automation.save_screenshots:
                    Path(CONFIG.automation.screenshot_dir).mkdir(parents=True, exist_ok=True)
                    ts = __import__("time").time()
                    save_path = Path(CONFIG.automation.screenshot_dir) / f"snap_{ts:.6f}.png"
                    save_path.write_bytes(img_bytes)
                return img_bytes
        except Exception:
            logger.exception("Screenshot failed")
        return None

    def encode_screenshot(self, img_bytes: bytes | None) -> str | None:
        """Encode screenshot to base64 for WebSocket transmission."""
        if not img_bytes:
            return None
        return base64.b64encode(img_bytes).decode("ascii")
