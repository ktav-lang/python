"""Nested-object edits carrying leading-space string data through reindentation.

Literal port of the Rust reference cases (commit ``1f7c717``): the
replacement object holds a string containing four spaces before
``four`` and six before ``six`` (LF value separators). Rebuilding the
document changes structural-marker indents (``text``/``))`` at 8, the
value and root closers at 4) while the verbatim data lines keep their
exact leading spaces.

Each case stores the actual output, compares it with the expected
bytes, and passes the actual text to ``loads`` for a round-trip value
comparison. Every case runs on the pure backend and, when the
extension exposes the 0.9 symbols, on the native backend via the
shared ``edit_apis`` harness (byte-for-byte agreement required).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.edit._backends import edit_apis

APIS = edit_apis()

VALUE = "    four\n      six"
NESTED = {"text": VALUE}


@pytest.mark.parametrize("api", APIS)
def test_replace_nested_object_with_leading_space_string_lf(api: Any) -> None:
    source = "a: {\n    value: old\n}\n"
    expected = (
        "a: {\n    value: {\n        text: ((\n    four\n      six\n        ))\n    }\n}\n"
    )
    actual = api.edit_value(source, "a.value", NESTED)
    assert actual == expected
    assert api.loads(actual)["a"]["value"]["text"] == VALUE


@pytest.mark.parametrize("api", APIS)
def test_replace_nested_object_with_leading_space_string_crlf(api: Any) -> None:
    source = "a: {\r\n    value: old\r\n}\r\n"
    expected = (
        "a: {\r\n    value: {\r\n        text: ((\r\n"
        "    four\r\n      six\r\n        ))\r\n    }\r\n}\r\n"
    )
    actual = api.edit_value(source, "a.value", NESTED)
    assert actual == expected
    assert api.loads(actual)["a"]["value"]["text"] == VALUE


@pytest.mark.parametrize("api", APIS)
def test_insert_nested_object_with_leading_space_string_lf(api: Any) -> None:
    source = "a: {\n    x: 1\n}\n"
    expected = (
        "a: {\n    x: 1\n    text: {\n        text: ((\n"
        "    four\n      six\n        ))\n    }\n}\n"
    )
    actual = api.insert_value(source, "a.text", NESTED)
    assert actual == expected
    assert api.loads(actual)["a"]["text"]["text"] == VALUE


@pytest.mark.parametrize("api", APIS)
def test_insert_nested_object_with_leading_space_string_crlf(api: Any) -> None:
    source = "a: {\r\n    x: 1\r\n}\r\n"
    expected = (
        "a: {\r\n    x: 1\r\n    text: {\r\n        text: ((\r\n"
        "    four\r\n      six\r\n        ))\r\n    }\r\n}\r\n"
    )
    actual = api.insert_value(source, "a.text", NESTED)
    assert actual == expected
    assert api.loads(actual)["a"]["text"]["text"] == VALUE
