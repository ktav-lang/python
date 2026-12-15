"""Fail-closed Rust provenance check for release builds.

Check the exact Cargo requirement, registry and published crate checksum.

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
CORE_SHA256 = "5ed1219a040fa93ca1071085fd6660c94912fa911de7125ae01e2a1ca8f51257"
DEFAULT_CORE_VERSION = "0.9.0"
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"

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

    deps = manifest.get("dependencies", {})
    ktav = deps.get("ktav") if isinstance(deps, dict) else None
    if ktav != {"version": f"={args.expect_core_version}"}:
        die(f"Cargo.toml ktav dependency must pin the exact registry version, got {ktav!r}")

    lock = load_toml(args.cargo_lock)
    entries = [p for p in lock.get("package", []) if p.get("name") == "ktav"]
    if len(entries) != 1:
        die(f"Cargo.lock has {len(entries)} ktav [[package]] entries, expected exactly 1")
    entry = entries[0]
    if entry.get("source") != REGISTRY:
        die(f"Cargo.lock ktav source {entry.get('source')!r} != {REGISTRY!r}")
    if entry.get("checksum") != CORE_SHA256:
        die("Cargo.lock ktav checksum mismatch")
    if entry.get("version") != args.expect_core_version:
        die(f"Cargo.lock ktav version {entry.get('version')!r} != {args.expect_core_version!r}")

    print(
        "rust provenance OK: "
        f"package version {args.expect_version}, "
        f"ktav core pinned to {REGISTRY}, "
        f"lock resolves ktav {args.expect_core_version} from that pinned source"
    )


if __name__ == "__main__":
    main()
