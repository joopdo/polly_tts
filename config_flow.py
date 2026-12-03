"""Config flow for Polly TTS."""

from __future__ import annotations

import logging
from typing import Any

import boto3
import botocore.exceptions
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_ACCESS_KEY_ID,
    CONF_ENGINE,
    CONF_OUTPUT_FORMAT,
    CONF_REGION,
    CONF_SAMPLE_RATE,
    CONF_SECRET_ACCESS_KEY,
    CONF_STREAM_BOOST_DB,
    CONF_STREAM_SAMPLE_RATE,
    CONF_STREAMING,
    CONF_TEXT_TYPE,
    CONF_VOICE,
    DEFAULT_ENGINE,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_REGION,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_STREAM_BOOST_DB,
    DEFAULT_STREAM_SAMPLE_RATE,
    DEFAULT_STREAMING,
    DEFAULT_TEXT_TYPE,
    DEFAULT_VOICE,
    DOMAIN,
    STREAM_PCM_SAMPLE_RATES,
    SUPPORTED_ENGINES,
    SUPPORTED_OUTPUT_FORMATS,
    SUPPORTED_REGIONS,
    SUPPORTED_SAMPLE_RATES,
    SUPPORTED_TEXT_TYPES,
)

_LOGGER = logging.getLogger(__name__)


class PollyTTSConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Polly TTS."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._voices: list[str] = []
        self._data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step - AWS credentials."""
        errors = {}

        if user_input is not None:
            # Test credentials and fetch voices
            try:
                voices = await self.hass.async_add_executor_job(
                    self._fetch_voices, user_input
                )
                if voices:
                    self._voices = voices
                    self._data = user_input
                    return await self.async_step_voice()
                else:
                    errors["base"] = "no_voices"
            except botocore.exceptions.ClientError as err:
                _LOGGER.error("AWS error: %s", err)
                errors["base"] = "invalid_auth"
            except Exception as err:
                _LOGGER.exception("Unexpected error: %s", err)
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ACCESS_KEY_ID): str,
                    vol.Required(CONF_SECRET_ACCESS_KEY): str,
                    vol.Required(CONF_REGION, default=DEFAULT_REGION): vol.In(
                        SUPPORTED_REGIONS
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_voice(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle voice selection step."""
        if user_input is not None:
            self._data.update(user_input)
            
            # Set unique ID based on voice
            await self.async_set_unique_id(
                f"polly_tts_{self._data[CONF_VOICE].lower()}"
            )
            self._abort_if_unique_id_configured()

            return self.async_create_entry(
                title=f"Polly {self._data[CONF_VOICE]}",
                data=self._data,
            )

        return self.async_show_form(
            step_id="voice",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_VOICE, default=DEFAULT_VOICE): vol.In(
                        self._voices
                    ),
                    vol.Required(CONF_ENGINE, default=DEFAULT_ENGINE): vol.In(
                        SUPPORTED_ENGINES
                    ),
                    vol.Required(
                        CONF_OUTPUT_FORMAT, default=DEFAULT_OUTPUT_FORMAT
                    ): vol.In(SUPPORTED_OUTPUT_FORMATS),
                    vol.Required(
                        CONF_SAMPLE_RATE, default=DEFAULT_SAMPLE_RATE
                    ): vol.In(SUPPORTED_SAMPLE_RATES),
                    vol.Required(CONF_TEXT_TYPE, default=DEFAULT_TEXT_TYPE): vol.In(
                        SUPPORTED_TEXT_TYPES
                    ),
                }
            ),
        )

    def _fetch_voices(self, user_input: dict[str, Any]) -> list[str]:
        """Fetch available voices from AWS Polly."""
        client = boto3.client(
            "polly",
            region_name=user_input[CONF_REGION],
            aws_access_key_id=user_input[CONF_ACCESS_KEY_ID],
            aws_secret_access_key=user_input[CONF_SECRET_ACCESS_KEY],
        )
        response = client.describe_voices()
        voices = [v["Id"] for v in response.get("Voices", [])]
        return sorted(voices)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Get the options flow."""
        return PollyTTSOptionsFlow()


class PollyTTSOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow.

    HA injects ``self.config_entry`` as a read-only property; assigning it (as
    older code did) raises AttributeError in current HA, so we don't.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ENGINE,
                        default=self.config_entry.data.get(
                            CONF_ENGINE, DEFAULT_ENGINE
                        ),
                    ): vol.In(SUPPORTED_ENGINES),
                    vol.Required(
                        CONF_OUTPUT_FORMAT,
                        default=self.config_entry.data.get(
                            CONF_OUTPUT_FORMAT, DEFAULT_OUTPUT_FORMAT
                        ),
                    ): vol.In(SUPPORTED_OUTPUT_FORMATS),
                    vol.Required(
                        CONF_SAMPLE_RATE,
                        default=self.config_entry.data.get(
                            CONF_SAMPLE_RATE, DEFAULT_SAMPLE_RATE
                        ),
                    ): vol.In(SUPPORTED_SAMPLE_RATES),
                    # --- Streaming (assist pipeline) ---
                    vol.Required(
                        CONF_STREAMING,
                        default=self.config_entry.options.get(
                            CONF_STREAMING, DEFAULT_STREAMING
                        ),
                    ): bool,
                    vol.Required(
                        CONF_STREAM_SAMPLE_RATE,
                        default=self.config_entry.options.get(
                            CONF_STREAM_SAMPLE_RATE, DEFAULT_STREAM_SAMPLE_RATE
                        ),
                    ): vol.In(STREAM_PCM_SAMPLE_RATES),
                    vol.Required(
                        CONF_STREAM_BOOST_DB,
                        default=self.config_entry.options.get(
                            CONF_STREAM_BOOST_DB, DEFAULT_STREAM_BOOST_DB
                        ),
                    ): vol.All(vol.Coerce(float), vol.Range(min=0, max=20)),
                }
            ),
        )
