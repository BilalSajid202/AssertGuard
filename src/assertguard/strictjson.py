"""Strict JSON for trusted configuration."""

from __future__ import annotations

import json
from typing import Any


class JsonProblem(ValueError):
    """The message is a fixed phrase and never contains input."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise JsonProblem("duplicate key")
        result[key] = value
    return result


def _constant(_: str) -> Any:
    raise JsonProblem("non-finite number")


def loads(data: bytes) -> Any:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise JsonProblem("not UTF-8") from None
    if text.startswith("\ufeff"):
        raise JsonProblem("byte order mark is not allowed")
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except JsonProblem:
        raise
    except (ValueError, RecursionError):
        raise JsonProblem("malformed JSON") from None
