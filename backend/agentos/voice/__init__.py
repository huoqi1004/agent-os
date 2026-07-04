"""Voice package: STT (faster-whisper) + TTS (edge-tts)."""

from __future__ import annotations

import logging
from agentos.voice.stt import STTEngine
from agentos.voice.tts import TTSEngine

__all__ = ["STTEngine", "TTSEngine"]
