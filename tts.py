"""TTS platform for Polly TTS."""

from __future__ import annotations

from functools import partial
import logging
from typing import Any, Final

from homeassistant.components.tts import (
    TextToSpeechEntity,
    TtsAudioType,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_ENGINE,
    CONF_OUTPUT_FORMAT,
    CONF_SAMPLE_RATE,
    CONF_TEXT_TYPE,
    CONF_VOICE,
    CONTENT_TYPE_EXTENSIONS,
    DEFAULT_ENGINE,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_TEXT_TYPE,
    DOMAIN,
)

_LOGGER: Final = logging.getLogger(__name__)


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

    async def async_get_tts_audio(
        self,
        message: str,
        language: str,
        options: dict[str, Any],
    ) -> TtsAudioType:
        """Generate TTS audio from Amazon Polly."""
        voice_id = options.get(CONF_VOICE, self._default_voice)
        engine = options.get(CONF_ENGINE, self._default_engine)

        # Check for options updates
        if self._config_entry.options:
            engine = self._config_entry.options.get(CONF_ENGINE, engine)
            self._output_format = self._config_entry.options.get(
                CONF_OUTPUT_FORMAT, self._output_format
            )
            self._sample_rate = self._config_entry.options.get(
                CONF_SAMPLE_RATE, self._sample_rate
            )

        # Validate voice exists
        voice_data = self._all_voices.get(voice_id)
        if not voice_data:
            _LOGGER.error("Unknown voice: %s", voice_id)
            return (None, None)

        # Validate voice supports the requested language
        voice_language = voice_data.get("LanguageCode")
        if language and voice_language and language != voice_language:
            _LOGGER.debug(
                "Voice %s uses language %s, but %s was requested",
                voice_id,
                voice_language,
                language,
            )

        # Validate voice supports the requested engine
        if voice_id not in self._all_engines.get(engine, set()):
            available_engines = [
                e for e, voices in self._all_engines.items() if voice_id in voices
            ]
            _LOGGER.error(
                "Voice %s does not support engine %s. Available: %s",
                voice_id,
                engine,
                available_engines,
            )
            # Fall back to first available engine
            if available_engines:
                engine = available_engines[0]
                _LOGGER.info("Falling back to engine: %s", engine)
            else:
                return (None, None)

        _LOGGER.debug(
            "Requesting TTS: '%s' (voice=%s, engine=%s, format=%s)",
            message[:50] if len(message) > 50 else message,
            voice_id,
            engine,
            self._output_format,
        )

        try:
            # Run synthesize_speech in executor (blocking boto3 call)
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

            content_type = response.get("ContentType")
            audio_stream = response.get("AudioStream")

            if not audio_stream:
                _LOGGER.error("No audio stream in Polly response")
                return (None, None)

            # Read audio data in executor (blocking I/O)
            audio_data = await self.hass.async_add_executor_job(audio_stream.read)

            # Get file extension from content type
            extension = CONTENT_TYPE_EXTENSIONS.get(content_type, self._output_format)

            _LOGGER.debug(
                "Received TTS audio: %d bytes, type=%s",
                len(audio_data),
                content_type,
            )

            return (extension, audio_data)

        except Exception as err:
            _LOGGER.error("Error synthesizing speech with Polly: %s", err)
            return (None, None)
