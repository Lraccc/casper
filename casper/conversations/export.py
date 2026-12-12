"""Plain-text export of a conversation.

ARCHITECTURE.md §10.7 asks for "plain-text export for owner inspection", and
ROADMAP.md 4.9 asks for a plain-text export of conversations and memory. The
format is Markdown: it reads in any editor, it is plain text, and it is
diffable — so the owner can see what changed between two exports.

The export is a *view*, not a copy of the database. It contains exactly the
messages that were stored, in the order they were stored, and nothing else.
"""

from __future__ import annotations

from .records import ConversationRecord, StoredMessage

#: The label each role gets in an export.
_ROLE_LABELS = {
    "user": "You",
    "assistant": "CASPER",
    "system": "System",
    "tool": "Tool",
}


def _label(role: str) -> str:
    return _ROLE_LABELS.get(role, role.title() or "Message")


def to_markdown(
    record: ConversationRecord,
    messages: list[StoredMessage],
) -> str:
    """A conversation as a Markdown transcript.

    The header carries the conversation's identity, so an exported file is
    traceable back to the conversation it came from.
    """
    title = record.title or "(untitled)"
    lines = [
        f"# {title}",
        "",
        f"- Conversation: `{record.conversation_id}`",
        f"- Source: {record.source}",
        f"- Started: {record.started_at.isoformat()}",
        f"- Last updated: {record.updated_at.isoformat()}",
        f"- Messages: {len(messages)}",
        "",
        "---",
        "",
    ]
    for message in messages:
        stamp = message.created_at.isoformat(timespec="seconds")
        lines.append(f"## {_label(message.role)} — {stamp}")
        lines.append("")
        lines.append(message.content)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def to_plain_text(
    record: ConversationRecord,
    messages: list[StoredMessage],
) -> str:
    """A conversation as plain text, without Markdown headings.

    Useful where the output has to survive a tool that does not render
    Markdown.
    """
    title = record.title or "(untitled)"
    lines = [
        f"Conversation: {record.conversation_id}",
        f"Title: {title}",
        f"Source: {record.source}",
        f"Started: {record.started_at.isoformat()}",
        f"Messages: {len(messages)}",
        "",
    ]
    for message in messages:
        stamp = message.created_at.isoformat(timespec="seconds")
        lines.append(f"[{stamp}] {_label(message.role)}:")
        lines.append(message.content)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


__all__ = ["to_markdown", "to_plain_text"]
