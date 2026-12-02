import io
import json
import os
from pathlib import Path

import pytest

from twin_lab.artifacts import create_bundle, install_bundle, reference_access, verify_bundle
from twin_lab.cache_inventory import (
    availability,
    check_remote_bundle,
    fetch_published_bundle,
    inventory,
    main,
)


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


@pytest.mark.parametrize(("url", "expected"), [
    ("https://github.com/owner/repo/releases/download/tag/bundle.tar.gz",
     "remote-reference-unchecked"),
    ("file:///other-workstation/bundle.tar.gz", "local-only"),
    ("https://127.0.0.2/bundle.tar.gz", "local-only"),
    ("https://[::1]/bundle.tar.gz", "local-only"),
    ("https://localhost./bundle.tar.gz", "local-only"),
    ("http://example.com/bundle.tar.gz", "unknown"),
    (None, "unknown"),
])
def test_source_labels_do_not_confuse_local_urls_with_cross_device_access(url, expected):
    assert reference_access({"url": url}) == expected


def _remote_reference(repo, reference):
    remote = {**reference, "url": "https://example.com/published.tar.gz"}
    selected = repo / "cad/revisions/revision-abc/bundles/saved.json"
    selected.write_text(json.dumps({"reference": remote}))
    return remote


def test_availability_on_empty_device_lists_sources_without_network_or_creating_storage(
    tmp_path, monkeypatch,
):
    repo, reference = _bundle(tmp_path)
    remote = _remote_reference(repo, reference)
    local = {**reference, "bundle_id": "a" * 64}
    (repo / "cad/local.artifacts.json").write_text(json.dumps(local))
    root = tmp_path / "durable"
    legacy = tmp_path / "legacy"

    def no_network(*args, **kwargs):
        pytest.fail("Read-only availability must not access the network")

    monkeypatch.setattr("urllib.request.urlopen", no_network)
    bundles = {
        entry["bundle_id"]: entry
        for entry in availability(root, legacy, repo_root=repo)["bundles"]
    }
    assert bundles[reference["bundle_id"]]["remote_status"] == "remote-reference-unchecked"
    assert bundles[reference["bundle_id"]]["remote_urls"] == [remote["url"]]
    assert bundles[reference["bundle_id"]]["fetch_command"] == (
        f"slac-cache fetch {reference['bundle_id']}"
    )
    assert bundles["a" * 64]["remote_status"] == "local-only"
    assert bundles["a" * 64]["fetch_command"] is None
    assert all(entry["local_status"] == "missing" for entry in bundles.values())
    assert not root.exists()
    assert not legacy.exists()


def test_local_recovery_does_not_mask_published_source_or_imply_synchronization(tmp_path):
    repo, reference = _bundle(tmp_path)
    remote = _remote_reference(repo, reference)
    root = tmp_path / "durable"
    installed = install_bundle(reference, root / "artifacts")
    (root / "references").mkdir()
    (root / "references/saved.json").write_text(json.dumps(reference))
    report = availability(root, tmp_path / "legacy", repo_root=repo)["bundles"][0]
    assert report["remote_status"] == "remote-reference-unchecked"
    assert report["installed_paths"] == [str(installed)]
    assert report["local_status"] == "present-unverified"
    entry = inventory([root], repo_root=repo)["roots"][0]["entries"]
    artifact = next(item for item in entry if item["kind"] == "artifact")
    assert artifact["remote_urls"] == [remote["url"]]
    assert artifact["local_urls"] == [reference["url"]]
    local_report = availability(root, tmp_path / "legacy", repo_root=tmp_path / "empty-repo")
    assert local_report["bundles"][0]["remote_status"] == "local-only"
    assert local_report["bundles"][0]["fetch_command"] is None
    assert local_report["bundles"][0]["repository_reference"] is False


def test_published_fetch_prepares_empty_device_and_retains_verified_offline_data(
    tmp_path, monkeypatch,
):
    import twin_lab.cache_inventory as module

    repo, reference = _bundle(tmp_path)
    remote = _remote_reference(repo, reference)
    root = tmp_path / "durable"
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(root))
    monkeypatch.setattr(module, "CACHE_ROOT", tmp_path / "empty-cache")
    requested = []

    def download(url, **kwargs):
        requested.append(url)
        return io.BytesIO((tmp_path / "bundle.tar.gz").read_bytes())

    monkeypatch.setattr("urllib.request.urlopen", download)
    installed = fetch_published_bundle(reference["bundle_id"], repo_root=repo)
    assert requested == [remote["url"]]
    assert installed == root / "artifacts" / reference["bundle_id"]
    assert verify_bundle(installed, remote)
    assert (root / "archives" / f"{reference['sha256']}.tar.gz").is_file()
    assert (root / "references" / f"{reference['bundle_id']}.json").is_file()
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: pytest.fail("offline"))
    assert install_bundle(remote, root / "artifacts", offline=True) == installed


def test_remote_check_ignores_existing_cache_and_cleans_temporary_verified_copy(
    tmp_path, monkeypatch,
):
    repo, reference = _bundle(tmp_path)
    remote = _remote_reference(repo, reference)
    root = tmp_path / "durable"
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(root))
    existing = install_bundle(reference, root / "artifacts")
    before = (existing / "mesh.obj").stat()
    requested = []
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    def download(url, **kwargs):
        requested.append(url)
        return io.BytesIO((tmp_path / "bundle.tar.gz").read_bytes())

    monkeypatch.setattr("urllib.request.urlopen", download)
    result = check_remote_bundle(reference["bundle_id"], repo_root=repo)
    assert result["remote_status"] == "verified-this-run"
    assert result["payload_file_count"] == 1
    assert result["archive_sha256"] == reference["sha256"]
    assert requested == [remote["url"]]
    assert before == (existing / "mesh.obj").stat()
    assert not list(tmp_path.glob("twinlab-remote-check-*"))


def test_local_only_fetch_and_failed_remote_checks_stop_without_rebuilding_or_changing_cache(
    tmp_path, monkeypatch,
):
    from urllib.error import HTTPError

    repo, reference = _bundle(tmp_path)
    root = tmp_path / "durable"
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(root))
    with pytest.raises(ValueError, match="No remote repository reference"):
        fetch_published_bundle(reference["bundle_id"], repo_root=repo)
    remote = _remote_reference(repo, reference)

    def unavailable(url, **kwargs):
        raise HTTPError(url, 404, "Missing published asset", None, None)

    monkeypatch.setattr("urllib.request.urlopen", unavailable)
    with pytest.raises(HTTPError, match="Missing published asset"):
        check_remote_bundle(reference["bundle_id"], repo_root=repo)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: io.BytesIO(b"corrupt"))
    with pytest.raises(ValueError, match="checksum mismatch"):
        check_remote_bundle(remote["bundle_id"], repo_root=repo)
    assert not root.exists()


def test_cross_device_cli_discovery_fetch_check_and_failure_are_explicit(
    tmp_path, monkeypatch, capsys,
):
    import twin_lab.cache_inventory as module

    repo, reference = _bundle(tmp_path)
    remote = _remote_reference(repo, reference)
    monkeypatch.setenv("TWIN_LAB_STORAGE_ROOT", str(tmp_path / "durable"))
    monkeypatch.setattr(module, "CACHE_ROOT", tmp_path / "empty-cache")
    monkeypatch.setattr(module, "_references", lambda repo_root: {remote["bundle_id"]: [remote]})
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: io.BytesIO((tmp_path / "bundle.tar.gz").read_bytes()),
    )
    monkeypatch.setattr("sys.argv", ["slac-cache", "availability", "--json"])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["schema"] == "twin-lab-cache-availability/v1"
    assert report["bundles"][0]["local_status"] == "missing"
    for command in ("fetch", "check-remote"):
        monkeypatch.setattr("sys.argv", ["slac-cache", command, remote["bundle_id"], "--json"])
        main()
        result = json.loads(capsys.readouterr().out)
        assert result["bundle_id"] == remote["bundle_id"]
    monkeypatch.setattr("sys.argv", ["slac-cache", "fetch", "a" * 64])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "Local recovery data is not synchronized" in capsys.readouterr().err
