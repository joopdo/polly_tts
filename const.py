"""Constants for Polly TTS."""

from __future__ import annotations
from typing import Final

DOMAIN: Final = "polly_tts"

CONF_REGION: Final = "region_name"
CONF_ACCESS_KEY_ID: Final = "aws_access_key_id"
CONF_SECRET_ACCESS_KEY: Final = "aws_secret_access_key"
CONF_ENGINE: Final = "engine"
CONF_VOICE: Final = "voice"
CONF_OUTPUT_FORMAT: Final = "output_format"
CONF_SAMPLE_RATE: Final = "sample_rate"
CONF_TEXT_TYPE: Final = "text_type"
# Streaming TTS (sentence-pipelined). Used by the assist pipeline when the
# conversation agent streams its reply; the batch path (async_get_tts_audio,
# used by tts.speak and the alarm) is unaffected.
CONF_STREAMING: Final = "streaming"
CONF_STREAM_SAMPLE_RATE: Final = "stream_sample_rate"
CONF_STREAM_BOOST_DB: Final = "stream_boost_db"

DEFAULT_REGION: Final = "eu-west-1"
DEFAULT_ENGINE: Final = "neural"
DEFAULT_VOICE: Final = "Joanna"
DEFAULT_OUTPUT_FORMAT: Final = "mp3"
DEFAULT_TEXT_TYPE: Final = "text"
DEFAULT_SAMPLE_RATE: Final = "24000"
DEFAULT_STREAMING: Final = True
DEFAULT_STREAM_BOOST_DB: Final = 8

# PCM is the only Polly format that concatenates cleanly across sentences
# (raw samples, no per-clip header). We wrap the stream in one WAV header.
# Polly PCM supports only 8 kHz / 16 kHz; 16 kHz is the speech sweet spot.
DEFAULT_STREAM_SAMPLE_RATE: Final = "16000"
STREAM_PCM_SAMPLE_RATES: Final[list[str]] = ["8000", "16000"]
# Max Polly SynthesizeSpeech calls in flight while pipelining sentences.
STREAM_MAX_INFLIGHT: Final = 2
# Skip sentence fragments shorter than this (punctuation-only, stray tokens).
STREAM_MIN_SENTENCE_CHARS: Final = 2
# Silence inserted between sentences for a natural pause (milliseconds).
STREAM_INTER_SENTENCE_SILENCE_MS: Final = 150
# One-shot requests (tts.speak, chime_tts, alarm: whole text in one chunk) skip
# the sentence path and use the batch path (single 24 kHz mp3 call). Window = how long after
# the first chunk the generator must end to count as one-shot.
ONE_SHOT_WINDOW_S: Final = 0.1
# Polly SynthesizeSpeech text limit is 3000 billed chars; stay under it.
ONE_SHOT_MAX_CHARS: Final = 2800

SUPPORTED_REGIONS: Final[list[str]] = [
    "us-east-1",
    "us-east-2",
    "us-west-1",
    "us-west-2",
    "ca-central-1",
    "eu-west-1",
    "eu-central-1",
    "eu-west-2",
    "eu-west-3",
    "ap-southeast-1",
    "ap-southeast-2",
    "ap-northeast-2",
    "ap-northeast-1",
    "ap-south-1",
    "sa-east-1",
]

SUPPORTED_ENGINES: Final[list[str]] = ["standard", "neural", "generative", "long-form"]
SUPPORTED_OUTPUT_FORMATS: Final[list[str]] = ["mp3", "ogg_vorbis", "pcm"]
SUPPORTED_TEXT_TYPES: Final[list[str]] = ["text", "ssml"]
SUPPORTED_SAMPLE_RATES: Final[list[str]] = ["8000", "16000", "22050", "24000"]

SUPPORTED_SAMPLE_RATES_MAP: Final[dict[str, list[str]]] = {
    "mp3": ["8000", "16000", "22050", "24000"],
    "ogg_vorbis": ["8000", "16000", "22050"],
    "pcm": ["8000", "16000"],
}

CONTENT_TYPE_EXTENSIONS: Final[dict[str, str]] = {
    "audio/mpeg": "mp3",
    "audio/ogg": "ogg",
    "audio/pcm": "pcm",
}
