import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from twin_lab.artifacts import (
    archive_installed_bundle,
    create_bundle,
    file_sha256,
    install_bundle,
    retain_archive,
    verify_bundle,
)
from twin_lab.cache_inventory import main
from twin_lab.paths import REPOSITORY_ROOT, storage_root
from twin_lab.storage import migrate_bundle, resolve_bundle, restore_bundle


@pytest.fixture
def saved_bundle(tmp_path, monkeypatch):
    root = tmp_path / "durable"
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(root))
    source = tmp_path / "source"
    (source / "nested").mkdir(parents=True)
    (source / "nested/mesh.obj").write_bytes(b"valuable geometry")
    (source / "nested-other.obj").write_bytes(b"more geometry")
    reference = create_bundle(
        source,
        tmp_path / "original.tar.gz",
        inputs={"review": "abc"},
        metadata={"cad": {"assembly_name": "43841 test", "revision_id": "revision-abc"}},
    )
    legacy = tmp_path / "legacy"
    installed = install_bundle(reference, legacy)
    return root, legacy, installed, reference


def test_migration_preserves_source_identity_and_creates_independent_recovery_data(saved_bundle):
    root, legacy, original, reference = saved_bundle
    before = {
        path.relative_to(original): (
            path.read_bytes(),
            path.stat().st_mode,
            path.stat().st_mtime_ns,
        )
        for path in original.rglob("*")
        if path.is_file()
    }
    result = migrate_bundle(reference["bundle_id"], legacy)
    installed = Path(result["installed"])
    archive = Path(result["archive"])
    recovery = json.loads(Path(result["reference"]).read_text())
    assert result["source_preserved"] is True
    assert installed == root / "artifacts" / reference["bundle_id"]
    assert archive.name == f"{reference['sha256']}.tar.gz"
    assert file_sha256(archive) == reference["sha256"]
    assert verify_bundle(installed, reference) == verify_bundle(original, reference)
    assert installed.stat().st_ino != original.stat().st_ino
    for name, facts in before.items():
        path = original / name
        assert (path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns) == facts
        assert (installed / name).stat().st_ino != path.stat().st_ino
    assert archive.stat().st_mode & 0o222 == 0
    assert recovery["bundle_id"] == reference["bundle_id"]
    assert recovery["url"] == archive.as_uri()
    assert recovery["cad"]["assembly_name"] == "43841 test"


def test_two_worktrees_share_migrated_data_and_legacy_offline_startup_still_works(
    saved_bundle,
    tmp_path,
    capsys,
):
    root, legacy, original, reference = saved_bundle
    assert resolve_bundle(reference, legacy_store=legacy, offline=True) == original
    assert "verified legacy artifact" in capsys.readouterr().err
    assert not root.exists()
    migrate_bundle(reference["bundle_id"], legacy)
    first = resolve_bundle(reference, legacy_store=legacy, offline=True)
    second = resolve_bundle(reference, legacy_store=tmp_path / "other-worktree", offline=True)
    assert first == second == root / "artifacts" / reference["bundle_id"]


def test_fetch_retains_archive_and_restore_uses_local_bytes_without_network(
    saved_bundle,
    tmp_path,
    monkeypatch,
):
    import urllib.request

    root, _, _, reference = saved_bundle
    installed = resolve_bundle(reference, legacy_store=tmp_path / "no-legacy")
    installed.rename(installed.with_name("installation-loss-simulation"))
    Path(reference["url"].removeprefix("file://")).rename(tmp_path / "original-archive-unavailable")
    urlopen = urllib.request.urlopen
    requested = []

    def local_only(url, *args, **kwargs):
        assert url.startswith("file://")
        requested.append(url)
        return urlopen(url, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", local_only)
    with pytest.raises(FileNotFoundError, match="not installed"):
        resolve_bundle(reference, legacy_store=tmp_path / "no-legacy", offline=True)
    assert requested == []
    assert resolve_bundle(reference, legacy_store=tmp_path / "no-legacy") == installed
    installed.rename(installed.with_name("second-installation-loss-simulation"))
    restored = restore_bundle(reference["bundle_id"])
    assert restored == installed
    assert verify_bundle(restored, reference)
    assert requested == [(root / "archives" / f"{reference['sha256']}.tar.gz").as_uri()] * 2


def test_corrupt_source_or_destination_fails_without_overwriting_data(saved_bundle):
    root, legacy, original, reference = saved_bundle
    migrate_bundle(reference["bundle_id"], legacy)
    destination = root / "artifacts" / reference["bundle_id"] / "nested/mesh.obj"
    destination.chmod(0o644)
    destination.write_bytes(b"corrupt destination")
    with pytest.raises(ValueError, match="checksum"):
        migrate_bundle(reference["bundle_id"], legacy)
    assert destination.read_bytes() == b"corrupt destination"
    assert verify_bundle(original, reference)
    with pytest.raises(ValueError, match="checksum"):
        resolve_bundle(reference, legacy_store=legacy, offline=True)
    source = original / "nested/mesh.obj"
    source.chmod(0o644)
    source.write_bytes(b"corrupt source")
    with pytest.raises(ValueError, match="checksum"):
        migrate_bundle(reference["bundle_id"], legacy)
    assert source.read_bytes() == b"corrupt source"


def test_bad_recovery_archive_does_not_trigger_network_or_create_an_installation(saved_bundle):
    root, legacy, _, reference = saved_bundle
    migrate_bundle(reference["bundle_id"], legacy)
    installed = root / "artifacts" / reference["bundle_id"]
    installed.rename(installed.with_name("lost-installation"))
    archive = root / "archives" / f"{reference['sha256']}.tar.gz"
    archive.chmod(0o644)
    archive.write_bytes(b"corrupt recovery archive")
    with pytest.raises(ValueError, match="checksum"):
        restore_bundle(reference["bundle_id"])
    assert not installed.exists()
    assert archive.read_bytes() == b"corrupt recovery archive"
    assert not list((root / "artifacts").glob(".install-*"))


def test_failed_archive_retention_leaves_no_installation_or_overwritten_archive(
    saved_bundle,
    tmp_path,
    monkeypatch,
):
    import twin_lab.artifacts as artifacts

    root, _, original, reference = saved_bundle

    def fail_link(*args, **kwargs):
        raise OSError("simulated storage failure")

    monkeypatch.setattr(os, "link", fail_link)
    with pytest.raises(OSError, match="storage failure"):
        artifacts.install_bundle(
            reference,
            root / "artifacts",
            archive_store=root / "archives",
        )
    assert not (root / "artifacts" / reference["bundle_id"]).exists()
    assert not list((root / "archives").iterdir())
    assert verify_bundle(original, reference)


def test_concurrent_archive_retention_and_installation_do_not_clobber(saved_bundle):
    root, _, _, reference = saved_bundle
    original_archive = Path(reference["url"].removeprefix("file://"))
    with ThreadPoolExecutor(max_workers=2) as workers:
        archives = list(
            workers.map(
                lambda _: retain_archive(original_archive, root / "archives", reference["sha256"]),
                range(2),
            )
        )
        installations = list(
            workers.map(
                lambda _: install_bundle(
                    reference, root / "artifacts", archive_store=root / "archives"
                ),
                range(2),
            )
        )
    assert archives[0] == archives[1]
    assert file_sha256(archives[0]) == reference["sha256"]
    assert installations[0] == installations[1]
    assert verify_bundle(installations[0], reference)
    assert not list(root.rglob(".install-*"))
    assert not list(root.rglob(".archive-*"))


def test_storage_root_defaults_overrides_and_unsafe_configurations(tmp_path, monkeypatch):
    monkeypatch.delenv("TWIN_LAB_STORAGE_ROOT", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert storage_root() == tmp_path / "data/twin-lab"
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(tmp_path / "other-disk"))
    assert storage_root() == tmp_path / "other-disk"
    for value in ("", "relative/path", str(REPOSITORY_ROOT / "store"), str(REPOSITORY_ROOT.parent)):
        monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", value)
        with pytest.raises(ValueError):
            storage_root()
    assert not (tmp_path / "data").exists()


def test_cli_migration_restoration_and_inventory_include_saved_references(
    saved_bundle,
    tmp_path,
    monkeypatch,
    capsys,
):
    import twin_lab.cache_inventory as module

    root, legacy, _, reference = saved_bundle
    monkeypatch.setattr(module, "CACHE_ROOT", tmp_path / "twin_lab")
    monkeypatch.setattr(module, "EXPORT_ROOT", tmp_path / "exports")
    monkeypatch.setattr(module, "_references", lambda repo_root: {})
    monkeypatch.setattr(
        "sys.argv",
        [
            "slac-cache",
            "migrate",
            reference["bundle_id"],
            "--source",
            str(legacy),
            "--json",
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["source_preserved"] is True
    monkeypatch.setattr("sys.argv", ["slac-cache", "list", "--json"])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["roots"][0]["path"] == str(root)
    entries = report["roots"][0]["entries"]
    assert any(entry["kind"] == "archive" for entry in entries)
    artifact = next(entry for entry in entries if entry["kind"] == "artifact")
    assert artifact["source_urls"] == [Path(result["archive"]).as_uri()]
    assert artifact["assembly"] == "43841 test"
    monkeypatch.setattr("sys.argv", ["slac-cache", "restore", reference["bundle_id"], "--json"])
    main()
    assert json.loads(capsys.readouterr().out)["installed"] == result["installed"]


def test_archiving_an_existing_bundle_preserves_manifest_identity(saved_bundle, tmp_path):
    _, _, original, reference = saved_bundle
    archived = archive_installed_bundle(original, tmp_path / "recreated.tar.gz")
    assert archived["bundle_id"] == reference["bundle_id"]
    assert archived["sha256"] == reference["sha256"]
    with pytest.raises(ValueError, match="outside"):
        archive_installed_bundle(original, original / "unsafe.tar.gz")
    assert not (original / "unsafe.tar.gz").exists()


def test_migration_rejects_symlinked_sources_and_restore_rejects_wrong_references(
    saved_bundle,
    tmp_path,
):
    root, legacy, original, reference = saved_bundle
    link = tmp_path / "linked-store"
    link.symlink_to(legacy, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        migrate_bundle(reference["bundle_id"], link)
    assert not root.exists()
    result = migrate_bundle(reference["bundle_id"], legacy)
    selected = Path(result["reference"])
    recovery = json.loads(selected.read_text())
    recovery["bundle_id"] = "a" * 64
    selected.write_text(json.dumps(recovery))
    with pytest.raises(ValueError, match="does not match"):
        restore_bundle(reference["bundle_id"])
    assert verify_bundle(original, reference)
