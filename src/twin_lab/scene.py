"""Load, inspect, and visualize standard Drake model scenes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import numpy as np
from pydrake.all import (
    AddMultibodyPlantSceneGraph,
    Diagram,
    DiagramBuilder,
    MultibodyPlant,
    Parser,
    QueryObject,
    SceneGraph,
)

from .memory import report_memory
from .meshcat_ui import announce_viewer
from .paths import REPOSITORY_ROOT

PACKAGE_XML = REPOSITORY_ROOT / "package.xml"


@dataclass(frozen=True)
class SignedDistanceReport:
    """Signed clearance between a pair of named collision geometries.

    The witness points and geometry poses ride along with the distance because
    re-checking a flagged pair against the CAD needs to know where on the two hulls the
    contact was found, and they are free here but unrecoverable afterwards.
    """

    a: str
    b: str
    distance_m: float
    # Kept out of equality: an array has no truth value, and the three fields above
    # already identify the pair.
    witness_a_m: np.ndarray | None = field(default=None, compare=False)
    witness_b_m: np.ndarray | None = field(default=None, compare=False)
    pose_a: np.ndarray | None = field(default=None, compare=False)
    pose_b: np.ndarray | None = field(default=None, compare=False)


@dataclass
class DrakeScene:
    """A parsed Model Directives scene ready for kinematic queries."""

    diagram: Diagram
    plant: MultibodyPlant
    scene_graph: SceneGraph

    def create_context(self):
        context = self.diagram.CreateDefaultContext()
        report_memory("context allocated")
        # Drake retains an augmented geometry copy for future context allocations.
        # Reapplying the same configuration releases it without changing live contexts.
        self.scene_graph.set_config(self.scene_graph.get_config())
        report_memory("allocation cache released")
        return context

    def set_joint_positions(self, root_context, positions: Mapping[str, float]) -> None:
        """Set scalar joints using scoped names such as ``stage_left::x``."""

        plant_context = self.plant.GetMyMutableContextFromRoot(root_context)
        for scoped_name, value in positions.items():
            model_name, separator, joint_name = scoped_name.partition("::")
            if not separator:
                raise ValueError(f"Joint name '{scoped_name}' must be scoped as MODEL::JOINT")
            model_instance = self.plant.GetModelInstanceByName(model_name)
            joint = self.plant.GetJointByName(joint_name, model_instance)
            if joint.num_positions() != 1:
                raise ValueError(f"Joint '{scoped_name}' is not a scalar joint")
            lower = float(joint.position_lower_limits()[0])
            upper = float(joint.position_upper_limits()[0])
            if not lower <= value <= upper:
                raise ValueError(
                    f"Joint '{scoped_name}' value {value} is outside [{lower}, {upper}]"
                )
            start = joint.position_start()
            positions_vector = self.plant.GetPositions(plant_context).copy()
            positions_vector[start] = value
            self.plant.SetPositions(plant_context, positions_vector)

    def signed_distances(
        self, root_context, *, max_distance_m: float
    ) -> list[SignedDistanceReport]:
        """Return candidate geometry pairs within the requested distance."""

        scene_context = self.scene_graph.GetMyContextFromRoot(root_context)
        query = cast(QueryObject, self.scene_graph.get_query_output_port().Eval(scene_context))
        inspector = query.inspector()
        pairs = query.ComputeSignedDistancePairwiseClosestPoints(max_distance_m)
        reports = []
        for pair in pairs:
            pose_a = query.GetPoseInWorld(pair.id_A).GetAsMatrix4()
            pose_b = query.GetPoseInWorld(pair.id_B).GetAsMatrix4()
            reports.append(
                SignedDistanceReport(
                    a=self.geometry_name(inspector, pair.id_A),
                    b=self.geometry_name(inspector, pair.id_B),
                    distance_m=float(pair.distance),
                    witness_a_m=_to_world(pose_a, pair.p_ACa),
                    witness_b_m=_to_world(pose_b, pair.p_BCb),
                    pose_a=pose_a,
                    pose_b=pose_b,
                )
            )
        return sorted(reports, key=lambda item: (item.distance_m, item.a, item.b))

    def geometry_name(self, inspector, geometry_id) -> str:
        frame_id = inspector.GetFrameId(geometry_id)
        body = self.plant.GetBodyFromFrameId(frame_id)
        model_name = self.plant.GetModelInstanceName(body.model_instance())
        return f"{model_name}::{body.name()}::{inspector.GetName(geometry_id)}"


def _to_world(pose: np.ndarray, point) -> np.ndarray:
    return pose[:3, :3] @ np.asarray(point, dtype=float).reshape(3) + pose[:3, 3]


def load_scene(path: str | Path, *, meshcat=None) -> DrakeScene:
    """Parse an SDF, URDF, or Drake Model Directives file."""

    model_path = Path(path).resolve()
    builder = DiagramBuilder()
    plant, scene_graph = AddMultibodyPlantSceneGraph(builder, time_step=0.0)
    parser = Parser(plant, scene_graph)
    parser.package_map().AddPackageXml(PACKAGE_XML)
    parser.AddModels(model_path)
    report_memory("model parsed")
    plant.Finalize()
    report_memory("plant finalized")
    if meshcat is not None:
        from pydrake.geometry import MeshcatVisualizer, MeshcatVisualizerParams, Role

        # Illustration only: the proximity role would draw every convex hull as wireframe.
        MeshcatVisualizer.AddToBuilder(
            builder, scene_graph, meshcat, MeshcatVisualizerParams(role=Role.kIllustration)
        )
    return DrakeScene(
        diagram=builder.Build(),
        plant=plant,
        scene_graph=scene_graph,
    )


def main() -> None:
    """Open a standard model file in Drake's browser-based ModelVisualizer."""

    import argparse

    # pydrake's stub omits ModelVisualizer, which exists at runtime.
    from pydrake.visualization import ModelVisualizer  # pyright: ignore[reportAttributeAccessIssue]

    parser = argparse.ArgumentParser(description="View an SDF, URDF, or Drake scene")
    parser.add_argument("model_file")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Publish once and exit (useful for automated smoke tests)",
    )
    args = parser.parse_args()

    visualizer = ModelVisualizer(visualize_frames=False)
    visualizer.package_map().AddPackageXml(PACKAGE_XML)
    visualizer.AddModels(Path(args.model_file).resolve())
    announce_viewer("Meshcat", visualizer.meshcat())
    visualizer.Run(loop_once=args.once)


if __name__ == "__main__":
    main()
