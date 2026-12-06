"""Telling voices apart in memory: same voice again, a new voice, or not sure."""

import numpy as np

from reachy_mini_deeplit import speaker_tracker as tracker_mod
from reachy_mini_deeplit.speaker_tracker import Heard, SpeakerTracker


def _voice(angle_deg: float) -> np.ndarray:
    """Return a unit print at an angle in a plane: two prints' cosine is the cosine of their angle difference."""
    angle = np.radians(angle_deg)
    return np.array([np.cos(angle), np.sin(angle), 0.0], dtype=np.float32)


def test_the_first_voice_is_speaker_1_and_comes_back_as_speaker_1() -> None:
    """A first voice starts the numbering; the same voice later keeps its number."""
    tracker = SpeakerTracker()
    first = tracker.hear(_voice(0), now=0)
    again = tracker.hear(_voice(10), now=1)  # cosine 0.98
    assert (first.number, first.new, again.number, again.new) == (1, True, 1, False)


def test_a_clearly_different_voice_becomes_the_next_speaker() -> None:
    """Far from every voice heard: a new number."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    other = tracker.hear(_voice(80), now=1)  # cosine 0.17
    assert (other.number, other.new) == (2, True)
    assert tracker.hear(_voice(85), now=2).number == 2


def test_in_between_is_not_sure_and_teaches_nothing() -> None:
    """Neither close nor far: no number, and the voices heard stay as they were."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    centre = tracker.voices[0].centre.copy()
    unsure = tracker.hear(_voice(61), now=1)  # cosine 0.48: between NEW_VOICE and SAME_VOICE
    assert (unsure.number, unsure.reason) == (None, "unsure")
    assert unsure.label is None and unsure.note() is None
    assert np.allclose(tracker.voices[0].centre, centre) and len(tracker.voices) == 1


def test_a_voice_close_to_two_speakers_is_not_sure() -> None:
    """Without a clear lead over the second voice, no number is given."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    tracker.hear(_voice(90), now=1)
    assert tracker.hear(_voice(45), now=2).number is None  # 0.71 to both


def test_at_most_four_speakers() -> None:
    """A fifth different voice is not sure, not Speaker 5."""
    tracker = SpeakerTracker()
    for index, angle in enumerate((0, 90, 180, 270)):
        assert tracker.hear(_voice(angle), now=index).new
    assert tracker.hear(np.array([0, 0, 1.0], dtype=np.float32), now=5).number is None
    assert len(tracker.voices) == tracker_mod.MAX_SPEAKERS


def test_voices_are_forgotten_on_start_over_and_after_a_long_quiet_spell() -> None:
    """New people come in: numbering starts again."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    tracker.hear(_voice(90), now=1)
    tracker.reset()
    assert tracker.hear(_voice(90), now=2).number == 1
    later = tracker.hear(_voice(0), now=2 + tracker_mod.FORGET_AFTER_S + 1)
    assert (later.number, later.new) == (1, True)


def test_labels_and_notes() -> None:
    """The Talk view shows "Speaker 2"; the model hears it is speaking, and when the voice is new."""
    assert Heard(2).label == "Speaker 2"
    assert Heard(2).note() == "Speaker 2 is speaking."
    assert Heard(3, new=True).note() == "Speaker 3 is speaking: a voice not heard before in this conversation."


def test_a_short_turn_joins_a_known_voice_only_when_clearly_close_and_ahead() -> None:
    """Under a second of speech: join, never start a new voice, never move a voice's average."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    tracker.hear(_voice(90), now=1)
    centre = tracker.voices[0].centre.copy()

    between = tracker.hear(_voice(45), speech_seconds=0.7, now=2)  # 0.71 to both: no lead
    joined = tracker.hear(_voice(10), speech_seconds=0.7, now=3)  # 0.98 vs 0.17: clearly Speaker 1
    stranger = tracker.hear(np.array([0, 0, 1.0], dtype=np.float32), speech_seconds=0.7, now=4)

    assert (between.number, between.reason) == (None, "short_unsure")
    assert (joined.number, joined.new) == (1, False)
    assert (stranger.number, stranger.reason) == (None, "short_unsure")
    assert len(tracker.voices) == 2 and np.allclose(tracker.voices[0].centre, centre)


def test_with_one_voice_known_a_short_turn_must_be_as_close_as_a_full_one() -> None:
    """Nothing to lead with a single voice: a short turn joins only above SAME_VOICE."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    assert tracker.hear(_voice(62), speech_seconds=0.8, now=1).number is None  # 0.47
    assert tracker.hear(_voice(20), speech_seconds=0.8, now=2).number == 1  # 0.94


def test_full_and_unsure_turns_say_why() -> None:
    """In between: not sure; a fifth voice: four heard already."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    assert tracker.hear(_voice(61), now=1).reason == "unsure"
    for index, angle in enumerate((90, 180, 270)):
        tracker.hear(_voice(angle), now=2 + index)
    assert tracker.hear(np.array([0, 0, 1.0], dtype=np.float32), now=9).reason == "full"
