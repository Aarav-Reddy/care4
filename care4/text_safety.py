"""Fail-closed validation for plain Unicode sent to browser speech synthesis."""

from __future__ import annotations

import re


class PlainSpeechTextError(ValueError):
    """Raised when speech-bound text is not bounded plain Unicode."""


_ENTITY_PATTERN = re.compile(r"&(?:#[0-9]{1,8}|#x[0-9A-Fa-f]{1,8}|[A-Za-z][A-Za-z0-9]{1,31});")


def validate_plain_speech_text(value: object, *, maximum_length: int) -> str:
    """Return unchanged plain text or reject markup, controls, and malformed Unicode.

    This intentionally does not normalize, unescape, or repair text. Candidate-visible
    text and the exact text passed to ``SpeechSynthesisUtterance`` must remain identical.
    """

    if not isinstance(value, str):
        raise PlainSpeechTextError("Speech presentation text must be a string")
    if not 1 <= len(value) <= maximum_length:
        raise PlainSpeechTextError("Speech presentation text is outside its size limit")
    if "<" in value or ">" in value or _ENTITY_PATTERN.search(value):
        raise PlainSpeechTextError("Speech presentation accepts plain text only")
    for character in value:
        codepoint = ord(character)
        if codepoint <= 0x1F or 0x7F <= codepoint <= 0x9F or 0xD800 <= codepoint <= 0xDFFF:
            raise PlainSpeechTextError(
                "Speech presentation text contains a prohibited control character"
            )
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise PlainSpeechTextError("Speech presentation text contains malformed Unicode") from exc
    return value
