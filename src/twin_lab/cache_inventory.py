"""Inspect local geometry storage or explicitly preserve and restore a bundle."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .artifacts import (
    BUNDLE_SCHEMA,
    MANIFEST_NAME,
    _identity,
    _validate_reference,
    install_bundle,
    reference_access,
)
from .paths import CACHE_ROOT, EXPORT_ROOT, REPOSITORY_ROOT, storage_root

GROUPS = {
    "artifacts": "artifact",
    "archives": "archive",
    "quarantine": "quarantine",
    "stage-cad": "tessellation",
    "convex-collision": "decomposition",
    "build-jobs": "build-workspace",
    "motion": "motion",
}


@dataclass
class Usage:
    file_count: int = 0
    logical_bytes: int = 0
    allocated_bytes: int | None = 0
    symlink_count: int = 0


def _record(usage: Usage, facts: os.stat_result, seen: set[tuple[int, int]]) -> None:
    if stat.S_ISREG(facts.st_mode):
        usage.file_count += 1
        usage.logical_bytes += facts.st_size
    elif stat.S_ISLNK(facts.st_mode):
        usage.symlink_count += 1
        usage.logical_bytes += facts.st_size
    inode = (facts.st_dev, facts.st_ino)
    if inode not in seen:
        seen.add(inode)
        blocks = getattr(facts, "st_blocks", None)
        if blocks is None:
            usage.allocated_bytes = None
        elif usage.allocated_bytes is not None:
            usage.allocated_bytes += blocks * 512


def _measure(path: Path, counters: list[tuple[Usage, set[tuple[int, int]]]]) -> Usage:
    usage = Usage()
    local_seen: set[tuple[int, int]] = set()
    pending = [path]
    while pending:
        current = pending.pop()
        facts = current.lstat()
        _record(usage, facts, local_seen)
        for total, seen in counters:
            _record(total, facts, seen)
        if stat.S_ISDIR(facts.st_mode):
            with os.scandir(current) as children:
                pending.extend(Path(child.path) for child in children)
    return usage


def _read_object(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise ValueError(f"Refusing symlinked metadata: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def _references(repo_root: Path) -> dict[str, list[dict[str, Any]]]:
    references: dict[str, list[dict[str, Any]]] = {}
    paths = sorted((repo_root / "cad").glob("**/*.artifacts.json"))
    bindings = sorted((repo_root / "cad" / "revisions").glob("*/bundles/*.json"))
    for path in [*paths, *bindings]:
        data = _read_object(path)
        reference = data.get("reference", data)
        if not isinstance(reference, dict):
            raise ValueError(f"Invalid artifact reference: {path}")
        _validate_reference(reference)
        references.setdefault(reference["bundle_id"], []).append(reference)
    return references


def _saved_references(root: Path) -> dict[str, list[dict[str, Any]]]:
    references: dict[str, list[dict[str, Any]]] = {}
    for path in sorted((root / "references").glob("*.json")):
        reference = _read_object(path)
        _validate_reference(reference)
        references.setdefault(reference["bundle_id"], []).append(reference)
    return references


def _source_metadata(references: list[dict[str, Any]]) -> dict[str, Any]:
    remote = sorted({
        reference["url"]
        for reference in references
        if reference_access(reference) == "remote-reference-unchecked"
    })
    local = sorted({
        reference["url"]
        for reference in references
        if reference_access(reference) == "local-only"
    })
    return {
        "remote_status": (
            "remote-reference-unchecked" if remote else ("local-only" if local else "unknown")
        ),
        "remote_urls": remote,
        "local_urls": local,
    }


def availability(
    root: Path,
    legacy_store: Path,
    *,
    repo_root: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    """List bundle sources even on a device with no local cache directories."""
    published = _references(repo_root)
    saved = _saved_references(root)
    bundle_ids = published.keys() | saved.keys()
    stores = list(dict.fromkeys([root / "artifacts", legacy_store]))
    for store in stores:
        if store.is_symlink():
            raise ValueError(f"Artifact store must not be a symlink: {store}")
        if store.exists():
            bundle_ids.update(
                path.name for path in store.iterdir()
                if re.fullmatch(r"[a-f0-9]{64}", path.name)
            )
    entries = []
    for bundle_id in sorted(bundle_ids):
        known = published.get(bundle_id, []) + saved.get(bundle_id, [])
        sources = _source_metadata(published.get(bundle_id, []))
        if bundle_id not in published and bundle_id in saved:
            sources["remote_status"] = "local-only"
        installed = [
            str(store / bundle_id)
            for store in stores
            if (store / bundle_id).is_dir() and not (store / bundle_id).is_symlink()
        ]
        archives = sorted({
            str(root / "archives" / f"{reference['sha256']}.tar.gz")
            for reference in known
            if (root / "archives" / f"{reference['sha256']}.tar.gz").is_file()
            and not (root / "archives" / f"{reference['sha256']}.tar.gz").is_symlink()
        })
        entries.append({
            **_artifact_metadata(
                Path(installed[0]) if installed else root / "artifacts" / bundle_id,
                {bundle_id: known},
                missing=not installed,
            ),
            **sources,
            "repository_reference": bundle_id in published,
            "installed_paths": installed,
            "retained_archives": archives,
            "local_status": "present-unverified" if installed else "missing",
            "fetch_command": (
                f"slac-cache fetch {bundle_id}"
                if any(reference_access(reference) == "remote-reference-unchecked"
                       for reference in published.get(bundle_id, []))
                else None
            ),
        })
    return {"schema": "twin-lab-cache-availability/v1", "bundles": entries}


def _published_reference(bundle_id: str, repo_root: Path) -> dict[str, Any]:
    if re.fullmatch(r"[a-f0-9]{64}", bundle_id) is None:
        raise ValueError("Fetch requires an exact 64-character bundle ID")
    choices = [
        reference for reference in _references(repo_root).get(bundle_id, [])
        if reference_access(reference) == "remote-reference-unchecked"
    ]
    if not choices:
        raise ValueError(
            f"No remote repository reference for {bundle_id}. "
            "This bundle is local-only or unregistered; ask its author for a published "
            "bundle and commit its reference. Local recovery data is not synchronized."
        )
    reference = sorted(choices, key=lambda item: item["url"])[0]
    if any(item.get("inputs") != reference.get("inputs") for item in choices):
        raise ValueError("Conflicting published bundle inputs; repair the repository references")
    return reference


def fetch_published_bundle(bundle_id: str, *, repo_root: Path = REPOSITORY_ROOT) -> Path:
    """Prepare an exact remotely referenced bundle; never generate geometry."""
    from .storage import resolve_bundle

    return resolve_bundle(
        _published_reference(bundle_id, repo_root), legacy_store=CACHE_ROOT / "artifacts"
    )


def check_remote_bundle(bundle_id: str, *, repo_root: Path = REPOSITORY_ROOT) -> dict[str, Any]:
    """Test a fresh download without reusing or modifying any local cache."""
    reference = _published_reference(bundle_id, repo_root)
    with tempfile.TemporaryDirectory(prefix="twinlab-remote-check-") as temporary:
        staging = Path(temporary)
        try:
            installed = install_bundle(reference, staging / "artifacts")
            manifest = _read_object(installed / MANIFEST_NAME)
        finally:
            # Only this disposable check's directories need to permit cleanup.
            for path in staging.rglob("*"):
                if path.is_dir() and not path.is_symlink():
                    path.chmod(0o700)
    return {
        "schema": "twin-lab-remote-check/v1",
        "bundle_id": bundle_id,
        "url": reference["url"],
        "archive_sha256": reference["sha256"],
        "payload_file_count": len(manifest["files"]),
        "remote_status": "verified-this-run",
        "checked_at": datetime.now(UTC).isoformat(),
    }


def _artifact_metadata(
    path: Path,
    references: dict[str, list[dict[str, Any]]],
    *,
    missing: bool = False,
) -> dict[str, Any]:
    known = references.get(path.name, [])
    cad = next(
        (reference["cad"] for reference in known if isinstance(reference.get("cad"), dict)),
        {},
    )
    result: dict[str, Any] = {
        "bundle_id": path.name,
        "status": "missing" if missing else "present-unverified",
        "assembly": cad.get("assembly_name") or cad.get("assembly"),
        "revision_id": cad.get("revision_id"),
        "source_urls": sorted(
            {reference["url"] for reference in known if isinstance(reference.get("url"), str)}
        ),
        **_source_metadata(known),
        "notes": [],
    }
    if missing:
        return result
    manifest = path / MANIFEST_NAME
    if not manifest.exists() and not manifest.is_symlink():
        result["status"] = "incomplete"
        result["notes"] = [f"Missing {MANIFEST_NAME}; contents have not been verified."]
        return result
    try:
        data = _read_object(manifest)
        if data.get("schema") != BUNDLE_SCHEMA or _identity(data) != path.name:
            raise ValueError("Bundle manifest identity does not match its directory")
        if any(reference.get("inputs") != data.get("inputs") for reference in known):
            raise ValueError("Bundle manifest inputs do not match the committed reference")
        metadata = data.get("metadata", {})
        embedded = metadata.get("cad", {}) if isinstance(metadata, dict) else {}
        if isinstance(embedded, dict):
            result["assembly"] = (
                embedded.get("assembly_name") or embedded.get("assembly") or result["assembly"]
            )
            result["revision_id"] = embedded.get("revision_id") or result["revision_id"]
    except ValueError as error:
        result["status"] = "invalid-metadata"
        result["notes"] = [str(error)]
    return result


def inventory(
    roots: list[Path],
    *,
    repo_root: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    """Measure selected roots without following links or verifying geometry contents."""
    selected: list[Path] = []
    for root in roots:
        if root.is_symlink():
            raise ValueError(f"Storage root must not be a symlink: {root}")
        resolved = root.resolve()
        if any(
            resolved == other or resolved in other.parents or other in resolved.parents
            for other in selected
        ):
            raise ValueError(f"Storage roots must not duplicate or overlap: {root}")
        selected.append(resolved)
    references = _references(repo_root)
    for root in selected:
        parent = root.parent if root.name in ("artifacts", "archives") else root
        for bundle_id, saved in _saved_references(parent).items():
            references.setdefault(bundle_id, []).extend(saved)
    total = Usage()
    seen: set[tuple[int, int]] = set()
    reports = []
    for root in selected:
        entries = []
        root_usage = Usage()
        root_seen: set[tuple[int, int]] = set()
        counters = [(root_usage, root_seen), (total, seen)]
        try:
            facts = root.lstat()
        except FileNotFoundError:
            reports.append(
                {
                    "path": str(root),
                    "status": "missing",
                    "usage": asdict(root_usage),
                    "entries": [],
                }
            )
            continue
        if not stat.S_ISDIR(facts.st_mode):
            raise ValueError(f"Storage root must be a directory: {root}")
        _record(root_usage, facts, root_seen)
        _record(total, facts, seen)
        children = sorted(root.iterdir())
        groups: list[tuple[Path, str, bool]] = []
        if root.name in ("artifacts", "archives"):
            kind = (
                "archive"
                if root.name == "archives" or root.parent.name == "exports"
                else "artifact"
            )
            groups.append((root, kind, False))
        else:
            for child in children:
                if child.name in GROUPS and child.is_dir() and not child.is_symlink():
                    kind = (
                        "archive"
                        if root.name == "exports" and child.name == "artifacts"
                        else GROUPS[child.name]
                    )
                    groups.append((child, kind, True))
                else:
                    kind = (
                        "build-workspace"
                        if child.name.startswith("artifact-build-")
                        else ("archive" if child.name.endswith(".tar.gz") else "unclassified")
                    )
                    entries.append(_entry(child, kind, references, counters))
            if (
                root.name in ("twin_lab", "twin-lab") or (root / "references").is_dir()
            ) and not any(group[0].name == "artifacts" for group in groups):
                artifact_path = root / "artifacts"
                if not artifact_path.exists() and not artifact_path.is_symlink():
                    groups.append((artifact_path, "artifact", False))
        for directory, kind, include_directory in groups:
            if include_directory:
                facts = directory.lstat()
                _record(root_usage, facts, root_seen)
                _record(total, facts, seen)
            paths = sorted(directory.iterdir()) if directory.is_dir() else []
            for child in paths:
                entries.append(_entry(child, kind, references, counters))
            if kind == "artifact":
                present = {child.name for child in paths}
                for bundle_id in sorted(references.keys() - present):
                    entries.append(
                        {
                            "path": str(directory / bundle_id),
                            "kind": kind,
                            "usage": asdict(Usage()),
                            **_artifact_metadata(directory / bundle_id, references, missing=True),
                        }
                    )
        reports.append(
            {
                "path": str(root),
                "status": "present",
                "usage": asdict(root_usage),
                "entries": entries,
            }
        )
    return {"schema": "twin-lab-cache-inventory/v1", "roots": reports, "totals": asdict(total)}


def _entry(
    path: Path,
    kind: str,
    references: dict[str, list[dict[str, Any]]],
    counters: list[tuple[Usage, set[tuple[int, int]]]],
) -> dict[str, Any]:
    usage = _measure(path, counters)
    if kind == "archive" and path.name.startswith(".archive-"):
        kind = "archive-workspace"
    elif kind == "artifact" and path.name.startswith(".install-"):
        kind = "install-workspace"
    elif kind == "artifact" and not path.is_dir():
        kind = "archive" if path.name.endswith(".tar.gz") else "unclassified"
    metadata = (
        _artifact_metadata(path, references)
        if kind in ("artifact", "quarantine") and path.is_dir() and not path.is_symlink()
        else {
            "status": "symlink-not-followed" if path.is_symlink() else "present-unverified",
            "bundle_id": None,
            "assembly": None,
            "revision_id": None,
            "source_urls": [],
            **_source_metadata([]),
            "notes": [],
        }
    )
    return {"path": str(path), "kind": kind, "usage": asdict(usage), **metadata}


def _size(value: int | None) -> str:
    if value is None:
        return "unavailable"
    number = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if number < 1024 or unit == "TiB":
            return f"{number:.1f} {unit}"
        number /= 1024
    raise AssertionError("Unreachable size unit")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "usage"):
        command = commands.add_parser(name)
        command.add_argument(
            "--root",
            type=Path,
            action="append",
            help="Storage root to scan; repeat. Defaults to durable storage, caches and exports.",
        )
        command.add_argument(
            "--json", action="store_true", help="Print machine-readable byte counts"
        )
    migrate = commands.add_parser(
        "migrate", help="Copy one verified bundle; never delete its source"
    )
    migrate.add_argument("bundle_id", help="Exact bundle ID from slac-cache list")
    migrate.add_argument(
        "--source",
        type=Path,
        default=CACHE_ROOT / "artifacts",
        help="Existing installed-artifact store; defaults to this checkout's store",
    )
    migrate.add_argument("--json", action="store_true")
    restore = commands.add_parser(
        "restore", help="Restore a missing bundle from retained local data"
    )
    restore.add_argument("bundle_id", help="Exact bundle ID with a saved recovery reference")
    restore.add_argument("--json", action="store_true")
    available = commands.add_parser(
        "availability", help="Distinguish remote repository references from local-only bundles"
    )
    available.add_argument("--json", action="store_true")
    fetch = commands.add_parser(
        "fetch", help="Download and verify an exact published bundle for this device"
    )
    fetch.add_argument("bundle_id")
    fetch.add_argument("--json", action="store_true")
    check = commands.add_parser(
        "check-remote", help="Test a fresh download and every file; does not reuse local caches"
    )
    check.add_argument("bundle_id")
    check.add_argument("--json", action="store_true")
    for name in ("plan", "pin", "unpin", "quarantine", "undo", "purge"):
        operation = commands.add_parser(name, help=f"Explicit durable bundle lifecycle: {name}")
        operation.add_argument("bundle_id")
        operation.add_argument("--json", action="store_true")
        if name == "pin":
            operation.add_argument("--reason", required=True)
        if name in ("quarantine", "purge"):
            operation.add_argument("--confirm", required=True, help="Repeat the exact bundle ID")
    args = parser.parse_args()
    try:
        if args.command in ("plan", "pin", "unpin", "quarantine", "undo", "purge"):
            from .cache_lifecycle import (
                cleanup_plan,
                pin_bundle,
                purge_bundle,
                quarantine_bundle,
                undo_quarantine,
                unpin_bundle,
            )

            if args.command == "pin":
                pin_bundle(args.bundle_id, args.reason)
            elif args.command == "unpin":
                unpin_bundle(args.bundle_id)
            elif args.command == "quarantine":
                quarantine_bundle(args.bundle_id, args.confirm)
            elif args.command == "undo":
                undo_quarantine(args.bundle_id)
            elif args.command == "purge":
                purge_bundle(args.bundle_id, args.confirm)
            result = cleanup_plan(args.bundle_id)
            print(json.dumps(result, indent=2))
            if not args.json:
                print(
                    "Only durable installed bundles are managed. Pins and cooperating viewers "
                    "block cleanup. Quarantine retains bytes; purge retains verified recovery "
                    "data. Allocation is not guaranteed reclaimable space."
                )
            return
        if args.command == "check-remote":
            result = check_remote_bundle(args.bundle_id)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print(f"Verified fresh remote download: {result['bundle_id']}")
                print(f"Source: {result['url']}")
                print(f"Payload files verified: {result['payload_file_count']}")
                print(f"Checked at: {result['checked_at']}")
                print("Point-in-time check; run fetch to retain an offline copy on this device.")
            return
        if args.command == "availability":
            report = availability(storage_root(), CACHE_ROOT / "artifacts")
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                for bundle in report["bundles"]:
                    print(
                        f"{bundle['bundle_id']} | {bundle['assembly'] or 'unknown'} | "
                        f"{bundle['remote_status']} | local: {bundle['local_status']}"
                    )
                    if bundle["fetch_command"]:
                        print(f"  Prepare this device: {bundle['fetch_command']}")
                    else:
                        print("  Not remotely selectable from this checkout; contact the author.")
                print(
                    "Read-only: remote reachability/access and local contents are not verified. "
                    "Local recovery archives do not synchronize between devices. "
                    "Fetch while online, then verify the intended viewer offline."
                )
            return
        if args.command == "fetch":
            installed = fetch_published_bundle(args.bundle_id)
            if args.json:
                print(json.dumps({"bundle_id": args.bundle_id, "installed": str(installed)}))
            else:
                print(f"Verified installation: {installed}")
                print("Existing local data may be reused; remote availability is not certified.")
            return
        if args.command == "migrate":
            from .storage import migrate_bundle

            result = migrate_bundle(args.bundle_id, args.source)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print(f"Verified durable installation: {result['installed']}")
                print(f"Retained recovery archive: {result['archive']}")
                print(f"Saved recovery reference: {result['reference']}")
                print(f"Source preserved: {result['source']}")
            return
        if args.command == "restore":
            from .storage import restore_bundle

            installed = restore_bundle(args.bundle_id)
            if args.json:
                print(json.dumps({"bundle_id": args.bundle_id, "installed": str(installed)}))
            else:
                print(f"Verified local restoration: {installed}")
            return
        report = inventory(
            args.root if args.root is not None else [storage_root(), CACHE_ROOT, EXPORT_ROOT]
        )
    except (OSError, ValueError) as error:
        parser.exit(2, f"Cache inventory: {error}\n")
    if args.json:
        if args.command == "usage":
            for root in report["roots"]:
                root.pop("entries")
        print(json.dumps(report, indent=2))
        return
    for root in report["roots"]:
        usage = root["usage"]
        print(f"\n{root['path']} [{root['status']}]")
        print(
            f"  Allocated: {_size(usage['allocated_bytes'])}; "
            f"logical: {_size(usage['logical_bytes'])}; files: {usage['file_count']}; "
            f"symlinks not followed: {usage['symlink_count']}"
        )
        if args.command == "list":
            for entry in root["entries"]:
                print(
                    f"  {_size(entry['usage']['allocated_bytes']):>12}  "
                    f"{entry['kind']}  {entry['status']}  {entry['path']}"
                )
                print(
                    f"    Logical: {_size(entry['usage']['logical_bytes'])}; "
                    f"files: {entry['usage']['file_count']}; "
                    f"symlinks not followed: {entry['usage']['symlink_count']}"
                )
                for label, value in (
                    ("Assembly", entry["assembly"]),
                    ("Revision", entry["revision_id"]),
                    ("Bundle", entry["bundle_id"]),
                ):
                    if value:
                        print(f"    {label}: {value}")
                for url in entry["source_urls"]:
                    print(f"    Reference URL (availability not checked): {url}")
                if entry["kind"] == "artifact":
                    print(f"    Cross-device source: {entry['remote_status']}")
                for note in entry["notes"]:
                    print(f"    WARNING: {note}")
    totals = report["totals"]
    print(
        f"\nTotal allocated: {_size(totals['allocated_bytes'])}; "
        f"logical: {_size(totals['logical_bytes'])}; files: {totals['file_count']}"
    )
    print(
        "Read-only report; not a deletion plan. Contents, backup availability and active use "
        "are not verified. Allocated bytes are not guaranteed reclaimable space."
    )


if __name__ == "__main__":
    main()
