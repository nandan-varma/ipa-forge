# SPDX-License-Identifier: GPL-3.0-or-later
"""IPA extraction and repackaging.

Uses the platform `zip`/`unzip` CLI tools rather than Python's `zipfile`
module because Apple bundles routinely contain symlinks (e.g.
`Foo.framework/Foo -> Versions/Current/Foo`), and `zip -y` / `unzip` round-trip
those correctly while `zipfile` does not preserve them by default.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from ipa_forge.bundle.inventory import build_inventory
from ipa_forge.bundle.models import AppBundle
from ipa_forge.bundle.plist import read_plist, validate_info_plist


def _run_archive_command(args: list[str], *, cwd: Path | None = None) -> None:
    """Keep native diagnostics out of command stdout, including JSON output."""
    try:
        subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or e.stdout or "no diagnostic output").strip()
        raise OSError(f"{args[0]} failed (exit {e.returncode}): {detail}") from e


def extract_ipa(ipa_path: Path, dest_dir: Path) -> Path:
    """Extract ipa_path into dest_dir. Returns the path to Payload/<App>.app.

    Structural validation of the archive itself is a separate stage
    (validators/ipa_validator.py) run by the pipeline before this is called;
    here we only require the extraction to yield exactly one Payload/*.app.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    _run_archive_command(["unzip", "-qq", "-o", str(ipa_path.resolve()), "-d", str(dest_dir.resolve())])
    payload_dir = dest_dir / "Payload"
    if not payload_dir.is_dir():
        raise FileNotFoundError(f"no Payload/ directory found under {dest_dir}")
    apps = [p for p in payload_dir.iterdir() if p.is_dir() and p.name.endswith(".app")]
    if len(apps) != 1:
        raise FileNotFoundError(f"expected exactly one Payload/*.app bundle under {payload_dir}, found {len(apps)}")
    return apps[0]


def repack_ipa(extraction_root: Path, output_path: Path) -> Path:
    """Zip extraction_root/Payload back into a standard-structure .ipa at output_path."""
    payload_dir = extraction_root / "Payload"
    if not payload_dir.is_dir():
        raise FileNotFoundError(f"No Payload/ directory under {extraction_root}")
    # zip runs inside extraction_root; resolve the destination in the caller's
    # working directory before changing cwd.
    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    tmp_path.unlink(missing_ok=True)
    try:
        _run_archive_command(["zip", "-qq", "-r", "-y", str(tmp_path), "Payload"], cwd=extraction_root)
        tmp_path.replace(output_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return output_path


def validate_and_extract(ipa: Path, dest: Path) -> Path:
    """Structure-validate (pipeline stage 1), then extract. Raises ValueError
    on malformed input; the neutral home shared by the GUI and CLI."""
    from ipa_forge.validators.ipa_validator import IpaValidationError, validate_ipa_structure

    try:
        validate_ipa_structure(ipa)
    except IpaValidationError as e:
        raise ValueError(str(e)) from e
    return extract_ipa(ipa, dest)


def load_bundle(app_path: Path) -> AppBundle:
    """Build an AppBundle model (with full inventory) from an already-extracted .app."""
    info_plist_path = app_path / "Info.plist"
    info_plist = read_plist(info_plist_path)
    validate_info_plist(info_plist)

    bundle = AppBundle(
        root=app_path,
        extraction_root=app_path.parent.parent,
        info_plist=info_plist,
        bundle_id=info_plist["CFBundleIdentifier"],
        version=info_plist.get("CFBundleShortVersionString", ""),
        build=info_plist.get("CFBundleVersion", ""),
    )
    bundle.executables = build_inventory(bundle)
    return bundle
