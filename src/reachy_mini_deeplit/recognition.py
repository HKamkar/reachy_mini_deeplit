"""Voice prints from the recognition service, and the session's microphone audio to cut turns from.

The service (services/deeplit_recognition, on Azure Container Apps) turns one user turn's audio into a voice print
and keeps nothing. The handler groups the prints itself (speaker_tracker) to tell the voices in the room apart.
It works the same with the Azure and the Hugging Face backends.
"""

import io
import wave
import logging
from collections import deque

import httpx
import numpy as np
from numpy.typing import NDArray

from reachy_mini_deeplit.config import config, speakers_active


logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
# How long one voice print may take before the robot replies without knowing the voice.
IDENTIFY_TIMEOUT_S = 1.5
# The turn as the server cut it, plus a little before: voice detection starts a moment into the first word.
TURN_PREROLL_S = 0.15
# Prints are asked for from this much speech on; under a second they only join a voice already known well.
MIN_PRINT_SECONDS = 0.6


class RecognitionError(RuntimeError):
    """The service refused a request or could not be reached; the message is the service's own."""


def wav_bytes(samples: NDArray[np.int16], rate: int = SAMPLE_RATE) -> bytes:
    """Return 16-bit mono WAV bytes for the samples."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(np.asarray(samples, dtype="<i2").tobytes())
    return buffer.getvalue()


class MicRing:
    """The last few seconds of microphone audio sent to the session, addressable by sample position.

    Position 0 is the first sample the session received, so a turn can be cut out by where it started and ended.
    """

    def __init__(self, seconds: float = 30.0) -> None:
        """Keep up to ``seconds`` of audio."""
        self._capacity = int(seconds * SAMPLE_RATE)
        self._chunks: deque[NDArray[np.int16]] = deque()
        self._kept = 0
        self.total = 0  # samples received since the session started

    def reset(self) -> None:
        """Start the clock again for a new session."""
        self._chunks.clear()
        self._kept = 0
        self.total = 0

    def append(self, samples: NDArray[np.int16]) -> None:
        """Add one microphone frame."""
        if samples.size == 0:
            return
        self._chunks.append(samples.copy())
        self._kept += samples.size
        self.total += samples.size
        while self._kept - self._chunks[0].size >= self._capacity:
            self._kept -= self._chunks.popleft().size

    def cut(self, start: int, end: int) -> NDArray[np.int16]:
        """Return samples [start, end) of the session's audio, as much of it as is still kept."""
        first = self.total - self._kept
        start, end = max(start, first), min(end, self.total)
        if end <= start:
            return np.zeros(0, np.int16)
        kept = np.concatenate(list(self._chunks)) if len(self._chunks) > 1 else self._chunks[0]
        return kept[start - first : end - first]


class RecognitionClient:
    """Calls the voice-print service over HTTPS with its API key."""

    def __init__(self, url: str, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """Remember where the service is."""
        self._url = url.strip().rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key.strip()}"}
        self._transport = transport

    async def _post(
        self, path: str, body: bytes, timeout: float, params: dict[str, str] | None = None
    ) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                base_url=self._url, headers=self._headers, timeout=timeout, transport=self._transport
            ) as client:
                response = await client.post(path, content=body, headers={"Content-Type": "audio/wav"}, params=params)
        except httpx.HTTPError as exc:
            raise RecognitionError(f"the voice-print service could not be reached: {exc}") from exc
        if response.status_code == 401:
            raise RecognitionError("the voice-print service refused the API key")
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail") or response.text
            except ValueError:
                detail = response.text
            raise RecognitionError(str(detail))
        return response

    async def voiceprint(
        self, audio_wav: bytes, timeout: float = IDENTIFY_TIMEOUT_S
    ) -> tuple[NDArray[np.float32] | None, float]:
        """Return a turn's voice print (None with too little speech) and how many seconds of speech it held."""
        params = {"min_seconds": str(MIN_PRINT_SECONDS)}
        answer = (await self._post("/v1/voiceprint", audio_wav, timeout, params)).json()
        embedding = answer.get("embedding")
        print_ = None if embedding is None else np.asarray(embedding, dtype=np.float32)
        return print_, float(answer.get("speech_seconds") or 0.0)

    async def check(self) -> None:
        """Raise RecognitionError unless the service answers with this key (a second of silence: no print)."""
        await self._post("/v1/voiceprint", wav_bytes(np.zeros(SAMPLE_RATE, np.int16)), 10.0)


def services_client() -> RecognitionClient | None:
    """Return a client for Deeplit's services (one address and key for all), or None when they are not set up."""
    url, key = (config.SERVICES_URL or "").strip(), (config.SERVICES_API_KEY or "").strip()
    return RecognitionClient(url, key) if url and key else None


def client_from_config() -> RecognitionClient | None:
    """Return the client the conversation uses to tell voices apart, or None when that is off."""
    return services_client() if speakers_active() else None
