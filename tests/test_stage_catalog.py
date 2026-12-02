import json
import math
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from pydrake import geometry

from twin_lab import meshcat_ui, stage_cad_viewer
from twin_lab.stage_cad_viewer import (
    _auto_amplitude,
    _is_fastener_name,
    _is_ongoing_playback_end,
    _joint_displacement,
    _joint_origin_m,
    _load_ongoing_resume_start,
    _pv_name_labels,
    _reviewed_cad_position,
    _reviewed_home,
    _reviewed_limits,
    _rotate_vector,
    _shape_center_m,
    _transform_data,
    _write_ongoing_resume,
    manual_playback_keys,
    view_stage_cad,
)


def test_ongoing_playback_end_sentinel_is_case_insensitive() -> None:
    assert _is_ongoing_playback_end("ongoing") is True
    assert _is_ongoing_playback_end("Continuous") is True
    assert _is_ongoing_playback_end("2026-08-26T15:36:40-07:00") is False


def test_ongoing_playback_resume_round_trips_timestamp(tmp_path) -> None:
    resume_path = tmp_path / "resume.json"
    moment = _write_ongoing_resume(
        resume_path, datetime.fromisoformat("2026-08-26T15:36:40-07:00")
    )

    assert moment == resume_path
    assert _load_ongoing_resume_start(resume_path).isoformat() == "2026-08-26T15:36:40-07:00"


def test_pv_name_labels_matches_real_crystal_stack_command_map() -> None:
    labels = _pv_name_labels("config/crystal-stack-command-map.yaml")

    assert labels["A213"] == "POLYCAP:CRY:N:SWI"
    assert labels["A233:x"] == "POLYCAP:PC:N:X"
    assert len(labels) == 19


@pytest.mark.parametrize("invalidate", [None, "changed supplement", "missing generated mesh"])
def test_stage_cad_cache_tracks_supplemental_mesh_as_input(tmp_path, monkeypatch, invalidate):
    class RebuildRequested(Exception):
        pass

    cache = tmp_path / "stage-cad" / "test"
    cache.mkdir(parents=True)
    step = tmp_path / "source.stp"
    catalog = tmp_path / "catalog.yaml"
    manifest = tmp_path / "manifest.json"
    supplement = tmp_path / "supplement.obj"
    generated = cache / "stage.obj"
    scene = cache / "scene.yaml"
    inventory = tmp_path / "test.inventory.yaml"
    step.touch()
    supplement.touch()
    generated.touch()
    catalog.write_text("stages: {}\n")
    manifest.write_text(json.dumps({"occurrences": [
        {"ref": "A1", "name": "Assembly"}, {"ref": "A2", "name": "LIB-Stage"},
    ]}))
    inventory.write_text(yaml.safe_dump({
        "source_step": str(step),
        "stage_catalog": str(catalog),
        "cad_manifest": str(manifest),
        "subassembly": {"ref": "A1", "name": "Assembly"},
        "stage_instances": [{"ref": "A2"}],
        "supplemental_attachments": [{"mesh": str(supplement)}],
    }))
    scene.write_text(yaml.safe_dump({
        "schema": "slac-stage-cad-scene/v8",
        "instances": [{"mesh": str(generated)}],
        "attachments": [{"mesh": str(supplement)}],
    }))
    os.utime(supplement, (100, 100))
    for path in (step, catalog, manifest, inventory):
        os.utime(path, (200, 200))
    for path in (generated, scene):
        os.utime(path, (300, 300))
    if invalidate == "changed supplement":
        os.utime(supplement, (400, 400))
    elif invalidate == "missing generated mesh":
        generated.unlink()

    read_step = Mock(side_effect=RebuildRequested)
    monkeypatch.setattr(stage_cad_viewer, "_read_step_document", read_step)
    if invalidate is None:
        assert stage_cad_viewer.prepare_stage_cad(inventory, cache_root=tmp_path) == scene
        read_step.assert_not_called()
    else:
        with pytest.raises(RebuildRequested):
            stage_cad_viewer.prepare_stage_cad(inventory, cache_root=tmp_path)
        read_step.assert_called_once_with(step)


@pytest.fixture
def reviewed_43841():
    catalog = yaml.safe_load(Path("config/stage-catalog.yaml").read_text(encoding="utf-8"))
    inventory = yaml.safe_load(
        Path("cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml").read_text(
            encoding="utf-8"
        )
    )
    manifest = json.loads(Path("cad/DSG-000040389/manifest.json").read_text(encoding="utf-8"))

    occurrences = {item["ref"]: item for item in manifest["occurrences"]}
    return inventory, occurrences, catalog["stages"]


def test_43841_inventory_uses_reusable_stage_catalog(reviewed_43841) -> None:
    inventory, occurrences, stages = reviewed_43841
    instances = inventory["stage_instances"]
    references = [instance["ref"] for instance in instances]

    root = occurrences[inventory["subassembly"]["ref"]]
    assert root["name"] == inventory["subassembly"]["name"] == "DSG-000043841"
    assert root["is_assembly"]
    assert len(instances) == 29
    assert len(references) == len(set(references))
    assert all(instance["catalog"] in stages for instance in instances)
    assert all(occurrences[ref]["is_assembly"] for ref in references)
    assert all(
        occurrences[ref]["id"].startswith("root[1]/DSG-000040389/")
        for ref in references
    )
    jet_stages = inventory["motion_chains"]["Long Jet"]
    jet_root = next(item for item in occurrences.values() if item["name"] == "DSG-000007948")
    assert all(occurrences[ref]["id"].startswith(jet_root["id"] + "/") for ref in jet_stages)
    assert not jet_root["id"].startswith(root["id"] + "/")


def test_43841_static_geometry_retains_reviewed_cad_identities(reviewed_43841) -> None:
    inventory, occurrences, _ = reviewed_43841
    static_geometry = inventory["static_geometry"]
    expected_names = {
        "Enclosure assembly": "DSG-000043161",
        "Camera assembly 1": "DSG-000042902",
        "Camera assembly 2": "DSG-000042902",
        "Shield cone": "REF-000226146",
        "Chamber": "DSG-000044253",
        "8020 base rail": "DSG-000048647",
        "8020 base support": "DSG-000105928",
        "Breadboard": "Thorlabs__Breadboard_18x36x.50_AlAly__MB1836",
        "8020 support frame": "DSG-000110674",
    }
    assert {
        item["name"]: occurrences[item["ref"]]["name"] for item in static_geometry
    } == expected_names
    by_name = {item["name"]: item for item in static_geometry}
    assert by_name["Enclosure assembly"]["rgba"] == [0.95, 0.78, 0.12, 0.28]
    assert by_name["Shield cone"]["rgba"] == [0.20, 0.65, 0.95, 0.35]


def test_43841_visual_styles_cover_reviewed_optical_payloads(reviewed_43841) -> None:
    inventory, occurrences, _ = reviewed_43841
    visual_styles = inventory["visual_styles"]
    stage_catalogs = {instance["catalog"] for instance in inventory["stage_instances"]}
    assert set(visual_styles["stage_models"]) == stage_catalogs
    groups = visual_styles["attachment_groups"]
    all_refs = [ref for group in groups.values() for ref in group["refs"]]
    assert len(all_refs) == len(set(all_refs))
    assert all(ref in occurrences and not occurrences[ref]["is_assembly"] for ref in all_refs)
    assert [occurrences[ref]["name"] for ref in groups["detector"]["refs"]] == [
        "EPIX DETECTOR 100P"
    ]
    assert [occurrences[ref]["name"] for ref in groups["detector_adapter"]["refs"]] == [
        "Newport__Pegs__PEG-10", "Newport__Pegs__PEG-10"
    ]
    moving = inventory["attachment_overrides"]["moving"]
    expected_payloads = {
        "crystal_and_holder": {
            ref for chain_name in ("North Crystal", "Middle Crystal", "South Crystal")
            for ref in moving[inventory["motion_chains"][chain_name][-1]]
        },
        "polycap_and_holder": {
            ref for chain in inventory["compound_motion_chains"].values()
            for ref in moving[chain[-1]["stage_ref"]]
        },
    }
    for group_name, refs in expected_payloads.items():
        assert set(groups[group_name]["refs"]) == refs


def test_43841_stage_catalog_preserves_mechanical_definitions(reviewed_43841) -> None:
    _, _, stages = reviewed_43841
    detector_stage = stages["micronix_vt_50l_c0014"]
    assert detector_stage["manufacturer"] == "MICRONIX USA"
    assert detector_stage["model"] == "VT-50L-C0014"
    assert detector_stage["axis_local"] == [0.0, 1.0, 0.0]
    assert detector_stage["component_roles"] == {"fixed": [2], "moving": [1]}
    assert detector_stage["limits"] == [-0.2, 0.2]

    assert stages["kohzu_sxa0530_r01_bm"]["limits"] == [-0.015, 0.015]
    assert stages["kohzu_sxa0750_r01_r_bm"]["limits"] == [-0.025, 0.025]
    assert stages["kohzu_sxa0750_r01_r_bm"]["mirrored"] is True
    assert stages["kohzu_sa04b_rt02_bm"]["pivot_offset_local"] == [0.0, 0.0, 0.057]
    assert stages["kohzu_sa04b_rt02_r_bm"]["pivot_offset_local"] == [0.0, 0.0, 0.057]

    # OEM travel windows for the long-jet stack, centred on the assembled CAD pose.
    assert stages["kohzu_xa05a_l202_r"]["limits"] == [-0.025, 0.025]
    assert stages["kohzu_xa05a_r202"]["limits"] == [-0.0075, 0.0075]
    assert stages["kohzu_za05a_w101_bm"]["limits"] == [-0.004, 0.004]
    assert stages["kohzu_za05a_w101_bm"]["axis_local"] == [0.0, 0.0, 1.0]

    assert stages["kohzu_za05a_w101_bm"]["component_roles"] == {
        "fixed": [1],
        "moving": [2],
    }
    assert stages["kohzu_ya04a_r102_rrn_bm"]["component_roles"] == {
        "fixed": [2],
        "y": [3],
        "x": [1],
    }


def test_43841_motion_chains_preserve_reviewed_stage_order(reviewed_43841) -> None:
    inventory, _, _ = reviewed_43841
    catalogs = {item["ref"]: item["catalog"] for item in inventory["stage_instances"]}
    assert {
        name: [catalogs[ref] for ref in refs] for name, refs in inventory["motion_chains"].items()
    } == {
        "Detector": ["thorlabs_lx10", "micronix_vt_50l_c0014", "thorlabs_lx10"],
        "North Crystal": [
            "kohzu_sxa0750_r01_r_bm", "kohzu_sxa0530_r01_bm",
            "kohzu_ra04a_w01", "kohzu_sa04b_rt02_bm",
        ],
        "Middle Crystal": [
            "kohzu_sxa0750_r01_bm", "kohzu_sxa0530_r01_bm",
            "kohzu_ra04a_w01", "kohzu_sa04b_rt02_r_bm",
        ],
        "South Crystal": [
            "kohzu_sxa0750_r01_bm", "kohzu_sxa0530_r01_bm",
            "kohzu_ra04a_w01", "kohzu_sa04b_rt02_r_bm",
        ],
        "Long Jet": ["kohzu_xa05a_l202_r", "kohzu_xa05a_r202", "kohzu_za05a_w101_bm"],
        "LJ Detector 1": ["lj_detector_vertical", "kohzu_xa05a_r202"],
        "LJ Detector 2": ["lj_detector_vertical", "kohzu_xa05a_r202"],
    }


def test_43841_attachment_overrides_reference_existing_geometry(reviewed_43841) -> None:
    inventory, occurrences, _ = reviewed_43841
    moving = inventory["attachment_overrides"]["moving"]
    stage_refs = {item["ref"] for item in inventory["stage_instances"]}
    assert set(moving) <= stage_refs
    attachment_refs = inventory["attachment_overrides"]["fixed"] + [
        ref for refs in moving.values() for ref in refs
    ]
    assert len(attachment_refs) == len(set(attachment_refs))
    assert all(
        ref in occurrences and not occurrences[ref]["is_assembly"] for ref in attachment_refs
    )
    detector_chain = inventory["motion_chains"]["Detector"]
    assert [occurrences[ref]["name"] for ref in moving[detector_chain[-1]]] == [
        "EPIX DETECTOR 100P", "DSG-000112059",
        "Newport__Pegs__PEG-10", "Newport__Pegs__PEG-10",
    ]
    assert [occurrences[ref]["name"] for ref in moving[detector_chain[0]]] == ["DSG-000112061"]
    assert [occurrences[ref]["name"] for ref in moving[detector_chain[1]]] == ["DSG-000112058"]
    hidden_names = [occurrences[ref]["name"] for ref in inventory["hidden_occurrences"]]
    assert hidden_names == [
        "REF-000168820", "REF-000168820", "REF-000168820",
        "DSG-000044951", "LIB-000013713", "DSG-000042757",
    ]


def test_43841_reviewed_connections_reference_current_manifest(reviewed_43841) -> None:
    inventory, occurrences, _ = reviewed_43841
    connections = inventory["reviewed_connections"]
    assert connections
    assert all(len(refs) >= 2 and len(refs) == len(set(refs)) for refs in connections)
    assert all(ref in occurrences for refs in connections for ref in refs)
    assert [occurrences[ref]["name"] for ref in connections[0]] == [
        "LIB-000001057", "LIB-000002306",
        "Molex__Connector_Receptacle_1Row_6Pin_Female__510210600",
    ]


def test_43841_compound_chains_preserve_polycap_roles_and_travel(reviewed_43841) -> None:
    inventory, occurrences, _ = reviewed_43841
    chains = inventory["compound_motion_chains"]
    assert set(chains) == {"North Polycap", "Middle Polycap", "South Polycap"}
    catalogs = {item["ref"]: item["catalog"] for item in inventory["stage_instances"]}
    for name, chain in chains.items():
        assert [joint["moving_role"] for joint in chain] == ["moving", "y", "x"]
        assert [joint["axis_local"] for joint in chain] == [[0, 0, 1], [1, 0, 0], [0, 1, 0]]
        assert [joint["key"] for joint in chain] == [
            f"{joint['stage_ref']}:{axis}"
            for joint, axis in zip(chain, ("z", "y", "x"), strict=True)
        ]
        assert [catalogs[joint["stage_ref"]] for joint in chain] == [
            "kohzu_za05a_w101_bm",
            "kohzu_ya04a_r102_rrn_bm" if name == "North Polycap" else "kohzu_ya04a_r102_nnr_bm",
            "kohzu_ya04a_r102_rrn_bm" if name == "North Polycap" else "kohzu_ya04a_r102_nnr_bm",
        ]
        assert [joint["limits"] for joint in chain] == [
            [-0.004, 0.004], [-0.005, 0.005], [-0.005, 0.005]
        ]
        assert chain[0]["cad_position"] == -0.003105455
        lift_payload = inventory["attachment_overrides"]["moving"][chain[0]["stage_ref"]]
        assert [occurrences[ref]["name"] for ref in lift_payload] == [
            "DSG-000046527" if name == "Middle Polycap" else "DSG-000046523"
        ]


def test_43841_reviewed_limits_preserve_detector_and_jet_home(reviewed_43841) -> None:
    inventory, _, stages = reviewed_43841
    detector = inventory["motion_chains"]["Detector"][1]
    jet_lift = inventory["motion_chains"]["Long Jet"][-1]
    assert inventory["joint_limit_overrides"][detector] == {
        "unit": "meter",
        "limits": [-0.4, 0.0],
        "home": 0.0,
    }
    assert _reviewed_limits(
        inventory, detector, detector, stages["micronix_vt_50l_c0014"]["limits"]
    ) == [
        -0.4,
        0.0,
    ]
    assert _reviewed_home(inventory, detector, detector) == 0.0
    # The jet lift is assembled at the bottom of its stroke, so its travel runs one way
    # from the CAD pose and home sits at that same lower endpoint.
    assert _reviewed_limits(
        inventory, jet_lift, jet_lift, stages["kohzu_za05a_w101_bm"]["limits"]
    ) == [
        0.0,
        0.008,
    ]
    assert _reviewed_home(inventory, jet_lift, jet_lift) == 0.0
    assert _reviewed_cad_position(inventory, jet_lift, jet_lift) == 0.0
    assert _reviewed_cad_position(inventory, detector, detector) == 0.0
    north_rotary = inventory["motion_chains"]["North Crystal"][-2]
    assert inventory["joint_limit_overrides"][north_rotary] == {
        "unit": "degree",
        "limits": [150, 210],
        "home": 180,
    }


def test_middle_crystal_rotary_home_preserves_imported_cad_pose() -> None:
    inventory = yaml.safe_load(
        Path("cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml").read_text(
            encoding="utf-8"
        )
    )
    home = _reviewed_home(inventory, "A211", "A211")
    cad_position = _reviewed_cad_position(inventory, "A211", "A211")
    assert math.isclose(home, math.radians(155.0))
    assert math.isclose(cad_position, home)
    assert _joint_displacement({"home": home, "cad_position": cad_position}, home) == 0.0
    lower, upper = _reviewed_limits(inventory, "A211", "A211", [-math.pi, math.pi])
    assert math.isclose(lower - cad_position, math.radians(-30.0))
    assert math.isclose(upper - cad_position, math.radians(30.0))


def test_current_43841_inventory_has_31_reviewed_joints_and_collision_cover() -> None:
    inventory = yaml.safe_load(
        Path("cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml").read_text()
    )
    manifest = json.loads(Path("cad/DSG-000040389/manifest.json").read_text())
    stages = yaml.safe_load(Path("config/stage-catalog.yaml").read_text())["stages"]
    by_ref = {item["ref"]: item for item in manifest["occurrences"]}
    assert by_ref[inventory["subassembly"]["ref"]]["name"] == "DSG-000043841"
    assert inventory["motion_chains"]["Detector"] == ["A206", "A204", "A205"]
    assert inventory["motion_chains"]["LJ Detector 1"] == ["A024", "A026"]
    assert inventory["motion_chains"]["LJ Detector 2"] == ["A030", "A032"]
    assert "LJ Camera" not in inventory["compound_motion_chains"]
    assert all("A043" not in refs for refs in inventory["motion_chains"].values())
    assert all(
        joint["stage_ref"] != "A043"
        for chain in inventory["compound_motion_chains"].values()
        for joint in chain
    )
    assert set(inventory["hidden_occurrences"]) >= {"P492", "P493", "P494"}
    assert inventory["hidden_stage_geometry"] == ["A043"]
    assert {
        "P642", "P649", "P643", "P644", "P647", "P648", "P654", "P659", "P665"
    } <= set(inventory["attachment_overrides"]["fixed"])
    assert "A043" not in inventory["attachment_overrides"]["moving"]
    camera_envelope = next(
        attachment
        for attachment in inventory["supplemental_attachments"]
        if attachment["name"] == "LIB-000000728-envelope"
    )
    assert camera_envelope.get("parent_joint_key") is None
    assert camera_envelope["parent_stage_ref"] is None
    assert sum(map(len, inventory["motion_chains"].values())) + sum(
        map(len, inventory["compound_motion_chains"].values())
    ) == 31
    lx10_catalogs = [
        item["catalog"] for item in inventory["stage_instances"]
        if item["ref"] in ("A205", "A206")
    ]
    assert lx10_catalogs == [
        "thorlabs_lx10", "thorlabs_lx10"
    ]
    assert stages["thorlabs_lx10"]["limits"] == [-0.0125, 0.0125]
    assert set(inventory["visual_styles"]["stage_models"]) == {
        item["catalog"] for item in inventory["stage_instances"]
    }
    assert inventory["selection_review"].endswith("43841-static-review.yaml")


def test_lx10_stage_instances_are_manual_replay_axes() -> None:
    inventory = yaml.safe_load(
        Path("cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml").read_text()
    )
    lx10 = [item for item in inventory["stage_instances"] if item["catalog"] == "thorlabs_lx10"]
    assert [item["ref"] for item in lx10] == ["A205", "A206"]


@pytest.mark.parametrize("spectroscopy", [False, True])
def test_slit_chains_and_supports_are_only_hidden_for_spectroscopy(
    tmp_path, monkeypatch, spectroscopy,
) -> None:
    scene_path = tmp_path / "scene.yaml"
    mesh_path = tmp_path / "triangle.obj"
    mesh_path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    stacks = {"Detector": "A205", "LJ Detector 1": "A024", "LJ Detector 2": "A030"}
    mixed = tmp_path / "fixed.obj"
    mixed.write_text(
        "o Support\nv 3 0 0\nv 4 0 0\nv 3 1 0\nf 1 2 3\n"
        "o Fixture\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 4 5 6\n"
    )
    instances = []
    chains = []
    attachments = []
    rgba = [0.7, 0.7, 0.7, 1.0]
    for stack, ref in stacks.items():
        instances.append({"ref": ref, "rgba": rgba, "translation_m": [0, 0, 0]})
        chains.append({"name": stack, "joints": [{
            "ref": ref, "key": ref, "stack": stack, "name": "motion", "model": "Test",
            "joint_type": "prismatic", "fixed_role": "fixed", "moving_role": "moving",
            "limits": [-0.01, 0.01], "home": 0.0, "axis_world": [1, 0, 0],
        }]})
        attachments.append({"parent_stage_ref": ref, "mesh": str(mesh_path), "rgba": rgba})
    attachments.append({
        "parent_stage_ref": None, "mesh": str(mixed), "rgba": rgba,
    })
    scene_path.write_text(yaml.safe_dump({
        "instances": instances, "motion_chains": chains,
        "motion_stage_meshes": {
            ref: {"fixed": str(mesh_path), "moving": str(mesh_path)} for ref in stacks.values()
        },
        "attachments": attachments, "attached_part_count": len(attachments),
    }))

    meshcat = Mock()
    meshcat.GetButtonClicks.return_value = meshcat.GetSliderValue.return_value = 0
    monkeypatch.setattr(geometry, "Meshcat", lambda params: meshcat)
    monkeypatch.setattr(meshcat_ui, "announce_viewer", Mock())
    monkeypatch.setattr(meshcat_ui, "patch_meshcat_page", Mock())
    preview = Mock()
    view_stage_cad(
        scene_path, once=True, open_browser=False,
        spectroscopy=(lambda _: preview) if spectroscopy else None,
        hidden_chains=("LJ Detector 1", "LJ Detector 2") if spectroscopy else (),
        hidden_fixed_parts=frozenset({"Support"}) if spectroscopy else frozenset(),
    )
    visible = {"Detector": "A205", "Lower Slit": "A024", "Upper Slit": "A030"}
    expected = ["Detector"] if spectroscopy else list(visible)
    labels = [call.args[0] for call in meshcat.AddSlider.call_args_list]
    slider_stacks = [label.split(" / ")[0] for label in labels if " / " in label]
    assert slider_stacks == expected
    objects = {call.args[0] for call in meshcat.SetObject.call_args_list}
    for stack, ref in visible.items():
        assert (f"/chains/{stack}/{ref} fixed geometry" in objects) == (stack in expected)
        assert (f"/chains/{stack}/{ref} motion/default geometry" in objects) == (stack in expected)
    fixed_path = "/attached geometry/fixed/default"
    assert (fixed_path in objects) == (not spectroscopy)
    if spectroscopy:
        meshcat.SetTriangleMesh.assert_called_once()
        path, verts, faces, _ = meshcat.SetTriangleMesh.call_args.args
        assert path == fixed_path
        assert verts.T.tolist() == [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        assert faces.T.tolist() == [[0, 1, 2]]
        preview.assert_called_once_with({"A205": 0})
    else:
        meshcat.SetTriangleMesh.assert_not_called()


def test_manual_replay_keys_only_include_unpowered_lx10_stages() -> None:
    joints = [{"key": "A205", "ref": "A205"}, {"key": "A204", "ref": "A204"}]
    instances = [
        {"ref": "A205", "catalog": "thorlabs_lx10"},
        {"ref": "A204", "catalog": "micronix_vt_50l_c0014"},
    ]
    assert manual_playback_keys(joints, instances) == {"A205"}


def test_empty_cad_shape_has_no_center() -> None:
    from OCP.TopoDS import TopoDS_Shape

    assert _shape_center_m(TopoDS_Shape()) is None


def test_converts_stage_occurrence_transform_to_meters() -> None:
    class Transform:
        def Value(self, row: int, column: int) -> float:
            values = (
                (1.0, 0.0, 0.0, 100.0),
                (0.0, 0.0, -1.0, 200.0),
                (0.0, 1.0, 0.0, 300.0),
            )
            return values[row - 1][column - 1]

    data = _transform_data(Transform())
    assert data["translation_m"] == [0.1, 0.2, 0.3]
    assert data["rotation"] == [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]]


def test_filters_screws_without_filtering_mounts() -> None:
    assert _is_fastener_name("McMasterCarr__SHCS_M3x.5x8mmSST")
    assert _is_fastener_name("0.25-20 SCREW, HEX SCH CAP")
    assert _is_fastener_name("97163A130_NO THREADS_Tapered Heat-Set Inserts for Plastic")
    assert not _is_fastener_name("Mounting Brackets for Cable and Hose Carrier")


def test_rotates_catalog_axis_into_assembly_frame() -> None:
    rotation = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
    assert _rotate_vector(rotation, [1.0, 0.0, 0.0]) == [0.0, 1.0, 0.0]


def test_transforms_revolute_pivot_offset_into_assembly_frame() -> None:
    instance = {
        "translation_m": [1.0, 2.0, 3.0],
        "rotation": [[0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]],
    }
    stage = {"pivot_offset_local": [0.0, 0.0, 0.057]}

    assert _joint_origin_m(instance, stage) == [1.057, 2.0, 3.0]


def test_reviewed_angular_limits_are_converted_to_radians() -> None:
    inventory = {
        "joint_limit_overrides": {
            "A043": {"unit": "degree", "limits": [-30, 30]},
        }
    }
    limits = _reviewed_limits(inventory, "A043", "A043", [-3.0, 3.0])
    assert limits == [-math.pi / 6.0, math.pi / 6.0]


def test_reviewed_angular_home_is_converted_to_radians() -> None:
    inventory = {
        "joint_limit_overrides": {
            "A046": {"unit": "degree", "limits": [150, 210], "home": 180},
        }
    }
    assert _reviewed_home(inventory, "A046", "A046") == math.pi


def test_joint_displacement_separates_home_from_imported_cad_position() -> None:
    joint = {"home": 0.0, "cad_position": -0.003105455}

    assert math.isclose(_joint_displacement(joint, 0.0), 0.003105455)
    assert math.isclose(_joint_displacement(joint, -0.004), -0.000894545)
    assert math.isclose(_joint_displacement(joint, 0.004), 0.007105455)


def test_auto_amplitude_stays_inside_the_shorter_side_of_reviewed_limits() -> None:
    off_center = {"limits": [-0.2, 0.2], "home": 0.15}

    assert math.isclose(_auto_amplitude(off_center, 1.0), 0.05)
    assert math.isclose(_auto_amplitude(off_center, 0.25), 0.0125)
    assert _auto_amplitude(off_center, 0.0) == 0.0

    for fraction in (0.0, 0.25, 0.6, 1.0):
        amplitude = _auto_amplitude(off_center, fraction)
        assert off_center["limits"][0] <= off_center["home"] - amplitude
        assert off_center["home"] + amplitude <= off_center["limits"][1]


def test_auto_amplitude_is_zero_when_home_sits_on_a_limit() -> None:
    assert _auto_amplitude({"limits": [0.0, 0.4], "home": 0.0}, 1.0) == 0.0
    assert _auto_amplitude({"limits": [0.0, 0.4], "home": -0.01}, 1.0) == 0.0


def test_each_polycap_chain_ends_on_its_collimating_optic() -> None:
    """The optic is the payload; if it is not on the last stage the stack is static."""

    inventory = yaml.safe_load(
        Path("cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml").read_text(
            encoding="utf-8"
        )
    )
    manifest = json.loads(
        Path("cad/DSG-000040389/manifest.json").read_text(encoding="utf-8")
    )
    by_ref = {item["ref"]: item for item in manifest["occurrences"]}
    optic_names = {"REF-000221282", "REF-000221284"}
    moving = inventory["attachment_overrides"]["moving"]

    polycap_chains = {
        name: specs
        for name, specs in inventory["compound_motion_chains"].items()
        if "Polycap" in name
    }
    assert len(polycap_chains) == 3

    for name, specs in polycap_chains.items():
        terminal_ref = str(specs[-1]["stage_ref"])
        carried = {by_ref[ref]["name"] for ref in moving.get(terminal_ref, [])}
        assert optic_names <= carried, f"{name} does not carry its collimating optic"
