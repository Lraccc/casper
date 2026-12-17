"""Spoken rendering rules.

A spoken answer must read as prose. A listener cannot see a table, a bullet
point or a code fence, and an acronym they have to decode on the fly is a
mistake waiting to happen. This module is the one place that knows how a
model answer becomes something worth listening to.

It is pure text: no audio, no models, no hardware. That is deliberate — the
rules are the part of voice that can be tested exactly.
"""

from __future__ import annotations

import re
from typing import AsyncIterator

#: A fenced code block is replaced wholesale. Source code read aloud is
#: noise, and saying so tells the listener why there is a gap.
_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HEADING = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*")
_RULE = re.compile(r"(?m)^[ \t]{0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_BLOCKQUOTE = re.compile(r"(?m)^[ \t]{0,3}>[ \t]?")
_LIST_ITEM = re.compile(r"(?m)^[ \t]*(?:[-*+]|\d+[.)])[ \t]+")
_TABLE_ROW = re.compile(r"^[ \t]*\|.*\|[ \t]*$")
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_BOLD3 = re.compile(r"\*{3}(.+?)\*{3}", re.DOTALL)
_BOLD2 = re.compile(r"\*{2}(.+?)\*{2}", re.DOTALL)
_BOLD_UNDERSCORE = re.compile(r"__(.+?)__", re.DOTALL)
_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_ITALIC_UNDERSCORE = re.compile(r"(?<![\w_])_([^_\n]+)_(?![\w_])")
_STRIKE = re.compile(r"~~(.+?)~~", re.DOTALL)

#: Uppercase acronyms, spoken letter by letter.
_ACRONYMS = {
    "AI": "A I",
    "API": "A P I",
    "CLI": "C L I",
    "CPU": "C P U",
    "CSS": "C S S",
    "GPU": "G P U",
    "HTML": "H T M L",
    "HTTP": "H T T P",
    "HTTPS": "H T T Ps",
    "ID": "I D",
    "JSON": "J S O N",
    "ML": "M L",
    "OS": "O S",
    "PDF": "P D F",
    "SQL": "S Q L",
    "UI": "U I",
    "URL": "U R L",
}

#: Lowercase abbreviations, spoken as the words they stand for.
_PHRASES = {
    "e.g.": "for example",
    "i.e.": "that is",
    "etc.": "et cetera",
    "vs.": "versus",
    "cf.": "compare",
    "approx.": "approximately",
}

#: Hosts whose spoken form is worth saying properly.
_KNOWN_HOSTS = {
    "api.tavily.com": "tavily search API",
}

#: Symbols the listener hears rather than sees.
_SYMBOLS = {
    "$": "dollars",
    "%": "percent",
    "&": "and",
}

#: A word that ends in a full stop but does not end a sentence.
_ABBREVIATIONS = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "sr",
        "jr",
        "st",
        "vs",
        "etc",
        "inc",
        "ltd",
        "fig",
        "no",
    }
)


def clean_for_speech(text: str) -> str:
    """Turn markdown and notation into something worth hearing."""
    if not text.strip():
        return ""

    text = _CODE_FENCE.sub(" code block omitted ", text)
    text = _INLINE_CODE.sub(r"\1", text)
    text = _IMAGE.sub(r"\1", text)
    text = _LINK.sub(r"\1", text)
    text = _speak_tables(text)
    text = _RULE.sub("", text)
    text = _HEADING.sub("", text)
    text = _BLOCKQUOTE.sub("", text)
    text = _LIST_ITEM.sub("", text)
    text = _BOLD3.sub(r"\1", text)
    text = _BOLD2.sub(r"\1", text)
    text = _BOLD_UNDERSCORE.sub(r"\1", text)
    text = _ITALIC.sub(r"\1", text)
    text = _ITALIC_UNDERSCORE.sub(r"\1", text)
    text = _STRIKE.sub(r"\1", text)

    # The URLs are spoken first and parked out of harm's way, so the
    # acronym and symbol rules cannot mangle them: "api.tavily.com" is a
    # name, not an acronym to spell out.
    urls: list[str] = []

    def park(match: re.Match[str]) -> str:
        urls.append(_speak_url(match.group(0)))
        return f"\x00{len(urls) - 1}\x00"

    text = _URL.sub(park, text)
    text = _speak_phrases(text)
    text = _speak_acronyms(text)
    text = _speak_symbols(text)
    for index, spoken in enumerate(urls):
        text = text.replace(f"\x00{index}\x00", spoken)
    return _tidy(text)


def _speak_tables(text: str) -> str:
    """Render a markdown table as sentences, one per row."""
    lines = text.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        if not _TABLE_ROW.match(lines[index]):
            out.append(lines[index])
            index += 1
            continue
        block = []
        while index < len(lines) and _TABLE_ROW.match(lines[index]):
            block.append(lines[index])
            index += 1
        out.append(_speak_table(block))
    return "\n".join(out)


def _speak_table(block: list[str]) -> str:
    """One table as `header: value` sentences."""
    rows = [_table_cells(line) for line in block]
    rows = [row for row in rows if not _is_separator(row)]
    if not rows:
        return ""
    header = rows[0]
    sentences = []
    for row in rows[1:]:
        pairs = [
            f"{header[i]}: {value}"
            for i, value in enumerate(row)
            if i < len(header) and value and header[i]
        ]
        if pairs:
            sentences.append(", ".join(pairs))
    if not sentences:
        # A table with only a header row has nothing to say.
        return ""
    return " ".join(sentences)


def _table_cells(line: str) -> list[str]:
    """The cells of one table row."""
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_separator(cells: list[str]) -> bool:
    """Whether a row is the `|---|---|` line under the header."""
    return bool(cells) and all(
        cell and set(cell) <= set(":-") and "-" in cell for cell in cells
    )


def _speak_url(url: str) -> str:
    """A URL as something a listener can hear."""
    without_scheme = url.split("://", 1)[-1]
    host, _, path = without_scheme.partition("/")
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    if host in _KNOWN_HOSTS:
        spoken = _KNOWN_HOSTS[host]
    else:
        spoken = " dot ".join(part for part in host.split(".") if part)
    if path:
        segments = [segment for segment in path.split("/") if segment]
        spoken += " slash " + " slash ".join(segments)
    return spoken


def _speak_phrases(text: str) -> str:
    """`e.g.` becomes "for example"."""
    for short, long in _PHRASES.items():
        text = re.sub(rf"(?<![\w.]){re.escape(short)}(?![\w])", long, text)
    return text


def _speak_acronyms(text: str) -> str:
    """`API` becomes "A P I"."""
    for acronym, spoken in _ACRONYMS.items():
        text = re.sub(
            rf"(?<![\w]){acronym}(?![\w])", spoken, text, flags=re.IGNORECASE
        )
    return text


def _speak_symbols(text: str) -> str:
    """`$` becomes "dollars", `%` becomes "percent"."""
    for symbol, word in _SYMBOLS.items():
        text = text.replace(symbol, f" {word} ")
    return text


def _tidy(text: str) -> str:
    """Collapse the whitespace the substitutions left behind."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{2,}", "\n", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    # A stray hash left by a heading that was not at the start of a line
    # is still markdown to the listener.
    text = re.sub(r"(?m)^\s*#+\s*", "", text)
    text = re.sub(r"\s+#+\s*", " ", text)
    return text.strip()


def _ends_sentence(text: str) -> bool:
    """Whether the text ends on a sentence boundary."""
    stripped = text.rstrip()
    if not stripped:
        return False
    if stripped[-1] not in ".!?":
        return False
    tail = stripped[:-1].rsplit(" ", 1)[-1].lower().rstrip(".")
    if tail in _ABBREVIATIONS:
        return False
    # A single letter before the stop is an initial: "J. Smith".
    return not (len(tail) == 1 and tail.isalpha())


def split_complete(buffer: str) -> tuple[str, str]:
    """Split the complete part off the buffer, leaving the rest.

    A chunk is a sentence, a markdown table, or a list item — the pieces a
    synthesiser can speak on its own. The remainder is the tail that might
    still grow.

    This is the incremental form of `chunk_sentences`: the caller keeps the
    remainder and offers it the next delta.
    """
    newline = buffer.find("\n")
    if newline >= 0 and _TABLE_ROW.match(buffer[: newline + 1]):
        end = newline + 1
        while True:
            nxt = buffer.find("\n", end)
            if nxt < 0 or not _TABLE_ROW.match(buffer[end : nxt + 1]):
                break
            end = nxt + 1
        return buffer[:end], buffer[end:]

    for index, char in enumerate(buffer):
        if char not in ".!?":
            continue
        rest = buffer[index + 1 :]
        if rest and not rest[0].isspace():
            continue
        candidate = buffer[: index + 1]
        if not _ends_sentence(candidate):
            continue
        return candidate, buffer[index + 1 :]

    # A markdown list item is a unit on its own, and its line end is the
    # only safe place to split it.
    for match in re.finditer(r"(?m)^[ \t]*(?:[-*+]|\d+[.)])[ \t]+", buffer):
        line_end = buffer.find("\n", match.end())
        if line_end >= 0:
            return buffer[: line_end + 1], buffer[line_end + 1 :]
    return "", buffer


async def chunk_sentences(text_stream: AsyncIterator[str]) -> AsyncIterator[str]:
    """Turn a stream of text deltas into speakable chunks.

    The chunks come out as soon as they are complete, so the first sentence
    can be on its way to the synthesiser while the model is still writing
    the second.
    """
    buffer = ""
    async for delta in text_stream:
        buffer += delta
        while True:
            chunk, buffer = split_complete(buffer)
            if not chunk:
                break
            if chunk.strip():
                yield chunk.strip()
    tail = buffer.strip()
    if tail:
        yield tail


__all__ = ["chunk_sentences", "clean_for_speech", "split_complete"]
