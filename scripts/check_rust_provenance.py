"""Fail-closed Rust provenance check for release builds.

Proves, from the workspace alone, that a native build compiles against
the immutable pinned ``ktav`` core from ktav-lang/rust: the workspace
``Cargo.toml`` pins the expected package version and the exact core
git rev, and a generated ``Cargo.lock`` resolves ktav from that same
pinned git source at the expected core version. The rev IS the core's
identity — a crates.io checksum does not exist for a git source and is
deliberately not asserted. Deliberately does NOT read any Python
``__version__`` — the Rust core version is proven from the lock, not
from host claims.

No writes, no network, no subprocess. Stdlib on Python 3.11+; Python 3.9/3.10
tooling uses the ``tomli`` backport.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

DEFAULT_VERSION = "0.9.0"
DEFAULT_REV = "c1d569f60b7f64fe94b5f022082a52c0bcac194e"
DEFAULT_CORE_VERSION = "0.9.0"
REPO_URL = "https://github.com/ktav-lang/rust"

REPO = Path(__file__).resolve().parent.parent


def die(reason: str) -> None:
    """Print a one-line failure reason and exit non-zero."""
    print(f"rust provenance check FAILED: {reason}", file=sys.stderr)
    raise SystemExit(1)


def load_toml(path: Path) -> dict:
    """Parse a TOML file, failing closed."""
    if not path.is_file():
        die(f"{path.name} not found ({path.parent})")
    with path.open("rb") as fh:
        return tomllib.load(fh)


def main() -> None:
    """Run all checks; print what was verified on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-version", default=DEFAULT_VERSION)
    parser.add_argument("--expect-rev", default=DEFAULT_REV)
    parser.add_argument("--expect-core-version", default=DEFAULT_CORE_VERSION)
    parser.add_argument("--cargo-manifest", type=Path, default=REPO / "Cargo.toml")
    parser.add_argument("--cargo-lock", type=Path, default=REPO / "Cargo.lock")
    args = parser.parse_args()

    # 1. [package] version in the workspace Cargo.toml.
    manifest = load_toml(args.cargo_manifest)
    package = manifest.get("package")
    if not isinstance(package, dict) or "version" not in package:
        die("Cargo.toml has no [package] version")
    if package["version"] != args.expect_version:
        die(f"Cargo.toml package version {package['version']!r} != {args.expect_version!r}")

    # 2. The ktav dependency must be the immutable git pin at the exact rev.
    deps = manifest.get("dependencies", {})
    ktav = deps.get("ktav") if isinstance(deps, dict) else None
    if not isinstance(ktav, dict):
        die("Cargo.toml has no inline-table ktav dependency")
    git = ktav.get("git")
    rev = ktav.get("rev")
    if git != REPO_URL:
        die(f"Cargo.toml ktav git URL {git!r} != {REPO_URL!r}")
    if rev != args.expect_rev:
        die(f"Cargo.toml ktav rev {rev!r} != {args.expect_rev!r}")

    # 3. Cargo.lock resolves ktav from that same pinned git source.
    lock = load_toml(args.cargo_lock)
    entries = [p for p in lock.get("package", []) if p.get("name") == "ktav"]
    if len(entries) != 1:
        die(f"Cargo.lock has {len(entries)} ktav [[package]] entries, expected exactly 1")
    entry = entries[0]
    expected_source = f"git+{REPO_URL}?rev={args.expect_rev}#{args.expect_rev}"
    if entry.get("source") != expected_source:
        die(f"Cargo.lock ktav source {entry.get('source')!r} != {expected_source!r}")
    if entry.get("version") != args.expect_core_version:
        die(f"Cargo.lock ktav version {entry.get('version')!r} != {args.expect_core_version!r}")

    print(
        "rust provenance OK: "
        f"package version {args.expect_version}, "
        f"ktav core pinned to {REPO_URL}@{args.expect_rev}, "
        f"lock resolves ktav {args.expect_core_version} from that pinned source"
    )


if __name__ == "__main__":
    main()
