import json
import subprocess
import sys
from pathlib import Path

import pytest

from twin_lab.artifacts import create_bundle, install_bundle, verify_bundle
from twin_lab.cache_inventory import inventory, main
from twin_lab.cache_lifecycle import (
    bundle_in_use,
    bundle_lock,
    cleanup_plan,
    pin_bundle,
    purge_bundle,
    quarantine_bundle,
    undo_quarantine,
    unpin_bundle,
)
from twin_lab.storage import migrate_bundle, restore_bundle


@pytest.fixture
def saved(tmp_path, monkeypatch):
    root = tmp_path / "durable"
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(root))
    source = tmp_path / "source"
    (source / "nested").mkdir(parents=True)
    (source / "nested/mesh.obj").write_bytes(b"valuable geometry")
    reference = create_bundle(source, tmp_path / "saved.tar.gz", inputs={})
    legacy = tmp_path / "legacy"
    original = install_bundle(reference, legacy)
    migrated = migrate_bundle(reference["bundle_id"], legacy)
    return root, original, Path(migrated["installed"]), reference


def test_quarantine_preserves_files_and_modes_and_undo_never_overwrites(saved):
    root, original, installed, reference = saved
    bundle_id = reference["bundle_id"]
    before = {
        path.relative_to(installed): (path.read_bytes(), path.stat().st_mode)
        for path in installed.rglob("*") if path.is_file()
    }
    mode = installed.stat().st_mode
    moved = quarantine_bundle(bundle_id, bundle_id)
    assert not installed.exists()
    assert moved == root / "quarantine" / bundle_id
    assert moved.stat().st_mode == mode
    assert before == {
        path.relative_to(moved): (path.read_bytes(), path.stat().st_mode)
        for path in moved.rglob("*") if path.is_file()
    }
    assert verify_bundle(original, reference)
    assert cleanup_plan(bundle_id)["status"] == "quarantined"
    installed.mkdir()
    with pytest.raises(ValueError, match="already exists"):
        undo_quarantine(bundle_id)
    installed.rmdir()
    assert undo_quarantine(bundle_id) == installed
    assert verify_bundle(installed, reference)


def test_confirmation_pins_and_active_viewers_block_cleanup(saved):
    _, _, installed, reference = saved
    bundle_id = reference["bundle_id"]
    with pytest.raises(ValueError, match="--confirm"):
        quarantine_bundle(bundle_id, "different")
    pin_bundle(bundle_id, "tomorrow's presentation")
    assert cleanup_plan(bundle_id)["pin"]["reason"] == "tomorrow's presentation"
    with pytest.raises(ValueError, match="pinned"):
        quarantine_bundle(bundle_id, bundle_id)
    unpin_bundle(bundle_id)
    with bundle_in_use(installed):
        assert cleanup_plan(bundle_id)["active"] is True
        with pytest.raises(ValueError, match="in use"):
            quarantine_bundle(bundle_id, bundle_id)
    assert cleanup_plan(bundle_id)["active"] is False
    assert quarantine_bundle(bundle_id, bundle_id).is_dir()
    with bundle_lock(bundle_id):
        with pytest.raises(ValueError, match="in use"):
            purge_bundle(bundle_id, bundle_id)


def test_purge_retains_verified_recovery_and_only_removes_selected_quarantine(saved):
    root, original, installed, reference = saved
    bundle_id = reference["bundle_id"]
    other = root / "quarantine" / ("a" * 64)
    other.mkdir(parents=True)
    (other / "keep").write_bytes(b"untouched")
    quarantine_bundle(bundle_id, bundle_id)
    purge_bundle(bundle_id, bundle_id)
    assert not (root / "quarantine" / bundle_id).exists()
    assert (other / "keep").read_bytes() == b"untouched"
    assert verify_bundle(original, reference)
    assert restore_bundle(bundle_id) == installed
    assert verify_bundle(installed, reference)


def test_purge_refuses_missing_corrupt_or_wrong_bundle_recovery_without_touching_data(saved):
    root, _, _, reference = saved
    bundle_id = reference["bundle_id"]
    moved = quarantine_bundle(bundle_id, bundle_id)
    archive = root / "archives" / f"{reference['sha256']}.tar.gz"
    bytes_before = archive.read_bytes()
    archive.rename(archive.with_suffix(".unavailable"))
    with pytest.raises(ValueError, match="No retained"):
        purge_bundle(bundle_id, bundle_id)
    archive.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        purge_bundle(bundle_id, bundle_id)
    assert verify_bundle(moved, reference)
    archive.write_bytes(bytes_before)
    selected = root / "references" / f"{bundle_id}.json"
    value = json.loads(selected.read_text())
    value["bundle_id"] = "a" * 64
    selected.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="does not match"):
        purge_bundle(bundle_id, bundle_id)
    assert verify_bundle(moved, reference)


def test_readonly_plan_creates_nothing_and_links_and_bad_ids_are_rejected(tmp_path, monkeypatch):
    root = tmp_path / "durable"
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(root))
    assert cleanup_plan("a" * 64)["status"] == "missing"
    assert not root.exists()
    for bundle_id in ("../outside", "a" * 63, "A" * 64):
        with pytest.raises(ValueError, match="exact"):
            cleanup_plan(bundle_id)
    (root / "artifacts").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_bytes(b"safe")
    (root / "artifacts" / ("a" * 64)).symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        quarantine_bundle("a" * 64, "a" * 64)
    assert (outside / "keep").read_bytes() == b"safe"


def test_cli_lifecycle_and_quarantine_storage_reporting(saved, monkeypatch, capsys):
    import twin_lab.cache_inventory as module

    root, _, _, reference = saved
    bundle_id = reference["bundle_id"]
    monkeypatch.setattr(module, "_references", lambda repo_root: {})
    monkeypatch.setattr(
        "sys.argv", ["slac-cache", "quarantine", bundle_id, "--confirm", bundle_id, "--json"]
    )
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "quarantined"
    entries = inventory([root], repo_root=root / "empty")["roots"][0]["entries"]
    moved = next(entry for entry in entries if entry["kind"] == "quarantine")
    assert moved["bundle_id"] == bundle_id
    assert moved["usage"]["file_count"] == 2
    monkeypatch.setattr("sys.argv", ["slac-cache", "undo", bundle_id, "--json"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "installed"


def test_collision_viewer_holds_lease_until_run_returns_and_releases_on_failure(
    saved, monkeypatch,
):
    from twin_lab import cad_catalog, collision_viewer

    _, _, installed, reference = saved
    bundle_id = reference["bundle_id"]
    installed.chmod(0o755)
    (installed / "runtime.json").write_text(json.dumps({"collision_mode": "convex"}))
    installed.chmod(0o555)
    monkeypatch.setattr(cad_catalog, "resolve_revision_runtime", lambda *args, **kwargs: installed)

    def run(*args, **kwargs):
        assert cleanup_plan(bundle_id)["active"] is True
        with pytest.raises(ValueError, match="in use"):
            quarantine_bundle(bundle_id, bundle_id)
        raise ValueError("fixture viewer failure")

    monkeypatch.setattr(collision_viewer, "run_collision_viewer", run)
    monkeypatch.setattr(
        "sys.argv", ["slac-collision", "--revision", "fixture-12345678", "--offline"]
    )
    with pytest.raises(SystemExit) as error:
        collision_viewer.main()
    assert error.value.code == 2
    assert cleanup_plan(bundle_id)["active"] is False


def test_reader_lock_blocks_another_process_and_release_allows_cleanup(saved):
    _, _, installed, reference = saved
    code = (
        "from twin_lab.cache_lifecycle import bundle_lock\n"
        f"try:\n with bundle_lock('{reference['bundle_id']}', exclusive=True): pass\n"
        "except ValueError: print('blocked')\n"
        "else: print('available')\n"
    )
    with bundle_in_use(installed):
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=10
        )
        assert result.stdout.strip() == "blocked"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=10
    )
    assert result.stdout.strip() == "available"


def test_failed_move_restores_original_permissions_and_keeps_payload(saved, monkeypatch):
    _, _, installed, reference = saved
    mode = installed.stat().st_mode

    def denied(*args, **kwargs):
        raise PermissionError("fixture rename denied")

    monkeypatch.setattr(Path, "rename", denied)
    with pytest.raises(PermissionError, match="rename denied"):
        quarantine_bundle(reference["bundle_id"], reference["bundle_id"])
    assert installed.stat().st_mode == mode
    assert verify_bundle(installed, reference)
