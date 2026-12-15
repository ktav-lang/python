"""Negative regressions for scripts/check_rust_provenance.py.

Runs the checker as a subprocess against hand-written fixture manifests
and locks under pytest tmp_path; no repo files are read or mutated.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_rust_provenance.py"

VERSION = "0.9.0"
CHECKSUM = "5ed1219a040fa93ca1071085fd6660c94912fa911de7125ae01e2a1ca8f51257"
LOCK_SOURCE = "registry+https://github.com/rust-lang/crates.io-index"


def manifest_text(version: str = VERSION, dep: str = 'version = "0.9.*"') -> str:
    return (
        f'[package]\nname = "ktav-workspace"\nversion = "{version}"\n\n'
        f"[dependencies]\nktav = {{ {dep} }}\n"
    )


def lock_text(version: str = VERSION, source: str = LOCK_SOURCE) -> str:
    return (
        f'version = 4\n\n[[package]]\nname = "ktav"\nversion = "{version}"\n'
        f'source = "{source}"\nchecksum = "{CHECKSUM}"\n'
    )


def run_checker(tmp_path: Path, manifest: str, lock: str | None):
    m = tmp_path / "Cargo.toml"
    m.write_text(manifest, encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), "--cargo-manifest", str(m)]
    if lock is None:
        cmd += ["--cargo-lock", str(tmp_path / "Cargo.lock")]
    else:
        lp = tmp_path / "Cargo.lock"
        lp.write_text(lock, encoding="utf-8")
        cmd += ["--cargo-lock", str(lp)]
    return subprocess.run(cmd, capture_output=True)


def test_valid_fixture_passes(tmp_path: Path) -> None:
    assert run_checker(tmp_path, manifest_text(), lock_text()).returncode == 0


def test_missing_lock_fails(tmp_path: Path) -> None:
    r = run_checker(tmp_path, manifest_text(), None)
    assert r.returncode != 0
    assert b"Cargo.lock" in r.stderr


def test_wrong_lock_version_fails(tmp_path: Path) -> None:
    r = run_checker(tmp_path, manifest_text(), lock_text(version="0.9.1"))
    assert r.returncode != 0


def test_wrong_lock_source_fails(tmp_path: Path) -> None:
    for source in ("git+https://github.com/ktav-lang/rust", "registry+https://example.org"):
        r = run_checker(tmp_path, manifest_text(), lock_text(source=source))
        assert r.returncode != 0
        assert b"source" in r.stderr


def test_invalid_checksum_fails(tmp_path: Path) -> None:
    for lock in (lock_text().replace(CHECKSUM, "0" * 64), lock_text().split("checksum")[0]):
        r = run_checker(tmp_path, manifest_text(), lock)
        assert r.returncode != 0
        assert b"checksum" in r.stderr


def test_duplicate_core_fails(tmp_path: Path) -> None:
    lock = lock_text() + lock_text().split("\n", 1)[1]
    r = run_checker(tmp_path, manifest_text(), lock)
    assert r.returncode != 0
    assert b"expected exactly 1" in r.stderr


def test_wrong_dependency_fails(tmp_path: Path) -> None:
    for dep in (
        'version = "=0.9.0"',
        'version = "0.10.*"',
        'version = "=0.9.1"',
        'version = "0.9.*", git = "https://github.com/ktav-lang/rust"',
        'version = "0.9.*", path = "../rust"',
        'version = "0.9.*", registry = "other"',
    ):
        r = run_checker(tmp_path, manifest_text(dep=dep), lock_text())
        assert r.returncode != 0
        assert b"dependency" in r.stderr


def test_dependency_as_plain_requirement_fails(tmp_path: Path) -> None:
    text = (
        f'[package]\nname = "ktav-workspace"\nversion = "{VERSION}"\n\n'
        '[dependencies]\nktav = ">=0.9.0, <0.10"\n'
    )
    r = run_checker(tmp_path, text, lock_text())
    assert r.returncode != 0


def test_manifest_without_package_version_fails(tmp_path: Path) -> None:
    text = manifest_text().replace(f'version = "{VERSION}"\n', "")
    r = run_checker(tmp_path, text, lock_text())
    assert r.returncode != 0


def test_wrong_package_version_fails(tmp_path: Path) -> None:
    r = run_checker(tmp_path, manifest_text(version="0.9.1"), lock_text())
    assert r.returncode != 0
