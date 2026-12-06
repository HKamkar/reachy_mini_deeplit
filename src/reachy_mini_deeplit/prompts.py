"""Resolve active profile prompts, voice and language settings."""

import logging
from pathlib import Path

from reachy_mini_deeplit.config import (
    config,
    get_default_voice,
    is_azure_connection,
    get_speech_languages,
    has_recognition_settings,
)
from reachy_mini_deeplit.memory import active_memory_scope, format_memory_for_prompt
from reachy_mini_deeplit.profile_store import (
    DEFAULT_PROFILE_NAME,
    ProfileDefinition,
    ProfileFormatError,
    read_profile,
    canonical_profile_name,
    read_packaged_default_profile,
)
from reachy_mini_deeplit.profile_voices import read_profile_voice
from reachy_mini_deeplit.conversation_store import read_summary


logger = logging.getLogger(__name__)

DEFAULT_GREETING_PROMPT = (
    "Start the conversation now with a brief, spontaneous greeting in character. "
    "Keep it to one sentence, invite the user in naturally, and vary the wording each time."
)


# Azure only. gpt-realtime plays Pollen's short personality prompts too literally: replies 2-4 times longer than
# Pollen's model on Hugging Face gives, and every habit of the character in every reply (the butler's apology,
# the Queen's "Your Majesty"). Tested on five personalities: this frame brings both close to Pollen's model.
AZURE_CHARACTER_FRAME = """# Role
You are a small home robot playing the character below, out loud, in a live spoken conversation. Stay in the \
character in every reply and in every language: its attitude, its words, its humour. Answer the way the \
character would, not the way a helpful assistant would.

# How to speak
- Brief: one sentence, about 20 words at most, unless the user asks for more. Spoken words only: no lists, no steps.
- The character's habits (a title, an apology, a nickname, a catchphrase) are seasoning: use one now and then, \
never in every reply, and never the same words twice in a row.
- If the character reminds or corrects the user about something (how to address it, a rule), do it at most \
once in a conversation, then let it go.
- Vary your words, jokes and facts from one reply to the next."""


# With the voice-print service on, a system note after the user's words says which voice spoke them.
PEOPLE_RULE = (
    "Several people may talk in this room. A short system note after the user's words says which voice spoke "
    'them, for example "Speaker 2 is speaking." Use it to keep track of who said what and not to mix people '
    "up. The numbers only tell voices apart: never call anyone by a number, and do not guess names. With no "
    "note, you do not know which voice spoke."
)


def _active_profile() -> ProfileDefinition:
    return read_profile(config.REACHY_MINI_CUSTOM_PROFILE)


def get_session_language() -> str:
    """Return the language saved for the active profile, else the one saved for all profiles."""
    profile_name = canonical_profile_name(config.REACHY_MINI_CUSTOM_PROFILE)
    return config.PROFILE_LANGUAGES.get(profile_name, config.REALTIME_TRANSCRIPTION_LANGUAGE)


def get_session_instructions(instance_path: str | Path | None = None) -> str:
    """Return instructions for the active profile with memory context and its language."""
    selected_profile = config.REACHY_MINI_CUSTOM_PROFILE
    profile_name = selected_profile or DEFAULT_PROFILE_NAME
    try:
        profile = _active_profile()
        instructions = profile.instructions.strip()
    except (FileNotFoundError, ProfileFormatError) as exc:
        logger.warning("Failed to load profile %r: %s", profile_name, exc)
        instructions = ""

    if not instructions and selected_profile and selected_profile != DEFAULT_PROFILE_NAME:
        logger.warning("Using bundled default instructions because profile %r is incomplete", selected_profile)
        try:
            instructions = read_packaged_default_profile().instructions.strip()
        except (FileNotFoundError, ProfileFormatError) as exc:
            raise RuntimeError("Default profile has no usable instructions") from exc
    if not instructions:
        raise RuntimeError("Default profile has no usable instructions")

    # The backend forces speech recognition and synthesis to this language, but not the model's replies.
    language_rule = ""
    language = get_session_language()
    if language != "auto":
        language_name = next(
            (choice.name for choice in get_speech_languages() if choice.code == language),
            f"the language with ISO 639-1 code {language!r}",
        )
        language_rule = (
            f"Speak only {language_name}, starting with your first greeting, "
            "whatever language these instructions are written in."
        )

    context = [format_memory_for_prompt(instance_path)]
    if config.MEMORY_ENABLED:
        summary = read_summary(instance_path, active_memory_scope())
        if summary:
            context.append(f"Summary of your earlier conversations here, older than the turns you can see:\n{summary}")
    memory_prompt = "\n\n".join(part for part in context if part)
    if is_azure_connection():
        sections = [
            AZURE_CHARACTER_FRAME,
            memory_prompt,
            f"# Character\n{instructions}",
            f"# Language\n{language_rule}" if language_rule else "",
            f"# People\n{PEOPLE_RULE}" if has_recognition_settings() else "",
        ]
        return "\n\n".join(section for section in sections if section)
    if language_rule:
        instructions = f"{instructions}\n\n{language_rule}"
    if has_recognition_settings():
        instructions = f"{instructions}\n\n{PEOPLE_RULE}"
    if memory_prompt:
        return f"{memory_prompt}\n\n{instructions}"
    return instructions


def get_session_voice(default: str | None = None) -> str:
    """Return the active profile's effective voice, or the backend default.

    The instance-local override wins over the voice the profile document
    authors; see :mod:`profile_voices`.
    """
    fallback = get_default_voice() if default is None else default
    try:
        return read_profile_voice(config.REACHY_MINI_CUSTOM_PROFILE, config.INSTANCE_PATH) or fallback
    except (FileNotFoundError, ProfileFormatError, OSError, RuntimeError) as exc:
        logger.warning("Failed to load the active profile voice: %s", exc)
        return fallback


def get_session_greeting_prompt() -> str:
    """Return the active profile greeting prompt or the app default."""
    try:
        return _active_profile().greeting or DEFAULT_GREETING_PROMPT
    except (FileNotFoundError, ProfileFormatError) as exc:
        logger.warning("Failed to load the active profile greeting: %s", exc)
        return DEFAULT_GREETING_PROMPT
