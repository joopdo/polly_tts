# Polly TTS - Amazon Polly Text-to-Speech for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

A Home Assistant custom integration for Amazon Polly TTS that supports the modern `tts.speak` service.

## Features

- ✅ Modern `tts.speak` service support (not just legacy `tts.xxx_say`)
- ✅ Config flow setup via UI (no YAML needed)
- ✅ All Amazon Polly voices supported
- ✅ Neural, Standard, Generative, and Long-form engines
- ✅ Multiple output formats (MP3, OGG, PCM)
- ✅ Configurable sample rates

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click on "Integrations"
3. Click the three dots in the top right corner
4. Select "Custom repositories"
5. Add `https://github.com/joopdo/polly_tts` with category "Integration"
6. Click "Install"
7. Restart Home Assistant

### Manual Installation

1. Download the `polly_tts` folder from this repository
2. Copy it to `config/custom_components/polly_tts`
3. Restart Home Assistant

## Configuration

1. Go to **Settings** → **Devices & Services**
2. Click **+ Add Integration**
3. Search for "Polly TTS"
4. Enter your AWS credentials:
   - AWS Access Key ID
   - AWS Secret Access Key
   - AWS Region (e.g., `eu-west-1`)
5. Select your preferred voice and settings

## AWS Setup

1. Create an AWS account at [aws.amazon.com](https://aws.amazon.com)
2. Go to IAM and create a new user with programmatic access
3. Attach the `AmazonPollyReadOnlyAccess` policy
4. Save the Access Key ID and Secret Access Key

## Usage

### Basic usage with tts.speak

```yaml
action: tts.speak
target:
  entity_id: tts.polly_lotte
data:
  media_player_entity_id: media_player.living_room_speaker
  message: "Hello, this is a test!"

## Credits

    Original Amazon Polly integration by @jschlyter
    Modern TTS Entity implementation by @joopdo
    Largely vibe-coded with Claude Opus 4 🤖


````
<img width="402" height="446" alt="Schermafdruk van 2026-02-21 21-59-54" src="https://github.com/user-attachments/assets/12d1334f-cfc0-4059-afb7-f8777322323f" />
<img width="321" height="864" alt="Schermafdruk van 2026-02-21 22-00-28" src="https://github.com/user-attachments/assets/0d1011ec-07ea-46f8-8525-85e42938dc9e" />
