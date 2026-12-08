"""Each personality's conversation as the realtime sessions save it, replay it and fold it into a summary.

Turns are stored by ``conversation_store``. A new session gets its personality's last turns, so it carries on where
the last one left off. Where a summary writer is given (Azure realtime gave one up to 1.6; none does now), older turns
are folded into the personality's summary, which the instructions carry.
"""

import time
import asyncio
import logging
from typing import TYPE_CHECKING
from pathlib import Path
from collections.abc import Callable, Awaitable

from openai import AsyncOpenAI
from openai.types.realtime import (
    RealtimeResponse,
    RealtimeSessionCreateRequestParam,
    RealtimeConversationItemUserMessageParam,
    RealtimeConversationItemAssistantMessageParam,
)

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.deeplit_robotics.memory import active_memory_scope
from reachy_mini_deeplit.deeplit_robotics.conversation_store import (
    Turn,
    TurnRole,
    append_turn,
    read_summary,
    recent_turns,
    turns_to_fold,
    save_folded_summary,
)


if TYPE_CHECKING:
    from openai.resources.realtime.realtime import AsyncRealtimeConnection


logger = logging.getLogger(__name__)

# A summary request may take this long; a stalled side connection must not block later ones.
CONVERSATION_SUMMARY_TIMEOUT_S = 60.0
# Marks the opening greeting's response, which is not saved: one per session would crowd the replayed turns.
GREETING_METADATA = {"reachy_mini_deeplit": "greeting"}
CONVERSATION_SUMMARY_INSTRUCTIONS = (
    "You keep the long-term memory of a home robot's conversations with one of its personalities. "
    "Merge the earlier summary and the new turns into one updated summary of at most 300 words, in English: "
    "who talked, what about, what was decided, promised or asked, and anything worth bringing up again. "
    "Keep names and details that matter later; drop greetings and small talk. Reply with the summary only."
)

SummaryWriter = Callable[[str, list[Turn]], Awaitable[str]]


def _now_ms() -> int:
    return int(time.time() * 1000)


async def summarize_conversation(client: AsyncOpenAI, model: str, previous: str, turns: list[Turn]) -> str:
    """Fold turns into a personality's summary on a side connection, leaving the live conversation alone."""
    transcript = "\n".join(f"{'User' if turn.role == 'user' else 'Robot'}: {turn.text}" for turn in turns)
    summary = ""
    async with client.realtime.connect(model=model) as conn:
        await conn.session.update(
            session=RealtimeSessionCreateRequestParam(
                type="realtime",
                output_modalities=["text"],
                instructions=CONVERSATION_SUMMARY_INSTRUCTIONS,
                max_output_tokens=600,
            )
        )
        await conn.conversation.item.create(
            item={
                "type": "message",
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": f"Earlier summary:\n{previous or '(none)'}\n\nNew turns:\n{transcript}",
                    }
                ],
            }
        )
        await conn.response.create()
        async for event in conn:
            if event.type == "response.output_text.done":
                summary = event.text
            elif event.type == "error":
                raise RuntimeError(f"summary request failed: {event.error.message}")
            elif event.type == "response.done":
                break
    if not summary.strip():
        raise RuntimeError("summary request returned no text")
    return summary.strip()


class SavedConversation:
    """The conversation a handler's sessions save to: the active personality's, fixed when a session opens."""

    def __init__(self, instance_path: str | Path | None, refresh_instructions: Callable[[], Awaitable[bool]]) -> None:
        """Save under ``instance_path``; ``refresh_instructions`` gives the live session a new summary."""
        self._instance_path = instance_path
        self._refresh_instructions = refresh_instructions
        # Folds older turns into the summary; None leaves them for a backend that has one.
        self.write_summary: SummaryWriter | None = None
        # A switch changes the active personality before the old session's last transcripts arrive.
        self.scope: str | None = None
        # When each utterance began (ms), so turns whose transcripts arrive late are saved in order.
        self._user_started_at: dict[str, int] = {}
        self._reply_started_at: dict[str, int] = {}
        self._greeting_ids: set[str] = set()
        self._summary_task: asyncio.Task[None] | None = None

    async def open(self, conn: "AsyncRealtimeConnection", scope: str) -> list[Turn]:
        """Save to ``scope`` from now on and give the new session its last turns; return them."""
        self.scope = scope
        self._user_started_at.clear()
        self._reply_started_at.clear()
        self._greeting_ids.clear()
        if not config.MEMORY_ENABLED:
            return []
        try:
            turns = await asyncio.to_thread(recent_turns, self._instance_path, scope)
        except OSError as exc:
            logger.warning("Failed to read the saved conversation of %s: %s", scope, exc)
            return []
        for turn in turns:
            item: RealtimeConversationItemUserMessageParam | RealtimeConversationItemAssistantMessageParam
            if turn.role == "user":
                item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": turn.text}]}
            else:
                item = {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": turn.text}],
                }
            await conn.conversation.item.create(item=item)
        if turns:
            logger.info("Replayed %d earlier turns of %s", len(turns), scope)
        self._start_summary()
        return turns

    def user_started(self, item_id: str) -> None:
        """Note when the user began a turn."""
        self._user_started_at[item_id] = _now_ms()

    def reply_started(self, response: RealtimeResponse) -> None:
        """Note when a reply began, and whether it is the greeting, which is not saved."""
        if response.id is None:
            return
        self._reply_started_at[response.id] = _now_ms()
        if response.metadata == GREETING_METADATA:
            self._greeting_ids.add(response.id)

    def reply_ended(self, response_id: str | None) -> None:
        """Forget a reply's start: tool-only and cut-off replies never get a transcript to take it."""
        if response_id is not None:
            self._reply_started_at.pop(response_id, None)

    async def save_user_turn(self, item_id: str, text: str) -> None:
        """Save what the user said in a turn."""
        await self._save("user", text, self._user_started_at.pop(item_id, None))

    async def save_reply(self, response_id: str, text: str) -> None:
        """Save a reply, unless it is the greeting."""
        started_at = self._reply_started_at.pop(response_id, None)
        if response_id in self._greeting_ids:
            self._greeting_ids.discard(response_id)
            return
        await self._save("assistant", text, started_at)

    async def _save(self, role: TurnRole, text: str, started_at: int | None) -> None:
        scope = self.scope
        if scope is None or not config.MEMORY_ENABLED or not text.strip():
            return
        try:
            await asyncio.to_thread(append_turn, self._instance_path, scope, role, text, started_at or _now_ms())
        except OSError as exc:
            logger.warning("Failed to save a conversation turn: %s", exc)
            return
        self._start_summary()

    def _start_summary(self) -> None:
        """Fold the oldest waiting turns into the summary in the background, if enough wait."""
        scope, write = self.scope, self.write_summary
        if scope is None or write is None or not config.MEMORY_ENABLED:
            return
        if self._summary_task is not None and not self._summary_task.done():
            return
        self._summary_task = asyncio.create_task(self._summarize(scope, write), name="conversation-summary")

    async def _summarize(self, scope: str, write: SummaryWriter) -> None:
        try:
            turns = await asyncio.to_thread(turns_to_fold, self._instance_path, scope)
            if not turns:
                return
            previous = await asyncio.to_thread(read_summary, self._instance_path, scope)
            summary = await asyncio.wait_for(write(previous, turns), CONVERSATION_SUMMARY_TIMEOUT_S)
            if not await asyncio.to_thread(save_folded_summary, self._instance_path, scope, summary, turns):
                logger.info("Conversation of %s changed while summarizing; summary dropped", scope)
                return
            logger.info("Folded %d older turns of %s into its summary", len(turns), scope)
            if scope == self.scope == active_memory_scope():
                # The live session gets the new summary now, not only the next one.
                await self._refresh_instructions()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The turns stay saved, so a later summary tries again.
            logger.warning("Failed to update the conversation summary of %s: %s", scope, exc)

    def cancel_summary(self) -> None:
        """Stop a summary in progress; its turns stay saved for the next one."""
        if self._summary_task is not None and not self._summary_task.done():
            self._summary_task.cancel()

    async def forget(self, delete: Callable[[], None]) -> None:
        """Stop saving and summarizing, then run ``delete``: nothing of the forgotten conversation is written back."""
        self.scope = None
        self.cancel_summary()
        await asyncio.to_thread(delete)
