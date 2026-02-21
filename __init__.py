"""Polly TTS integration."""
from __future__ import annotations

import logging
from collections import defaultdict
from functools import partial
from typing import Final

import boto3
import botocore

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ACCESS_KEY_ID,
    CONF_REGION,
    CONF_SECRET_ACCESS_KEY,
    DOMAIN,
)

_LOGGER: Final = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.TTS]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Polly TTS from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    # Build AWS config
    aws_config = {
        "region_name": entry.data[CONF_REGION],
        "aws_access_key_id": entry.data[CONF_ACCESS_KEY_ID],
        "aws_secret_access_key": entry.data[CONF_SECRET_ACCESS_KEY],
        "config": botocore.config.Config(
            connect_timeout=10,
            read_timeout=5,
            max_pool_connections=1,
        ),
    }

    # Create client in executor
    try:
        polly_client = await hass.async_add_executor_job(
            partial(boto3.client, "polly", **aws_config)
        )
    except Exception as err:
        _LOGGER.error("Failed to create Polly client: %s", err)
        return False

    # Fetch all voices
    try:
        all_voices_req = await hass.async_add_executor_job(
            polly_client.describe_voices
        )
    except Exception as err:
        _LOGGER.error("Failed to fetch Polly voices: %s", err)
        return False

    supported_languages: list[str] = []
    all_voices: dict[str, dict] = {}
    all_engines: dict[str, set[str]] = defaultdict(set)

    for voice in all_voices_req.get("Voices", []):
        voice_id = voice.get("Id")
        if voice_id is None:
            continue
        all_voices[voice_id] = voice
        language_code = voice.get("LanguageCode")
        if language_code and language_code not in supported_languages:
            supported_languages.append(language_code)
        for engine in voice.get("SupportedEngines", []):
            all_engines[engine].add(voice_id)

    hass.data[DOMAIN][entry.entry_id] = {
        "client": polly_client,
        "supported_languages": supported_languages,
        "all_voices": all_voices,
        "all_engines": dict(all_engines),
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry."""
    await async_unload_entry(hass, entry)
    await async_setup_entry(hass, entry)
