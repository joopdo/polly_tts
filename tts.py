"""TTS platform for Polly TTS.

Two paths:

* **Batch** (``async_get_tts_audio``): single SynthesizeSpeech call for the
  whole message, mp3 24 kHz + ffmpeg peak-normalise. NB: HA routes EVERY
  entity request (tts.speak, chime_tts, the alarm) through
  ``async_stream_tts_audio``, so batch is only reached via the one-shot
  branch there (or with streaming disabled / invalid voice).

* **Streaming** (``async_stream_tts_audio``): sentence-pipelined. As the
  conversation agent streams its reply token-by-token, complete sentences are
  peeled off and synthesised (PCM) with bounded concurrency, and the audio is
  emitted as one continuous WAV stream. This gives low time-to-first-audio and
  — importantly — makes HA's assist pipeline report ``stream_response: true``,
  which is what lets a mid-turn spoken filler ("Even opzoeken") be heard.

  Polly has no incremental/generative streaming synthesis API (SynthesizeSpeech
  returns a clip only once it is fully rendered), so the latency win comes from
  pipelining at the sentence level, not from streaming a single call. PCM is
  used because raw samples concatenate cleanly under a single WAV header;
  mp3/ogg carry per-clip headers that don't.
"""

from __future__ import annotations

import asyncio
from functools import partial
import contextlib
import logging
import re
import struct
import time
from typing import Any, AsyncGenerator, Final

from homeassistant.components.tts import (
    TextToSpeechEntity,
    TTSAudioRequest,
    TTSAudioResponse,
    TtsAudioType,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_ENGINE,
    CONF_OUTPUT_FORMAT,
    CONF_SAMPLE_RATE,
    CONF_STREAM_BOOST_DB,
    CONF_STREAM_SAMPLE_RATE,
    CONF_STREAMING,
    CONF_TEXT_TYPE,
    CONF_VOICE,
    CONTENT_TYPE_EXTENSIONS,
    DEFAULT_ENGINE,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_STREAM_BOOST_DB,
    DEFAULT_STREAM_SAMPLE_RATE,
    DEFAULT_STREAMING,
    DEFAULT_TEXT_TYPE,
    DOMAIN,
    STREAM_INTER_SENTENCE_SILENCE_MS,
    STREAM_MAX_INFLIGHT,
    STREAM_MIN_SENTENCE_CHARS,
    ONE_SHOT_MAX_CHARS,
    ONE_SHOT_WINDOW_S,
)

_LOGGER: Final = logging.getLogger(__name__)

# Sentence segmentation: text up to and including a run of terminators.
_SENTENCE_RE: Final = re.compile(r"[^.!?…\n]*[.!?…\n]+", re.S)
# Any letter or digit in ANY script. The old class [0-9A-Za-zÀ-ÿ] was Latin-only, so
# Korean (Hangul) text scored as "no speakable content": every Seoyeon sentence was
# dropped by _pop_sentences, the stream produced zero audio bytes and HA's wav->mp3
# ffmpeg step then failed with "Invalid data found when processing input". That silently
# killed every Korean chime_tts announcement (phone-call alert, gas/window warnings)
# from at least 2026-09-27 on. [^\W_] with re.UNICODE = letter/digit, no punctuation,
# so Hangul/CJK/Cyrillic all count now.
_SPEAKABLE_RE: Final = re.compile(r"[^\W_]", re.UNICODE)


def _has_speakable(text: str) -> bool:
    """True if the text has at least one letter/digit in any script."""
    return bool(_SPEAKABLE_RE.search(text or ""))


def _pop_sentences(buffer: str, min_chars: int) -> tuple[list[str], str]:
    """Peel complete sentences off the front of a growing token buffer.

    Returns ``(sentences, remainder)``. Only sentences that contain speakable
    content and meet ``min_chars`` are returned; shorter/empty fragments are
    dropped so we don't fire Polly on stray punctuation.
    """
    sentences: list[str] = []
    last_end = 0
    for match in _SENTENCE_RE.finditer(buffer):
        chunk = match.group().strip()
        last_end = match.end()
        if len(chunk) >= min_chars and _has_speakable(chunk):
            sentences.append(chunk)
    return sentences, buffer[last_end:]


def _wav_header(sample_rate: int, bits: int = 16, channels: int = 1) -> bytes:
    """Build a 44-byte WAV header for a stream of unknown length.

    RIFF and data chunk sizes are set to 0xFFFFFFFF (the streaming convention)
    since the total isn't known up front; players read until the stream ends.
    """
    byte_rate = sample_rate * channels * bits // 8
    block_align = channels * bits // 8
    return (
        b"RIFF"
        + struct.pack("<I", 0xFFFFFFFF)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, channels, sample_rate, byte_rate, block_align, bits)
        + b"data"
        + struct.pack("<I", 0xFFFFFFFF)
    )


def _pcm_silence(sample_rate: int, ms: int, bits: int = 16, channels: int = 1) -> bytes:
    """Return `ms` milliseconds of PCM silence (zero samples)."""
    return bytes((sample_rate * channels * bits // 8) * ms // 1000)


def _gain_pcm(pcm: bytes, db: float) -> bytes:
    """Apply gain to signed 16-bit little-endian PCM with a soft peak limiter.

    Uses tanh soft-clipping so the boost can't hard-clip loud phonemes (the
    batch path uses ffmpeg's alimiter for the same reason). Degrades to the
    original bytes if numpy is unavailable.
    """
    if not pcm or db == 0:
        return pcm
    try:
        import numpy as np  # noqa: PLC0415
    except ImportError:
        _LOGGER.debug("numpy unavailable — streaming volume boost skipped")
        return pcm
    if len(pcm) % 2:
        pcm = pcm[:-1]
    factor = 10 ** (db / 20)
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    limited = np.tanh(samples * factor / 32768.0) * 32767.0
    return limited.astype("<i2").tobytes()


async def _once(data: bytes) -> AsyncGenerator[bytes, None]:
    """Yield a finished clip as a one-chunk stream."""
    yield data


async def _replay(
    head: list[str], nxt: asyncio.Future | None, it: Any
) -> AsyncGenerator[str, None]:
    """Re-emit chunks already read during one-shot detection, then the pending
    read (if any), then the rest of the original message generator."""
    try:
        for chunk in head:
            yield chunk
        if nxt is None:
            return
        try:
            yield await nxt
        except StopAsyncIteration:
            return
        async for chunk in it:
            yield chunk
    finally:
        if nxt is not None and not nxt.done():
            nxt.cancel()
            await asyncio.gather(nxt, return_exceptions=True)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Polly TTS from a config entry."""
    data = hass.data[DOMAIN][config_entry.entry_id]

    async_add_entities(
        [
            PollyTTSEntity(
                config_entry=config_entry,
                client=data["client"],
                supported_languages=data["supported_languages"],
                all_voices=data["all_voices"],
                all_engines=data["all_engines"],
            )
        ]
    )


class PollyTTSEntity(TextToSpeechEntity):
    """Polly TTS Entity."""

    _attr_has_entity_name = True

    def __init__(
        self,
        config_entry: ConfigEntry,
        client,
        supported_languages: list[str],
        all_voices: dict[str, dict],
        all_engines: dict[str, set[str]],
    ) -> None:
        """Initialize Polly TTS Entity."""
        self._config_entry = config_entry
        self._client = client
        self._supported_languages = supported_languages
        self._all_voices = all_voices
        self._all_engines = all_engines

        self._default_voice: str = config_entry.data.get(CONF_VOICE, "Joanna")
        self._default_engine: str = config_entry.data.get(CONF_ENGINE, DEFAULT_ENGINE)
        self._output_format: str = config_entry.data.get(
            CONF_OUTPUT_FORMAT, DEFAULT_OUTPUT_FORMAT
        )
        self._sample_rate: str = config_entry.data.get(
            CONF_SAMPLE_RATE, DEFAULT_SAMPLE_RATE
        )
        self._text_type: str = config_entry.data.get(CONF_TEXT_TYPE, DEFAULT_TEXT_TYPE)

        self._attr_unique_id = f"{config_entry.entry_id}"
        self._attr_name = f"Polly {self._default_voice}"

    @property
    def default_language(self) -> str:
        """Return the default language."""
        voice_data = self._all_voices.get(self._default_voice, {})
        return voice_data.get("LanguageCode", "en-US")

    @property
    def supported_languages(self) -> list[str]:
        """Return list of supported languages."""
        return self._supported_languages

    @property
    def supported_options(self) -> list[str]:
        """Return list of supported options."""
        return [CONF_VOICE, CONF_ENGINE]

    @property
    def default_options(self) -> dict[str, Any]:
        """Return dict with default options."""
        return {
            CONF_VOICE: self._default_voice,
            CONF_ENGINE: self._default_engine,
        }

    # ------------------------------------------------------------------
    # Option helpers
    # ------------------------------------------------------------------
    def _opt(self, key: str, default: Any) -> Any:
        return self._config_entry.options.get(key, default)

    def _resolve_voice_engine(self, options: dict[str, Any]) -> tuple[str, str] | None:
        """Resolve and validate (voice, engine); None if voice is unusable."""
        voice_id = options.get(CONF_VOICE, self._default_voice)
        engine = options.get(CONF_ENGINE, self._opt(CONF_ENGINE, self._default_engine))

        if not self._all_voices.get(voice_id):
            _LOGGER.error("Unknown voice: %s", voice_id)
            return None
        if voice_id not in self._all_engines.get(engine, set()):
            available = [e for e, vs in self._all_engines.items() if voice_id in vs]
            if not available:
                _LOGGER.error("Voice %s supports no known engine", voice_id)
                return None
            _LOGGER.warning(
                "Voice %s does not support engine %s; using %s",
                voice_id, engine, available[0],
            )
            engine = available[0]
        return voice_id, engine

    # ------------------------------------------------------------------
    # Batch path (unchanged) — tts.speak service calls and the alarm
    # ------------------------------------------------------------------
    async def async_get_tts_audio(
        self,
        message: str,
        language: str,
        options: dict[str, Any],
    ) -> TtsAudioType:
        """Generate TTS audio from Amazon Polly."""
        if self._config_entry.options:
            self._output_format = self._opt(CONF_OUTPUT_FORMAT, self._output_format)
            self._sample_rate = self._opt(CONF_SAMPLE_RATE, self._sample_rate)

        resolved = self._resolve_voice_engine(options)
        if resolved is None:
            return (None, None)
        voice_id, engine = resolved

        _LOGGER.debug(
            "Requesting TTS (batch): '%s' (voice=%s, engine=%s)",
            message[:50] if len(message) > 50 else message,
            voice_id,
            engine,
        )

        try:
            response = await self.hass.async_add_executor_job(
                partial(
                    self._client.synthesize_speech,
                    Engine=engine,
                    OutputFormat=self._output_format,
                    SampleRate=self._sample_rate,
                    Text=message,
                    TextType=self._text_type,
                    VoiceId=voice_id,
                )
            )

            audio_stream = response.get("AudioStream")
            if not audio_stream:
                _LOGGER.error("No audio stream in Polly response")
                return (None, None)

            audio_data = await self.hass.async_add_executor_job(audio_stream.read)

            # 2026-10-08: peak-normalise instead of the fixed +8 dB boost +
            # alimiter. That boost existed for the soft espcontrol P4 panel
            # (2026-09-13); speech no longer needs the panel, and the limiter
            # was squashing every batch clip (alarm included). Now: gain up to
            # -1 dBFS peak, no limiter, one re-encode at 160k.
            audio_data = await self._boost_volume(audio_data)

            content_type = response.get("ContentType")
            extension = CONTENT_TYPE_EXTENSIONS.get(content_type, self._output_format)

            return (extension, audio_data)

        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Error synthesizing speech with Polly: %s", err)
            return (None, None)

    async def _boost_volume(
        self, audio_data: bytes, target_peak_db: float = -1.0, max_gain_db: float = 8.0
    ) -> bytes:
        """Peak-normalise to target_peak_db (gain capped, never attenuates)."""
        import os  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as in_file:
            in_file.write(audio_data)
            in_path = in_file.name

        out_path = in_path.replace(".mp3", "_boosted.mp3")

        try:
            probe = await asyncio.create_subprocess_exec(
                "ffmpeg", "-hide_banner", "-nostats",
                "-i", in_path, "-af", "volumedetect", "-f", "null", "-",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            _, err = await probe.communicate()
            m = re.search(r"max_volume:\s*(-?[\d.]+) dB", err.decode(errors="ignore"))
            if not m:
                _LOGGER.warning("volumedetect failed, returning original audio")
                return audio_data
            gain = min(max(target_peak_db - float(m.group(1)), 0.0), max_gain_db)
            if gain < 0.5:
                return audio_data

            process = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y",
                "-i", in_path,
                "-filter:a", f"volume={gain:.2f}dB",
                "-c:a", "libmp3lame", "-b:a", "160k",
                out_path,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await process.wait()

            if os.path.exists(out_path):
                with open(out_path, "rb") as f:
                    return f.read()
            _LOGGER.warning("Volume boost failed, returning original audio")
            return audio_data
        finally:
            if os.path.exists(in_path):
                os.unlink(in_path)
            if os.path.exists(out_path):
                os.unlink(out_path)

    # ------------------------------------------------------------------
    # Streaming path — sentence-pipelined, used by the assist pipeline
    # ------------------------------------------------------------------
    async def async_stream_tts_audio(
        self, request: TTSAudioRequest
    ) -> TTSAudioResponse:
        """Stream WAV audio while the conversation agent is still replying.

        Overriding this is also what makes HA report the entity as
        streaming-capable (async_supports_streaming_input compares this method
        against the base class), flipping the pipeline to stream_response=true.
        """
        if not self._opt(CONF_STREAMING, DEFAULT_STREAMING):
            # Streaming disabled: fall back to the base implementation, which
            # collects the whole message and calls async_get_tts_audio (batch).
            return await super().async_stream_tts_audio(request)

        resolved = self._resolve_voice_engine(request.options)
        if resolved is None:
            return await super().async_stream_tts_audio(request)
        voice_id, engine = resolved

        try:
            sample_rate = int(self._opt(CONF_STREAM_SAMPLE_RATE, DEFAULT_STREAM_SAMPLE_RATE))
        except (TypeError, ValueError):
            sample_rate = int(DEFAULT_STREAM_SAMPLE_RATE)
        boost_db = float(self._opt(CONF_STREAM_BOOST_DB, DEFAULT_STREAM_BOOST_DB))

        # One-shot detection (2026-10-08). tts.speak / chime_tts / the alarm
        # arrive as a generator that yields the whole text once and ends; HA
        # wraps plain strings like that. Those used to get the sentence path
        # (16 kHz PCM, 150 ms gaps, per-sentence intonation, +8 dB tanh). If the
        # generator ends within ONE_SHOT_WINDOW_S of its first chunk, use the
        # batch path instead and return its mp3 as-is (no extra transcode).
        # Real LLM streams are replayed (chunks already read + the pending
        # read) into the unchanged sentence pipeline.
        it = request.message_gen.__aiter__()
        head: list[str] = []
        nxt: asyncio.Future | None = None
        handed_off = False
        t0 = time.monotonic()
        try:
            try:
                head.append(await it.__anext__())
            except StopAsyncIteration:
                pass
            else:
                nxt = asyncio.ensure_future(it.__anext__())
                await asyncio.wait({nxt}, timeout=ONE_SHOT_WINDOW_S)
            ended = nxt is None or (
                nxt.done()
                and not nxt.cancelled()
                and isinstance(nxt.exception(), StopAsyncIteration)
            )
            text = "".join(head).strip()
            _LOGGER.debug(
                "TTS route: %s after %.0f ms (%d chars, voice=%s, engine=%s)",
                "one-shot" if ended else "stream",
                (time.monotonic() - t0) * 1000, len(text), voice_id, engine,
            )
            if ended and text and _has_speakable(text) and len(text) <= ONE_SHOT_MAX_CHARS:
                extension, audio = await self.async_get_tts_audio(
                    text, request.language, request.options
                )
                if audio:
                    return TTSAudioResponse(extension=extension, data_gen=_once(audio))
                _LOGGER.warning("One-shot Polly synth failed, using sentence path")

            replay = _replay(head, None if ended else nxt, it)
            handed_off = True
            return TTSAudioResponse(
                extension="wav",
                data_gen=self._stream_generator(
                    replay, voice_id, engine, sample_rate, boost_db
                ),
            )
        finally:
            # Cancellation-safe: if we never handed the pending read to the
            # replay generator (cancelled mid-wait/mid-synth, or one-shot
            # done), don't leave the __anext__ task or the input gen behind.
            if not handed_off and nxt is not None:
                if not nxt.done():
                    nxt.cancel()
                await asyncio.gather(nxt, return_exceptions=True)
                with contextlib.suppress(Exception):
                    await it.aclose()

    async def _stream_generator(
        self,
        message_gen: AsyncGenerator[str, None],
        voice_id: str,
        engine: str,
        sample_rate: int,
        boost_db: float,
    ) -> AsyncGenerator[bytes, None]:
        """Peel sentences off the token stream, synthesise them pipelined, and
        yield one continuous WAV stream (header once, then PCM per sentence)."""
        sem = asyncio.Semaphore(STREAM_MAX_INFLIGHT)
        queue: asyncio.Queue[asyncio.Task | None] = asyncio.Queue()
        silence = _pcm_silence(sample_rate, STREAM_INTER_SENTENCE_SILENCE_MS)

        async def producer() -> None:
            try:
                buffer = ""
                async for token in message_gen:
                    if not token:
                        continue
                    buffer += token
                    sentences, buffer = _pop_sentences(buffer, STREAM_MIN_SENTENCE_CHARS)
                    for sentence in sentences:
                        queue.put_nowait(
                            asyncio.create_task(
                                self._synth_sentence(sentence, voice_id, engine, sample_rate, boost_db, sem)
                            )
                        )
                tail = buffer.strip()
                if tail and _has_speakable(tail):
                    queue.put_nowait(
                        asyncio.create_task(
                            self._synth_sentence(tail, voice_id, engine, sample_rate, boost_db, sem)
                        )
                    )
            finally:
                queue.put_nowait(None)

        producer_task = asyncio.create_task(producer())
        pending: list[asyncio.Task] = []
        first = True
        try:
            while True:
                task = await queue.get()
                if task is None:
                    break
                pending.append(task)
                try:
                    pcm = await task
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # pylint: disable=broad-except
                    # One sentence failing (Polly 4xx, network blip) shouldn't
                    # truncate the rest of the reply.
                    _LOGGER.warning("Skipping sentence, Polly synth failed: %s", err)
                    continue
                if not pcm:
                    continue
                if first:
                    yield _wav_header(sample_rate)
                    first = False
                else:
                    yield silence
                yield pcm
        finally:
            if not producer_task.done():
                producer_task.cancel()
            for task in pending:
                if not task.done():
                    task.cancel()
            await asyncio.gather(producer_task, *pending, return_exceptions=True)

    async def _synth_sentence(
        self,
        text: str,
        voice_id: str,
        engine: str,
        sample_rate: int,
        boost_db: float,
        sem: asyncio.Semaphore,
    ) -> bytes:
        """Synthesise one sentence to PCM (bounded concurrency), volume-boosted."""
        async with sem:
            response = await self.hass.async_add_executor_job(
                partial(
                    self._client.synthesize_speech,
                    Engine=engine,
                    OutputFormat="pcm",
                    SampleRate=str(sample_rate),
                    Text=text,
                    TextType="text",
                    VoiceId=voice_id,
                )
            )
            audio_stream = response.get("AudioStream")
            if not audio_stream:
                return b""
            pcm = await self.hass.async_add_executor_job(audio_stream.read)
        return _gain_pcm(pcm, boost_db)
