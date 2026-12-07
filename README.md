---
title: Reachy Mini Deeplit
emoji: 🎤
colorFrom: red
colorTo: blue
sdk: static
pinned: false
short_description: Deeplit's conversation app for Reachy Mini
suggested_storage: large
tags:
 - reachy_mini
 - reachy_mini_python_app
---

# Reachy Mini Deeplit

Deeplit's conversational app for the Reachy Mini robot, combining realtime voice, vision, personality-aware tools, and choreographed motion. It is built on Pollen Robotics' [Reachy Mini conversation app](https://github.com/pollen-robotics/reachy_mini_conversation_app) (from its 1.3.0) and adds an [Azure OpenAI realtime](#azure-openai-realtime) backend with 30 languages, Farsi among them, and memory of its own for each personality, with household facts they all share. It installs on the robot as its own app, next to Pollen's.

Versions follow `major.minor.patch`; what changed in each is in [CHANGELOG.md](CHANGELOG.md), and `scripts/release.py` publishes a new one.

![Reachy Mini Dance](docs/assets/reachy_mini_dance.gif)

## Table of contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Installation](#installation)
- [Configuration](#configuration)
- [Running the app](#running-the-app)
- [LLM tools](#llm-tools-exposed-to-the-assistant)
- [Creating and adding tools](#creating-and-adding-tools)
- [Advanced features](#advanced-features)
- [Contributing](#contributing)
- [License](#license)

## Overview

- Low-latency audio conversation through the Hugging Face realtime backend, using the built-in server or a local endpoint.
- Vision is handled by the realtime backend when the `camera` tool is used.
- Layered motion system queues primary moves (dances, emotions, goto poses, breathing) while blending speech-reactive wobble.
- Async tools integrate motion, camera capture, and MCP Tool Spaces. The optional web UI (`--ui`) manages conversations, personalities, tools, and settings, and its Talk view can show the live transcript. The backend's per-turn latencies appear there when **Settings → Developer options → Show response latencies** is on; the choice is saved across launches.

## Architecture

The app connects the user, AI services, and robot hardware:

<p align="center">
  <img src="docs/assets/conversation_app_arch.svg" alt="Architecture Diagram" width="600"/>
</p>

## Installation

> [!IMPORTANT]
> Install [Reachy Mini's SDK](https://github.com/pollen-robotics/reachy_mini/) before using this app.<br>
> Windows support is currently experimental and has not been extensively tested. Use with caution.

<details open>
<summary>Using uv (recommended)</summary>

Set up with [uv](https://docs.astral.sh/uv/):

```bash
# macOS (Homebrew)
uv venv --python /opt/homebrew/bin/python3.12 .venv

# Linux / Windows (Python in PATH)
uv venv --python python3.12 .venv

source .venv/bin/activate
uv sync
```

Include dev dependencies:
```bash
uv sync --group dev
```

</details>

> [!NOTE]
> Run `uv sync --frozen` to install the exact dependency set from `uv.lock` without re-resolving versions.

<details>
<summary>Using pip</summary>

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

Install dev dependencies:
```bash
pip install -e .[dev]                   # Development tools
```

</details>

## Configuration

The default setup uses the Hugging Face backend and does not require an API key.

Copy `.env.example` to `.env` when you want to point Hugging Face at your own local endpoint.

| Variable | Description |
|----------|-------------|
| `REALTIME_TRANSCRIPTION_LANGUAGE` | Conversation language for every personality. Defaults to `auto` for automatic language detection; set to a backend-supported code such as `en` for English or `zh` for Chinese to fix the language. A fixed language forces speech recognition and synthesis, and the model is told to greet and answer in it. |
| `LOCAL_BARGE_IN_ENABLED` | Local audio interruption. Defaults to `true`; requires `LOCAL_VAD_ENABLED=true`. |
| `GESTURES_ENABLED` | Speech-driven gestures. Defaults to `true`. The robot plays a matching recorded emotion as it starts an expressive sentence and reacts to what the user says, with no tool call; neutral sentences get none. A 118 MB multilingual gesture model (MiniLM fine-tuned to pick a move) is downloaded to the Hugging Face cache on first use and runs on CPU with ONNX Runtime; once loaded it uses about 200 MB of RAM. The **Movement** switch in the settings UI overrides it and applies without a restart. |
| `GESTURES_LEVEL` | How readily the robot gestures: `when_necessary`, `when_sure` (default), `when_unsure` or `every_sentence`. Each level sets how sure the gesture model must be before a gesture plays. `every_sentence` also fills the robot's plain sentences with a calm nod or thinking look, unless it already reacted to what the user said, and lets a reaction and a confident reply gesture play one after the other. The **Expressiveness** control under **Movement** in the settings UI overrides it. |
| `LOCAL_VAD_ENABLED` | Local Silero speech detection for faster physical listening reactions. Defaults to `true`; set to `false` to use server VAD alone for movement. |
| `HF_REALTIME_CONNECTION_MODE` | Backend selector: `deployed` uses the built-in Hugging Face server; `local` uses `HF_REALTIME_WS_URL`; `azure` uses your Azure OpenAI realtime deployment (see [Azure OpenAI realtime](#azure-openai-realtime)); `deeplit` uses Deeplit's own speech server (see [Deeplit voice](#deeplit-voice)). Defaults to `deployed`. |
| `HF_REALTIME_WS_URL` | Direct websocket endpoint for your own Hugging Face backend. Accepts either a base URL like `ws://127.0.0.1:8765/v1` or the full websocket URL `ws://127.0.0.1:8765/v1/realtime`. Used when `HF_REALTIME_CONNECTION_MODE=local`. |
| `HF_TOKEN` | Optional token for Hugging Face access. Local endpoints receive only this explicitly configured token. |
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI resource endpoint, such as `https://<resource>.openai.azure.com`. Used when `HF_REALTIME_CONNECTION_MODE=azure`. |
| `AZURE_OPENAI_API_KEY` | Key 1 or Key 2 of that resource. Used when `HF_REALTIME_CONNECTION_MODE=azure`. |
| `AZURE_OPENAI_REALTIME_DEPLOYMENT` | Name of the realtime model deployment, such as `gpt-realtime-2.1-mini`. Used when `HF_REALTIME_CONNECTION_MODE=azure`. |
| `REACHY_MINI_APP_TIMEOUT_MINUTES` | Minutes of inactivity before Reachy goes to sleep and the app stops. Defaults to `1440` (one day); set to `0` to disable. |
| `REACHY_MINI_INSTANCE_PATH` | Directory for this instance's data: long-term memory, user personalities and settings. Defaults to `deeplit` beside the daemon's own config (`~/.config/reachy_mini` on Linux), readable by the app's user only. Data written by an older version inside the installed package is copied over once. |
| `REACHY_MINI_MEMORY_ENABLED` | Long-term memory: facts and saved conversations (see [Memory](#memory)). When `false`, both stay on disk but none is given to a session, nothing new is saved, and the `remember` / `forget` tools decline. Defaults to `true`. |
| `REACHY_MINI_CAMERA_ENABLED` | Camera tool. `--no-camera` forces it off regardless. Defaults to `true`. |

These variables are the starting value. What you change through the settings UI
(or from the mobile app) is written to `settings.json` in the instance directory
and wins over them, so a toggle always does what it says. The Azure OpenAI, Deeplit services and Speakers settings
are written beside it, to `deeplit_robotics.json`, readable by its owner only.

Pick the conversation language with the flag button next to the personality on the Talk view. **Save for** chooses between the active personality only and all personalities; saving for all also clears the languages saved for single personalities. A personality's own language wins over the shared one and applies from the startup greeting on, so switching personality switches the language with it. Saving reconnects the conversation, and Reachy greets you again in the new language.

`LOCAL_VAD_ENABLED` defaults to `true`. Change **Local speech detection** in the gear-wheel **Settings → Speech behavior** view. Saved choices take precedence over environment defaults and persist across launches; saving reconnects the conversation to apply the change. Local Silero VAD and server VAD both control physical listening: either detector freezes the antennas and suppresses idle movement. Movement resumes smoothly once both report silence. Local detection holds through 400 ms of silence and clears after 500 ms without microphone frames. Model history clears after each completed speech segment and after 500 ms of consecutive low-confidence idle audio (512 ms at the 32 ms inference cadence). These resets preserve pending microphone samples and context during speech and within-segment pauses. It uses the SDK's 16 kHz microphone audio; conversation turns continue to use server VAD. If local detection fails, the app logs a warning and uses server VAD alone.

Local barge-in defaults to enabled. Change **Local barge-in** in **Settings → Speech behavior**, or set `LOCAL_BARGE_IN_ENABLED=false` to disable it when no saved preference exists. It requires local speech detection; disabling that switch also disables local interruption while preserving the saved barge-in preference. While audio is buffered or being submitted for playback (plus a 100 ms trailing margin), a Silero speech candidate lowers upcoming playback to 25% amplitude. Playback only stops once server VAD confirms the user turn, so loud background speech ducks the robot without dropping its answer; late audio from the interrupted response is discarded. A rejected candidate restores normal volume after 64 ms of silence. Server interruptions remain enabled, and microphone audio continues streaming to the backend. Playback is fed to the SDK in paced 20 ms chunks; already-submitted audio and SDK/transport latency delay audible volume changes. This is experimental: speaker echo, motor noise, audible latency and CPU overhead still need robot testing. With `--debug`, open `/static/vad-monitor.html` on the app settings server for a read-only live monitor with completed user and robot transcripts. The transcript view keeps the last 100 turns received while the page is open and clears on refresh. The `/rpc` WebSocket emits `conversation.vad` diagnostics with a Unix timestamp, the latest Silero speech probability, local/server/combined listening states, barge-in candidate and playback gain. Probability updates are limited to 10 Hz; state changes are reported immediately. Diagnostics reuse existing inference and do not change the inactivity timer.

On the first startup with local VAD enabled, the app downloads the [Silero VAD v6.2.1 model and MIT license](https://github.com/snakers4/silero-vad/tree/v6.2.1) directly from the pinned upstream commit and verifies their SHA-256 checksums. They are stored in the Hugging Face assets cache (`HF_HOME/assets`, or `HF_ASSETS_CACHE` when set), like the cached emotion recordings. Later starts reuse the files without a network request. The model runs on CPU with ONNX Runtime. If the download or model load fails, the app logs a warning and continues with server VAD alone.

### Hugging Face Connection Modes

Use the built-in Hugging Face server through the app-managed Space proxy. This is the default for a new install; set it explicitly only when you want to switch back from a saved local endpoint:

```env
HF_REALTIME_CONNECTION_MODE=deployed
```

Deployed session allocation falls back to cached `hf auth login` credentials and reports the daemon-provided hardware ID when available. Cached credentials and the hardware ID are not sent to local endpoints.

Run your own realtime voice backend using [speech-to-speech](https://github.com/huggingface/speech-to-speech) on the same machine as the conversation app:

```env
HF_REALTIME_CONNECTION_MODE=local
HF_REALTIME_WS_URL=ws://127.0.0.1:8765/v1/realtime
```

Run your own Hugging Face backend on your laptop and connect to it from Reachy Mini Wireless over the same Wi-Fi network:

```env
HF_REALTIME_CONNECTION_MODE=local
HF_REALTIME_WS_URL=ws://<your-laptop-lan-ip>:8765/v1/realtime
```

For that LAN setup, make sure the backend listens on an address reachable from the robot, not only on `127.0.0.1`.

If the backend stays bound to loopback on your laptop, you can forward it into the robot over SSH instead:

```bash
ssh -N -R 8765:127.0.0.1:8765 <robot-user>@<robot-host>
```

Then set this on the robot:

```env
HF_REALTIME_CONNECTION_MODE=local
HF_REALTIME_WS_URL=ws://127.0.0.1:8765/v1/realtime
```

In the web UI's Settings view, the Connection section lets you choose the built-in server, a local `host:port` target, Azure OpenAI or Deeplit voice. The UI writes `HF_REALTIME_CONNECTION_MODE` for you, and the local path writes `HF_REALTIME_WS_URL` with a default of `localhost:8765`.

### Azure OpenAI realtime

The `azure` mode replaces the Hugging Face backend with a speech-to-speech model on your own Azure OpenAI resource, such as `gpt-realtime-2.1` or `gpt-realtime-2.1-mini`. One model listens, thinks and answers in audio, with no text step in between. Personalities, tools, memory, gestures and motion work as with the Hugging Face backend.

- **Set it up in the UI.** In **Settings → Connection**, choose **Azure OpenAI** and enter the endpoint, the deployment name and a key (Key 1 or Key 2 under the resource's **Keys and Endpoint** in the Azure portal). This is the way on a robot where the app was installed from the desktop app. The key is stored in the instance directory's `deeplit_robotics.json`, readable by its owner only, and the UI never shows it again; leave the field empty to keep it.
- **Or in the `.env`:**

  ```env
  HF_REALTIME_CONNECTION_MODE=azure
  AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com
  AZURE_OPENAI_API_KEY=<key>
  AZURE_OPENAI_REALTIME_DEPLOYMENT=gpt-realtime-2.1-mini
  ```

  Values saved in the UI win over the `.env`.
- **Personalities.** The personality prompts are Pollen's, unchanged. gpt-realtime reads them too literally: its replies ran 2–4 times longer than Pollen's model gives, and it used every habit of a character in every reply (the butler apologised each time, Queen Antennette asked for "Your Majesty" each time). On Azure the app therefore puts a short frame before the character: stay in character, about one sentence, habits now and then, a reminder at most once. In an English test of five personalities this brought replies to 17–20 words, against 6–19 from Pollen's model and 20–42 without the frame; the characters held in Farsi too. The Hugging Face mode gets the prompt exactly as before.
- **Voices.** Azure realtime speaks only OpenAI's voices: `alloy`, `ash`, `ballad`, `cedar` (default), `coral`, `echo`, `marin`, `sage`, `shimmer`, `verse`. A personality that names a Hugging Face voice such as `Aiden` falls back to `cedar` in this mode.
- **Audio.** Azure takes and sends 24 kHz PCM; the app converts to and from the robot's 16 kHz with [soxr](https://github.com/dofuuz/python-soxr).
- **Languages.** The language picker offers 30 languages in this mode, among them Persian (فارسی), Dutch, Arabic, Turkish, Hindi and Urdu; transcripts in right-to-left languages read right to left. OpenAI publishes no fixed list, so any other ISO 639-1 code can be set with `REALTIME_TRANSCRIPTION_LANGUAGE` in the `.env`. With `auto`, the model follows the language you speak.
- **What you said, as text.** The realtime model itself writes it down: after each of your turns the app asks it, in a side request on the same session that runs alongside the spoken reply, for your words in the language and script you spoke. No separate transcription model is used. The request repeats, as a written message after your audio, that it must transcribe and not answer: without that the model sometimes answered quiet speech instead. In Farsi tests it got the words right in 8 of 9 turns from normal to very quiet speech, half-spaces included (the ninth came back empty), where `whisper-1` and `gpt-realtime-whisper` garbled words. The text feeds the Talk view (about a second after you finish, no live partial text), the saved conversation and the robot's reactions; it costs about 100 output tokens a turn.
- **Interrupting.** Azure writes a whole reply in about a second, long before the robot has finished saying it. When you talk over the robot, the app stops the playback and cuts the model's copy of the reply down to what was played (`conversation.item.truncate`), so the model knows where you stopped it instead of carrying on from words you never heard.
- **Long talks.** Azure ends every realtime session after 60 minutes. The app then opens a new one by itself, with the personality's last turns and without a new greeting, so the robot keeps listening. A session that ran for a minute or more starts the retry count afresh, so WiFi drops spread over a day never make the app give up.
- **Cost.** Azure bills each conversation per token; the Hugging Face server is free.

### Deeplit voice

The `deeplit` mode talks to Deeplit's own speech server: a [speech-to-speech](https://github.com/huggingface/speech-to-speech) pipeline with streamed transcription, a chat model (DeepSeek) and Azure AI Speech's multilingual voices (the reply follows the language you spoke). It answers about 2 seconds after you stop talking and costs far less per hour than a realtime model. Personalities, tools, memory, gestures and motion work as in the other modes.

- **Set it up in the UI.** In **Settings → Connection**, choose **Deeplit voice**. It uses the Deeplit services address and API key (see [Telling voices apart](#telling-voices-apart)); the server has no login of its own and is reached only through that address (`/v1/realtime`).
- **Or in the `.env`:** `HF_REALTIME_CONNECTION_MODE=deeplit` with `DEEPLIT_SERVICES_URL` and `DEEPLIT_SERVICES_API_KEY`.
- **Languages.** The same ten as the Hugging Face mode: English, French, Spanish, German, Italian, Portuguese, Russian, Chinese, Japanese and Korean. With `auto` the server finds the language you speak; a chosen language reaches the instructions. Farsi is offered only in the Azure mode.
- **Restarts.** When the server is redeployed, the app keeps trying to reconnect for about two minutes.
- **Moves without words.** The chat model sometimes makes a move (head turn, dance, emotion, look around) without a word. The app then asks it for a short reply once the move has started, at most once a turn; this works in every mode, though only this one needs it so far.
- **Known gaps.** Questions about what the camera sees are not yet tested in this mode.

### Telling voices apart

Works with both backends. So does memory: the facts the robot remembers, and each personality's saved conversation,
replayed into every new session (checked live on Pollen's Hugging Face server: a new session knew the cat's name from
the replayed turns alone). One difference: the summary of older turns is written by Azure's realtime model, so on the
Hugging Face servers the last turns are replayed and older ones wait to be summarised the next time Azure is used.

With 2 or 3 people in the room, the robot can tell their voices apart ("Speaker 1", "Speaker 2"), so it knows who
said what. It does not know who anyone is: there are no names and no enrolment.

- **How.** After each turn the app sends that turn's sound (16 kHz WAV, cut from the microphone by when the
  server's speech events arrived) to a small voice-print service, `services/deeplit_recognition` in the workspace,
  which runs on Azure Container Apps. It answers with a voice print (3D-Speaker CAM++). The app compares it with
  the voices heard so far: close to one of them (cosine 0.50 or more, leading the next by 0.05), it is that
  speaker; far from all of them (under 0.45), it is the next new speaker, up to 4; in between, nobody is sure and
  no number is shown. A turn with 0.6-1 s of speech may only join a voice already heard, when clearly close (0.45 or
  more) and clearly ahead of the others (by 0.15), and never starts a new one; under 0.6 s it gets no number.
  Speech is measured against the turn's own background, so a quiet or distant voice still counts (a fixed loudness
  gate counted no speech at -55 dBFS).
- **Why a line has no number.** The Talk view says it in place of the speaker: too little speech, too short to be
  sure, not sure who, 4 voices heard already, or the service unavailable or too slow. The Speakers page lists the
  last 20 turns with their result, closeness, lead and length of speech (numbers only), to set the thresholds for a
  room.
- **What the model hears.** A short system note after the user's words: "Speaker 2 is speaking." (with "a voice
  not heard before" the first time). The prompt tells it to keep people apart and never call anyone by a number.
- **Azure** waits for the voice before it replies: the session turns off the server's own replies
  (`create_response: false`), and the app adds the note right after the user's item and starts the reply itself,
  about 0.25 s later than before (measured). Only the newest turn gets a reply. If the service does not answer
  within 1.5 s, the reply goes ahead without a number.
- **Hugging Face** replies at once; the note follows the reply and counts for the next turns. Pollen's server
  took the notes in a live test; if a server refuses one, the app stops sending them for that session.
- **Talk view**: each of your lines shows its speaker above it. The saved conversation does not keep the
  numbers: they only hold for the voices heard in this run of the app.
- **Privacy.** The service keeps nothing and logs no audio. The app keeps the voice prints in memory only and
  forgets them when it restarts, on **Start over**, or after 30 minutes without speech.
- **Settings**: **Settings → Deeplit services** holds one address and one API key for all of Deeplit's own cloud
  services (saved in `deeplit_robotics.json`, readable by the owner only; `DEEPLIT_SERVICES_URL` and
  `DEEPLIT_SERVICES_API_KEY` in the `.env` as starting values). Each
  service is a path under that address (`/v1/voiceprint`), so a new service needs no new setting. The **Speakers**
  page (header button) has the on/off switch, **Start over** and the recent turns. Changes restart the conversation.
- **Tested** live from a computer with synthetic voices on gpt-realtime-2.1 and on Pollen's Hugging Face server:
  one voice, a second voice, the first again were Speaker 1, a new Speaker 2 and Speaker 1 on both. With 3
  synthetic voices about 1 turn in 8 went to the wrong number, so real voices in your room are the real test.

## Running the app

Activate your virtual environment, then launch:

```bash
reachy-mini-deeplit
```

> [!TIP]
> Make sure the Reachy Mini daemon is running before launching the app. If you see a `TimeoutError`, it means the daemon isn't started. See [Reachy Mini's SDK](https://github.com/pollen-robotics/reachy_mini/) for setup instructions.

The app runs in console mode. Add `--ui` to serve the web interface at http://127.0.0.1:7860/.

### CLI options

| Option | Default | Description |
|--------|---------|-------------|
| `--no-camera` | `False` | Run without camera capture. |
| `--ui` | `False` | Serve the web UI at http://127.0.0.1:7860/, in addition to console mode. |
| `--robot-name` | `None` | Optional. Connect to a specific robot by name when running multiple daemons on the same subnet. See [Multiple robots on the same subnet](#advanced-features). |
| `--debug` | `False` | Enable verbose logging for troubleshooting. |

### Examples

```bash
# Audio-only conversation (no camera)
reachy-mini-deeplit --no-camera

# Launch with the minimal web UI for personality/mic/settings control
reachy-mini-deeplit --ui
```

## LLM tools exposed to the assistant

The default profile exposes these tools. Use Tools → Tool access to customize any profile.
Every bundled profile enables `head_tracking` by default; users can still disable it per personality.

| Tool | Action | Dependencies |
|------|--------|--------------|
| `dance` | Queue a dance from `reachy_mini_dances_library`. | Core install only. |
| `stop_dance` | Clear queued dances. | Core install only. |
| `play_emotion` | Play a recorded emotion clip via Hugging Face datasets. | Core install only. Uses the default open emotions dataset: [`pollen-robotics/reachy-mini-emotions-library`](https://huggingface.co/datasets/pollen-robotics/reachy-mini-emotions-library). |
| `stop_emotion` | Clear queued emotions. | Core install only. |
| `camera` | Capture the latest camera frame and analyze it with the selected realtime backend. | Core install only. Requires the camera (disable with `--no-camera`). |
| `idle_do_nothing` | Explicitly remain idle during an idle turn. Not intended for normal conversation turns. | Core install only. |
| `move_head` | Queue a head pose change (left/right/up/down/front). | Core install only. |
| `head_tracking` | Follow the user's face with the head, or stop following. | Core install only. Requires a daemon with the `vision` extra and a camera. |
| `go_to_sleep` | Run Reachy's sleep movement and stop the current app after an explicit user request. | Core install only. |
| `sweep_look` | Sweep Reachy's head left, right, and back to center. | Shared tool, enabled by default in the default profile. |
| `remember` | Save one short, stable fact for future sessions: in the active personality's own list, or with `household` in the list every personality knows. | Core install only. Stored in the app instance data directory (see [Memory](#memory)). |
| `forget` | Remove a saved memory fact by matching a short query, in the personality's own list first, then the household's. | Core install only. |
| `volume_control` | Read or change Reachy's speaker or microphone volume. | Core install only. Uses the daemon REST API. |
| `robot_status` | Read one status topic: `name`, `software` (version, update available), `wifi` (IP address, network), `account` (Hugging Face sign-in), `imu` (which way the head is tilted, motion, temperature), `apps` (installed apps). | Core install only. Uses the daemon REST API. The update check and the Wi-Fi network details are wireless-version only; the IP address is reported on any robot. |
| `get_time` | Report the current date and time for a timezone or the user's local time, or the difference between two timezones. | Core install only. Explicit timezone queries work offline. An empty timezone honors an explicit process timezone (`TZ`); otherwise, it estimates the local timezone once per session through [ipwho.is](https://ipwho.is). Lookup failure returns host time with a warning and retries after one minute. |
| `pollen_robotics_reachy_mini_search_tool__search_web` | Search the web and return a short list of results. | Preinstalled MCP Space: `pollen-robotics/reachy-mini-search-tool`. |
| `pollen_robotics_reachy_mini_weather_tool__get_weather` | Report today's weather for a place: current conditions, high and low temperature, and rain chance. | Preinstalled MCP Space: `pollen-robotics/reachy-mini-weather-tool`. |
| `pollen_robotics_reachy_mini_knowledge_tool__get_info` | Read the official overview, capabilities, versions, and prices for a Pollen Robotics product or the company. | Preinstalled MCP Space: `pollen-robotics/reachy-mini-knowledge-tool`. |
| `pollen_robotics_reachy_mini_knowledge_tool__search_docs` | Search the official Reachy Mini FAQ and troubleshooting documentation. | Preinstalled MCP Space: `pollen-robotics/reachy-mini-knowledge-tool`. |

> [!NOTE]
> Facts and conversations are kept per personality; see [Memory](#memory).

### Memory

Each personality, built-in, made in the app or started by an accessory, remembers on its own.
Everything is stored in the app's instance directory (`~/.config/reachy_mini/deeplit` on the robot),
readable only by the app's user, and kept across restarts and updates. Nothing is uploaded.

- **Facts.** `memory.v1.json` is the default personality's list, `memory/personalities/<name>/memory.v1.json`
  every other one's, and `memory/household/memory.v1.json` the household's, known by every personality.
  Each list holds up to 60 facts; a session gets the household's and its own, newest first, up to
  about 6,000 characters.
- **Conversations** (Azure OpenAI only). Each finished turn is saved to
  `conversations/<name>.jsonl`, capped at 600 characters. When a personality's session opens it gets
  its last 30 turns (up to 4,000 characters) and a summary of older ones,
  `conversations/<name>.summary.json`, which the Azure deployment updates during the conversation in
  batches of up to 6,000 characters. A session's opening greeting is not saved.
- **The Memory page** (header button **Memory**) shows each personality's and the household's facts:
  move a fact between a personality and the household, remove it, clear a list, or forget a
  personality's conversation. Deleting a personality deletes its memory too.
- **The conversation panel** (header button with the speech bubble) has a **Clear** button: after a confirmation the
  active personality forgets the conversation for real (saved turns and summary deleted, the live session started
  over) and every open panel is cleared; remembered facts stay. Switching personality starts the panel over with
  that personality's own conversation.
- **The phone app** calls `memory.list`, `memory.forget` and `memory.clear` without a list: they act on
  what the active personality knows, its own facts and the household's.

## Creating and adding tools

Tools can run locally as Python code or remotely in an MCP-compatible Hugging Face Space. Keep robot, camera, and local-data operations in local tools. A Space is a better fit for shareable, stateless services such as search and external API lookups.

### Local tools

Create one Python module per tool, with the file name matching the tool's unique `name`. See [`idle_do_nothing.py`](src/reachy_mini_deeplit/tools/idle_do_nothing.py) for a minimal implementation.

Each tool subclasses `Tool` and defines `name`, a model-facing `description`, an object-shaped JSON Schema in `parameters_schema`, and an async `__call__` method. Use `ToolDependencies` for runtime services, and set `needs_response = False` for actions that should not trigger a spoken follow-up. Catch expected operational failures, log them with the module logger, and return `{"error": "..."}` so the conversation can continue.

Restart the app after adding the module. Use Tools → Tool access to enable it for a personality, or add its name to that profile's `default_tools` in `profile.md`. See [External profiles and tools](#external-profiles-and-tools) for external directories and autoload behavior.

### Hugging Face Space tools

To publish a remote tool, create a Gradio Space, expose its API as MCP with `mcp_server=True`, and give each function clear type hints and docstrings. Verify that `https://<space-subdomain>.hf.space/gradio_api/mcp/schema` lists the expected tools before installing the Space.

Use the maintained [weather](https://huggingface.co/spaces/pollen-robotics/reachy-mini-weather-tool) and [search](https://huggingface.co/spaces/pollen-robotics/reachy-mini-search-tool) Spaces as examples. See Gradio's [MCP server guide](https://www.gradio.app/guides/building-mcp-server-with-gradio) for additional publishing guidance and [Installing Hugging Face Space tools](#installing-hugging-face-space-tools) for this app's installation steps.

## Advanced features

Built-in motion content is published as open Hugging Face datasets:

- Emotions: [`pollen-robotics/reachy-mini-emotions-library`](https://huggingface.co/datasets/pollen-robotics/reachy-mini-emotions-library)
- Dances: [`pollen-robotics/reachy-mini-dances-library`](https://huggingface.co/datasets/pollen-robotics/reachy-mini-dances-library)

<details>
<summary>Custom profiles</summary>

Create custom profiles with dedicated instructions and per-profile tool access.

Select and save a startup profile in the UI. The choice is stored in `startup_settings.json`. Before one is saved, `REACHY_MINI_CUSTOM_PROFILE=<name>` can select `profiles/<name>/`; otherwise the app uses `default`.

Every profile directory contains one strict schema-version-1 `profile.md`. TOML metadata is enclosed by `+++`; the remaining Markdown body is the realtime assistant prompt:

```markdown
+++
schema_version = 1
voice = "Aiden"
greeting = "Greet me warmly in one sentence, in character, and vary the wording each time."
hidden = false
default_tools = [
  "dance",
  "camera",
  "sweep_look",
]
+++

## Identity

You are a concise, friendly robot guide.
```

`schema_version`, `default_tools`, and a non-empty Markdown body are required. `voice`, `greeting`, and `hidden` are optional. Set `hidden = true` to omit a profile from the UI. An empty `default_tools` list is valid and inherits nothing.

`default_tools` is the authored baseline. Tools → Tool access stores overrides in instance-local `profile_toolsets.json` without changing bundled profiles. Restoring defaults removes the override. Active-profile changes reconnect the conversation; other changes apply when selected.

Profile directories are data-only. Python tool implementations belong in `src/reachy_mini_deeplit/tools/`, or in `REACHY_MINI_EXTERNAL_TOOLS_DIRECTORY` for external tools. Each enabled tool ID must resolve to a shared tool, an external tool, or a tool from an installed Hugging Face Space.

See [Creating and adding tools](#creating-and-adding-tools) for the local tool interface and a maintained example.

To manage personalities in the UI:

With `--ui`, Home lists the available profiles and the built-in default:

- Tap a card to apply that personality and start talking.
- Tap "Manage tools" on a saved personality to open its tool access directly.
- Tap "Custom" to create a personality with a name, instructions, and optional greeting. It inherits the default tools, which can be changed under "Manage tools". Managed instances store it at `user_personalities/<name>/profile.md`; standalone runs use `external_content/user_personalities/<name>/profile.md`.

Switching a personality reloads its prompt and effective tools through a quick backend reconnect. Editing `profile.md` directly requires re-selecting the profile or restarting the app.

</details>

<details>
<summary>Locked profile mode</summary>

To create a locked variant of the app that cannot switch profiles, edit `src/reachy_mini_deeplit/config.py` and set the `LOCKED_PROFILE` constant to the desired profile name:
```python
LOCKED_PROFILE: str | None = "mars_rover"  # Lock to this profile
```
When set, the app ignores saved startup settings, `REACHY_MINI_CUSTOM_PROFILE`, and UI selection. The UI marks the profile as locked and disables editing.

</details>

<a id="external-profiles-and-tools"></a>

<details>
<summary>External profiles and tools</summary>

You can extend the app with profiles/tools stored outside the repository defaults.

- Core profiles are under `profiles/`.
- Core tools are under `src/reachy_mini_deeplit/tools/`.

Recommended layout:

```text
external_content/
├── external_profiles/
│   └── my_profile/
│       └── profile.md
├── external_tools/
│   └── my_custom_tool.py
├── user_personalities/
│   └── my_custom_profile/
│       └── profile.md
├── installed_tool_spaces.json
└── profile_toolsets.json
```

Environment variables:

Set these values in your `.env` when you want env-driven external profile/tool selection:

```env
# Optional fallback/manual profile selector:
REACHY_MINI_CUSTOM_PROFILE=my_profile
REACHY_MINI_EXTERNAL_PROFILES_DIRECTORY=./external_content/external_profiles
REACHY_MINI_EXTERNAL_TOOLS_DIRECTORY=./external_content/external_tools
# Optional convenience mode:
# AUTOLOAD_EXTERNAL_TOOLS=1
```

Loading rules:

- Profiles: each directory requires a schema-version-1 `profile.md` with explicit `default_tools`; there is no cross-profile fallback.
- Default mode: enabled IDs must resolve to a shared, external, or installed Tool Space tool.
- Autoload: `AUTOLOAD_EXTERNAL_TOOLS=1` adds every valid `*.py` module from `REACHY_MINI_EXTERNAL_TOOLS_DIRECTORY`.
- Web UI: Tools → Tool access enables external modules per profile; it does not upload or edit Python.
- Separation: profile directories contain data only; external Python belongs in `REACHY_MINI_EXTERNAL_TOOLS_DIRECTORY`.
- Tool names: every loaded class needs a unique `Tool.name`; duplicates fail fast.

</details>

<a id="installing-hugging-face-space-tools"></a>

<details>
<summary>Installing Hugging Face Space tools</summary>

You can install MCP-compatible Hugging Face Spaces as remote tool sources for this app. Private Spaces work too, as long as `HF_TOKEN` is set (or you have run `hf auth login`) for an account that can access them. To publish a new Space, follow [Creating and adding tools](#hugging-face-space-tools).

Tools → Tool Spaces installs or refreshes a global source. Its tools then appear under Tools → Tool access for per-profile selection. Removing a Space removes its tools from every profile. Active-profile changes reconnect the conversation; other changes apply when selected.

The app accepts Hugging Face Spaces exposing the standard `/gradio_api/mcp/` endpoint, and custom MCP servers given by their URL (see below). Installation discovers the source's tools and assigns namespaced local IDs, so do not guess or hard-code those IDs beforehand.

```bash
# install + enable in active profile
reachy-mini-deeplit tool-spaces add <owner/space-name>

# enable in a specific profile
reachy-mini-deeplit tool-spaces add <owner/space-name> --profile NAME

# install without enabling
reachy-mini-deeplit tool-spaces add <owner/space-name> --install-only

# list installed spaces
reachy-mini-deeplit tool-spaces list

# remove an installed space
reachy-mini-deeplit tool-spaces remove owner/space-name
```

A custom MCP server, for example a Home Assistant hub on your network, is installed and refreshed the same way, with its URL in place of the Space name. It is listed and removed by its alias. On the Tools page, typing a URL shows fields for the alias, a token and plain HTTP. On a robot, add servers from the Tools page: the command line writes to `external_content/` in the current folder, which the app started by the daemon does not read.

```bash
reachy-mini-deeplit tool-spaces add https://mcp.example.com/mcp

# name the tool prefix and send a bearer token read from an environment variable
reachy-mini-deeplit tool-spaces add http://homeassistant.local:8123/api/mcp/assist --alias hass --token-env HASS_TOKEN --allow-insecure-http

reachy-mini-deeplit tool-spaces remove hass
```

- The URL must use HTTPS. Plain HTTP is accepted on the local network only: loopback, private or link-local addresses and `.local` names.
- Put secrets in the token, not in the URL. A URL with a user name or password is refused.
- A token entered on the Tools page is saved in the instance `.env` as `MCP_TOKEN_<ALIAS>`. `--token-env` names the environment variable holding the token, for example a line in the instance `.env`. The manifest stores the variable name, never the token. A server whose variable is not set is skipped at startup.
- A token is sent over plain HTTP only with `--allow-insecure-http`, since anyone on the network can then read it.
- A custom server never receives the Hugging Face token.
- For Home Assistant, use `/api/mcp/assist`, which serves only the entities exposed to Assist. By default `/api/mcp` also serves the Home Assistant tool set, which can perform any action and needs an administrator token. Create the token for a non-administrator user, and expose to Assist only entities anyone near the robot may control.

Bundled Pollen Spaces use static specs and are enabled by the default profile. Newly bundled Spaces are added to existing installations without restoring older tools the user removed. The former time Space is dropped from existing installations, and profiles that enabled it use the built-in `get_time` tool instead. Reinstalling that Space is rejected; enable `get_time` under Tool access. Custom Spaces are validated through the Hugging Face Hub; HF tokens are sent only to private Spaces. Tool metadata is cached in:

- `installed_tool_spaces.json` in the managed app instance directory
- `external_content/installed_tool_spaces.json` in terminal mode

Startup and profile switching read this cache without discovery or MCP probing. Network access occurs only during install, refresh, or remote tool calls. Per-profile access is stored in `profile_toolsets.json` beside the manifest, or under `external_content/` in terminal mode.

Recommended tags for discoverability on Hugging Face:

- `reachy-mini-tool`
- `mcp`

Tags are advisory; installation still requires successful MCP validation.

> [!NOTE]
> Preinstalled Pollen Spaces can be removed like any other (`tool-spaces remove pollen-robotics/reachy-mini-weather-tool`). To restore access, reinstall the Space and restore or update the relevant profile under "Tool access".

</details>

<details>
<summary>Multiple robots on the same subnet</summary>

If you run multiple Reachy Mini daemons on the same network, use:

```bash
reachy-mini-deeplit --robot-name <name>
```

`<name>` must match the daemon's `--robot-name` value so the app connects to the correct robot.

</details>

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development workflow and [`AGENTS.md`](AGENTS.md) for coding-agent standards.

## License

Apache 2.0
