# Changelog

What changed in each version of Reachy Mini Deeplit. Versions are `major.minor.patch`:
patch for fixes, minor for new features, major for changes that need something from you.
Each release names the Pollen Robotics conversation app version it builds on.
`scripts/release.py` adds the entries below the line, newest first.

<!-- releases -->

## 1.8.4 (2026-12-09)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.1 (commit 2679150).

- Vision page: laptops, keyboards, remotes, phones, mice, cups and ovens get a distance from their typical size, like faces, instead of sitting on the direction-only ring.


## 1.8.3 (2026-12-09)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.1 (commit 2679150).

- Vision page: the map stays fixed to the room, so people and things no longer jump when the robot turns its body; a small mark shows which way the body faces.
- Live vision: head turns are now measured over the camera frame's time, so the speed checks see fast turns and fewer people jump between frames.


## 1.8.2 (2026-12-09)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.1 (commit 2679150).

- Vision page: the map shows where the head looks, turning with it, and each glance toward someone who comes in.
- Vision page: people placed by distance (from the size of a face), a fading trail of each person's last minute, and a replay of that minute.
- Live vision's debug log: what moved the head, who spoke when (no words), the robot's moves, looks and glances with reasons, load and temperature, and a Mark box to note what is really happening.


## 1.8.1 (2026-12-09)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.1 (commit 2679150).

- Text boxes no longer stretch after a visit to the Vision page; Tools is now part of Settings.
- deeplit® logos for both themes, matching tab and app icons, and a cleaner phone menu.
- The robot serves the app cached and compressed: a repeat visit moves about 5 kB instead of up to 430 kB.
- Live vision: when the robot turns its head to look, it holds the turn and says what it sees there.
- Personalities can have their own signature moves, checked against the robot's limits before they ever play.
- Private personalities ship only with the private Space; tests and docs no longer go to the robot.


## 1.8.0 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.1 (commit 2679150).

- deeplit® Robotics' own web app replaces Pollen's page: deeplit.ai's design with a light theme, one menu on every page, Talk that moves with the voices, Vision as the one place for seeing, Speakers inside Settings. Installable from the home screen, opens fast on the robot. Live vision keeps people through a busy room: someone half hidden is no longer counted gone and new again (tuned on a 32-minute family test).


## 1.7.0 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.1 (commit 2679150).

- Motion is Pollen's own again: the speed guard is removed. The Azure OpenAI realtime mode is removed; a robot saved on it starts on Pollen's servers (Deeplit Robotics voice and services stay). Built on Pollen's 1.3.1, which loads the gesture model before the conversation starts. The robot glances at a person who comes in (Live vision; a switch on the Vision page).


## 1.6.1 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Back to 1.5.2's motion: 1.6.0's motion guard made the head vibrate and tilt on the robot; it comes back rebuilt and tested with real camera and audio timing


## 1.6.0 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Safe motion: every pose goes through a motion guard before it reaches the motors: guardrails on head pitch, roll, height and turn, each head motor kept inside its range, speed and acceleration limits, and face tracking and the speech sway computed in the app inside the same limits (no more snaps). Why and how: MOTION.md


## 1.5.2 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Live vision: one track per thing (a book seen twice in a frame, or as a laptop, is one book), the same person kept as they move; tuned on the robot's first log


## 1.5.1 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Safe speeds: a speed guard limits every move, so no more snapping dances or jerky emotions. Live vision: the debug log also opens in a browser (Open in browser, for the Reachy Mini app's window), and records where the camera looked. The robot sees in conversation: tick live_vision in a personality's Tools to give it a note of what the camera sees before each of your turns (passive, works in every mode)


## 1.5.0 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Live vision: the robot sees people and objects around it with its own processor, no picture leaves it (Vision page, off by default); the conversation does not use it yet


## 1.4.0 (2026-12-08)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Runs without Pollen's Reachy Mini app: a Start with the robot switch in Settings, and the page can be added to a phone's home screen


## 1.3.1 (2026-12-07)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Deeplit Robotics voice moves less: at most one gesture a reply, as on Pollen's servers, and the chat model moves the robot only when asked


## 1.3.0 (2026-12-07)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Deeplit Robotics: the app's own features are now an extension of Pollen's conversation app; Pollen's files keep only small hooks, so Pollen's updates merge easily (scripts/update_pollen.py, DEEPLIT_ROBOTICS.md)
- What you see says Deeplit Robotics: page title, Settings (Deeplit Robotics voice, Deeplit Robotics services), the Space
- Settings with keys move to deeplit_robotics.json and memory to one folder per list, once, at the first start
- Reconnecting uses Pollen's own retry; a session that ran a minute or more reopens at once
- Fixed: a fresh install copied Pollen's app data; changing the services address in Deeplit Robotics voice mode did not reconnect; Settings showed '-' as the backend in that mode; the Speakers page's spacing and its link to Settings


## 1.2.2 (2026-12-07)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Deeplit voice mode offers Pollen's ten languages (English, French, Spanish, German, Italian, Portuguese, Russian, Chinese, Japanese, Korean); the server finds the language you speak. Farsi stays in the Azure mode.


## 1.2.1 (2026-12-07)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- The robot no longer moves in silence: when the chat model makes a move (head turn, dance, emotion) without a word, the robot now says a few words once the move starts


## 1.2.0 (2026-12-07)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- New connection mode Deeplit voice: Deeplit's own speech server with native Farsi and English voices, about 2 s from the end of your words to the robot's voice, at a fraction of a realtime model's cost; set it in Settings -> Connection with the Deeplit services address and key
- The conversation panel has a Clear button: the active personality forgets the conversation (remembered facts stay)


## 1.1.2 (2026-12-06)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Hugging Face backend: each personality's conversation is now saved and replayed into new sessions, as on Azure (older turns are summarised the next time Azure is used)


## 1.1.1 (2026-12-06)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- The page's status follows the room on Azure: Listening while anyone speaks, Speaking until the reply has played
- Speakers: short replies (0.6-1 s) can join a known voice; unlabelled lines say why; the Speakers page lists the last turns' numbers
- The conversation panel starts over when another personality takes over; no sideways scroll in Reachy Mini Control's panel
- One address and API key for all Deeplit services, in Settings (1.1.0's speaker settings carry over)


## 1.1.0 (2026-12-06)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Tell 2-3 voices apart: the robot labels each turn Speaker 1, Speaker 2 (no names, nothing saved), using a voice-print service set on the new Speakers page
- Azure: the reply waits for the voice (about 0.3 s) and the model is told which voice spoke; Hugging Face: replies at once and the note follows


## 1.0.3 (2026-12-06)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Azure: personalities sound like they do on Pollen's servers again: replies about one sentence instead of 2-4 times longer, and a character's habits (the butler's apology, Queen Antennette's "Your Majesty") now and then instead of in every reply. The Hugging Face mode is unchanged.


## 1.0.2 (2026-12-06)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Azure: what you said is written by the realtime model itself (a side request over your audio), no longer by a transcription model; the transcription-model setting from 1.0.1 is removed
- Azure: talking over the robot cuts the model's copy of its reply down to what was played, so it knows where you stopped it
- The robot keeps listening when Azure ends a session after 60 minutes: a new session opens by itself; WiFi drops spread over a day no longer make the app give up


## 1.0.1 (2026-12-06)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

- Transcription model setting in Settings → Connection: pick gpt-realtime-whisper, which hears Farsi better than whisper-1 (retiring 2027-02-26).
- Fixed two save messages that still said Reachy Mini Conversation.


## 1.0.0 (2026-12-06)

Built on Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3).

### Added
- Azure OpenAI realtime backend (`gpt-realtime-2.1`, `gpt-realtime-2.1-mini`): endpoint,
  deployment and key are set in Settings → Connection, the key stays on the robot. The
  robot's 16 kHz audio is converted to and from Azure's 24 kHz.
- 30 conversation languages with Azure, Farsi and Dutch among them; right-to-left
  transcripts and language names.
- Each personality keeps a voice of its own gender on Azure (Serena → marin,
  Vivian → coral, Ono_Anna → shimmer, Sohee → sage; the men → cedar, ash, echo).
- Memory per personality: its own facts, household facts every personality knows, and
  its own conversation (Azure). When its session opens it gets its last 30 turns and a
  running summary of older ones, which the Azure deployment updates during the
  conversation in bounded batches and hands to the live session. Kept across restarts
  and updates, on the robot only; deleting a personality deletes its memory.
- Memory page: see each personality's and the household's facts, move or remove them,
  clear a list, forget a personality's conversation.
- The version, in Settings → Current state.
- `scripts/release.py`: checks, version, changelog, tag, GitHub and the Hugging Face Space.

### Changed
- Its own app on the robot: package and Space `reachy_mini_deeplit`, installed next to
  Pollen's conversation app. Data lives in `~/.config/reachy_mini/deeplit`, copied once
  from `conversation_app` so an earlier install's settings, facts and conversations carry over.
- Voice changes on Azure open a new session: OpenAI cannot change a voice mid-conversation.
- Settings, fact and conversation files are readable by their owner only.
- Kept small for the robot and a small deployment: saved turns are capped at 600
  characters, replay at 4,000, the facts given to a session at about 6,000; a session's
  opening greeting is not saved.
- Hardened after an independent review: each session saves to the personality it opened
  with, "forget conversation" cannot be undone by a summary in progress, a full facts list
  refuses a move instead of losing a fact, and an unreadable facts file is kept aside.
