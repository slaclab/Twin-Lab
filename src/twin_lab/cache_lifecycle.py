"""Explicit protection and two-step cleanup of durable installed bundles."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .artifacts import (
    _read_manifest,
    _validate_reference,
    install_bundle,
)
from .paths import storage_root


def _id(bundle_id: str) -> None:
    if re.fullmatch(r"[a-f0-9]{64}", bundle_id) is None:
        raise ValueError("Select an exact 64-character bundle ID")


def _path(group: str, bundle_id: str) -> Path:
    _id(bundle_id)
    parent = storage_root() / group
    if parent.is_symlink():
        raise ValueError(f"Refusing symlinked lifecycle directory: {parent}")
    path = parent / bundle_id
    if path.is_symlink():
        raise ValueError(f"Refusing symlinked lifecycle target: {path}")
    return path


@contextmanager
def bundle_lock(bundle_id: str, *, exclusive: bool = False) -> Iterator[None]:
    """Hold a process-scoped shared reader or exclusive lifecycle lock on Linux/WSL."""
    import fcntl

    path = _path("locks", bundle_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a+b") as stream:
        try:
            fcntl.flock(
                stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
            )
        except BlockingIOError as error:
            raise ValueError(
                "Bundle is in use; stop its viewer or lifecycle operation first"
            ) from error
        yield


@contextmanager
def bundle_in_use(directory: Path) -> Iterator[None]:
    """Protect durable files for the entire compatible viewer session."""
    if directory.parent.resolve() != storage_root() / "artifacts":
        yield
        return
    with bundle_lock(directory.name):
        if not directory.is_dir() or directory.is_symlink():
            raise FileNotFoundError("Durable installation disappeared before viewer startup")
        yield


def _active(bundle_id: str) -> bool:
    import fcntl

    path = _path("locks", bundle_id)
    if not path.exists():
        return False
    with path.open("r+b") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def _object(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise ValueError(f"Refusing symlinked lifecycle metadata: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Invalid lifecycle metadata: {path}")
    return value


def _pin(bundle_id: str) -> dict[str, Any] | None:
    selected = _path("pins", bundle_id)
    if not selected.exists():
        return None
    value = _object(selected)
    if value.get("bundle_id") != bundle_id:
        raise ValueError("Pin does not match the selected bundle")
    return value


def _recovery(bundle_id: str) -> tuple[dict[str, Any], Path] | None:
    directory = storage_root() / "references"
    if directory.is_symlink():
        raise ValueError("Recovery reference directory must not be a symlink")
    selected = directory / f"{bundle_id}.json"
    if not selected.exists() and not selected.is_symlink():
        return None
    reference = _object(selected)
    _validate_reference(reference)
    if reference["bundle_id"] != bundle_id:
        raise ValueError("Recovery reference does not match the selected bundle")
    archive = _path("archives", reference["sha256"]).with_suffix(".tar.gz")
    if archive.is_symlink():
        raise ValueError("Recovery archive must not be a symlink")
    return reference, archive


def cleanup_plan(bundle_id: str) -> dict[str, Any]:
    """Read-only snapshot, not authorization to remove data."""
    from dataclasses import asdict

    from .cache_inventory import _measure

    installed = _path("artifacts", bundle_id)
    quarantine = _path("quarantine", bundle_id)
    target = quarantine if quarantine.exists() else installed
    recovery = _recovery(bundle_id)
    return {
        "bundle_id": bundle_id,
        "installed": str(installed),
        "quarantine": str(quarantine),
        "status": (
            "quarantined" if quarantine.is_dir()
            else ("installed" if installed.is_dir() else "missing")
        ),
        "pin": _pin(bundle_id),
        "active": _active(bundle_id),
        "usage": asdict(_measure(target, [])) if target.exists() else None,
        "recovery_archive": str(recovery[1]) if recovery else None,
        "recovery_status": (
            "present-unverified" if recovery and recovery[1].is_file() else "missing"
        ),
    }


def pin_bundle(bundle_id: str, reason: str) -> Path:
    from .collision_artifacts import write_reference

    if not reason.strip():
        raise ValueError("A pin requires a nonblank reason")
    with bundle_lock(bundle_id):
        if not any(_path(group, bundle_id).is_dir() for group in ("artifacts", "quarantine")):
            raise FileNotFoundError("No durable installation or quarantine to pin")
        selected = _path("pins", bundle_id)
        write_reference(selected, {"bundle_id": bundle_id, "reason": reason})
    return selected


def unpin_bundle(bundle_id: str) -> None:
    with bundle_lock(bundle_id):
        if _pin(bundle_id) is None:
            raise FileNotFoundError("Bundle has no pin")
        _path("pins", bundle_id).unlink()


def _confirm(bundle_id: str, confirmation: str) -> None:
    _id(bundle_id)
    if confirmation != bundle_id:
        raise ValueError("Repeat the exact bundle ID with --confirm to authorize this operation")
    if _pin(bundle_id) is not None:
        raise ValueError("Bundle is pinned; explicitly unpin it before cleanup")


def _move(source: Path, destination: Path) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"No bundle directory: {source}")
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Destination already exists; nothing overwritten: {destination}")
    _read_manifest(source, source.name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(source.stat().st_mode)
    # Linux requires write permission on a directory when changing its parent.
    source.chmod(mode | stat.S_IWUSR)
    moved = False
    try:
        source.rename(destination)
        moved = True
    finally:
        (destination if moved else source).chmod(mode)


def quarantine_bundle(bundle_id: str, confirmation: str) -> Path:
    with bundle_lock(bundle_id, exclusive=True):
        _confirm(bundle_id, confirmation)
        destination = _path("quarantine", bundle_id)
        _move(_path("artifacts", bundle_id), destination)
    return destination


def undo_quarantine(bundle_id: str) -> Path:
    with bundle_lock(bundle_id, exclusive=True):
        destination = _path("artifacts", bundle_id)
        _move(_path("quarantine", bundle_id), destination)
    return destination


def purge_bundle(bundle_id: str, confirmation: str) -> None:
    """Remove only a quarantined bundle after proving its local archive can restore it."""
    with bundle_lock(bundle_id, exclusive=True):
        _confirm(bundle_id, confirmation)
        target = _path("quarantine", bundle_id)
        if not target.is_dir():
            raise FileNotFoundError("Quarantine the bundle before permanently purging it")
        _read_manifest(target, bundle_id)
        recovery = _recovery(bundle_id)
        if recovery is None or not recovery[1].is_file():
            raise ValueError("No retained local recovery archive; preserve one before purging")
        reference, archive = recovery
        local = {**reference, "url": archive.as_uri()}
        with tempfile.TemporaryDirectory(prefix="twinlab-purge-check-") as temporary:
            staging = Path(temporary)
            try:
                install_bundle(local, staging / "artifacts")
            finally:
                for path in staging.rglob("*"):
                    if path.is_dir() and not path.is_symlink():
                        path.chmod(0o700)
        for path in target.rglob("*"):
            if path.is_dir() and not path.is_symlink():
                path.chmod(stat.S_IMODE(path.stat().st_mode) | stat.S_IRWXU)
        target.chmod(stat.S_IMODE(target.stat().st_mode) | stat.S_IRWXU)
        shutil.rmtree(target)
