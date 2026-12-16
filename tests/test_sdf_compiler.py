import csv
import math
import os
import struct
import subprocess
import sysconfig
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from twin_lab.convex_collision import ConvexPart
from twin_lab.sdf_compiler import (
    NEUTRAL_VISUAL_RGB,
    PACKAGE_MARKER_NAME,
    LinkSpec,
    _convert_meshes,
    compile_sdf_package,
    package_is_current,
)


def _write_triangle_obj(path: Path, x_offset: float = 0.0) -> None:
    path.write_text(
        f"v {x_offset} 0 0\nv {x_offset + 0.01} 0 0\nv {x_offset} 0.01 0\nf 1 2 3\n",
        encoding="utf-8",
    )


def test_supplied_candidate_hulls_are_copied_without_redecomposing(monkeypatch, tmp_path):
    from twin_lab import sdf_compiler

    source = tmp_path / "body_P750.obj"
    hull = tmp_path / "improved.obj"
    _write_triangle_obj(source)
    _write_triangle_obj(hull, 0.02)
    meshes = tmp_path / "meshes"
    meshes.mkdir()
    monkeypatch.setattr(
        sdf_compiler, "decompose_sources",
        lambda *args, **kwargs: pytest.fail("Candidate builds must not run CoACD"),
    )
    parts = {source: [ConvexPart(source, "P750", (hull,))]}

    visual, _, collision = _convert_meshes(
        [LinkSpec("body", [("P750", source, None)])], meshes, tmp_path / "scene.yaml",
        include_collision_obj=True, collision_mode="convex", decomposed_parts=parts,
    )

    assert (tmp_path / visual[source]).read_bytes() == source.read_bytes()
    assert collision[source] == [("p750_000", "meshes/body_p750_p750_000.obj")]
    assert (tmp_path / collision[source][0][1]).read_bytes() == hull.read_bytes()


@pytest.mark.parametrize("missing", ["source", "hulls", "file"])
def test_supplied_candidate_hulls_must_be_complete(tmp_path, missing):
    source = tmp_path / "part.obj"
    parts = {source: [ConvexPart(source, "P750", (tmp_path / "missing.obj",))]}
    if missing == "source":
        parts = {}
    elif missing == "hulls":
        parts = {source: [ConvexPart(source, "P750", ())]}

    with pytest.raises(ValueError, match="[Ss]upplied"):
        _convert_meshes(
            [LinkSpec("body", [("P750", source, None)])], tmp_path / "meshes",
            tmp_path / "scene.yaml", include_collision_obj=True, collision_mode="convex",
            decomposed_parts=parts,
        )


def test_compiles_portable_sdf_with_cad_relative_joint_limits(tmp_path: Path) -> None:
    fixed = tmp_path / "fixed.obj"
    moving = tmp_path / "moving.obj"
    attachment = tmp_path / "attachment.obj"
    environment = tmp_path / "environment.obj"
    cover = tmp_path / "cover.obj"
    _write_triangle_obj(fixed)
    _write_triangle_obj(moving, 0.02)
    _write_triangle_obj(attachment, 0.04)
    _write_triangle_obj(environment, 0.06)
    _write_triangle_obj(cover, 0.08)

    scene = {
        "schema": "slac-stage-cad-scene/v6",
        "instances": [],
        "motion_stage_meshes": {"A001": {"fixed": str(fixed), "moving": str(moving)}},
        "attachments": [{"parent_stage_ref": "A001", "mesh": str(attachment), "part_count": 1}],
        "static_geometry": [
            {
                "source_ref": "A100",
                "name": "Enclosure",
                "mesh": str(environment),
                "part_count": 1,
                "rgba": [0.95, 0.78, 0.12, 0.28],
            }
        ],
        "collision_only_geometry": [
            {"name": "clamped_cover", "mesh": str(cover), "part_refs": ["P2050"]}
        ],
        "motion_chains": [
            {
                "name": "North Crystal",
                "joints": [
                    {
                        "key": "A001",
                        "ref": "A001",
                        "stack": "North Crystal",
                        "name": "rotation",
                        "joint_type": "revolute",
                        "fixed_role": "fixed",
                        "moving_role": "moving",
                        "axis_world": [0.0, 0.0, 1.0],
                        "origin_m": [0.1, 0.2, 0.3],
                        "limits": [math.radians(150.0), math.radians(210.0)],
                        "home": math.pi,
                        "cad_position": math.radians(170.0),
                    }
                ],
            }
        ],
    }
    scene_path = tmp_path / "scene.yaml"
    scene_path.write_text(yaml.safe_dump(scene, sort_keys=False), encoding="utf-8")

    sdf_path, archive_path = compile_sdf_package(
        scene_path,
        tmp_path / "package",
        model_name="test stack",
        include_collisions=True,
        archive=False,
    )

    assert archive_path is None
    root = ET.parse(sdf_path).getroot()
    assert root.attrib == {"version": "1.6"}
    assert root.find("model").attrib["name"] == "test_stack"
    assert len(root.findall("./model/link")) == 2
    assert any(
        "environment" in (visual.attrib.get("name") or "") for visual in root.findall(".//visual")
    )
    assert not any("clamped_cover" in visual.attrib["name"] for visual in root.findall(".//visual"))
    assert any(
        "clamped_cover" in collision.attrib["name"]
        for collision in root.findall(".//collision")
    )
    stamp = yaml.safe_load((sdf_path.parent / PACKAGE_MARKER_NAME).read_text(encoding="utf-8"))
    assert stamp["collision_only_parts"] == ["P2050"]
    environment_visual = next(
        visual
        for visual in root.findall(".//visual")
        if "environment" in (visual.attrib.get("name") or "")
    )
    assert environment_visual.findtext("material/diffuse") == "0.95 0.78 0.12 0.28"
    base_joint = root.find("./model/joint[@type='fixed']")
    assert base_joint.findtext("parent") == "world"
    assert base_joint.findtext("child") == "assembly_base"
    joint = root.find("./model/joint[@type='revolute']")
    assert joint.findtext("parent") == "assembly_base"
    assert joint.findtext("pose") == "0.1 0.2 0.3 0 0 0"
    assert math.isclose(float(joint.findtext("axis/limit/lower")), -math.pi / 9.0)
    assert math.isclose(float(joint.findtext("axis/limit/upper")), 2.0 * math.pi / 9.0)

    visual_uris = [element.text for element in root.findall(".//visual/geometry/mesh/uri")]
    collision_uris = [element.text for element in root.findall(".//collision/geometry/mesh/uri")]
    assert visual_uris and collision_uris
    # Drake's Meshcat cannot render STL, so the canonical SDF must use OBJ visuals.
    assert all(not Path(uri).is_absolute() and uri.endswith(".obj") for uri in visual_uris)
    assert all(uri.endswith(".obj") for uri in collision_uris)

    matlab_root = ET.parse(sdf_path.with_name(f"{sdf_path.stem}_matlab.sdf")).getroot()
    matlab_visual_uris = [
        element.text for element in matlab_root.findall(".//visual/geometry/mesh/uri")
    ]
    assert all(uri.endswith(".stl") for uri in matlab_visual_uris)
    stl_path = sdf_path.parent / matlab_visual_uris[0]
    with stl_path.open("rb") as stream:
        stream.seek(80)
        assert struct.unpack("<I", stream.read(4))[0] == 1

    matlab_collision_uris = [
        element.text for element in matlab_root.findall(".//collision/geometry/mesh/uri")
    ]
    assert matlab_collision_uris
    assert all(uri.endswith(".stl") for uri in matlab_collision_uris)

    with (sdf_path.parent / "joint_metadata.csv").open(encoding="utf-8") as stream:
        metadata = next(csv.DictReader(stream))
    assert math.isclose(float(metadata["logical_home_offset"]), math.radians(170.0))
    assert (sdf_path.parent / "load_in_matlab.m").exists()


def test_default_package_is_a_visual_only_drake_and_matlab_pair(tmp_path: Path) -> None:
    mesh = tmp_path / "fixed.obj"
    _write_triangle_obj(mesh)
    scene_path = tmp_path / "scene.yaml"
    scene_path.write_text(
        yaml.safe_dump(
            {
                "schema": "slac-stage-cad-scene/v6",
                "instances": [{"ref": "A001", "model": "fixed", "mesh": str(mesh)}],
                "motion_stage_meshes": {},
                "attachments": [],
                "motion_chains": [],
            }
        ),
        encoding="utf-8",
    )

    sdf_path, _ = compile_sdf_package(scene_path, tmp_path / "package", archive=False)
    root = ET.parse(sdf_path).getroot()
    assert root.findall(".//visual")
    assert not root.findall(".//collision")
    # Drake needs OBJ visuals and MATLAB needs STL, so the default package is a matched pair
    # of visual-only SDFs rather than a single portable file.
    assert all(
        element.text.endswith(".obj") for element in root.findall(".//visual/geometry/mesh/uri")
    )
    matlab_path = sdf_path.with_name(f"{sdf_path.stem}_matlab.sdf")
    matlab_root = ET.parse(matlab_path).getroot()
    assert not matlab_root.findall(".//collision")
    assert all(
        element.text.endswith(".stl")
        for element in matlab_root.findall(".//visual/geometry/mesh/uri")
    )
    loader = (sdf_path.parent / "load_in_matlab.m").read_text(encoding="utf-8")
    assert "sdfFile" in loader
    assert matlab_path.name in loader


def test_compile_cli_exports_prepared_scene_and_shareable_zip(tmp_path: Path) -> None:
    mesh = tmp_path / "fixed.obj"
    _write_triangle_obj(mesh)
    scene = tmp_path / "scene.yaml"
    scene.write_text(
        yaml.safe_dump(
            {
                "schema": "slac-stage-cad-scene/v6",
                "instances": [{"ref": "A001", "model": "fixed", "mesh": str(mesh)}],
                "motion_stage_meshes": {},
                "attachments": [],
                "motion_chains": [],
            }
        ),
        encoding="utf-8",
    )
    package = tmp_path / "export package"
    scripts = sysconfig.get_path("scripts")
    assert scripts is not None
    command = Path(scripts) / "slac-compile-sdf"
    result = subprocess.run(
        [str(command), str(scene), "--output-dir", str(package), "--model-name", "fixture"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Shareable ZIP:" in result.stdout
    for model in ("fixture.sdf", "fixture_matlab.sdf"):
        assert ET.parse(package / model).getroot().find(".//visual") is not None
    with ZipFile(package.with_suffix(".zip")) as archive:
        assert {
            "export package/fixture.sdf",
            "export package/fixture_matlab.sdf",
            "export package/joint_metadata.csv",
            "export package/load_in_matlab.m",
        } <= set(archive.namelist())


def test_hidden_static_stage_is_excluded_from_visuals_and_collisions(tmp_path: Path) -> None:
    mesh = tmp_path / "stage.obj"
    _write_triangle_obj(mesh)
    scene_path = tmp_path / "scene.yaml"
    scene_path.write_text(
        yaml.safe_dump(
            {
                "schema": "slac-stage-cad-scene/v8",
                "instances": [
                    {"ref": "A043", "model": "hidden_stage", "mesh": str(mesh)},
                    {"ref": "A001", "model": "visible_stage", "mesh": str(mesh)},
                ],
                "hidden_stage_geometry": ["A043"],
                "motion_stage_meshes": {},
                "attachments": [],
                "motion_chains": [],
            }
        ),
        encoding="utf-8",
    )
    sdf_path, _ = compile_sdf_package(
        scene_path, tmp_path / "package", include_collisions=True, archive=False
    )
    for model_path in (sdf_path, sdf_path.with_name(f"{sdf_path.stem}_matlab.sdf")):
        root = ET.parse(model_path).getroot()
        for geometry_type in ("visual", "collision"):
            names = [item.attrib["name"] for item in root.findall(f".//{geometry_type}")]
            assert names
            assert all("a043" not in name.lower() for name in names)
            assert any("a001" in name.lower() for name in names)


def test_refuses_to_replace_an_unmanaged_output_directory(tmp_path: Path) -> None:
    scene_path = tmp_path / "scene.yaml"
    scene_path.write_text(
        yaml.safe_dump(
            {
                "schema": "slac-stage-cad-scene/v6",
                "instances": [],
                "motion_stage_meshes": {},
                "attachments": [],
                "motion_chains": [],
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "existing"
    output.mkdir()
    (output / "user-file.txt").write_text("keep", encoding="utf-8")

    try:
        compile_sdf_package(scene_path, output, archive=False)
    except FileExistsError:
        pass
    else:
        raise AssertionError("Expected unmanaged output-directory protection")
    assert (output / "user-file.txt").read_text(encoding="utf-8") == "keep"


def test_neutral_visuals_drop_the_review_colours_but_keep_transparency(tmp_path: Path) -> None:
    mesh = tmp_path / "shell.obj"
    _write_triangle_obj(mesh)
    scene_path = tmp_path / "scene.yaml"
    scene_path.write_text(
        yaml.safe_dump(
            {
                "schema": "slac-stage-cad-scene/v6",
                "instances": [],
                "motion_stage_meshes": {},
                "attachments": [],
                "motion_chains": [],
                "static_geometry": [
                    {
                        "source_ref": "A037",
                        "name": "Enclosure",
                        "mesh": str(mesh),
                        "part_count": 1,
                        "rgba": [0.95, 0.78, 0.12, 0.28],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    sdf_path, _ = compile_sdf_package(
        scene_path, tmp_path / "package", neutral_visuals=True, archive=False
    )

    diffuse = ET.parse(sdf_path).getroot().findtext(".//visual/material/diffuse")
    red, green, blue, alpha = (float(value) for value in diffuse.split())
    assert (red, green, blue) == NEUTRAL_VISUAL_RGB
    # The enclosure has to stay see-through or the highlights inside it are invisible.
    assert alpha == 0.28
    assert not package_is_current(tmp_path / "package", scene_path)
    assert package_is_current(tmp_path / "package", scene_path, neutral_visuals=True)


def test_package_is_stale_when_the_review_or_its_meshes_change(tmp_path: Path) -> None:
    mesh = tmp_path / "fixed.obj"
    _write_triangle_obj(mesh)
    inventory = tmp_path / "stack.inventory.yaml"

    def write_inventory(threshold: float) -> None:
        inventory.write_text(
            yaml.safe_dump(
                {"decomposition": {"overrides": [{"refs": ["P650"], "threshold": threshold}]}}
            ),
            encoding="utf-8",
        )

    write_inventory(0.05)
    scene_path = tmp_path / "scene.yaml"
    scene_path.write_text(
        yaml.safe_dump(
            {
                "schema": "slac-stage-cad-scene/v6",
                "source_inventory": str(inventory),
                "instances": [{"ref": "A001", "model": "fixed", "mesh": str(mesh)}],
                "motion_stage_meshes": {},
                "attachments": [],
                "motion_chains": [],
            }
        ),
        encoding="utf-8",
    )
    package = tmp_path / "package"

    compile_sdf_package(scene_path, package, archive=False)
    assert package_is_current(package, scene_path)
    assert not package_is_current(package, scene_path, collision_mode="convex")

    write_inventory(0.01)
    assert not package_is_current(package, scene_path)

    write_inventory(0.05)
    assert package_is_current(package, scene_path)

    stamped = (package / PACKAGE_MARKER_NAME).stat().st_mtime_ns
    os.utime(mesh, ns=(stamped + 1, stamped + 1))
    assert not package_is_current(package, scene_path)


def test_add_mesh_geometry_declares_convex_only_when_requested():
    import xml.etree.ElementTree as ET

    from twin_lab.sdf_compiler import _add_mesh_geometry

    plain = ET.Element("collision")
    _add_mesh_geometry(plain, "meshes/a048.obj")
    assert plain.find("geometry/mesh/uri").text == "meshes/a048.obj"
    assert [child.tag for child in plain.find("geometry/mesh")] == ["uri", "scale"]

    convex = ET.Element("collision")
    _add_mesh_geometry(convex, "meshes/a048_p901_003.obj", declare_convex=True)
    assert "drake:declare_convex" in [child.tag for child in convex.find("geometry/mesh")]


def test_compile_sdf_package_rejects_an_unknown_collision_mode(tmp_path):
    import pytest

    from twin_lab.sdf_compiler import compile_sdf_package

    with pytest.raises(ValueError, match="collision_mode"):
        compile_sdf_package(tmp_path / "scene.yaml", tmp_path / "out", collision_mode="vhacd")
