# Reachy Mini Deeplit Robotics

Deeplit Robotics' additions to Pollen Robotics' [Reachy Mini conversation app](https://github.com/pollen-robotics/reachy_mini_conversation_app).
Everything in [README.md](README.md) holds; this file describes what Deeplit Robotics adds:

- [Azure OpenAI realtime](#azure-openai-realtime): a backend on your own Azure OpenAI resource, with 30 languages.
- [Deeplit Robotics voice](#deeplit-robotics-voice): Deeplit Robotics' own speech server, every model in it changeable.
- [Memory](#memory): each personality remembers on its own, with household facts they all share, and its conversation.
- [Telling voices apart](#telling-voices-apart): with 2 or 3 people in the room, the robot knows who said what.
- [Live vision](#live-vision): the robot sees people and objects around it with its own processor; no picture leaves it.
- [How it is built on Pollen's app](#how-it-is-built-on-pollens-app): an extension, so Pollen's updates come in easily.

The app installs on the robot as its own app, next to Pollen's (package `reachy_mini_deeplit`, data in
`~/.config/reachy_mini/deeplit`). Versions follow `major.minor.patch`; [CHANGELOG.md](CHANGELOG.md) lists each one.

## Settings

Choose the backend in **Settings → Connection**; the Azure OpenAI, Deeplit Robotics services and Speakers settings are
saved in the instance directory's `deeplit_robotics.json`, readable by its owner only, and the page never shows a key
again (leave a key field empty to keep it). The `.env` gives starting values; what is saved in Settings wins.

| Variable | Description |
|---|---|
| `HF_REALTIME_CONNECTION_MODE` | Besides Pollen's `deployed` and `local`: `azure` ([Azure OpenAI realtime](#azure-openai-realtime)) or `deeplit` ([Deeplit Robotics voice](#deeplit-robotics-voice)). |
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI resource endpoint, such as `https://<resource>.openai.azure.com`. |
| `AZURE_OPENAI_API_KEY` | Key 1 or Key 2 of that resource. |
| `AZURE_OPENAI_REALTIME_DEPLOYMENT` | The realtime model deployment, such as `gpt-realtime-2.1-mini`. |
| `DEEPLIT_SERVICES_URL` | The Deeplit Robotics services address: one address for all of Deeplit Robotics' cloud services. |
| `DEEPLIT_SERVICES_API_KEY` | Its API key. |
| `REACHY_MINI_INSTANCE_PATH` | As in Pollen's app, but the default folder is `deeplit` (`~/.config/reachy_mini/deeplit`), readable by its owner only, so the two apps never share data. |

## Azure OpenAI realtime

The `azure` mode replaces the Hugging Face backend with a speech-to-speech model on your own Azure OpenAI resource, such
as `gpt-realtime-2.1` or `gpt-realtime-2.1-mini`. One model listens, thinks and answers in audio, with no text step in
between. Personalities, tools, memory, gestures and motion work as with the Hugging Face backend.

- **Set it up** in **Settings → Connection**: choose **Azure OpenAI** and enter the endpoint, the deployment name and a
  key (Key 1 or Key 2 under the resource's **Keys and Endpoint** in the Azure portal). Or in the `.env`:

  ```env
  HF_REALTIME_CONNECTION_MODE=azure
  AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com
  AZURE_OPENAI_API_KEY=<key>
  AZURE_OPENAI_REALTIME_DEPLOYMENT=gpt-realtime-2.1-mini
  ```
- **Personalities.** The personality prompts are Pollen's, unchanged. gpt-realtime reads them too literally: its replies
  ran 2–4 times longer than Pollen's model gives, and it used every habit of a character in every reply. On Azure the
  app therefore puts a short frame before the character: stay in character, about one sentence, habits now and then, a
  reminder at most once. In an English test of five personalities this brought replies to 17–20 words, against 6–19
  from Pollen's model and 20–42 without the frame.
- **Voices.** Azure realtime speaks only OpenAI's voices: `alloy`, `ash`, `ballad`, `cedar` (default), `coral`, `echo`,
  `marin`, `sage`, `shimmer`, `verse`. A personality that names a Hugging Face voice such as `Aiden` falls back to
  `cedar` in this mode.
- **Audio.** Azure takes and sends 24 kHz PCM; the app converts to and from the robot's 16 kHz with
  [soxr](https://github.com/dofuuz/python-soxr).
- **Languages.** 30, among them Persian (فارسی), Dutch, Arabic, Turkish, Hindi and Urdu; right-to-left transcripts read
  right to left. Any other ISO 639-1 code can be set with `REALTIME_TRANSCRIPTION_LANGUAGE`. With `auto`, the model
  follows the language you speak.
- **What you said, as text.** The realtime model writes it down: after each of your turns the app asks it, in a side
  request on the same session, for your words in the language and script you spoke; no separate transcription model.
  In Farsi tests it got the words right in 8 of 9 turns, where `whisper-1` and `gpt-realtime-whisper` garbled words.
  It costs about 100 output tokens a turn.
- **Interrupting.** Azure writes a whole reply in about a second, long before the robot has said it. When you talk over
  the robot, the app stops the playback and cuts the model's copy of the reply down to what was played, so the model
  knows where you stopped it.
- **Long talks.** Azure ends every session after 60 minutes. A session that ran a minute or more reopens at once, with
  the personality's last turns and no new greeting; otherwise the app tries again every 5 seconds, without giving up.
- **Cost.** Azure bills each conversation per token; the Hugging Face server is free.

## Deeplit Robotics voice

The `deeplit` mode talks to Deeplit Robotics' own speech server (`services/deeplit_voice` in the workspace): Hugging
Face's [speech-to-speech](https://github.com/huggingface/speech-to-speech) pipeline, with streamed transcription, a chat
model (DeepSeek) and Azure AI Speech's multilingual voices. Every model in that chain is a setting of the server, so
any of them can change without touching the app. It answers about 2 seconds after you stop talking and costs far less
per hour than a realtime model. Personalities, tools, memory, gestures and motion work as in the other modes.

- **Set it up** in **Settings → Connection**: choose **Deeplit Robotics voice**. It uses the Deeplit Robotics services
  address and key; the server has no login of its own and is reached only through that address (`/v1/realtime`). Or
  in the `.env`: `HF_REALTIME_CONNECTION_MODE=deeplit` with `DEEPLIT_SERVICES_URL` and `DEEPLIT_SERVICES_API_KEY`.
- **Languages.** The same ten as the Hugging Face mode: English, French, Spanish, German, Italian, Portuguese, Russian,
  Chinese, Japanese and Korean. With `auto` the server finds the language you speak. Farsi is offered only on Azure.
- **Restarts.** When the server is redeployed, the app tries again every 5 seconds until it is back.
- **Calmer than it would be.** The server sends a reply sentence by sentence, where Pollen's sends it whole, so only
  each reply's first sentence goes to the gesture model: at most one gesture a reply, as on Pollen's servers. The
  chat model played emotions unasked, so this mode's prompt tells it to move only when asked (`movement_rule` in
  `modes.py`, the last line of the prompt, where the model follows it best: unasked moves fell from 20 of 48 chat
  replies to 8).
- **Moves without words.** The chat model sometimes makes a move (head turn, dance, emotion, look around) without a
  word. The app then asks it for a short reply once the move has started, at most once a turn (in every mode).
- **Known gap.** Questions about what the camera sees are not yet tested in this mode.

## Without the Reachy Mini app

Pollen's Reachy Mini app (desktop or phone) is needed to install and update the app, and no longer to run it. While it
is open, the robot streams video and sound to it, whether it shows them or not: about 40% of the robot's processor and
300 kB/s of Wi-Fi (measured 2026-12-07). The app itself gets the microphone, speaker and camera from the robot's
daemon locally, without that stream.

- **Start with the robot** (Settings): makes Reachy Mini Deeplit Robotics the daemon's startup app. It then starts
  when the robot wakes up after booting, and when an antenna of an idle robot is touched. The choice is kept by the
  daemon (`/api/apps/startup-app`), across reboots and updates; switched off, the robot starts no app by itself (it
  only clears this app, never another app's choice). A robot whose software has no startup app says so.
- **The page** is served by the app at `http://reachy-mini.local:7860` (the robot's name on your network): settings,
  the conversation, Memory and Speakers, in any browser.
- **On a phone**, "Add to Home Screen" gives it an icon (Reachy's head) and opens it full screen on an iPhone. Android
  opens it from the icon in the browser: Chrome installs full-screen apps only from https pages.

## Safe speeds

Some of Pollen's recorded emotions and dances command speeds no motor can follow, so the robot jumped (measured at
100 Hz: the dance grid_snap turns the head at 4,000 deg/s, jackson_square 2,169, yeah_nod 1,500, chicken_peck
shifts it at 2,000 mm/s, the emotion dying1 760 deg/s; the median of the 107 moves is 119 deg/s). The speed guard
(`deeplit_robotics/speed_guard.py`, one hook in Pollen's `main.py`) sits where Pollen's movement loop sends every
target to the motors and limits how far each may move from the last: head turn 180 deg/s, head shift 300 mm/s, body
turn 120 deg/s, antennas 600 deg/s. Every source is covered (dances, emotions, speech gestures, idle moves, tools);
gentle moves are unchanged. In the simulator the guarded dances and emotions moved no faster than a steady turn at
those limits.

## Memory

Each personality, built-in, made in the app or started by an accessory, remembers on its own. Everything is stored in
the app's instance directory, readable only by the app's user, and kept across restarts and updates. Nothing is
uploaded. It works with every backend.

- **Facts.** `memory.v1.json` is the default personality's list (Pollen's file),
  `memory/personalities/<name>/memory.v1.json` every other one's, and `memory/household/memory.v1.json` the
  household's, known by every personality. The `remember` tool saves to the household's list when asked to; `forget`
  looks in the personality's own list first, then the household's. Each list holds up to 60 facts; a session gets the
  household's and its own, newest first, up to about 6,000 characters.
- **Conversations.** Each finished turn is saved to `conversations/<name>.jsonl`, capped at 600 characters. When a
  personality's session opens it gets its last 30 turns (up to 4,000 characters) and a summary of older ones,
  `conversations/<name>.summary.json`. The summary is written by the Azure deployment: with another backend the last
  turns are replayed and older ones wait for the next time Azure is used. The opening greeting is not saved.
- **The Memory page** (header button **Memory**) shows each personality's and the household's facts: move a fact
  between a personality and the household, remove it, clear a list, or forget a personality's conversation. Deleting a
  personality deletes its memory too.
- **The conversation panel** (header button with the speech bubble) has a **Clear** button: after a confirmation the
  active personality forgets the conversation (saved turns and summary deleted, the live session started over); facts
  stay. Switching personality starts the panel over with that personality's own conversation.
- **The phone app** calls `memory.list`, `memory.forget` and `memory.clear` without a list: they act on what the active
  personality knows, its own facts and the household's.

## Telling voices apart

With 2 or 3 people in the room, the robot can tell their voices apart ("Speaker 1", "Speaker 2"), so it knows who said
what. It does not know who anyone is yet: no names and no enrolment. All of it is in one module,
`deeplit_robotics/speakers.py`: a turn's audio in, a speaker label out.

- **How.** After each turn the app sends that turn's sound (16 kHz WAV) to the Deeplit Robotics services address
  (`/v1/voiceprint`, `services/deeplit_recognition` in the workspace), which answers with a voice print. The app
  compares it with the voices heard so far: close to one of them (cosine 0.50 or more, leading the next by 0.05), it is
  that speaker; far from all of them (under 0.45), it is the next new speaker, up to 4; in between, no number is shown.
  A turn with 0.6–1 s of speech may only join a voice already heard, when clearly close (0.45 or more) and clearly
  ahead (by 0.15); under 0.6 s it gets no number. Speech is measured against the turn's own background, so a quiet or
  distant voice still counts.
- **Why a line has no number.** The Talk view says it in place of the speaker: too little speech, too short to be sure,
  not sure who, 4 voices heard already, or the service unavailable or too slow. The **Speakers** page lists the last 20
  turns with their result, closeness, lead and length of speech, to set the thresholds for a room.
- **What the model hears.** A short system note after the user's words: "Speaker 2 is speaking." (with "a voice not
  heard before" the first time). The prompt tells it to keep people apart and never call anyone by a number.
- **Azure** waits for the voice before it replies (about 0.25 s later than without); if the service does not answer
  within 1.5 s, the reply goes ahead without a number. **Hugging Face** replies at once; the note counts for the next
  turns.
- **Privacy.** The service keeps nothing and logs no audio. The app keeps the voice prints in memory only and forgets
  them when it restarts, on **Start over**, or after 30 minutes without speech.
- **Settings.** **Settings → Deeplit Robotics services** holds one address and one key for all of Deeplit Robotics'
  cloud services; each service is a path under that address, so a new service needs no new setting. The **Speakers**
  page (header button) has the on/off switch, **Start over** and the recent turns. Changes restart the conversation.

## Live vision

The robot looks around with its own processor, for privacy: people (and whether they look at it) and objects, by
direction, so a head turn does not lose them. Switch it on on the **Vision** page (header button); it is off by
default and needs the camera switched on.

- **What runs.** Deeplit Robotics vision, in one background thread of the app at the lowest priority, so the
  conversation's sound always comes first: YuNet (the SDK's face detector) once a second, and yolo26n (80 everyday
  objects) every 5 seconds in conversation at 640 px, every third time at 960 px for small and far things. Idle, it
  looks every 10 seconds, less with nobody around. No object frame while the head turns fast. Measured on the robot:
  about a quarter of one of its four cores.
- **What it keeps.** Something is "seen" after two sightings in a similar direction, so a one-off mistake never
  counts; what the camera no longer looks at is "out of view", not gone. No picture is kept or sent anywhere.
- **The Vision page** shows what the robot sees now (the line the language model will read), each person and object
  with its direction, the time each model takes and the share of a core. **Download debug log** gives what the
  models found in each frame of the last half hour, as directions and scores: no pictures.
- **What the personality knows.** Tick **live_vision** in a personality's Tools to let it see: a passive ability,
  never a tool the model calls. Then, when you start speaking and the scene has changed, the conversation gets one
  short system note, "What your camera sees now: In view: a person (ahead close, looking at you), a laptop (20° left
  low)", replacing the previous one, and the prompt tells the model what the note is (never read it out, it can be
  wrong). No reply is asked for, and the note is never saved with the conversation. It works in every mode, and is
  Deeplit Robotics voice's only way to see: DeepSeek reads text only. The **camera** tool stays the active way to
  look: a photo, for models that read pictures.
- **Glances.** When someone comes in, the robot turns its head toward them for a moment (about 0.6 s out, 0.4 s
  hold, 0.7 s back), within its limits, then looks back. Only for a personality that sees, never during a dance, an
  emotion, a move the model asked for or head tracking, at most once every 20 seconds, and not for someone already in
  front. **Glance at people who come in** on the Vision page switches it off.
- **Private.** The vision package is Deeplit Robotics' private code: the release adds it, with its model, to the
  private Hugging Face Space only. A copy of the app without it shows Live vision as not installed.

## How it is built on Pollen's app

Robot apps share one Python environment, so this app needs its own package name: Pollen's `reachy_mini_conversation_app`
becomes `reachy_mini_deeplit`. The rename is done by script, and Deeplit Robotics' code stays out of Pollen's files:

- **Deeplit Robotics' code** is in `src/reachy_mini_deeplit/deeplit_robotics/` (backends, settings, memory, speakers,
  conversations, routes), `src/reachy_mini_deeplit/static/deeplit_robotics/` (the page's additions) and
  `tests/deeplit_robotics/`.
- **Pollen's files carry only hooks**, about 200 lines in all: `git diff pollen` shows every one. The main ones:
  `huggingface_realtime.py` (`_on_event`, `_on_session_open`, `_on_user_transcript`, `_wire_audio`,
  `_queue_reply_audio`, `_follows_up`, `GREETING_RESPONSE_CREATE`), `main.py` (`handler_class()`), `console.py`
  (`register_deeplit_robotics_methods`), `config.py` (asks the modes table), `settings_store.py`, `prompts.py`, the
  `remember` / `forget` tools, the tool loader and Tools catalog (`tools/core_tools.py`, `personality.py`: Deeplit
  Robotics' own tools, listed in `deeplit_robotics/extension_tools.py`), and on the page `main.js`, `index.html`, `settings.js` and `conversation-panel.js`.
  Pollen's own tests pass unchanged.
- **A new backend** is one entry in `deeplit_robotics/modes.py`.
- **Pollen's updates:** `.venv/bin/python scripts/update_pollen.py` (or a tag of Pollen's) renames Pollen's new version
  on the local branch `pollen` and merges it into `main`; a conflict can only come from a hook. Then run the checks
  (`.venv/bin/python scripts/release.py current --dry-run`) and commit.
- **Releases:** `.venv/bin/python scripts/release.py patch|minor|major "notes"` runs the checks, updates
  [CHANGELOG.md](CHANGELOG.md), tags `deeplit-vX.Y.Z` and publishes to GitHub and the Hugging Face Space.
