import json
import os
from pathlib import Path

import pytest

from twin_lab.artifacts import create_bundle, install_bundle
from twin_lab.cache_inventory import inventory, main


def _bundle(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "mesh.obj").write_text("saved expensive geometry", encoding="utf-8")
    cad = {"assembly_name": "Reviewed 43841", "revision_id": "revision-abc"}
    reference = create_bundle(
        source,
        tmp_path / "bundle.tar.gz",
        inputs={},
        metadata={"cad": cad},
    )
    reference["cad"] = cad
    repo = tmp_path / "repo"
    bindings = repo / "cad/revisions/revision-abc/bundles"
    bindings.mkdir(parents=True)
    (bindings / "saved.json").write_text(json.dumps({"reference": reference}), encoding="utf-8")
    return repo, reference


def test_inventory_reports_installed_missing_and_unclassified_without_modifying_data(tmp_path):
    repo, reference = _bundle(tmp_path)
    cache = repo / ".cache/twin_lab"
    installed = install_bundle(reference, cache / "artifacts")
    working = cache / "stage-cad/model"
    working.mkdir(parents=True)
    (working / "mesh.obj").write_bytes(b"working")
    unknown = cache / "old-experiment"
    unknown.mkdir()
    (unknown / "result.bin").write_bytes(b"123")
    missing_reference = {**reference, "bundle_id": "a" * 64}
    (repo / "cad/missing.artifacts.json").write_text(json.dumps(missing_reference))
    before = {
        path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode)
        for path in cache.rglob("*")
        if path.is_file()
    }

    report = inventory([cache], repo_root=repo)
    entries = {Path(entry["path"]).name: entry for entry in report["roots"][0]["entries"]}
    artifact = entries[reference["bundle_id"]]
    assert artifact["status"] == "present-unverified"
    assert artifact["assembly"] == "Reviewed 43841"
    assert artifact["revision_id"] == "revision-abc"
    assert artifact["source_urls"] == [reference["url"]]
    assert artifact["usage"]["file_count"] == 2
    assert artifact["usage"]["logical_bytes"] == sum(
        path.stat().st_size for path in before if path.parent == installed
    )
    assert entries["a" * 64]["status"] == "missing"
    assert entries["a" * 64]["usage"]["logical_bytes"] == 0
    assert entries["model"]["kind"] == "tessellation"
    assert entries["old-experiment"]["kind"] == "unclassified"
    assert report["totals"]["file_count"] == 4
    assert before == {
        path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode)
        for path in cache.rglob("*")
        if path.is_file()
    }


def test_metadata_problems_are_visible_and_contents_are_never_assumed_verified(tmp_path):
    repo, reference = _bundle(tmp_path)
    artifacts = tmp_path / "artifacts"
    installed = install_bundle(reference, artifacts)
    (installed / "mesh.obj").chmod(0o644)
    (installed / "mesh.obj").write_text("corrupt contents")
    incomplete = artifacts / ("b" * 64)
    incomplete.mkdir()
    invalid = artifacts / ("c" * 64)
    invalid.mkdir()
    (invalid / "bundle.json").write_text("{invalid json")

    entries = {
        entry["bundle_id"]: entry
        for entry in inventory([artifacts], repo_root=repo)["roots"][0]["entries"]
    }
    assert entries[reference["bundle_id"]]["status"] == "present-unverified"
    assert entries["b" * 64]["status"] == "incomplete"
    assert entries["b" * 64]["notes"]
    assert entries["c" * 64]["status"] == "invalid-metadata"
    assert entries["c" * 64]["notes"]


def test_symlinks_are_not_followed_and_hardlinks_are_deduplicated_in_totals(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    data = first / "data.bin"
    data.write_bytes(b"abcd")
    os.link(data, second / "same.bin")
    external = tmp_path / "outside"
    external.mkdir()
    (external / "large.bin").write_bytes(b"x" * 10000)
    link = first / "outside-link"
    link.symlink_to(external, target_is_directory=True)
    report = inventory([first, second], repo_root=tmp_path / "repo")
    assert report["totals"]["file_count"] == 2
    assert report["totals"]["symlink_count"] == 1
    assert report["totals"]["logical_bytes"] == 8 + link.lstat().st_size
    if hasattr(data.stat(), "st_blocks"):
        expected = sum(path.lstat().st_blocks * 512 for path in (first, second, data, link))
        assert report["totals"]["allocated_bytes"] == expected
    assert report["roots"][0]["entries"][1]["status"] == "symlink-not-followed"


def test_roots_are_explicit_missing_roots_are_reported_and_overlaps_are_rejected(tmp_path):
    missing = tmp_path / "missing"
    report = inventory([missing], repo_root=tmp_path)
    assert report["roots"][0]["status"] == "missing"
    assert report["totals"]["file_count"] == 0
    assert not missing.exists()
    with pytest.raises(ValueError, match="overlap"):
        inventory([tmp_path, tmp_path / "nested"], repo_root=tmp_path)
    link = tmp_path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        inventory([link], repo_root=tmp_path)


def test_exports_are_listed_as_individual_archives_and_build_workspaces(tmp_path):
    exports = tmp_path / "exports"
    (exports / "artifacts").mkdir(parents=True)
    (exports / "artifacts/saved.tar.gz").write_bytes(b"archive")
    cache = tmp_path / "twin_lab"
    (cache / "artifact-build-interrupted").mkdir(parents=True)
    (cache / "artifact-build-interrupted/progress.json").write_text("{}")
    report = inventory([exports, cache], repo_root=tmp_path / "repo")
    assert report["roots"][0]["entries"][0]["kind"] == "archive"
    assert report["roots"][1]["entries"][0]["kind"] == "build-workspace"
    assert report["totals"]["logical_bytes"] == 9


def test_sparse_files_report_allocation_separately_from_logical_size(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    sparse = root / "large.bin"
    with sparse.open("wb") as stream:
        stream.seek(16 * 1024 * 1024)
        stream.write(b"x")
    facts = sparse.stat()
    if not hasattr(facts, "st_blocks") or facts.st_blocks * 512 >= facts.st_size:
        pytest.skip("Filesystem does not expose sparse-file allocation")
    report = inventory([root], repo_root=tmp_path / "repo")
    entry = report["roots"][0]["entries"][0]
    assert entry["usage"]["logical_bytes"] == 16 * 1024 * 1024 + 1
    assert entry["usage"]["allocated_bytes"] == facts.st_blocks * 512
    assert report["totals"]["allocated_bytes"] < report["totals"]["logical_bytes"]


def test_cli_json_shapes_and_scan_errors_are_explicit(tmp_path, monkeypatch, capsys):
    import twin_lab.cache_inventory as module

    root = tmp_path / "cache"
    root.mkdir()
    (root / "data").write_bytes(b"hello")
    monkeypatch.setattr(module, "_references", lambda repo_root: {})
    for command in ("list", "usage"):
        monkeypatch.setattr("sys.argv", ["slac-cache", command, "--root", str(root), "--json"])
        main()
        report = json.loads(capsys.readouterr().out)
        assert report["schema"] == "twin-lab-cache-inventory/v1"
        assert report["totals"]["logical_bytes"] == 5
        assert ("entries" in report["roots"][0]) == (command == "list")

    def denied(path, counters):
        raise PermissionError("cannot read saved geometry")

    monkeypatch.setattr(module, "_measure", denied)
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "cannot read saved geometry" in capsys.readouterr().err
