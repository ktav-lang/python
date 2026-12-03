"""Negative regressions for scripts/check_rust_provenance.py.

Runs the checker as a subprocess against hand-written fixture manifests
and locks under pytest tmp_path; no repo files are read or mutated.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_rust_provenance.py"

VERSION = "0.9.0"
REV = "c1d569f60b7f64fe94b5f022082a52c0bcac194e"
URL = "https://github.com/ktav-lang/rust"
LOCK_SOURCE = f"git+{URL}?rev={REV}#{REV}"


def manifest_text(
    version: str = VERSION,
    rev: str | None = REV,
    git: str | None = URL,
) -> str:
    dep = "ktav"
    if git is not None or rev is not None:
        inner = ", ".join(
            part
            for part in (
                f'git = "{git}"' if git is not None else None,
                f'rev = "{rev}"' if rev is not None else None,
            )
            if part is not None
        )
        dep = f"ktav = {{ {inner} }}"
    return f'[package]\nname = "ktav-workspace"\nversion = "{version}"\n\n[dependencies]\n{dep}\n'


def lock_text(
    version: str = "0.9.0",
    source: str = LOCK_SOURCE,
) -> str:
    return (
        'version = 4\n\n[[package]]\nname = "ktav"\n'
        f'version = "{version}"\nsource = "{source}"\n'
    )


def run_checker(tmp_path: Path, manifest: str, lock: str | None, rev: str = REV):
    m = tmp_path / "Cargo.toml"
    m.write_text(manifest, encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), "--cargo-manifest", str(m), "--expect-rev", rev]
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
    r = run_checker(
        tmp_path,
        manifest_text(),
        lock_text(source=f"git+{URL}?rev={REV}#{'f' * 40}"),
    )
    assert r.returncode != 0


def test_registry_source_fails(tmp_path: Path) -> None:
    r = run_checker(
        tmp_path,
        manifest_text(),
        lock_text(source="registry+https://github.com/rust-lang/crates.io-index"),
    )
    assert r.returncode != 0


def test_wrong_manifest_rev_fails(tmp_path: Path) -> None:
    r = run_checker(tmp_path, manifest_text(rev="a" * 40), lock_text(), rev="a" * 40)
    assert r.returncode != 0


def test_wrong_expected_rev_fails(tmp_path: Path) -> None:
    r = run_checker(tmp_path, manifest_text(), lock_text(), rev="b" * 40)
    assert r.returncode != 0


def test_wrong_git_url_fails(tmp_path: Path) -> None:
    r = run_checker(
        tmp_path,
        manifest_text(git="https://github.com/ktav-lang/rust-private"),
        lock_text(),
    )
    assert r.returncode != 0


def test_dependency_without_rev_fails(tmp_path: Path) -> None:
    r = run_checker(tmp_path, manifest_text(rev=None), lock_text())
    assert r.returncode != 0


def test_dependency_as_plain_requirement_fails(tmp_path: Path) -> None:
    text = (
        f'[package]\nname = "ktav-workspace"\nversion = "{VERSION}"\n\n'
        '[dependencies]\nktav = ">=0.9.0, <0.10"\n'
    )
    r = run_checker(tmp_path, text, lock_text())
    assert r.returncode != 0


def test_manifest_without_package_version_fails(tmp_path: Path) -> None:
    text = (
        '[package]\nname = "ktav-workspace"\n\n'
        f'[dependencies]\nktav = {{ git = "{URL}", rev = "{REV}" }}\n'
    )
    r = run_checker(tmp_path, text, lock_text())
    assert r.returncode != 0


def test_wrong_package_version_fails(tmp_path: Path) -> None:
    r = run_checker(tmp_path, manifest_text(version="0.9.1"), lock_text())
    assert r.returncode != 0
