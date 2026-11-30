"""Mask card numbers and US Social Security numbers before anything is written."""

from __future__ import annotations

import re

_CARD = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
_SSN = re.compile(r"(?<!\d)\d{3}[- ]\d{2}[- ]\d{4}(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def redact(text: str) -> str:
    def card(match: "re.Match[str]") -> str:
        return "[card number]" if _luhn(re.sub(r"\D", "", match.group())) else match.group()

    return _SSN.sub("[ssn]", _CARD.sub(card, text))
