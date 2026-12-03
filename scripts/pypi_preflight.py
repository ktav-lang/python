#!/usr/bin/env python3
"""Single implementation of the production PyPI release checks.

This module implements the PyPI preflight / post-upload checks and the
out-of-checkout sdist consumer probe, and is the ONLY source of that logic:

* the release workflow (``release.yml``) calls the CLI entry points
  (``preflight``, ``post-upload``, ``consumer-probe``) — no inline copies;
* PR CI (``CI.yml``) unit-tests the same functions with mocked HTTP
  openers and fake local files — no real PyPI requests, no uploads.

Every remote condition that is not "version absent from PyPI" fails
closed: the caller must abort instead of guessing that an upload is safe.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

DEFAULT_PROJECT = "ktav"
PYPI_TIMEOUT = 30
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


class PypiCheckError(Exception):
    """Fail-closed condition: refuse to continue the release."""


class VersionAbsentError(Exception):
    """PyPI answered 404 — the version is not published yet (safe)."""


# ----------------------------------------------------------------------
# HTTP plumbing (injected so unit tests never touch the network)
# ----------------------------------------------------------------------

Opener = Callable[[str], object]


def default_opener(url: str):
    """Open ``url`` with a fixed User-Agent and the shared PyPI timeout."""
    req = urllib.request.Request(url, headers={"User-Agent": "ktav-release-check"})
    return urllib.request.urlopen(req, timeout=PYPI_TIMEOUT)


def _read_json(opener: Opener, url: str, not_found_is_absent: bool) -> dict:
    """Fetch ``url`` and return the parsed JSON payload.

    With ``not_found_is_absent`` a 404 maps to :class:`VersionAbsentError`
    ("new release"); any other HTTP error or payload problem fails closed.
    """
    try:
        with opener(url) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise PypiCheckError(
                    f"PyPI API returned HTTP {status}; refusing to continue (fail closed)"
                )
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        if not_found_is_absent and exc.code == 404:
            raise VersionAbsentError(f"{url}: HTTP 404 (version absent)") from exc
        raise PypiCheckError(
            f"PyPI API request failed with HTTP {exc.code}; refusing to continue (fail closed)"
        ) from exc
    except VersionAbsentError:
        raise
    except PypiCheckError:
        raise
    except Exception as exc:  # network/socket/protocol problems
        raise PypiCheckError(
            f"PyPI API request failed ({exc!r}); refusing to continue (fail closed)"
        ) from exc

    def _no_duplicate_keys(pairs):
        seen = set()
        out = {}
        for key, value in pairs:
            if key in seen:
                raise ValueError(f"duplicate JSON key: {key!r}")
            seen.add(key)
            out[key] = value
        return out

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
    except Exception as exc:
        raise PypiCheckError(
            f"PyPI API response is not valid JSON ({exc!r}); fail closed"
        ) from exc
    if not isinstance(data, dict):
        raise PypiCheckError("PyPI API response is not a JSON object; fail closed")
    return data


def validate_payload(version: str, data: dict, *, context: str = "") -> dict[str, str]:
    """Fail-closed validation of a PyPI JSON payload; returns name -> sha256.

    A 200 response that does not carry the expected version and a
    well-formed ``urls`` list with unique, non-empty filenames and
    64-hex sha256
    digests must NEVER be read as "files are absent / verification ok".
    """
    prefix = f"{context}: " if context else ""
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, dict) or info.get("version") != version:
        raise PypiCheckError(
            f"{prefix}PyPI API response has unexpected/missing version info; fail closed"
        )
    urls = data.get("urls")
    if not isinstance(urls, list):
        raise PypiCheckError(f"{prefix}PyPI API response has malformed 'urls'; fail closed")
    remote: dict[str, str] = {}
    for entry in urls:
        if not isinstance(entry, dict):
            raise PypiCheckError(f"{prefix}PyPI API 'urls' contains a malformed entry; fail closed")
        name = entry.get("filename")
        digests = entry.get("digests")
        sha = digests.get("sha256") if isinstance(digests, dict) else None
        if (
            not isinstance(name, str)
            or not isinstance(sha, str)
            or not sha
            or not name.strip()
        ):
            raise PypiCheckError(
                f"{prefix}PyPI API 'urls' entry lacks filename/sha256 ({entry!r}); fail closed"
            )
        if not _SHA256_RE.fullmatch(sha):
            raise PypiCheckError(
                f"{prefix}PyPI API sha256 for {name!r} is not a 64-char hex digest "
                f"({sha!r}); fail closed"
            )
        # A repeated filename means PyPI reports the same distribution
        # twice — ambiguous state; fail closed even when both entries
        # carry the same digest.
        if name in remote:
            raise PypiCheckError(
                f"{prefix}PyPI API 'urls' repeats filename {name!r}; fail closed"
            )
        remote[name] = sha
    return remote


def fetch_remote_files(project: str, version: str, opener: Opener) -> dict[str, str]:
    """Return filename -> sha256 for ``version`` on PyPI.

    Raises :class:`VersionAbsentError` when PyPI answers 404 (new release).
    """
    url = f"https://pypi.org/pypi/{project}/{version}/json"
    data = _read_json(opener, url, not_found_is_absent=True)
    return validate_payload(version, data, context="preflight")


# ----------------------------------------------------------------------
# Local dist helpers
# ----------------------------------------------------------------------


def hash_dist_dir(dist: str) -> dict[str, str]:
    """Return filename -> sha256 for every file in ``dist``."""
    dist_path = Path(dist)
    files = sorted(p.name for p in dist_path.iterdir() if p.is_file())
    if not files:
        raise PypiCheckError("dist is empty; nothing to publish")
    local: dict[str, str] = {}
    for name in files:
        with (dist_path / name).open("rb") as fh:
            local[name] = hashlib.sha256(fh.read()).hexdigest()
    for name, digest in sorted(local.items()):
        print(f"local {name} sha256={digest}")
    return local


# ----------------------------------------------------------------------
# Preflight (hash-checked idempotency, fail closed)
# ----------------------------------------------------------------------


def pypi_preflight(
    dist: str,
    project: str,
    version: str,
    opener: Opener | None = None,
) -> dict[str, object]:
    """Compare local ``dist`` files against PyPI and decide what to upload.

    Returns ``{"skip": bool, "upload_dir": str, "missing": [...],
    "identical": [...]}``. Stages only missing files into a fresh
    ``dist-upload`` directory, re-hashing each staged copy.
    """
    if opener is None:
        opener = default_opener
    local = hash_dist_dir(dist)
    try:
        remote = fetch_remote_files(project, version, opener)
    except VersionAbsentError:
        print(f"{project} {version} is absent from PyPI (new release)")
        remote = {}

    mismatched = [n for n in sorted(local) if n in remote and remote[n] != local[n]]
    if mismatched:
        for n in mismatched:
            print(f"CONFLICT {n}: local sha256={local[n]} remote sha256={remote[n]}")
        raise PypiCheckError(
            "PyPI already has file(s) with a DIFFERENT sha256 for the same "
            "distribution names; refusing to overwrite or skip (fail closed). "
            "The release must be stopped and investigated."
        )

    # Sibling of the dist directory ("dist-upload" next to "dist" in the
    # release workflow); keeps parallel/unit-test runs isolated.
    upload_dir = Path(dist).resolve().parent / "dist-upload"
    missing = [n for n in sorted(local) if n not in remote]
    upload_dir.mkdir(exist_ok=False)
    for n in missing:
        src = Path(dist) / n
        dst = upload_dir / n
        with Path(src).open("rb") as fin, Path(dst).open("wb") as fout:
            fout.write(fin.read())
        with Path(dst).open("rb") as fh:
            copied = hashlib.sha256(fh.read()).hexdigest()
        if copied != local[n]:
            raise PypiCheckError(f"staged copy of {n} changed sha256; fail closed")

    identical = sorted(n for n in local if n in remote)
    skip = not missing
    print(f"identical files already on PyPI: {identical or 'none'}")
    print(f"files to upload: {missing or 'none (full set already on PyPI)'}")
    print(f"skip-upload={str(skip).lower()} upload-dir={upload_dir if missing else '-'}")
    return {
        "skip": skip,
        "upload_dir": str(upload_dir) if missing else "",
        "missing": missing,
        "identical": identical,
    }


def run_preflight_cli(dist: str, project: str, version: str, output_path: str | None) -> int:
    """CLI wrapper used by the release workflow."""
    try:
        result = pypi_preflight(dist, project, version)
    except VersionAbsentError as exc:  # defensive; preflight treats it as new release
        print(f"unexpected VersionAbsentError: {exc}", file=sys.stderr)
        return 1
    except PypiCheckError as exc:
        print(f"PyPI pre-flight FAILED (fail closed): {exc}", file=sys.stderr)
        return 1
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as out:
            out.write(f"skip={str(result['skip']).lower()}\n")
            out.write(f"upload-dir={result['upload_dir']}\n")
    return 0


# ----------------------------------------------------------------------
# Post-upload verification of every published digest
# ----------------------------------------------------------------------


def pypi_post_upload_verify(
    dist: str,
    project: str,
    version: str,
    opener: Opener | None = None,
) -> None:
    """Verify every local dist file matches PyPI's recorded sha256."""
    if opener is None:
        opener = default_opener
    url = f"https://pypi.org/pypi/{project}/{version}/json"
    data = _read_json(opener, url, not_found_is_absent=False)
    remote = validate_payload(version, data, context="post-upload")
    failed = []
    for entry in sorted(Path(dist).iterdir()):
        with entry.open("rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
        name = entry.name
        if remote.get(name) != digest:
            failed.append((name, digest, remote.get(name)))
    if failed:
        for name, local_sha, remote_sha in failed:
            print(f"MISMATCH {name}: local={local_sha} remote={remote_sha}")
        raise PypiCheckError(
            "uploaded files do not all match PyPI's recorded sha256; fail closed"
        )
    print("all uploaded files verified byte-identical on PyPI by sha256")


def run_post_upload_cli(dist: str, project: str, version: str) -> int:
    """CLI wrapper: verify every uploaded file; exit nonzero on failure."""
    try:
        pypi_post_upload_verify(dist, project, version)
    except PypiCheckError as exc:
        print(f"PyPI post-upload verification FAILED (fail closed): {exc}", file=sys.stderr)
        return 1
    return 0


# ----------------------------------------------------------------------
# Consumer probe: install the EXACT built sdist in a clean venv OUTSIDE
# the checkout, then prove the installed package resolves from the venv.
# Used identically by the release sdist job and the PR CI job.
# ----------------------------------------------------------------------

_PROBE_SNIPPET = r"""
import importlib.machinery
import json
import sys

import ktav
import ktav._core

version = sys.argv[1]
venv_marker = sys.argv[2]

assert ktav.__version__ == version, ktav.__version__
# Package and compiled core must BOTH resolve inside the scratch venv,
# proving no checkout path leaked into sys.path.
assert venv_marker in ktav.__file__, ktav.__file__
assert venv_marker in ktav._core.__file__, ktav._core.__file__
# The native backend must actually be present: a source-edit must not be
# passable through the pure-Python fallback.
has_core = getattr(ktav, "_HAS_CORE", None)
assert has_core is True, f"_HAS_CORE={has_core!r} (pure fallback active?)"
core_file = ktav._core.__file__
suffixes = importlib.machinery.EXTENSION_SUFFIXES
assert any(core_file.endswith(s) for s in suffixes), (
    f"ktav._core is not a compiled extension: {core_file!r}"
)
print(f"native core extension verified: {core_file}")
# Real source-edit round trip through the installed package, matching
# tests/edit/test_native_pin.py:38 exactly (byte-identical result).
out = ktav.edit_value("a: 1\n", "a", 2)
assert out == "a: 2\n", out
print(json.dumps({
    "version": ktav.__version__,
    "ktav": ktav.__file__,
    "core": ktav._core.__file__,
    "edit_value": out,
}))
"""


def consumer_probe(
    sdist: str,
    version: str,
    scratch: str | None = None,
    runner: Callable[..., object] = subprocess.run,
) -> dict[str, str]:
    """Verify the native package installed from ``sdist`` outside the checkout.

    The venv directory name (``venv-sdist``) is asserted against
    ``ktav.__file__`` so a checkout path leak fails the probe.
    """
    sdist = Path(sdist).resolve()
    if not sdist.is_file():
        raise PypiCheckError(f"consumer probe: missing sdist {sdist}")
    if scratch is None:
        import tempfile

        scratch = Path(tempfile.mkdtemp(prefix="ktav-consumer-"))
    scratch = Path(scratch).resolve()
    python = sys.executable
    venv_dir = scratch / "venv-sdist"
    marker = "venv-sdist"

    def run(cmd, **kw):
        print(f"probe: {' '.join(str(part) for part in cmd)}")
        result = runner(cmd, **kw)
        if getattr(result, "returncode", 0) != 0:
            raise PypiCheckError(
                f"consumer probe step failed ({cmd[0]}): "
                f"{getattr(result, 'stderr', '') or getattr(result, 'stdout', '')}"
            )
        return result

    run([python, "-m", "venv", str(venv_dir)])
    venv_python = venv_dir / ("Scripts" if os.name == "nt" else "bin") / "python"
    run([venv_python, "-m", "pip", "install", "--upgrade", "pip"])
    # ktav can ONLY come from the sdist file path — never from the
    # checkout as a package source.
    run([venv_python, "-m", "pip", "install", sdist])
    probe = run(
        [venv_python, "-c", _PROBE_SNIPPET, version, marker],
        capture_output=True,
        text=True,
    )
    print(probe.stdout)
    return {"stdout": probe.stdout, "venv": str(venv_dir)}


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and dispatch to the selected subcommand."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["preflight", "post-upload", "consumer-probe"])
    parser.add_argument("--dist", default="dist")
    parser.add_argument("--project", default=DEFAULT_PROJECT)
    parser.add_argument("--version", required=True)
    parser.add_argument("--sdist", help="consumer-probe only: path to the sdist tarball")
    parser.add_argument(
        "--scratch", help="consumer-probe only: scratch directory (default: mkdtemp)"
    )
    parser.add_argument("--output", help="preflight only: GitHub outputs file to append to")
    args = parser.parse_args(argv)

    if args.command == "preflight":
        return run_preflight_cli(args.dist, args.project, args.version, args.output)
    if args.command == "post-upload":
        return run_post_upload_cli(args.dist, args.project, args.version)
    if not args.sdist:
        parser.error("consumer-probe requires --sdist")
    try:
        consumer_probe(args.sdist, args.version, scratch=args.scratch)
    except PypiCheckError as exc:
        print(f"consumer probe FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
