"""Tests for convex decomposition caching, clearance reporting, and viewer sliders."""

from __future__ import annotations

import json
import math
import os
from concurrent.futures import Future
from types import SimpleNamespace

import pytest
import yaml

from twin_lab.clearance_refine import Refinement
from twin_lab.collision import (
    Clearance,
    ClearanceReport,
    CollisionModel,
    _pair_key,
    _short,
    part_of,
    read_collision_excluded_parts,
    read_home_ignored_pairs,
    read_ignored_pairs,
)
from twin_lab.collision_viewer import (
    OFFENDER_LIMIT,
    SliderJoint,
    _CollisionWorker,
    _Highlighter,
    _KinematicView,
    _offender_labels,
    _set_offender_readout,
    _set_readout,
    read_joint_metadata,
)
from twin_lab.convex_collision import (
    CACHE_SCHEMA,
    ConvexPart,
    DecompositionSettings,
    PartSettings,
    _clear_part_dir,
    _override_snippet,
    _read_manifest,
    _read_part_marker,
    _write_manifest,
    _write_part_marker,
    cached_hull_count,
    invalidate_parts,
    part_settings_from_config,
    read_obj_parts,
    read_part_refs,
)

SPLIT_OBJ = """\
o P001
v 0 0 0
v 1 0 0
v 0 1 0
f 1 2 3
o P002
v 0 0 5
v 1 0 5
v 0 1 5
f 4 5 6
"""


def test_collision_only_cover_highlight_is_translucent() -> None:
    import numpy as np

    class MeshcatStub:
        def SetTriangleMesh(self, path, vertices, faces, rgba):
            self.path = path
            self.vertices = vertices
            self.faces = faces
            self.rgba = rgba

        def SetTransform(self, path, pose):
            pass

        def SetProperty(self, path, name, value):
            pass

    meshcat = MeshcatStub()
    highlighter = _Highlighter.__new__(_Highlighter)
    highlighter._meshcat = meshcat
    highlighter._refiner = None
    highlighter._collision_only_parts = frozenset({"P2050"})
    part_key = "cover/P2050"
    vertices = np.asarray([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    faces = np.asarray([[0, 1, 2]], dtype=np.int32)
    highlighter._parts = {part_key: ("/cover", "P2050", object())}
    highlighter._part_meshes = {part_key: (vertices, faces)}
    highlighter._geometry_parts = {
        "assembly::cover_P2050_000": part_key,
        "assembly::cover_P2050_001": part_key,
    }
    highlighter._uploaded = {}
    highlighter._shown = {}

    class Report:
        def geometry_states(self):
            return {
                "assembly::cover_P2050_000": "close",
                "assembly::cover_P2050_001": "interference",
            }

    highlighter.update(Report())
    assert meshcat.path == "/cover"
    np.testing.assert_array_equal(meshcat.vertices, vertices.T)
    np.testing.assert_array_equal(meshcat.faces, faces.T)
    assert meshcat.rgba.r() > 0.9
    assert meshcat.rgba.a() == pytest.approx(0.42)

    class CloseReport:
        def geometry_states(self):
            return {"assembly::cover_P2050_000": "close"}

    highlighter.update(CloseReport())
    assert meshcat.rgba.g() > 0.7
    assert meshcat.rgba.a() == pytest.approx(0.42)


def test_highlight_falls_back_to_hulls_without_a_cad_mesh() -> None:
    calls = []
    meshcat = SimpleNamespace(
        SetObject=lambda path, shape, rgba: calls.append(("object", path, shape, rgba)),
        SetTransform=lambda path, pose: calls.append(("transform", path, pose)),
        SetProperty=lambda path, name, value: calls.append(("property", path, name, value)),
    )
    highlighter = _Highlighter.__new__(_Highlighter)
    highlighter._meshcat = meshcat
    highlighter._refiner = None
    highlighter._collision_only_parts = frozenset()
    part_key = "lift/P920"
    highlighter._parts = {part_key: ("/lift/P920", "P920", object())}
    highlighter._part_meshes = {}
    highlighter._hulls = {part_key: [("hull 0", "pose 0"), ("hull 1", "pose 1")]}
    highlighter._geometry_parts = {"lift::p920_000": part_key, "lift::p920_001": part_key}
    highlighter._uploaded = {}
    highlighter._shown = {}
    report = SimpleNamespace(geometry_states=lambda: {"lift::p920_001": "interference"})

    highlighter.update(report)

    objects = [call for call in calls if call[0] == "object"]
    assert [(path, shape) for _, path, shape, _ in objects] == [
        ("/lift/P920/0", "hull 0"),
        ("/lift/P920/1", "hull 1"),
    ]
    assert all(rgba.r() > 0.9 and rgba.a() == 1.0 for *_, rgba in objects)
    assert ("transform", "/lift/P920/1", "pose 1") in calls
    assert ("property", "/lift/P920", "visible", True) in calls
    assert highlighter._shown == {part_key: "interference"}

    highlighter.clear()

    assert calls[-1] == ("property", "/lift/P920", "visible", False)


def test_read_obj_parts_splits_on_group_markers_and_rebases_indices(tmp_path):
    path = tmp_path / "merged.obj"
    path.write_text(SPLIT_OBJ, encoding="utf-8")

    parts = read_obj_parts(path)

    assert [ref for ref, _, _ in parts] == ["P001", "P002"]
    assert parts[1][1] == [(0.0, 0.0, 5.0), (1.0, 0.0, 5.0), (0.0, 1.0, 5.0)]
    # The second face used global indices 4-6; after splitting it must be local 0-2.
    assert parts[1][2] == [(0, 1, 2)]


def test_read_obj_parts_falls_back_to_the_file_stem_without_group_markers(tmp_path):
    path = tmp_path / "kohzu_sa04b.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")

    parts = read_obj_parts(path)

    assert [ref for ref, _, _ in parts] == ["kohzu_sa04b"]
    assert parts[0][2] == [(0, 1, 2)]


def test_read_part_refs_indexes_exactly_like_read_obj_parts(tmp_path):
    path = tmp_path / "merged.obj"
    # The empty P002 group must be skipped by both, or cache markers index the wrong part.
    path.write_text(SPLIT_OBJ.replace("o P002", "o P002\no P003"), encoding="utf-8")

    assert read_part_refs(path) == [ref for ref, _, _ in read_obj_parts(path)] == ["P001", "P003"]


def test_invalidate_parts_drops_only_the_named_parts(tmp_path):
    source = tmp_path / "merged.obj"
    source.write_text(SPLIT_OBJ, encoding="utf-8")
    part_dir = tmp_path / "cache" / "merged"
    part_dir.mkdir(parents=True)
    (part_dir / "manifest.json").write_text("{}", encoding="utf-8")
    settings = DecompositionSettings()
    kept = []
    for index, ref in enumerate(read_part_refs(source)):
        hull = part_dir / f"{ref.lower()}_hull000.obj"
        hull.write_text("v 0 0 0\n", encoding="utf-8")
        _write_part_marker(
            part_dir / f"part{index:04d}.json",
            source,
            settings,
            ConvexPart(source=source, part_ref=ref, hulls=(hull,)),
        )
        kept.append(hull)

    removed = invalidate_parts(tmp_path / "cache", source, [0])

    assert removed == 1
    assert not kept[0].exists() and not (part_dir / "part0000.json").exists()
    assert kept[1].exists() and (part_dir / "part0001.json").exists()
    # The manifest vouches for the whole source, so it must go or nothing is dispatched.
    assert not (part_dir / "manifest.json").exists()
    assert cached_hull_count(tmp_path / "cache", source, 0) is None
    assert cached_hull_count(tmp_path / "cache", source, 1) == 1


def test_override_snippet_parses_back_into_the_same_settings():
    resolver = PartSettings(
        DecompositionSettings(),
        {
            "P650": DecompositionSettings(threshold=0.01, max_hulls=64, preprocess_resolution=400),
            "P651": DecompositionSettings(threshold=0.01, max_hulls=64, preprocess_resolution=400),
            "P900": DecompositionSettings(threshold=0.02, max_hulls=8),
        },
    )

    snippet = yaml.safe_load(_override_snippet(["P900", "P651", "P650"], resolver))
    parsed = part_settings_from_config(snippet["decomposition"])

    assert len(snippet["decomposition"]["overrides"]) == 2
    for ref in ("P650", "P651", "P900"):
        assert parsed.for_part(ref) == resolver.for_part(ref)


def test_decomposition_settings_round_trip_through_the_cache_key():
    settings = DecompositionSettings(threshold=0.02, max_hulls=16, seed=7)

    assert settings.as_dict() == {"threshold": 0.02, "max_hulls": 16, "seed": 7}
    # The manifest must be JSON-serialisable so cache validation can compare it verbatim.
    assert json.loads(json.dumps(settings.as_dict())) == settings.as_dict()
    assert CACHE_SCHEMA.startswith("slac-convex-decomposition/")


def test_preprocessing_resolution_is_inherited_and_changes_the_cache_key():
    resolver = part_settings_from_config({
        "preprocess_resolution": 200,
        "overrides": [{"refs": ["P750"], "preprocess_resolution": 800}],
    })

    assert resolver.default.preprocess_resolution == 200
    assert resolver.for_part("P750").preprocess_resolution == 800
    assert resolver.for_part("P750").as_dict()["preprocess_resolution"] == 800
    assert resolver.default.as_dict() != resolver.for_part("P750").as_dict()
    assert "preprocess_resolution" not in DecompositionSettings().as_dict()


def test_preprocessing_resolution_must_be_positive():
    with pytest.raises(ValueError, match="preprocess_resolution"):
        DecompositionSettings(preprocess_resolution=0)


def test_decomposition_passes_preprocessing_resolution_to_coacd(monkeypatch, tmp_path):
    import coacd

    from twin_lab import convex_collision

    source = tmp_path / "part.obj"
    source.write_text("o P750\nv 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 2 3\nf 1 3 4\n")
    calls = []

    def decompose(mesh, **settings):
        calls.append(settings)
        return []

    monkeypatch.setattr(coacd, "run_coacd", decompose)
    part_dir = tmp_path / "cache"
    part_dir.mkdir()
    settings = DecompositionSettings(preprocess_resolution=200)

    convex_collision._decompose_part(source, part_dir, settings, 0)

    assert calls == [{
        "threshold": 0.05, "max_convex_hull": 32, "seed": 0,
        "preprocess_resolution": 200,
    }]
    marker = json.loads((part_dir / "part0000.json").read_text())
    assert marker["settings"]["preprocess_resolution"] == 200


@pytest.mark.parametrize(
    ("geometry_name", "expected"),
    [
        ("stack::link::stack::a043_moving_1_collision", "A043"),
        ("stack::link::stack::environment_a037_enclosure_assembly_1_collision", "A037"),
        ("stack::link::stack::p901_hull003_collision", "P901"),
        ("stack::link::stack::kohzu_sa04b_collision", "kohzu_sa04b_collision"),
    ],
)
def test_part_of_finds_references_that_are_delimited_by_underscores(geometry_name, expected):
    assert part_of(geometry_name) == expected


def test_short_names_a_geometry_by_its_link_and_part():
    name = "stack::north_crystal_02_a050_motion::stack::a050_moving_1_collision"

    assert _short(name) == "north_crystal_02_a050_motion/A050"


def test_pair_key_is_order_independent():
    assert _pair_key("A050", "A037") == _pair_key("A037", "A050")


def test_clearance_report_splits_touching_from_warnings():
    report = ClearanceReport(
        clearances=(
            Clearance("a::l::a::a001_collision", "a::l::a::a002_collision", -0.002),
            Clearance("a::l::a::a003_collision", "a::l::a::a004_collision", 0.0),
            Clearance("a::l::a::a005_collision", "a::l::a::a006_collision", 0.003),
            Clearance("a::l::a::a007_collision", "a::l::a::a008_collision", 0.009),
        ),
        warn_m=0.005,
    )

    assert [item.distance_m for item in report.touching] == [-0.002, 0.0]
    assert [item.distance_m for item in report.warnings] == [0.003]
    assert report.worst_m == -0.002
    assert "TOUCHING" in report.summary()


def test_clearance_counts_are_reported_per_part_pair_not_per_hull():
    # Two hulls of A001 touch one hull of A002, which is one interface, not two.
    report = ClearanceReport(
        clearances=(
            Clearance("a::l::a::a001_000_collision", "a::l::a::a002_000_collision", -0.002),
            Clearance("a::l::a::a001_001_collision", "a::l::a::a002_000_collision", -0.001),
            Clearance("a::l::a::a003_000_collision", "a::l::a::a004_000_collision", 0.003),
        ),
        warn_m=0.005,
    )

    assert report.touching_pairs == (("A001", "A002"),)
    assert report.warning_pairs == (("A003", "A004"),)
    assert "1 part pairs touching, 1 more within 5 mm" in report.summary()


def test_a_part_pair_inside_the_band_is_not_counted_again_as_a_warning():
    report = ClearanceReport(
        clearances=(
            Clearance("a::l::a::a001_000_collision", "a::l::a::a002_000_collision", -0.002),
            Clearance("a::l::a::a001_001_collision", "a::l::a::a002_001_collision", 0.003),
        ),
        warn_m=0.005,
    )

    assert report.touching_pairs == (("A001", "A002"),)
    assert report.warning_pairs == ()


def _hull_pair(first: str, second: str, distance_m: float) -> Clearance:
    return Clearance(
        f"a::l::a::{first.lower()}_000_collision",
        f"a::l::a::{second.lower()}_000_collision",
        distance_m,
    )


def test_a_cad_recheck_clears_a_contact_the_hulls_invented():
    report = ClearanceReport(clearances=(_hull_pair("A001", "A002", -0.002),), warn_m=0.005)

    corrected = report.corrected([_refinement(("A001", "A002"), -0.002, mesh_distance_m=0.006)])

    assert corrected.clearances == ()
    assert corrected.status == "clear"


def test_a_cad_recheck_that_only_opens_the_gap_leaves_the_pair_in_the_band():
    report = ClearanceReport(clearances=(_hull_pair("A001", "A002", -0.002),), warn_m=0.005)

    corrected = report.corrected([_refinement(("A001", "A002"), -0.002, mesh_distance_m=0.001)])

    assert corrected.status == "close"
    assert corrected.clearances[0].distance_m == pytest.approx(0.001)


def test_a_cad_recheck_can_never_make_a_pair_look_closer_than_its_hulls():
    """Hulls enclose their parts, so a correction that closes a gap is the correction failing."""

    report = ClearanceReport(clearances=(_hull_pair("A001", "A002", 0.003),), warn_m=0.005)

    corrected = report.corrected([_refinement(("A001", "A002"), 0.003, mesh_distance_m=-0.004)])

    assert corrected.clearances[0].distance_m == pytest.approx(0.003)


def test_a_cad_recheck_corrects_every_hull_pair_of_the_part_pair_and_resorts():
    report = ClearanceReport(
        clearances=(
            _hull_pair("A001", "A002", -0.002),
            Clearance("a::l::a::a001_001_collision", "a::l::a::a002_001_collision", -0.001),
            _hull_pair("A003", "A004", 0.001),
        ),
        warn_m=0.005,
    )

    corrected = report.corrected([_refinement(("A001", "A002"), -0.002, mesh_distance_m=0.004)])

    assert corrected.touching_pairs == ()
    assert [item.distance_m for item in corrected.clearances] == pytest.approx(
        [0.001, 0.004, 0.004]
    )


def test_a_pair_the_recheck_could_not_measure_stays_as_the_hulls_reported_it():
    report = ClearanceReport(clearances=(_hull_pair("A001", "A002", -0.002),), warn_m=0.005)

    corrected = report.corrected([_refinement(("A001", "A002"), -0.002)])

    assert corrected is report


def _refinement(parts, hull_distance_m, *, bulge_m=None, mesh_distance_m=None) -> Refinement:
    return Refinement(
        parts=parts,
        hull_distance_m=hull_distance_m,
        bulge_m=bulge_m,
        mesh_distance_m=mesh_distance_m,
    )


def test_offender_labels_state_each_pair_by_its_own_clearance():
    """A near miss listed under a contact used to read TOUCHING and never turn red."""

    report = ClearanceReport(
        clearances=(
            Clearance("a::l::a::a001_000_collision", "a::l::a::a002_000_collision", -0.002),
            Clearance("a::l::a::a003_000_collision", "a::l::a::a004_000_collision", 0.003),
            Clearance("a::l::a::a005_000_collision", "a::l::a::a006_000_collision", 0.004),
        ),
        warn_m=0.005,
    )

    assert _offender_labels(report, OFFENDER_LIMIT) == [
        "TOUCHING 1: A001 <-> A002",
        "CLOSE 1: A003 <-> A004",
        "CLOSE 2: A005 <-> A006",
    ]


def test_offender_labels_admit_the_pairs_they_leave_out():
    report = ClearanceReport(
        clearances=tuple(
            Clearance(
                f"a::l::a::a{index:03d}_000_collision",
                f"a::l::a::b{index:03d}_000_collision",
                -0.001 * (index + 1),
            )
            for index in range(5)
        ),
        warn_m=0.005,
    )

    labels = _offender_labels(report, 3)

    assert len(labels) == 4
    assert labels[-1] == "+2 more part pairs (see Log clearance report)"
    # Drake pastes a control name into a single-quoted JS literal and evals it.
    assert not any("'" in label for label in labels)


def test_empty_clearance_report_reads_as_clear():
    report = ClearanceReport(clearances=(), warn_m=0.005)

    assert report.worst_m is None
    assert report.summary() == "clear: nothing within 5 mm"


def test_collision_worker_discards_old_pose_results_and_keeps_only_one_query(monkeypatch):
    from twin_lab import collision_viewer

    context = SimpleNamespace(Clone=lambda: pytest.fail("worker must not clone query state"))
    model = SimpleNamespace(context=context)
    submitted = []

    class Executor:
        def __init__(self, **kwargs):
            pass

        def submit(self, *args):
            future = Future()
            submitted.append((future, args))
            return future

        def shutdown(self, **kwargs):
            pass

    monkeypatch.setattr(collision_viewer, "ThreadPoolExecutor", Executor)
    worker = _CollisionWorker(model)
    assert worker._model is model
    positions = {"lift": 0.0}
    worker.submit("old", positions, warn_m=0.0)
    positions["lift"] = 0.1
    assert submitted[0][1][1] == {"lift": 0.0}
    assert worker.poll("new") is None
    with pytest.raises(RuntimeError, match="already running"):
        worker.submit("new", positions, warn_m=0.0)
    submitted[0][0].set_result(("old report", (), 2.0))
    assert worker.poll("new") is None
    assert not worker.busy
    worker.submit("new", positions, warn_m=0.0)
    submitted[1][0].set_result(("current report", (), 0.1))
    assert worker.poll("new") == ("current report", (), 0.1)
    worker.submit("new", positions, warn_m=0.0)
    worker.invalidate()
    submitted[2][0].set_result(("disabled report", (), 0.2))
    assert worker.poll("new") is None
    worker.close()


@pytest.mark.parametrize("refiner", [None, object()])
def test_collision_model_exposes_verification_capability(refiner):
    model = object.__new__(CollisionModel)
    model.refiner = refiner

    assert model.supports_verification == (refiner is not None)


@pytest.mark.parametrize("supports_verification", [False, True])
def test_collision_accuracy_toggle_is_available_when_supported_and_defaults_off(
    monkeypatch, tmp_path, supports_verification
):
    import pydrake.geometry

    from twin_lab import collision_viewer, meshcat_ui, scene

    (tmp_path / "rig.sdf").touch()
    sliders = {}
    meshcat = SimpleNamespace(
        AddSlider=lambda name, *settings: sliders.update({name: settings}),
        AddButton=lambda *args: None,
        GetButtonClicks=lambda name: 1,
    )
    model = SimpleNamespace(
        supports_verification=supports_verification,
        refiner=None,
        reopened_joints=0,
        collision_excluded_parts=frozenset(),
        set_reviewed_home=lambda positions: None,
        context=SimpleNamespace(Clone=lambda: object()),
    )
    monkeypatch.setattr(pydrake.geometry, "Meshcat", lambda params: meshcat)
    monkeypatch.setattr(meshcat_ui, "patch_meshcat_page", lambda: None)
    monkeypatch.setattr(meshcat_ui, "announce_viewer", lambda *args: None)
    monkeypatch.setattr(
        scene, "load_scene",
        lambda *args, **kwargs: SimpleNamespace(
            diagram=SimpleNamespace(ForcedPublish=lambda context: None)
        ),
    )
    monkeypatch.setattr(collision_viewer, "CollisionModel", lambda *args: model)
    monkeypatch.setattr(collision_viewer, "read_joint_metadata", lambda package: [])
    monkeypatch.setattr(collision_viewer, "_Highlighter", lambda *args: None)
    monkeypatch.setattr(collision_viewer, "_KinematicView", lambda *args: None)
    monkeypatch.setattr(collision_viewer, "_proximity_geometry_count", lambda model: 0)

    collision_viewer.run_collision_viewer(tmp_path)

    assert collision_viewer.VERIFY_LABEL == "Collision accuracy check"
    if supports_verification:
        assert sliders[collision_viewer.VERIFY_LABEL] == (0.0, 1.0, 1.0, 0.0)
    else:
        assert collision_viewer.VERIFY_LABEL not in sliders


def test_collision_worker_only_refines_when_accuracy_is_enabled():
    raw = ClearanceReport((Clearance("P001", "P002", -0.002),), warn_m=0.0)
    checked = ClearanceReport((), warn_m=0.0)
    calls = []

    def verify(report, **options):
        calls.append((report, options))
        return checked, ()

    model = SimpleNamespace(
        context=SimpleNamespace(Clone=lambda: object()),
        set_positions=lambda positions: None,
        report=lambda **options: raw,
        verify=verify,
    )
    worker = _CollisionWorker(model)
    try:
        for enabled in (False, True, False):
            key = ((), 0.0, enabled)
            worker.submit(key, {}, warn_m=0.0, verify=enabled, with_mesh=True)
            worker._future.result(timeout=5)
            report, _, _, _ = worker.poll(key)
            assert report is (checked if enabled else raw)
        assert calls == [(raw, {"limit": OFFENDER_LIMIT, "with_mesh": True})]
    finally:
        worker.close()


def test_checking_readout_replaces_clear_and_reports_completed_duration():
    labels = []
    meshcat = SimpleNamespace(AddButton=labels.append, DeleteButton=labels.remove)
    report = ClearanceReport(clearances=(), warn_m=0.0)
    previous = _set_offender_readout(meshcat, report, [], show_all=True, check_seconds=0.25)
    assert labels == ["clear: nothing within 0 mm", "Collision check: 0.25 s"]
    pending = _set_readout(meshcat, ["Checking current pose..."], previous)
    assert labels == ["Checking current pose..."]
    assert _set_readout(meshcat, pending, pending) is pending


def test_geometry_states_paint_contact_red_and_near_misses_yellow():
    shared = "a::l::a::a003_collision"
    report = ClearanceReport(
        clearances=(
            Clearance("a::l::a::a001_collision", "a::l::a::a002_collision", -0.002),
            Clearance(shared, "a::l::a::a004_collision", 0.001),
            # The shared geometry also touches, and contact has to win over the near miss.
            Clearance("a::l::a::a005_collision", shared, -0.001),
            Clearance("a::l::a::a006_collision", "a::l::a::a007_collision", 0.009),
        ),
        warn_m=0.005,
    )

    states = report.geometry_states()

    assert states["a::l::a::a001_collision"] == "interference"
    assert states["a::l::a::a004_collision"] == "close"
    assert states[shared] == "interference"
    # Beyond the warning band nothing is painted, so a clear pose leaves the model alone.
    assert "a::l::a::a006_collision" not in states


ANCHORED_ENVIRONMENT_SDF = """\
<?xml version="1.0"?>
<sdf version="1.9">
  <model name="rig">
    <link name="assembly_base">
      <collision name="a010_fixed_0_p001_collision">
        <pose>0 0 0 0 0 0</pose>
        <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
      </collision>
      <collision name="environment_wall_p002_collision">
        <pose>1 0 0 0 0 0</pose>
        <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
      </collision>
    </link>
    <link name="stack_01_a010_motion">
      <pose>0 0 0.2 0 0 0</pose>
      <inertial><mass>1</mass>
        <inertia><ixx>1</ixx><iyy>1</iyy><izz>1</izz></inertia>
      </inertial>
      <collision name="a010_moving_1_p003_collision">
        <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
      </collision>
    </link>
    <joint name="assembly_base_to_world" type="fixed">
      <parent>world</parent><child>assembly_base</child>
    </joint>
    <joint name="stack_a010_motion" type="prismatic">
      <parent>assembly_base</parent><child>stack_01_a010_motion</child>
      <axis><xyz>1 0 0</xyz><limit><lower>-1</lower><upper>1</upper></limit></axis>
    </joint>
  </model>
</sdf>
"""


def test_the_environment_stays_checked_against_a_stages_first_moving_link(tmp_path):
    """Drake filters bodies either side of a joint, which would hide the whole room.

    The static environment shares one anchored body with each stage's fixed rail, so the
    default filter has to be reopened for everything except that stage's own rail.
    """

    from pydrake.geometry import Role

    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    path = tmp_path / "rig.sdf"
    path.write_text(ANCHORED_ENVIRONMENT_SDF, encoding="utf-8")
    model = CollisionModel(load_scene(path))
    inspector = model.scene.scene_graph.model_inspector()
    ids = {
        inspector.GetName(geometry_id).rsplit("::", 1)[-1]: geometry_id
        for geometry_id in inspector.GetAllGeometryIds(Role.kProximity)
    }
    context = model.scene.scene_graph.GetMyContextFromRoot(model.context)
    query = model.scene.scene_graph.get_query_output_port().Eval(context)
    live = query.inspector()

    assert model.reopened_joints == 1
    moving = ids["a010_moving_1_p003_collision"]
    assert not live.CollisionFiltered(moving, ids["environment_wall_p002_collision"])
    # The stage's own rail is genuinely adjacent across the joint, so it stays filtered.
    assert live.CollisionFiltered(moving, ids["a010_fixed_0_p001_collision"])


def test_background_collision_query_owns_full_context_and_preserves_reviewed_filters(tmp_path):
    from pydrake.geometry import Role

    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    path = tmp_path / "rig.sdf"
    path.write_text(ANCHORED_ENVIRONMENT_SDF, encoding="utf-8")
    model = CollisionModel(load_scene(path))
    model.set_positions({"stack_a010_motion": 0.25})
    expected = model.report(warn_m=1.0)
    model.set_positions({"stack_a010_motion": 0.0})
    view = _KinematicView(model)
    worker = _CollisionWorker(model)
    try:
        worker.submit("moved", {"stack_a010_motion": 0.25}, warn_m=1.0)
        worker._future.result(timeout=10)
        report, _, elapsed, _ = worker.poll("moved")
        assert report.clearances
        assert report == expected
        assert elapsed >= 0.0
        plant = model.scene.plant
        assert plant.GetPositions(view._context)[0] == 0.0
        assert plant.GetPositions(plant.GetMyContextFromRoot(worker._model.context))[0] == 0.25
        graph = model.scene.scene_graph
        query = graph.get_query_output_port().Eval(
            graph.GetMyContextFromRoot(worker._model.context)
        )
        inspector = query.inspector()
        ids = {
            inspector.GetName(geometry).rsplit("::", 1)[-1]: geometry
            for geometry in inspector.GetAllGeometryIds(Role.kProximity)
        }
        moving = ids["a010_moving_1_p003_collision"]
        assert not inspector.CollisionFiltered(moving, ids["environment_wall_p002_collision"])
        assert inspector.CollisionFiltered(moving, ids["a010_fixed_0_p001_collision"])
    finally:
        worker.close()


def test_kinematic_view_matches_drake_geometry_poses_and_publishes_without_query_state(tmp_path):
    import numpy as np
    from pydrake.geometry import Role

    from twin_lab.scene import load_scene

    path = tmp_path / "rig.sdf"
    path.write_text(ANCHORED_ENVIRONMENT_SDF, encoding="utf-8")
    model = CollisionModel(load_scene(path))
    model.set_positions({"stack_a010_motion": 0.1})
    view = _KinematicView(model)
    view.set_positions({"stack_a010_motion": 5.0})  # Same limit clamping as collision.
    model.set_positions({"stack_a010_motion": 5.0})
    graph = model.scene.scene_graph
    query = graph.get_query_output_port().Eval(graph.GetMyContextFromRoot(model.context))
    for geometry in query.inspector().GetAllGeometryIds(Role.kProximity):
        np.testing.assert_allclose(
            view.GetPoseInWorld(geometry).GetAsMatrix4(),
            query.GetPoseInWorld(geometry).GetAsMatrix4(),
        )
    transforms = {}
    view.publish(SimpleNamespace(SetTransform=lambda path, pose: transforms.update({path: pose})))
    assert "/drake/visualizer/rig/stack_01_a010_motion" in transforms
    np.testing.assert_allclose(
        transforms["/drake/visualizer/rig/stack_01_a010_motion"].GetAsMatrix4(),
        model.scene.plant.GetBodyByName("stack_01_a010_motion").EvalPoseInWorld(
            model.scene.plant.GetMyContextFromRoot(model.context)
        ).GetAsMatrix4(),
    )
    view.set_positions({"stack_a010_motion": -0.5})
    assert model.scene.plant.GetPositions(
        model.scene.plant.GetMyContextFromRoot(model.context)
    )[0] == 1.0


def test_collision_worker_traces_beams_on_its_owned_context_without_disabling_queries(monkeypatch):
    from twin_lab import collision_viewer

    positions = {}
    raw = ClearanceReport((), warn_m=0.005)
    model = SimpleNamespace(
        set_positions=lambda pose: positions.update(pose),
        report=lambda **options: raw,
    )
    traced = []

    def trace(model_arg, specs):
        assert model_arg is model
        traced.append((dict(positions), specs))
        return ["beam result"]

    monkeypatch.setattr(collision_viewer, "_trace_beams", trace)
    worker = _CollisionWorker(model)
    try:
        for detect in (True, False):
            worker.submit(detect, {"axis": 0.2}, warn_m=0.005, beams=("beam",), detect=detect)
            worker._future.result(timeout=5)
            report, _, _, (paths, beam_seconds) = worker.poll(detect)
            assert report is (raw if detect else None)
            assert paths == ["beam result"]
            assert beam_seconds >= 0.0
        assert traced == [({"axis": 0.2}, ("beam",))] * 2
    finally:
        worker.close()


def test_beam_only_query_does_not_display_a_pending_clearance_check(monkeypatch, tmp_path):
    import pydrake.geometry

    from twin_lab import collision_viewer, meshcat_ui, scene

    (tmp_path / "rig.sdf").touch()
    ticks = iter((0, 1))
    labels = []
    meshcat = SimpleNamespace(
        AddSlider=lambda *args: None,
        AddButton=lambda *args: None,
        GetButtonClicks=lambda name: next(ticks) if name == "Stop viewer" else 0,
        GetSliderValue=lambda name: 1.0 if name == collision_viewer.BEAM_LABEL else 0.0,
        Flush=lambda: None,
    )
    fake_scene = SimpleNamespace(diagram=SimpleNamespace(ForcedPublish=lambda context: None))
    model = SimpleNamespace(
        supports_verification=False, refiner=None, reopened_joints=0,
        collision_excluded_parts=frozenset(), context=object(),
        set_reviewed_home=lambda positions: None, set_positions=lambda positions: None,
    )
    monkeypatch.setattr(pydrake.geometry, "Meshcat", lambda params: meshcat)
    monkeypatch.setattr(meshcat_ui, "patch_meshcat_page", lambda: None)
    monkeypatch.setattr(meshcat_ui, "announce_viewer", lambda *args: None)
    monkeypatch.setattr(scene, "load_scene", lambda *args, **kwargs: fake_scene)
    monkeypatch.setattr(collision_viewer, "CollisionModel", lambda *args: model)
    monkeypatch.setattr(collision_viewer, "read_joint_metadata", lambda package: [])
    monkeypatch.setattr(collision_viewer, "_proximity_geometry_count", lambda model: 0)
    monkeypatch.setattr(collision_viewer, "_Highlighter", lambda *args: SimpleNamespace(
        clear=lambda: None, isolate=lambda *args: None,
    ))
    monkeypatch.setattr(collision_viewer, "_KinematicView", lambda *args: SimpleNamespace(
        set_positions=lambda positions: None, publish=lambda meshcat: None,
    ))
    monkeypatch.setattr(collision_viewer, "_resolve_beams", lambda *args: ["beam"])
    monkeypatch.setattr(collision_viewer, "_trace_beams", lambda *args: [])
    monkeypatch.setattr(collision_viewer, "_BeamDrawer", lambda *args: SimpleNamespace())
    monkeypatch.setattr(collision_viewer, "_reset_status", lambda *args: None)
    monkeypatch.setattr(collision_viewer, "_set_readout",
                        lambda _meshcat, current, previous: labels.extend(current) or current)
    collision_viewer.run_collision_viewer(tmp_path)
    assert not labels


STACKED_STAGE_SDF = """\
<?xml version="1.0"?>
<sdf version="1.9">
    <model name="rig">
        <link name="assembly_base">
            <collision name="environment_wall_p002_collision">
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
            <collision name="a010_fixed_0_p001_collision">
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
        </link>
        <link name="stack_01_a010_motion">
            <inertial><mass>1</mass>
                <inertia><ixx>1</ixx><iyy>1</iyy><izz>1</izz></inertia>
            </inertial>
            <collision name="a010_moving_1_p003_collision">
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
            <collision name="a011_fixed_1_p004_collision">
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
        </link>
        <link name="stack_02_a011_motion">
            <inertial><mass>1</mass>
                <inertia><ixx>1</ixx><iyy>1</iyy><izz>1</izz></inertia>
            </inertial>
            <collision name="a011_moving_1_p005_collision">
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
            <collision name="a011_attachment_1_p006_collision">
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
        </link>
        <joint name="test_stack_a010_motion" type="prismatic">
            <parent>assembly_base</parent><child>stack_01_a010_motion</child>
            <axis><xyz>1 0 0</xyz><limit><lower>-1</lower><upper>1</upper></limit></axis>
        </joint>
        <joint name="test_stack_a011_motion" type="SECOND_JOINT_TYPE">
            <parent>stack_01_a010_motion</parent><child>stack_02_a011_motion</child>
            <axis><xyz>0 0 1</xyz><limit><lower>-1</lower><upper>1</upper></limit></axis>
        </joint>
        <joint name="assembly_base_to_world" type="fixed">
            <parent>world</parent><child>assembly_base</child>
        </joint>
    </model>
</sdf>
"""


@pytest.mark.parametrize(
    ("second_joint_type", "same_stack_pair_filtered"),
    [("prismatic", True), ("revolute", False)],
)
def test_same_stack_clearance_filter_preserves_rotary_sweeps(
    tmp_path, second_joint_type, same_stack_pair_filtered
):
    from pydrake.geometry import Role

    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    path = tmp_path / "stack.sdf"
    path.write_text(
        STACKED_STAGE_SDF.replace("SECOND_JOINT_TYPE", second_joint_type), encoding="utf-8"
    )
    model = CollisionModel(load_scene(path))
    model.set_reviewed_home({"test_stack_a010_motion": 0.0, "test_stack_a011_motion": 0.0})
    inspector = model.scene.scene_graph.model_inspector()
    ids = {
        part_of(inspector.GetName(geometry_id)): geometry_id
        for geometry_id in inspector.GetAllGeometryIds(Role.kProximity)
    }
    context = model.scene.scene_graph.GetMyContextFromRoot(model.context)
    query = model.scene.scene_graph.get_query_output_port().Eval(context)
    live = query.inspector()

    assert live.CollisionFiltered(ids["P004"], ids["P005"])
    assert live.CollisionFiltered(ids["P003"], ids["P006"]) is same_stack_pair_filtered
    report = model.report()
    pair_reported = any(set(clearance.parts) == {"P003", "P006"} for clearance in report.clearances)
    assert not pair_reported
    assert report.status == "clear"
    assert not any(set(clearance.parts) == {"P002", "P003"} for clearance in report.clearances)

    moved_joint = "test_stack_a010_motion" if same_stack_pair_filtered else "test_stack_a011_motion"
    model.set_positions({moved_joint: 0.05})
    moved_report = model.report()
    expected_pair = {"P002", "P003"} if same_stack_pair_filtered else {"P003", "P006"}
    assert any(set(clearance.parts) == expected_pair for clearance in moved_report.clearances)


def test_read_ignored_pairs_is_order_independent(tmp_path):
    path = tmp_path / "ignore.yaml"
    path.write_text(
        "ignored_pairs:\n"
        "  - pair: [A050, A037]\n"
        "    reason: cable tray passes through the reviewed envelope\n",
        encoding="utf-8",
    )

    pairs = read_ignored_pairs(path)

    assert _pair_key("A037", "A050") in pairs
    assert _pair_key("A050", "A037") in pairs


def test_home_ignored_pairs_return_to_collision_checks_after_motion(tmp_path):
    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(
        "home_ignored_pairs:\n"
        "  - pair: [P002, P003]\n"
        "    reason: reviewed home mount relationship\n",
        encoding="utf-8",
    )
    collision = STACKED_STAGE_SDF.replace(
        "<collision name=\"a010_moving_1_p003_collision\">\n"
        "                <geometry>",
        "<collision name=\"a010_moving_1_p003_collision\">\n"
        "                <pose>0.104 0 0 0 0 0</pose>\n"
        "                <geometry>",
    )
    path = tmp_path / "stack.sdf"
    path.write_text(collision.replace("SECOND_JOINT_TYPE", "prismatic"), encoding="utf-8")

    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    model = CollisionModel(
        load_scene(path), home_ignored_pairs=read_home_ignored_pairs(inventory)
    )
    model.set_reviewed_home(
        {"test_stack_a010_motion": 0.0, "test_stack_a011_motion": 0.0}
    )

    assert any(
        {part_of(clearance.a), part_of(clearance.b)} == {"P002", "P003"}
        and clearance.distance_m > 0.0
        for clearance in model.scene.signed_distances(model.context, max_distance_m=0.005)
    )
    assert not any(
        set(clearance.parts) == {"P002", "P003"}
        for clearance in model.report().clearances
    )

    model.set_positions({"test_stack_a010_motion": -0.005})
    assert any(
        set(clearance.parts) == {"P002", "P003"} and clearance.distance_m <= 0.0
        for clearance in model.report().clearances
    )


BRANCHED_STAGE_SDF = """\
<?xml version="1.0"?>
<sdf version="1.9">
    <model name="rig">
        <link name="assembly_base">
            <collision name="chamber_p001_collision">
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
            <collision name="port_p007_collision">
                <pose>0 0 0.3 0 0 0</pose>
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
        </link>
        <link name="jet_x">
            <inertial><mass>1</mass>
                <inertia><ixx>1</ixx><iyy>1</iyy><izz>1</izz></inertia>
            </inertial>
        </link>
        <link name="jet_y">
            <inertial><mass>1</mass>
                <inertia><ixx>1</ixx><iyy>1</iyy><izz>1</izz></inertia>
            </inertial>
            <collision name="adapter_p002_collision">
                <pose>0.09 0 0 0 0 0</pose>
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
            <collision name="nozzle_p008_collision">
                <pose>0 0 0.402 0 0 0</pose>
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
        </link>
        <link name="detector">
            <inertial><mass>1</mass>
                <inertia><ixx>1</ixx><iyy>1</iyy><izz>1</izz></inertia>
            </inertial>
            <collision name="sensor_p003_collision">
                <pose>1 0 0 0 0 0</pose>
                <geometry><box><size>0.1 0.1 0.1</size></box></geometry>
            </collision>
        </link>
        <joint name="jet_x_joint" type="prismatic">
            <parent>assembly_base</parent><child>jet_x</child>
            <axis><xyz>1 0 0</xyz><limit><lower>-1</lower><upper>1</upper></limit></axis>
        </joint>
        <joint name="jet_y_joint" type="prismatic">
            <parent>jet_x</parent><child>jet_y</child>
            <axis><xyz>0 0 1</xyz><limit><lower>-1</lower><upper>1</upper></limit></axis>
        </joint>
        <joint name="detector_joint" type="prismatic">
            <parent>assembly_base</parent><child>detector</child>
            <axis><xyz>0 1 0</xyz><limit><lower>-1</lower><upper>1</upper></limit></axis>
        </joint>
        <joint name="assembly_base_to_world" type="fixed">
            <parent>world</parent><child>assembly_base</child>
        </joint>
    </model>
</sdf>
"""


def test_home_baseline_follows_relative_pose_not_unrelated_motion(tmp_path):
    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(
        "home_ignored_pairs:\n"
        "  - pair: [P007, P008]\n"
        "    reason: reviewed home clearance\n",
        encoding="utf-8",
    )
    path = tmp_path / "branched.sdf"
    path.write_text(BRANCHED_STAGE_SDF, encoding="utf-8")
    model = CollisionModel(
        load_scene(path), home_ignored_pairs=read_home_ignored_pairs(inventory)
    )
    home = {"jet_x_joint": 0.0, "jet_y_joint": 0.0, "detector_joint": 0.0}
    model.set_reviewed_home(home)

    def pairs():
        return {frozenset(clearance.parts) for clearance in model.report(warn_m=0.005).clearances}

    raw = {
        frozenset((part_of(item.a), part_of(item.b)))
        for item in model.scene.signed_distances(model.context, max_distance_m=0.005)
    }
    assert {frozenset({"P001", "P002"}), frozenset({"P007", "P008"})} <= raw
    assert pairs() == set()

    model.set_positions({"detector_joint": 0.2})
    assert pairs() == set()

    model.set_positions({"detector_joint": 0.0, "jet_y_joint": 0.001})
    assert pairs() == {frozenset({"P001", "P002"}), frozenset({"P007", "P008"})}

    model.set_positions({"jet_y_joint": 0.0, "jet_x_joint": 0.001})
    assert frozenset({"P001", "P002"}) in pairs()


def test_camera_stage_base_to_breadboard_is_a_reviewed_ignored_pair(tmp_path):
    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(
        "ignored_pairs:\n"
        "  - pair: [P642, P2033]\n"
        "    reason: fixed camera-stage base mounted to breadboard\n",
        encoding="utf-8",
    )
    sdf_path = tmp_path / "stack.sdf"
    sdf_path.write_text(
        STACKED_STAGE_SDF.replace("SECOND_JOINT_TYPE", "prismatic")
        .replace("p002", "p2033")
        .replace("p003", "p642"),
        encoding="utf-8",
    )
    from pydrake.geometry import Role

    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    model = CollisionModel(load_scene(sdf_path), read_ignored_pairs(inventory))
    inspector = model.scene.scene_graph.model_inspector()
    context = model.scene.scene_graph.GetMyContextFromRoot(model.context)
    query = model.scene.scene_graph.get_query_output_port().Eval(context)
    parts = {
        part_of(inspector.GetName(geometry_id)): geometry_id
        for geometry_id in inspector.GetAllGeometryIds(Role.kProximity)
    }

    assert not query.inspector().CollisionFiltered(parts["P2033"], parts["P642"])
    assert not any(
        set(clearance.parts) == {"P2033", "P642"} for clearance in model.report().clearances
    )


def test_camera_mounts_to_rotary_stage_are_not_clearance_warnings(tmp_path):
    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(
        "ignored_pairs:\n"
        "  - pair: [A043, P647]\n"
        "    reason: camera bracket mounted to rotary stage\n"
        "  - pair: [A043, P644]\n"
        "    reason: camera mount fixed to rotary stage\n",
        encoding="utf-8",
    )
    path = tmp_path / "stack.sdf"
    path.write_text(
        STACKED_STAGE_SDF.replace("SECOND_JOINT_TYPE", "prismatic")
        .replace("p002", "a043")
        .replace("p003", "p647")
        .replace("p004", "p644"),
        encoding="utf-8",
    )
    model = CollisionModel(load_scene(path), read_ignored_pairs(inventory))
    raw = model.scene.signed_distances(model.context, max_distance_m=0.005)
    report = model.report()
    pairs = {frozenset((part_of(item.a), part_of(item.b))) for item in raw}

    assert frozenset(("A043", "P647")) in pairs
    assert frozenset(("A043", "P644")) in pairs
    assert not any(
        set(clearance.parts) in ({"A043", "P647"}, {"A043", "P644"})
        for clearance in report.clearances
    )


def test_intentional_chamber_to_camera_mount_pair_is_ignored(tmp_path):
    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(
        "ignored_pairs:\n"
        "  - pair: [P516, P647]\n"
        "    reason: chamber support and camera bracket are mounted together\n",
        encoding="utf-8",
    )
    path = tmp_path / "stack.sdf"
    path.write_text(
        STACKED_STAGE_SDF.replace("SECOND_JOINT_TYPE", "prismatic")
        .replace("p002", "p516")
        .replace("p003", "p647"),
        encoding="utf-8",
    )
    model = CollisionModel(load_scene(path), read_ignored_pairs(inventory))
    raw = model.scene.signed_distances(model.context, max_distance_m=0.005)
    report = model.report()

    assert any(set((part_of(item.a), part_of(item.b))) == {"P516", "P647"} for item in raw)
    assert not any(set(clearance.parts) == {"P516", "P647"} for clearance in report.clearances)


@pytest.mark.parametrize(
    ("support_ref", "stage_ref"),
    [
        ("P349", "P258"),
        ("P330", "P251"),
        ("P330", "P252"),
        ("P232", "P300"),
        ("P232", "P301"),
    ],
)
def test_detector_stage_to_its_fixed_support_is_not_a_clearance_warning(
    tmp_path, support_ref, stage_ref
):
    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(
        "ignored_pairs:\n"
        f"  - pair: [{support_ref}, {stage_ref}]\n"
        "    reason: detector stage mount to fixed support\n",
        encoding="utf-8",
    )
    path = tmp_path / "stack.sdf"
    path.write_text(
        STACKED_STAGE_SDF.replace("SECOND_JOINT_TYPE", "prismatic")
        .replace("p002", support_ref.lower())
        .replace("p003", stage_ref.lower()),
        encoding="utf-8",
    )
    model = CollisionModel(load_scene(path), read_ignored_pairs(inventory))
    raw = model.scene.signed_distances(model.context, max_distance_m=0.005)
    report = model.report()

    expected = {support_ref, stage_ref}
    assert any(set((part_of(item.a), part_of(item.b))) == expected for item in raw)
    assert not any(set(clearance.parts) == expected for clearance in report.clearances)


def test_collision_excluded_parts_are_filtered_from_the_whole_scene(tmp_path):
    from pydrake.geometry import Role

    from twin_lab.collision import CollisionModel
    from twin_lab.scene import load_scene

    path = tmp_path / "stack.sdf"
    path.write_text(STACKED_STAGE_SDF.replace("SECOND_JOINT_TYPE", "prismatic"), encoding="utf-8")
    model = CollisionModel(load_scene(path), collision_excluded_parts=frozenset({"P002"}))
    inspector = model.scene.scene_graph.model_inspector()
    ids = {
        part_of(inspector.GetName(geometry_id)): geometry_id
        for geometry_id in inspector.GetAllGeometryIds(Role.kProximity)
    }
    context = model.scene.scene_graph.GetMyContextFromRoot(model.context)
    query = model.scene.scene_graph.get_query_output_port().Eval(context)

    assert query.inspector().CollisionFiltered(ids["P002"], ids["P003"])
    assert not any("P002" in clearance.parts for clearance in model.report().clearances)


def test_read_collision_excluded_parts_normalizes_references(tmp_path):
    path = tmp_path / "review.yaml"
    path.write_text("collision_excluded_parts: [P514, p527]\n", encoding="utf-8")

    assert read_collision_excluded_parts(path) == frozenset({"P514", "P527"})


def test_prismatic_slider_bounds_are_reported_in_millimetres_about_the_logical_home():
    joint = SliderJoint(
        joint_name="detector_a041_motion",
        stack="Detector",
        stage_ref="A041",
        joint_type="prismatic",
        sdf_lower=-0.4,
        sdf_upper=0.0,
        logical_offset=0.0,
        reviewed_home=0.0,
    )

    assert joint.unit == "mm"
    assert joint.slider_bounds() == pytest.approx((-400.0, 0.0, 0.0))
    assert joint.to_sdf(-250.0) == pytest.approx(-0.25)


def test_revolute_slider_bounds_recentre_on_the_reviewed_home_angle():
    # A049 is reviewed in degrees over [150, 210] with a logical home of 180 degrees.
    joint = SliderJoint(
        joint_name="north_crystal_a049_motion",
        stack="North Crystal",
        stage_ref="A049",
        joint_type="revolute",
        sdf_lower=math.radians(-30.0),
        sdf_upper=math.radians(30.0),
        logical_offset=math.pi,
        reviewed_home=math.pi,
    )

    lower, upper, home = joint.slider_bounds()

    assert (lower, upper, home) == pytest.approx((150.0, 210.0, 180.0))
    assert joint.unit == "deg"
    # A slider reading of 180 degrees must sit at the SDF origin, not at pi.
    assert joint.to_sdf(180.0) == pytest.approx(0.0)
    assert joint.to_sdf(210.0) == pytest.approx(math.radians(30.0))


def test_slider_home_follows_the_reviewed_home_not_the_cad_pose():
    # A066/A064/A060 are modelled 3.105 mm off centre, but travel is [-4, +4] mm
    # and the reviewed home is the centre of travel.
    joint = SliderJoint(
        joint_name="north_polycap_a066_z",
        stack="North Polycap",
        stage_ref="A066",
        joint_type="prismatic",
        sdf_lower=-0.000894545,
        sdf_upper=0.007105455,
        logical_offset=-0.003105455,
        reviewed_home=0.0,
    )

    assert joint.slider_bounds() == pytest.approx((-4.0, 4.0, 0.0))
    # Home still has to map back onto the CAD-relative SDF coordinate.
    assert joint.to_sdf(0.0) == pytest.approx(0.003105455)


def test_read_joint_metadata_parses_the_compiled_table(tmp_path):
    (tmp_path / "joint_metadata.csv").write_text(
        "joint_name,stack,stage_ref,type,sdf_lower,sdf_upper,logical_home_offset,"
        "reviewed_home,units,axis_x,axis_y,axis_z\n"
        "detector_a041_motion,Detector,A041,prismatic,-0.4,0.0,0.0,0.0,m,1,0,0\n"
        "lj_detector_1_a024_motion,LJ Detector 1,A024,prismatic,-0.004,0.004,0,0,m,0,0,1\n"
        "lj_detector_2_a030_motion,LJ Detector 2,A030,prismatic,-0.004,0.004,0,0,m,0,0,1\n",
        encoding="utf-8",
    )

    joints = read_joint_metadata(tmp_path)

    assert [joint.label for joint in joints] == [
        "Detector / A041 detector_a041_motion (mm)",
        "Lower Slit / A024 motion (mm)",
        "Upper Slit / A030 motion (mm)",
    ]
    assert joints[0].slider_bounds() == pytest.approx((-400.0, 0.0, 0.0))


def _marker_fixture(tmp_path):
    """A source mesh plus a part directory holding one finished hull."""

    source = tmp_path / "static_A037.obj"
    source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 2 3\n", encoding="utf-8")
    part_dir = tmp_path / "cache" / "static_a037"
    part_dir.mkdir(parents=True)
    hull = part_dir / "p650_hull000.obj"
    hull.write_text("v 0 0 0\n", encoding="utf-8")
    part = ConvexPart(source=source, part_ref="P650", hulls=(hull,))
    return source, part_dir, part


def test_part_marker_round_trips_so_an_interrupted_build_resumes(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    marker = part_dir / "part0005.json"

    _write_part_marker(marker, source, settings, part)
    resumed = _read_part_marker(marker, source, settings)

    assert resumed is not None
    assert resumed.part_ref == "P650"
    assert resumed.hulls == (part_dir / "p650_hull000.obj",)


def test_part_marker_is_rejected_when_settings_change(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    marker = part_dir / "part0005.json"
    _write_part_marker(marker, source, DecompositionSettings(), part)

    assert _read_part_marker(marker, source, DecompositionSettings(max_hulls=4)) is None


def test_part_marker_is_rejected_when_the_source_mesh_changes(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    marker = part_dir / "part0005.json"
    _write_part_marker(marker, source, settings, part)

    source.write_text("v 0 0 0\nv 2 0 0\nv 0 2 0\nv 0 0 2\nf 1 2 3\n", encoding="utf-8")

    assert _read_part_marker(marker, source, settings) is None


def test_part_marker_is_rejected_when_its_hull_file_is_missing(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    marker = part_dir / "part0005.json"
    _write_part_marker(marker, source, settings, part)
    part.hulls[0].unlink()

    assert _read_part_marker(marker, source, settings) is None


def test_clear_part_dir_keeps_hulls_a_marker_vouches_for(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    _write_part_marker(part_dir / "part0005.json", source, settings, part)
    orphan = part_dir / "p999_hull000.obj"
    orphan.write_text("v 0 0 0\n", encoding="utf-8")

    _clear_part_dir(part_dir, source, settings)

    # Resumable work survives; hulls from a half-finished part do not.
    assert part.hulls[0].exists()
    assert not orphan.exists()


def test_clear_part_dir_drops_markers_from_an_earlier_generation(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    marker = part_dir / "part0005.json"
    _write_part_marker(marker, source, DecompositionSettings(max_hulls=4), part)

    _clear_part_dir(part_dir, source, DecompositionSettings())

    assert not marker.exists()
    assert not part.hulls[0].exists()


def _touch(path, *, seconds=10):
    """Bump mtime without touching content, the way re-tessellation does."""

    stamp = path.stat().st_mtime_ns + seconds * 10**9
    os.utime(path, ns=(stamp, stamp))


def test_part_marker_survives_a_byte_identical_rewrite_of_the_source(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    marker = part_dir / "part0005.json"
    _write_part_marker(marker, source, settings, part)

    _touch(source)

    # Re-tessellating the STEP rewrites identical bytes; that must not cost an 8 h rebuild.
    assert _read_part_marker(marker, source, settings) == part


def test_manifest_survives_a_byte_identical_rewrite_of_the_source(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    manifest = part_dir / "manifest.json"
    _write_manifest(manifest, source, settings, [part])

    _touch(source)

    assert _read_manifest(manifest, source, settings) == [part]


def test_manifest_is_rejected_when_the_source_bytes_change(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    manifest = part_dir / "manifest.json"
    _write_manifest(manifest, source, settings, [part])

    # Same byte count, different geometry: only the digest can tell these apart.
    source.write_text("v 0 0 0\nv 2 0 0\nv 0 2 0\nv 0 0 2\nf 1 2 3\n", encoding="utf-8")
    _touch(source)

    assert _read_manifest(manifest, source, settings) is None


def test_manifest_without_a_digest_still_validates_on_mtime(tmp_path):
    source, part_dir, part = _marker_fixture(tmp_path)
    settings = DecompositionSettings()
    manifest = part_dir / "manifest.json"
    _write_manifest(manifest, source, settings, [part])
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    del payload["source_sha256"]
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    assert _read_manifest(manifest, source, settings) == [part]
