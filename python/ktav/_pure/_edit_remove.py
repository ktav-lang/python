"""Pure-Python lossless positional removal edits."""

from __future__ import annotations

from typing import Any

from ._edit_common import (
    _inline_segments,
    _detect_eol,
    _not_found,
    _parse_index,
    _physical_line_span,
    _same,
    _unsupported,
)
from ._edit_tree import (
    _build_tree,
    _collect_multiline_scalar_ranges,
    _descend,
    _has_comment_line,
)
from ._inline import ScanError
from ._keys import split_key_path
from ._text import WS_CHARS, WS_INLINE_CHARS
from .errors import KtavDecodeError, KtavEditError
from .parser import parse_document

__all__ = ["remove_value_segments"]


def _clone(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _clone(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_clone(child) for child in value]
    return value


def _line_end(source: str, pos: int) -> int:
    i = pos
    while i < len(source) and source[i] not in "\r\n":
        i += 1
    if i < len(source) and source[i] == "\r":
        i += 1
        if i < len(source) and source[i] == "\n":
            i += 1
    elif i < len(source):
        i += 1
    return i


def _line_start(source: str, pos: int) -> int:
    return max(source.rfind("\n", 0, pos), source.rfind("\r", 0, pos)) + 1


def _expected_without(original: Any, segments: list[str]) -> Any:
    expected = _clone(original)
    parent = expected
    for seg in segments[:-1]:
        if isinstance(parent, dict):
            if seg not in parent:
                raise _not_found()
            parent = parent[seg]
        elif isinstance(parent, list):
            idx = _parse_index(seg)
            if idx is None or idx >= len(parent):
                raise _not_found()
            parent = parent[idx]
        else:
            raise _not_found()
    key = segments[-1]
    if isinstance(parent, dict):
        if key not in parent:
            raise _not_found()
        del parent[key]
    elif isinstance(parent, list):
        idx = _parse_index(key)
        if idx is None or idx >= len(parent):
            raise _not_found()
        del parent[idx]
    else:
        raise _not_found()
    # Keep empty intermediate objects: no-prune semantics.
    return expected


def _inline_parent(
    source: str, root: Any, segments: list[str], explicit: bool, anchor: int
) -> tuple[int, int]:
    for depth in range(len(segments) - 1, 0, -1):
        parent, _, _ = _descend(root, segments[:depth], explicit)
        slot = parent.slot or parent.physical
        if slot and slot[0] != "block" and slot[2] <= anchor < slot[3]:
            return slot[2], slot[3]
    if root.inline:
        a, _b, line = _physical_line_span(source, _line_start(source, anchor))
        lead = len(line) - len(line.lstrip(WS_CHARS))
        content = line[lead:]
        bom = 1 if content.startswith("\ufeff") else 0
        content = content[bom:]
        after_bom_lead = len(content) - len(content.lstrip(WS_CHARS))
        content = content[after_bom_lead:]
        content = content.rstrip(WS_CHARS)
        start = a + lead + bom + after_bom_lead
        return start, start + len(content)
    raise _unsupported("inline target without inline parent")


def _inline_range(
    source: str, root: Any, segments: list[str], explicit: bool, slot: tuple[Any, ...]
) -> tuple[int, int]:
    anchor = slot[1]
    p0, p1 = _inline_parent(source, root, segments, explicit, anchor)
    body = source[p0:p1]
    if not body.endswith("}") and not body.endswith("]"):
        raise _unsupported("invalid inline parent range")
    try:
        spans = _inline_segments(body)
    except (ScanError, ValueError):
        raise _unsupported("cannot split inline parent for removal") from None
    parts: list[tuple[int, int]] = []
    for a, b in spans:
        raw = body[a:b]
        left = len(raw) - len(raw.lstrip(WS_INLINE_CHARS))
        right = len(raw.rstrip(WS_INLINE_CHARS))
        if left < right:
            parts.append((p0 + a + left, p0 + a + right))
    pos = next((i for i, (a, b) in enumerate(parts) if a <= anchor < b), None)
    if pos is None:
        raise _unsupported("target segment not found in inline parent")
    if len(parts) == 1:
        return p0 + 1, p1 - 1
    if pos + 1 < len(parts):
        return parts[pos][0], parts[pos + 1][0]
    return parts[pos - 1][1], parts[pos][1]


def _same_parse(candidate: str, expected: Any) -> bool:
    try:
        return _same(parse_document(candidate), expected)
    except KtavDecodeError:
        return False


def remove_value_segments(source: str, segments: list[str]) -> str:
    """Remove an existing value by decoded literal path segments."""
    original = parse_document(source)
    if not segments:
        raise _not_found()
    if any(not isinstance(segment, str) for segment in segments):
        raise KtavEditError("edit path segments must be strings", error="Message")
    expected = _expected_without(original, segments)
    root, explicit = _build_tree(source)
    node, _inline, _root_first = _descend(root, list(segments), explicit)
    slot = node.slot
    if slot is None:
        raise _unsupported(
            "target is a noncontiguous value (dotted-key/reopen intermediate); "
            "no lossless single-range removal exists"
        )
    if node.inline:
        start, end = _inline_range(source, root, list(segments), explicit, slot)
    else:
        anchor = slot[1] if slot[0] != "block" else slot[2]
        start = _line_start(source, anchor)
        if start == 0 and source.startswith("\ufeff"):
            start = 1
        end = _line_end(source, slot[3])
        if end == len(source) and not source[start:end].endswith(("\n", "\r")):
            if start and source[start - 1] == "\n":
                start -= 1
                if start and source[start - 1] == "\r":
                    start -= 1
            elif start and source[start - 1] == "\r":
                start -= 1
    if node.kind in ("object", "array"):
        ranges: list[tuple[int, int]] = []
        _collect_multiline_scalar_ranges(node, ranges)
        if _has_comment_line(source, start, end, ranges):
            raise _unsupported(
                "target contains comment lines; removal cannot preserve them losslessly"
            )

    cut_candidate = source[:start] + source[end:]
    if _same_parse(cut_candidate, expected):
        return cut_candidate

    if len(segments) == 1 and not explicit and not root.inline and isinstance(expected, list):
        items = root.children
        if not isinstance(items, list) or _parse_index(segments[0]) != 0:
            raise _unsupported("cannot preserve root array")
        if not expected:
            first = slot[2] if slot[0] == "block" else slot[1]
            candidate = source[:first] + "[]" + source[slot[3] :]
        else:
            nxt, last = items[1].slot, items[-1].slot
            if nxt is None or last is None:
                raise _unsupported("missing root item range")
            if items[1].kind == "scalar" and nxt[0] == "item":
                candidate = source[:start] + source[end : nxt[1]] + ":: " + source[nxt[1] :]
            else:
                nl = _detect_eol(source, start)
                body = source[end : last[3]]
                candidate = source[:start] + "[" + nl + body + nl + "]" + source[last[3] :]
    elif slot[0] != "item" and slot[1] is not None:
        colon = slot[1]
        first = node.key_start if node.inline else _line_start(source, colon)
        parts = split_key_path(source[first:colon])
        if len(parts) < 2:
            raise _unsupported("cannot preserve object after removal")
        prefix = source[: colon - len(parts[-1]) - 1].rstrip(WS_INLINE_CHARS)
        candidate = prefix + ": {}" + source[slot[3] :]
    else:
        raise _unsupported("cannot preserve removal")
    if _same_parse(candidate, expected):
        return candidate
    raise _unsupported("semantic mismatch after splice; no lossless patch produced")
