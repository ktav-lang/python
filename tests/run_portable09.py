import json
import sys
from pathlib import Path

import ktav.pure as pure
import pytest


def revive(obj):
    if list(obj) == ["$i"]:
        return int(obj["$i"])
    if list(obj) == ["$f"]:
        return float(obj["$f"])
    return obj


def ordered(actual, expected):
    assert type(actual) is type(expected)
    if isinstance(expected, dict):
        assert list(actual) == list(expected)
        for key, value in expected.items():
            ordered(actual[key], value)
    elif isinstance(expected, list):
        assert len(actual) == len(expected)
        for i, item in enumerate(expected):
            ordered(actual[i], item)
    else:
        assert actual == expected


def run(op, src, path, wire, want, keys):
    arg = json.loads(wire, object_hook=revive)
    if op in ("edit", "insert", "remove", "rename"):
        name = "rename_key" if op == "rename" else op + "_value"
        args = [] if op == "remove" else [arg]
        actual = getattr(pure, name)(src, path, *args)
        assert actual == want, (name, actual, want)
        segmented = getattr(pure, name + "_segments")(src, keys, *args)
        assert segmented == want, (name + "_segments", segmented, want)
    elif op in ("transition", "expand"):
        got = pure.edit_value(src, path, arg)
        ordered(pure.loads(got), pure.loads(want))
        if op == "expand":
            assert "cfg: {\n" in got
        else:
            assert got.startswith(keys[0])
            assert got.endswith(keys[1])
            if src == want:
                assert got == src
    elif op == "unsupported":
        with pytest.raises(pure.KtavUnsupportedError):
            pure.edit_value(src, path, arg)
    elif op == "escape":
        with pytest.raises(pure.KtavDecodeError) as caught:
            pure.loads(src)
        assert caught.value.error == "BadEscapeSequence"
        assert caught.value.span == {"start": int(path), "end": int(want)}
    elif op == "writer":
        with pytest.raises(pure.KtavEncodeError) as caught:
            pure.dumps(arg)
        assert caught.value.reason == path
        assert caught.value.path == keys
    elif op == "format":
        assert pure.format(src) == want
    elif op == "trivia":
        assert (pure.format(src) != pure.canonical_from_source(src)) == (want == "true")
    elif op == "utf8":
        with pytest.raises(pure.KtavDecodeError) as caught:
            pure.loads(bytes(arg))
        assert caught.value.error == "InvalidUtf8"
    elif op == "invalid":
        with pytest.raises(pure.KtavDecodeError):
            pure.loads(src)
    elif op == "value":
        ordered(pure.loads(src), arg)
    elif op in ("roundtrip", "document"):
        value = pure.loads(src) if op == "document" else arg
        ordered(pure.loads(pure.dumps(value)), value)
    else:
        raise ValueError(op)


def check(index, row):
    try:
        run(*row)
    except Exception as exc:
        return f"case {index}: {row!r}: {exc!r}"
    return None


if __name__ == "__main__":
    rows = json.loads(Path(sys.argv[1]).read_bytes())
    assert len(rows) == 1577
    failures = [error for i, row in enumerate(rows) if (error := check(i, row))]
    if failures:
        raise AssertionError(chr(10).join(failures))
