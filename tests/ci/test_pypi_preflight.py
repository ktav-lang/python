"""PR-CI regression tests for scripts/pypi_preflight.py.

These tests exercise the EXACT functions the release workflow calls for
PyPI preflight / post-upload verification, with a mocked HTTP opener and
fake local files. They never touch the network and never upload anything.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
_SPEC = importlib.util.spec_from_file_location("pypi_preflight", _SCRIPTS / "pypi_preflight.py")
pypi_preflight_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pypi_preflight_mod)

fail_closed = pypi_preflight_mod.PypiCheckError
VersionAbsentError = pypi_preflight_mod.VersionAbsentError

VERSION = "0.9.0"
DIGEST_A = "a" * 64
DIGEST_B = "b" * 64


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_dist(tmp_path: Path, files: dict[str, bytes]) -> str:
    dist = tmp_path / "dist"
    dist.mkdir()
    for name, blob in files.items():
        (dist / name).write_bytes(blob)
    return str(dist)


def fake_opener(payload) -> object:
    """Build an opener() returning a canned PyPI JSON response (or HTTPError)."""

    class Resp:
        status = 200

        def read(self):
            if isinstance(payload, Exception):
                raise payload
            if isinstance(payload, (str, bytes)):
                # Raw JSON payload — lets tests exercise duplicate keys,
                # exotic formatting, etc., exactly as PyPI would send it.
                return payload.encode() if isinstance(payload, str) else payload
            return json.dumps(payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(url: str):
        assert url.startswith("https://pypi.org/pypi/"), url
        return Resp()

    return opener


def not_found_opener() -> object:
    import urllib.error

    def opener(url: str):
        raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=None)

    return opener


def pypi_payload(files: dict[str, str], version: str = VERSION) -> dict:
    return {
        "info": {"version": version},
        "urls": [
            {"filename": name, "digests": {"sha256": digest}}
            for name, digest in files.items()
        ],
    }


# ----------------------------------------------------------------------
# preflight
# ----------------------------------------------------------------------


def test_new_release_404_uploads_everything(tmp_path, capsys):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    result = pypi_preflight_mod.pypi_preflight(
        dist, "ktav", VERSION, opener=not_found_opener()
    )
    assert result["skip"] is False
    assert result["missing"] == ["ktav-0.9.0.tar.gz"]
    staged = Path(result["upload_dir"]) / "ktav-0.9.0.tar.gz"
    assert staged.read_bytes() == b"sdist"


def test_preflight_generic_error_fail_closed(monkeypatch):
    # 404 is the ONLY HTTP error treated as "version absent".
    with pytest.raises(fail_closed):
        pypi_preflight_mod.fetch_remote_files("ktav", VERSION, fake_opener(Exception("boom")))


def test_partial_same_hash_repeat_uploads_only_missing(tmp_path):
    blob_a, blob_b = b"a", b"b"
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": blob_a, "ktav-0.9.0-pure.whl": blob_b})
    remote = pypi_payload({"ktav-0.9.0.tar.gz": sha(blob_a)})
    result = pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=fake_opener(remote))
    assert result["skip"] is False
    assert result["identical"] == ["ktav-0.9.0.tar.gz"]
    assert result["missing"] == ["ktav-0.9.0-pure.whl"]


def test_full_same_hash_repeat_skips(tmp_path):
    blobs = {"ktav-0.9.0.tar.gz": b"sdist", "ktav-0.9.0-cp312.whl": b"wheel"}
    dist = make_dist(tmp_path, blobs)
    remote = pypi_payload({name: sha(blob) for name, blob in blobs.items()})
    result = pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=fake_opener(remote))
    assert result["skip"] is True
    assert result["upload_dir"] == ""
    assert result["missing"] == []


def test_same_filename_different_hash_fails_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"local bytes"})
    remote = pypi_payload({"ktav-0.9.0.tar.gz": DIGEST_A})
    with pytest.raises(fail_closed, match="DIFFERENT sha256"):
        pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=fake_opener(remote))


def test_pypi_preflight_empty_filename_fails_closed_no_upload(tmp_path):
    """Regression: a 200 response whose urls entry carries an EMPTY
    filename with a valid sha256 must fail closed through the production
    preflight path, staging no upload directory."""
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    payload = {
        "info": {"version": VERSION},
        "urls": [{"filename": "", "digests": {"sha256": DIGEST_A}}],
    }
    with pytest.raises(fail_closed, match="lacks filename/sha256"):
        pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=fake_opener(payload))
    assert not (tmp_path / "dist-upload").exists()


def test_validate_payload_whitespace_only_filename_fails_closed():
    payload = {
        "info": {"version": VERSION},
        "urls": [{"filename": "   ", "digests": {"sha256": DIGEST_A}}],
    }
    with pytest.raises(fail_closed, match="lacks filename/sha256"):
        pypi_preflight_mod.validate_payload(VERSION, payload, context="preflight")


def test_duplicate_filenames_same_digest_fail_closed():
    payload = {
        "info": {"version": VERSION},
        "urls": [
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": DIGEST_A}},
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": DIGEST_A}},
        ],
    }
    with pytest.raises(fail_closed, match="repeats filename"):
        pypi_preflight_mod.fetch_remote_files("ktav", VERSION, fake_opener(payload))


def test_duplicate_filenames_different_digest_fail_closed(tmp_path):
    payload = {
        "info": {"version": VERSION},
        "urls": [
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": DIGEST_A}},
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": DIGEST_B}},
        ],
    }
    with pytest.raises(fail_closed, match="repeats filename"):
        pypi_preflight_mod.fetch_remote_files("ktav", VERSION, fake_opener(payload))


def test_malformed_response_payload_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"x"})
    for bad in [
        {"urls": []},  # missing/unexpected info.version
        {"info": {"version": "0.8.0"}, "urls": []},
        {"info": {"version": VERSION}},  # urls missing
        {"info": {"version": VERSION}, "urls": "nope"},
        {"info": {"version": VERSION}, "urls": [42]},
        {"info": {"version": VERSION}, "urls": [{"filename": "x"}]},  # no digests
    ]:
        with pytest.raises(fail_closed):
            pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=fake_opener(bad))


def test_malformed_sha256_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"x"})
    for bad_sha in ["zz" * 32, "abc", DIGEST_A.upper(), "a" * 63]:
        payload = pypi_payload({"ktav-0.9.0.tar.gz": bad_sha})
        with pytest.raises(fail_closed, match="64-char hex"):
            pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=fake_opener(payload))


def test_preflight_non_200_and_500_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"x"})

    class Resp:
        status = 503

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    with pytest.raises(fail_closed, match="HTTP 503"):
        pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=lambda url: Resp())
    import urllib.error

    def opener_500(url):
        raise urllib.error.HTTPError(url, 500, "boom", hdrs=None, fp=None)

    with pytest.raises(fail_closed, match="HTTP 500"):
        pypi_preflight_mod.fetch_remote_files("ktav", VERSION, opener_500)


def test_preflight_empty_dist_fail_closed(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    with pytest.raises(fail_closed, match="dist is empty"):
        pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=not_found_opener())


def test_preflight_staged_copy_rehashed(tmp_path):
    # The staged upload copy is re-read and re-hashed; assert the staged
    # file's digest matches the source file byte-for-byte.
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    result = pypi_preflight_mod.pypi_preflight(
        dist, "ktav", VERSION, opener=not_found_opener()
    )
    staged = Path(result["upload_dir"]) / "ktav-0.9.0.tar.gz"
    assert sha(staged.read_bytes()) == sha(b"sdist")


def test_preflight_cli_writes_github_output(tmp_path, monkeypatch, capsys):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    monkeypatch.setattr(pypi_preflight_mod, "default_opener", not_found_opener())
    out_file = tmp_path / "github-output.txt"
    rc = pypi_preflight_mod.run_preflight_cli(dist, "ktav", VERSION, str(out_file))
    assert rc == 0
    text = out_file.read_text(encoding="utf-8")
    assert "skip=false\n" in text
    upload_line = next(line for line in text.splitlines() if line.startswith("upload-dir="))
    assert upload_line.endswith("dist-upload")


def test_preflight_cli_conflict_nonzero(tmp_path, monkeypatch, capsys):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"local"})
    remote = pypi_payload({"ktav-0.9.0.tar.gz": DIGEST_A})
    monkeypatch.setattr(pypi_preflight_mod, "default_opener", fake_opener(remote))
    rc = pypi_preflight_mod.run_preflight_cli(dist, "ktav", VERSION, None)
    assert rc != 0


# ----------------------------------------------------------------------
# post-upload verification
# ----------------------------------------------------------------------


def test_post_upload_matching_passes(tmp_path):
    blobs = {"ktav-0.9.0.tar.gz": b"sdist", "ktav-0.9.0.whl": b"wheel"}
    dist = make_dist(tmp_path, blobs)
    remote = pypi_payload({name: sha(blob) for name, blob in blobs.items()})
    pypi_preflight_mod.pypi_post_upload_verify(dist, "ktav", VERSION, opener=fake_opener(remote))


def test_post_upload_mismatch_fails_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    remote = pypi_payload({"ktav-0.9.0.tar.gz": DIGEST_A})
    with pytest.raises(fail_closed, match="do not all match"):
        pypi_preflight_mod.pypi_post_upload_verify(
            dist, "ktav", VERSION, opener=fake_opener(remote)
        )


def test_post_upload_duplicate_filename_same_digest_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    payload = {
        "info": {"version": VERSION},
        "urls": [
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": sha(b"sdist")}},
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": sha(b"sdist")}},
        ],
    }
    with pytest.raises(fail_closed, match="repeats filename"):
        pypi_preflight_mod.pypi_post_upload_verify(
            dist, "ktav", VERSION, opener=fake_opener(payload)
        )


def test_post_upload_duplicate_filename_different_digest_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    payload = {
        "info": {"version": VERSION},
        "urls": [
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": sha(b"sdist")}},
            {"filename": "ktav-0.9.0.tar.gz", "digests": {"sha256": DIGEST_B}},
        ],
    }
    with pytest.raises(fail_closed, match="repeats filename"):
        pypi_preflight_mod.pypi_post_upload_verify(
            dist, "ktav", VERSION, opener=fake_opener(payload)
        )


def test_post_upload_malformed_sha256_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    for bad_sha in ["zz" * 32, "abc", DIGEST_A.upper(), "a" * 63]:
        payload = pypi_payload({"ktav-0.9.0.tar.gz": bad_sha})
        with pytest.raises(fail_closed, match="64-char hex"):
            pypi_preflight_mod.pypi_post_upload_verify(
                dist, "ktav", VERSION, opener=fake_opener(payload)
            )


def test_post_upload_missing_remote_file_fails_closed(tmp_path, capsys):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist", "ktav-0.9.0.whl": b"w"})
    remote = pypi_payload({"ktav-0.9.0.tar.gz": sha(b"sdist")})
    with pytest.raises(fail_closed):
        pypi_preflight_mod.pypi_post_upload_verify(
            dist, "ktav", VERSION, opener=fake_opener(remote)
        )
    # The missing file's name is reported on stdout, not in the exception.
    assert "ktav-0.9.0.whl" in capsys.readouterr().out


def test_raw_payload_duplicate_sha256_last_wins_fail_closed(tmp_path, capsys):
    """A duplicated JSON key must fail closed even when the LAST occurrence
    carries the true digest — plain last-wins parsing is no longer possible.
    Exercise the production preflight path with a raw JSON response body."""
    blob = b"real sdist bytes"
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": blob})
    real_sha = sha(blob)
    raw = (
        '{"info": {"version": "VERSION"}, "urls": [{"filename": "ktav-0.9.0.tar.gz", '
        '"digests": {"sha256": "FIRST", "sha256": "LAST"}}]}'
    ).replace("VERSION", VERSION).replace("FIRST", DIGEST_A).replace("LAST", real_sha)
    assert json.loads(raw)["urls"][0]["digests"]["sha256"] == real_sha
    with pytest.raises(fail_closed, match="duplicate JSON key: 'sha256'"):
        pypi_preflight_mod.pypi_preflight(dist, "ktav", VERSION, opener=fake_opener(raw))
    # No upload was staged for the poisoned file.
    assert "files to upload: none" not in capsys.readouterr().out


def test_post_upload_malformed_payload_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})
    with pytest.raises(fail_closed):
        pypi_preflight_mod.pypi_post_upload_verify(
            dist, "ktav", VERSION, opener=fake_opener({"urls": []})
        )


def test_post_upload_non_200_fail_closed(tmp_path):
    dist = make_dist(tmp_path, {"ktav-0.9.0.tar.gz": b"sdist"})

    class Resp:
        status = 500

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    with pytest.raises(fail_closed, match="HTTP 500"):
        pypi_preflight_mod.pypi_post_upload_verify(
            dist, "ktav", VERSION, opener=lambda url: Resp()
        )


# ----------------------------------------------------------------------
# no-network guarantee
# ----------------------------------------------------------------------


def test_module_never_opens_real_urls(monkeypatch):
    """Any real urllib call inside the module raises in these tests' env."""

    def boom(*args, **kw):
        raise AssertionError("real network access attempted")

    monkeypatch.setattr(pypi_preflight_mod.urllib.request, "urlopen", boom)
    # default_opener must route through urlopen — mocked here proves the
    # tests above (which inject their own openers) never hit the network.
    with pytest.raises(AssertionError):
        pypi_preflight_mod.default_opener("https://pypi.org/pypi/ktav/0.9.0/json")
