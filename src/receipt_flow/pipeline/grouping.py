"""Group related messages into one record (brief §8.2).

People often send a photo and then a note ("isto foi para a obra X"), or the note
first. Rules:

* A reply forms its own group: it is a correction for the message it answers.
* Each file starts a group; one group never holds two documents.
* A short note from the same sender within the window joins the nearest file group.
* A text that is a purchase of its own (a NIF, or a multi-line invoice) is never a note:
  it forms its own group, even next to a file.
* Remaining notes within the window of each other form a text-only group.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta

from receipt_flow.pipeline.records import IngestedMessage

_NIF_LIKE = re.compile(r"\bNIF\b|\b(?:PT)?\d{9}\b", re.IGNORECASE)
INVOICE_TEXT_LINES = 4


def is_standalone_text(text: str) -> bool:
    """Whether a text describes a purchase of its own rather than a note on a file.

    A note is short ("pago 45,90€", "obra X"); a text with a NIF, or several lines like
    an invoice typed out, is a separate submission.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    return bool(_NIF_LIKE.search(text)) or len(lines) >= INVOICE_TEXT_LINES


@dataclass(frozen=True, slots=True)
class MessageGroup:
    """Messages processed together as one purchase."""

    messages: tuple[IngestedMessage, ...]

    @property
    def anchor(self) -> IngestedMessage:
        """Message the bot replies to: the file, else the first message."""
        return self.file_message or self.messages[0]

    @property
    def file_message(self) -> IngestedMessage | None:
        """The message carrying the document, if any."""
        return next((m for m in self.messages if m.has_file), None)

    @property
    def text(self) -> str:
        """All texts and captions, in order."""
        return "\n".join(m.text for m in self.messages if m.text)

    @property
    def reply_to(self) -> int | None:
        """Id of the message replied to, for correction groups."""
        return self.messages[0].reply_to_message_id

    @property
    def message_ids(self) -> tuple[int, ...]:
        """Ids of all messages in the group."""
        return tuple(m.message_id for m in self.messages)


def group_messages(messages: Iterable[IngestedMessage], window: timedelta) -> list[MessageGroup]:
    """Group messages per the module rules.

    Args:
        messages: Pending messages in any order.
        window: Maximum gap between related messages.

    Returns:
        Groups ordered by the time of their first message.
    """
    by_sender: dict[tuple[int, int], list[IngestedMessage]] = defaultdict(list)
    groups: list[MessageGroup] = []
    for message in messages:
        if message.reply_to_message_id is not None:
            groups.append(MessageGroup((message,)))
        else:
            by_sender[message.chat_id, message.sender_id].append(message)
    for sender_messages in by_sender.values():
        groups.extend(_group_sender(sorted(sender_messages, key=lambda m: m.sent_at), window))
    return sorted(groups, key=lambda g: (g.messages[0].sent_at, g.messages[0].message_id))


def _group_sender(messages: list[IngestedMessage], window: timedelta) -> list[MessageGroup]:
    files = [m for m in messages if m.has_file]
    members: dict[int, list[IngestedMessage]] = {m.message_id: [m] for m in files}
    loose: list[IngestedMessage] = []
    groups_alone: list[MessageGroup] = []
    for message in messages:
        if message.has_file:
            continue
        if is_standalone_text(message.text or ""):
            groups_alone.append(MessageGroup((message,)))
            continue
        nearest = min(
            files,
            key=lambda f: abs(f.sent_at - message.sent_at),
            default=None,
        )
        if nearest is not None and abs(nearest.sent_at - message.sent_at) <= window:
            members[nearest.message_id].append(message)
        else:
            loose.append(message)
    groups = [
        MessageGroup(tuple(sorted(group, key=lambda m: m.sent_at))) for group in members.values()
    ]
    current: list[IngestedMessage] = []
    for message in loose:
        if current and message.sent_at - current[-1].sent_at > window:
            groups.append(MessageGroup(tuple(current)))
            current = []
        current.append(message)
    if current:
        groups.append(MessageGroup(tuple(current)))
    return groups + groups_alone
