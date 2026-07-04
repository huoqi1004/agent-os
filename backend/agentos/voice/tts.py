"""TTS Engine: edge-tts for online text-to-speech."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


class TTSEngine:
    """Text-to-Speech using Microsoft edge-tts (online)."""

    def __init__(self, voice: str = "zh-CN-XiaoxiaoNeural",
                 rate: float = 1.0, volume: float = 1.0) -> None:
        self._voice = voice
        self._rate = rate
        self._volume = volume
        self._silent = False

    def set_silent(self, silent: bool) -> None:
        self._silent = silent

    async def speak(self, text: str) -> None:
        """Convert text to speech and play it."""
        if self._silent or not text:
            return

        try:
            import edge_tts

            # Generate speech
            communicate = edge_tts.Communicate(
                text, self._voice,
                rate=f"+{int((self._rate - 1) * 100)}%",
                volume=f"+{int((self._volume - 1) * 100)}%",
            )

            # Save to temp file
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp_path = Path(tmp.name)

            await communicate.save(str(tmp_path))

            # Play audio
            await self._play_audio(tmp_path)

            # Cleanup
            tmp_path.unlink(missing_ok=True)

        except ImportError:
            logger.error("edge-tts not installed. Run: pip install edge-tts")
        except Exception:
            logger.exception("TTS playback failed")

    async def _play_audio(self, file_path: Path) -> None:
        """Play audio file cross-platform (non-blocking)."""
        try:
            # Try playsound first (run in thread to avoid blocking)
            import playsound
            await asyncio.to_thread(playsound.playsound, str(file_path))
        except ImportError:
            pass
        except Exception:
            # Fallback: use system command
            import subprocess, sys
            try:
                if sys.platform == "win32":
                    await asyncio.to_thread(
                        subprocess.run,
                        ["powershell", "-c",
                         f"(New-Object Media.SoundPlayer '{file_path}').PlaySync()"],
                        **{"check": False, "timeout": 10}
                    )
                else:
                    await asyncio.to_thread(
                        subprocess.run,
                        ["mpg123", str(file_path)],
                        **{"check": False, "timeout": 10}
                    )
            except Exception:
                logger.warning("No audio playback method available")
