"""The spoken text cleaner.

The rules are pure text, so they are tested exactly: no audio, no models,
no hardware.
"""

from __future__ import annotations

from casper.voice.text_cleaner import chunk_sentences, clean_for_speech, split_complete


def test_bold_and_italics_are_stripped():
    assert clean_for_speech("This is **important** and *urgent*.") == (
        "This is important and urgent."
    )


def test_underscore_emphasis_is_stripped():
    assert clean_for_speech("This is __important__ and _urgent_.") == (
        "This is important and urgent."
    )


def test_headings_lose_their_marks():
    assert clean_for_speech("## The Title\n\nThe body.") == "The Title\nThe body."


def test_a_code_block_is_replaced_with_a_note():
    out = clean_for_speech("Before.\n\n```python\nprint('hi')\n```\n\nAfter.")
    assert "print" not in out
    assert "code block omitted" in out
    assert out.startswith("Before.")
    assert out.endswith("After.")


def test_inline_code_keeps_its_text():
    assert clean_for_speech("Call `read_file` now.") == "Call read_file now."


def test_a_link_speaks_its_label():
    assert clean_for_speech("See [the docs](https://example.com/a).") == (
        "See the docs."
    )


def test_an_image_speaks_its_alt_text():
    assert clean_for_speech("![a chart](chart.png) Done.") == "a chart Done."


def test_a_list_becomes_flowing_text():
    out = clean_for_speech("- first item\n- second item\n- third item")
    assert out == "first item\nsecond item\nthird item"


def test_a_numbered_list_loses_its_numbers():
    out = clean_for_speech("1. alpha\n2. beta")
    assert out == "alpha\nbeta"


def test_a_table_becomes_sentences():
    text = "| Tool | Cost |\n|---|---|\n| search | free |\n| write | paid |"
    out = clean_for_speech(text)
    assert "Tool: Cost" not in out
    assert "Tool: search" in out
    assert "Cost: free" in out
    assert "Tool: write" in out
    assert "Cost: paid" in out


def test_a_table_with_no_rows_says_nothing():
    assert clean_for_speech("| Tool | Cost |\n|---|---|") == ""


def test_a_horizontal_rule_is_removed():
    assert clean_for_speech("Above.\n\n---\n\nBelow.") == "Above.\nBelow."


def test_a_blockquote_loses_its_marker():
    assert clean_for_speech("> quoted text") == "quoted text"


def test_acronyms_are_spelled_out():
    assert "A P I" in clean_for_speech("The API is here.")
    assert "H T T P" in clean_for_speech("Use HTTP for that.")


def test_an_acronym_inside_a_word_is_untouched():
    assert clean_for_speech("capitalist") == "capitalist"


def test_abbreviations_become_words():
    out = clean_for_speech("Use one, e.g. the first, and not two.")
    assert "for example" in out
    assert "e.g." not in out


def test_a_url_is_spoken_as_a_host():
    out = clean_for_speech("See https://example.com/docs for more.")
    assert "example dot com" in out
    assert "https" not in out


def test_a_known_url_is_spoken_by_name():
    out = clean_for_speech("Call https://api.tavily.com now.")
    assert "tavily search API" in out


def test_a_url_path_is_spoken_with_slashes():
    out = clean_for_speech("See https://example.com/a/b now.")
    assert "slash a slash b" in out


def test_currency_and_percent_are_spoken():
    out = clean_for_speech("It costs $5 and 20% of it.")
    assert "dollars" in out
    assert "percent" in out
    assert "$" not in out
    assert "%" not in out


def test_an_ampersand_is_spoken():
    assert clean_for_speech("rock & roll") == "rock and roll"


def test_empty_text_is_empty():
    assert clean_for_speech("") == ""
    assert clean_for_speech("   \n  ") == ""


def test_markdown_is_not_left_in_the_output():
    out = clean_for_speech("**Bold** and `code` and [link](x) and # head")
    for marker in ("**", "`", "](", "#"):
        assert marker not in out


# -- chunking ---------------------------------------------------------------


async def _stream(*pieces: str):
    for piece in pieces:
        yield piece


async def test_the_stream_is_split_into_sentences():
    chunks = [chunk async for chunk in chunk_sentences(_stream("One. Two. Three."))]
    assert chunks == ["One.", "Two.", "Three."]


async def test_a_chunk_arrives_before_the_stream_ends():
    """The first sentence must not wait for the rest of the answer."""
    async def slow():
        yield "First sentence."
        await asyncio_sleep()
        yield " Second sentence."

    chunks = []
    async for chunk in chunk_sentences(slow()):
        chunks.append(chunk)
        if len(chunks) == 1:
            # The first chunk is out while the stream is still going.
            break
    assert chunks == ["First sentence."]


async def asyncio_sleep():
    import asyncio

    await asyncio.sleep(0)


async def test_an_abbreviation_does_not_end_a_sentence():
    out = [chunk async for chunk in chunk_sentences(_stream("Dr. Smith called."))]
    assert out == ["Dr. Smith called."]


async def test_an_initial_does_not_end_a_sentence():
    out = [chunk async for chunk in chunk_sentences(_stream("J. Smith called."))]
    assert out == ["J. Smith called."]


async def test_the_tail_is_spoken_when_it_is_never_a_sentence():
    out = [chunk async for chunk in chunk_sentences(_stream("No stop here"))]
    assert out == ["No stop here"]


def test_split_complete_keeps_the_incomplete_tail():
    chunk, rest = split_complete("Done. Still going")
    assert chunk == "Done."
    assert rest == " Still going"


def test_split_complete_returns_nothing_for_an_incomplete_buffer():
    chunk, rest = split_complete("Still going")
    assert chunk == ""
    assert rest == "Still going"


def test_split_complete_splits_a_table_as_one_piece():
    text = "| A | B |\n|---|---|\n| 1 | 2 |\nAfter."
    chunk, rest = split_complete(text)
    assert "A | B" in chunk
    assert "1 | 2" in chunk
    assert rest == "After."
