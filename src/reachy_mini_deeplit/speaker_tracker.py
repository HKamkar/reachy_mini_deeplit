"""Tell the voices in the room apart, without knowing who anyone is.

Each user turn's voice print (from the voice-print service) is compared with the voices heard so far in this
conversation: close to one of them, it is that speaker again; far from all of them, it is a new speaker; in
between, nobody is sure. The voices live in memory only: nothing is saved, and they are forgotten when the app
restarts, on "Start over", or after a long quiet spell (the people in the room have changed).
"""

import time
from dataclasses import field, dataclass

import numpy as np
from numpy.typing import NDArray


# Cosine thresholds for CAM++ prints (3D-Speaker, VoxCeleb), to be set from real recordings. Tuned on synthetic
# voices, also made quieter, noisier and shorter like the robot hears them (2026-12-06): with 2 voices no turn went
# to the wrong voice at any setting; with 3, these mixed up the fewest (about 1 turn in 8), at the cost of a person
# now and then getting a second number. Mixing people up defeats the purpose; an extra number is milder.
SAME_VOICE = 0.50
NEW_VOICE = 0.45
# The best voice must lead the second by this much to count as that voice.
LEAD = 0.05
MAX_SPEAKERS = 4
# A voice's average stops moving much after this many turns, so one odd turn cannot drag it away.
MAX_WEIGHT = 20
FORGET_AFTER_S = 30 * 60


@dataclass
class Voice:
    """One voice heard in this conversation: its number and the running average of its prints."""

    number: int
    centre: NDArray[np.float32]
    turns: int = 1


@dataclass(frozen=True)
class Heard:
    """Which voice spoke a turn."""

    number: int | None  # None: not sure
    new: bool = False
    score: float = 0.0

    @property
    def label(self) -> str | None:
        """Return what the Talk view shows, or None when not sure."""
        return f"Speaker {self.number}" if self.number is not None else None

    def note(self) -> str | None:
        """Return the note the model gets after the user's words, or None when not sure."""
        if self.number is None:
            return None
        if self.new:
            return f"Speaker {self.number} is speaking: a voice not heard before in this conversation."
        return f"Speaker {self.number} is speaking."


@dataclass
class SpeakerTracker:
    """The voices heard so far, in memory."""

    voices: list[Voice] = field(default_factory=list)
    last_heard: float = 0.0

    def reset(self) -> None:
        """Forget every voice: the next one is Speaker 1 again."""
        self.voices.clear()

    def hear(self, print_: NDArray[np.floating], now: float | None = None) -> Heard:
        """Return which voice spoke a turn, and learn from it when sure."""
        now = time.monotonic() if now is None else now
        if self.voices and now - self.last_heard > FORGET_AFTER_S:
            self.reset()
        self.last_heard = now
        vector = _unit(np.asarray(print_, dtype=np.float32))
        scores = sorted(((float(vector @ voice.centre), voice) for voice in self.voices), key=lambda x: -x[0])
        best, voice = scores[0] if scores else (-1.0, None)
        second = scores[1][0] if len(scores) > 1 else -1.0

        if voice is not None and best >= SAME_VOICE and best - second >= LEAD:
            weight = min(voice.turns, MAX_WEIGHT)
            voice.centre = _unit(voice.centre * weight + vector)
            voice.turns += 1
            return Heard(voice.number, score=best)
        if best < NEW_VOICE and len(self.voices) < MAX_SPEAKERS:
            number = len(self.voices) + 1
            self.voices.append(Voice(number=number, centre=vector))
            return Heard(number, new=True, score=best)
        return Heard(None, score=best)


def _unit(vector: NDArray[np.float32]) -> NDArray[np.float32]:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector
