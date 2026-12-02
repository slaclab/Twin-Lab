"""Durable artifact storage and explicit migration from checkout-local stores."""

from __future__ import annotations

import json
import re
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Any, TypedDict

from .artifacts import (
    _validate_reference,
    archive_installed_bundle,
    install_bundle,
    retain_archive,
    verify_bundle,
)
from .paths import storage_root


class MigrationResult(TypedDict):
    bundle_id: str
    source: str
    installed: str
    archive: str
    reference: str
    source_preserved: bool


def _save_recovery_reference(reference: dict[str, Any], root: Path) -> Path:
    from .collision_artifacts import write_reference

    destination = root / "references" / f"{reference['bundle_id']}.json"
    recovery = {
        **reference,
        "url": (root / "archives" / f"{reference['sha256']}.tar.gz").as_uri(),
    }
    if destination.is_symlink():
        raise ValueError("Recovery reference must not be a symlink")
    if destination.exists():
        existing = json.loads(destination.read_text(encoding="utf-8"))
        if not isinstance(existing, dict):
            raise ValueError("Invalid saved recovery reference")
        _validate_reference(existing)
        if any(existing.get(key) != recovery.get(key) for key in ("bundle_id", "inputs")):
            raise ValueError("An existing recovery reference cannot be rebound")
    write_reference(destination, recovery)
    return destination


def resolve_bundle(
    reference: dict[str, Any],
    *,
    legacy_store: Path,
    store: Path | None = None,
    offline: bool = False,
) -> Path:
    """Prefer durable data, with an explicitly announced, verified legacy fallback."""
    if store is not None:
        return install_bundle(reference, store, offline=offline)
    _validate_reference(reference)
    root = storage_root()
    destination = root / "artifacts" / reference["bundle_id"]
    already_installed = destination.exists()
    legacy = legacy_store / reference["bundle_id"]
    if (
        not destination.exists()
        and not destination.is_symlink()
        and (legacy.exists() or legacy.is_symlink())
    ):
        installed = install_bundle(reference, legacy_store, offline=True)
        command = shlex.join(
            [
                "slac-cache",
                "migrate",
                reference["bundle_id"],
                "--source",
                str(legacy_store),
            ]
        )
        print(
            f"Using verified legacy artifact: {installed}\n"
            f"Preserve it outside the checkout with: {command}",
            file=sys.stderr,
        )
        return installed
    installed = install_bundle(
        reference,
        root / "artifacts",
        offline=offline,
        archive_store=root / "archives",
    )
    archive = root / "archives" / f"{reference['sha256']}.tar.gz"
    if not offline and not already_installed and archive.is_file():
        _save_recovery_reference(reference, root)
    return installed


def migrate_bundle(bundle_id: str, source: Path) -> MigrationResult:
    """Copy one verified installed bundle into durable storage, retaining its source."""
    if re.fullmatch(r"[a-f0-9]{64}", bundle_id) is None:
        raise ValueError("Migration requires an exact 64-character bundle ID")
    root = storage_root()
    if source.is_symlink():
        raise ValueError("Migration source store must not be a symlink")
    directory = source.resolve() / bundle_id
    # Only archives and installations are staged; the original geometry is never edited.
    with tempfile.TemporaryDirectory(prefix="twinlab-migrate-") as temporary:
        archive = Path(temporary) / "bundle.tar.gz"
        reference = archive_installed_bundle(directory, archive)
        if (root / "artifacts" / bundle_id).exists():
            install_bundle(reference, Path(temporary) / "verification")
        installed = install_bundle(
            reference,
            root / "artifacts",
            archive_store=root / "archives",
        )
        saved = retain_archive(archive, root / "archives", reference["sha256"])
        reference["url"] = saved.as_uri()
        verify_bundle(directory, reference)
        manifest = verify_bundle(installed, reference)
        metadata = manifest.get("metadata", {})
        if isinstance(metadata, dict) and isinstance(metadata.get("cad"), dict):
            reference["cad"] = metadata["cad"]
        selected = _save_recovery_reference(reference, root)
    return {
        "bundle_id": bundle_id,
        "source": str(directory),
        "installed": str(installed),
        "archive": str(saved),
        "reference": str(selected),
        "source_preserved": True,
    }


def restore_bundle(bundle_id: str) -> Path:
    """Restore a missing installation from its saved local reference and archive only."""
    if re.fullmatch(r"[a-f0-9]{64}", bundle_id) is None:
        raise ValueError("Restoration requires an exact 64-character bundle ID")
    root = storage_root()
    selected = root / "references" / f"{bundle_id}.json"
    if selected.is_symlink():
        raise ValueError("Recovery reference must not be a symlink")
    reference = json.loads(selected.read_text(encoding="utf-8"))
    if not isinstance(reference, dict):
        raise ValueError("Invalid saved recovery reference")
    _validate_reference(reference)
    if reference["bundle_id"] != bundle_id:
        raise ValueError("Recovery reference does not match the selected bundle")
    archive = root / "archives" / f"{reference['sha256']}.tar.gz"
    if archive.is_symlink():
        raise ValueError("Retained archive must not be a symlink")
    if not archive.is_file():
        raise FileNotFoundError(f"No retained recovery archive: {archive}")
    retain_archive(archive, root / "archives", reference["sha256"])
    reference["url"] = archive.as_uri()
    return install_bundle(
        reference,
        root / "artifacts",
        archive_store=root / "archives",
    )
