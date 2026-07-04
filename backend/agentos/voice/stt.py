"""STT Engine: faster-whisper for local speech recognition."""

from __future__ import annotations

import logging
import tempfile
import wave
from pathlib import Path

logger = logging.getLogger(__name__)


class STTEngine:
    """Local Speech-to-Text using faster-whisper."""

    def __init__(self, model_size: str = "base") -> None:
        self._model_size = model_size
        self._model = None

    def _ensure_model(self):
        """Lazy-load the whisper model."""
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
                logger.info("Loading Whisper model: %s", self._model_size)
                self._model = WhisperModel(self._model_size, device="cpu", compute_type="int8")
                logger.info("Whisper model loaded.")
            except ImportError:
                logger.error("faster-whisper not installed. Run: pip install faster-whisper")
                return None
            except Exception:
                logger.exception("Failed to load Whisper model")
                return None
        return self._model

    async def transcribe(self, audio_bytes: bytes, sample_rate: int = 16000) -> str:
        """Transcribe audio bytes to text.
        
        Args:
            audio_bytes: Raw audio data (PCM 16-bit mono).
            sample_rate: Audio sample rate.
            
        Returns:
            Transcribed text string.
        """
        model = self._ensure_model()
        if not model:
            return ""

        try:
            # Save to temp WAV file
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = Path(tmp.name)

            with wave.open(str(tmp_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)  # 16-bit
                wf.setframerate(sample_rate)
                wf.writeframes(audio_bytes)

            # Transcribe
            segments, _ = model.transcribe(str(tmp_path), language="zh")
            text = " ".join(segment.text.strip() for segment in segments)

            # Cleanup
            tmp_path.unlink(missing_ok=True)

            logger.info("STT result: %s", text[:100])
            return text.strip()
        except Exception:
            logger.exception("STT transcription failed")
            return ""

    def is_ready(self) -> bool:
        """Check if the model is loaded."""
        return self._model is not None
