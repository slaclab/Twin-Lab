"""Engineer-facing clearance reporting for a compiled stage assembly.

Drake already filters geometry pairs that share a body, sit either side of one
joint, or are welded into the same rigid subgraph. Everything left over is a
pair that the reviewed CAD says can genuinely approach, so a nonzero count at
the home pose is a finding rather than noise.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import yaml

from .clearance_refine import ClearanceRefiner, Refinement
from .memory import report_memory
from .paths import resolve_repo_path
from .scene import DrakeScene, load_scene

if TYPE_CHECKING:
    from pydrake.systems.framework import Context

PART_PATTERN = re.compile(r"(?<![0-9A-Za-z])([AP]\d{3,4})(?![0-9A-Za-z])", re.IGNORECASE)
# Compiled joint names carry the stage they drive, e.g. ``middle_crystal_a044_motion``.
STAGE_PATTERN = re.compile(r"(?<![0-9A-Za-z])(A\d{3,4})(?![0-9A-Za-z])", re.IGNORECASE)


@dataclass(frozen=True)
class Clearance:
    """Signed distance between two collision geometries at one pose."""

    a: str
    b: str
    distance_m: float
    # Where on the two hulls the distance was measured, and how those hulls sit in the
    # world. Both are needed to re-check the pair against the CAD; see clearance_refine.
    witness_a_m: np.ndarray | None = field(default=None, compare=False)
    witness_b_m: np.ndarray | None = field(default=None, compare=False)
    pose_a: np.ndarray | None = field(default=None, compare=False)
    pose_b: np.ndarray | None = field(default=None, compare=False)

    @property
    def parts(self) -> tuple[str, str]:
        return (part_of(self.a), part_of(self.b))

    @property
    def names(self) -> tuple[str, str]:
        return (_short(self.a), _short(self.b))


@dataclass(frozen=True)
class ClearanceReport:
    """Sorted clearances at one pose, split by an engineering warning band."""

    clearances: tuple[Clearance, ...]
    warn_m: float
    part_labels: Mapping[str, str] = field(default_factory=dict)

    def label(self, ref: str) -> str:
        """The part's Teamcenter number, or the reviewed ref when the CAD gives no number."""

        return self.part_labels.get(ref, ref)

    def labeled_parts(self, clearance: Clearance) -> tuple[str, str]:
        first, second = clearance.parts
        return (self.label(first), self.label(second))

    def described(self, clearance: Clearance) -> tuple[str, str]:
        return (_short(clearance.a, self.part_labels), _short(clearance.b, self.part_labels))

    @property
    def touching(self) -> tuple[Clearance, ...]:
        return tuple(item for item in self.clearances if item.distance_m <= 0.0)

    @property
    def warnings(self) -> tuple[Clearance, ...]:
        return tuple(item for item in self.clearances if 0.0 < item.distance_m <= self.warn_m)

    @property
    def touching_pairs(self) -> tuple[tuple[str, str], ...]:
        """Distinct part pairs in contact.

        One part carries dozens of hulls, so a raw clearance count says nothing about how
        many interfaces there are to look at.
        """

        return tuple(dict.fromkeys(item.parts for item in self.touching))

    @property
    def warning_pairs(self) -> tuple[tuple[str, str], ...]:
        """Distinct part pairs inside the band that are not already in contact."""

        touching = set(self.touching_pairs)
        return tuple(
            pair
            for pair in dict.fromkeys(item.parts for item in self.warnings)
            if pair not in touching
        )

    @property
    def interference(self) -> bool:
        """True when any reviewed pair is in contact or penetrating at this pose."""

        return bool(self.touching)

    @property
    def status(self) -> str:
        """``interference`` when touching, ``close`` when inside the band, else ``clear``."""

        if self.touching:
            return "interference"
        return "close" if self.warnings else "clear"

    def corrected(self, refinements: Iterable[Refinement]) -> ClearanceReport:
        """A copy with the CAD re-check applied, and only ever in the clearing direction.

        A hull encloses the part it stands in for, so a hull distance can only understate
        the gap. Taking the larger of the two therefore keeps the report a superset of the
        real interferences: a re-check can drop a pair out of the band, never add one.
        """

        corrections = {
            tuple(sorted(ref.parts)): ref.verified_m
            for ref in refinements
            if ref.verified_m is not None
        }
        if not corrections:
            return self
        kept = []
        for item in self.clearances:
            verified = corrections.get(tuple(sorted(part.upper() for part in item.parts)))
            if verified is None or verified <= item.distance_m:
                kept.append(item)
            elif verified <= self.warn_m:
                kept.append(replace(item, distance_m=verified))
        kept.sort(key=lambda item: (item.distance_m, item.a, item.b))
        return replace(self, clearances=tuple(kept))

    def offenders(self, limit: int = 3) -> tuple[Clearance, ...]:
        """Worst clearance per part pair, so one physical interface is reported once."""

        worst_by_pair: dict[tuple[str, str], Clearance] = {}
        for item in self.clearances:
            worst_by_pair.setdefault(item.parts, item)
        return tuple(worst_by_pair.values())[:limit]

    def geometry_states(self) -> dict[str, str]:
        """Map each offending collision geometry to ``interference`` or ``close``, worst first.

        A geometry can appear in several pairs, and contact outranks a near miss.
        """

        states: dict[str, str] = {}
        for item in self.clearances:
            if item.distance_m > self.warn_m:
                continue
            state = "interference" if item.distance_m <= 0.0 else "close"
            for name in (item.a, item.b):
                if states.get(name) != "interference":
                    states[name] = state
        return states

    @property
    def worst_m(self) -> float | None:
        return self.clearances[0].distance_m if self.clearances else None

    def summary(self) -> str:
        if not self.clearances:
            return f"clear: nothing within {self.warn_m * 1000:.0f} mm"
        worst = self.clearances[0]
        state = "TOUCHING" if worst.distance_m <= 0.0 else "close"
        first, second = self.described(worst)
        return (
            f"{state}: {worst.distance_m * 1000:+.2f} mm "
            f"{first} <-> {second} "
            f"({len(self.touching_pairs)} part pairs touching, "
            f"{len(self.warning_pairs)} more within {self.warn_m * 1000:.0f} mm)"
        )


class CollisionModel:
    """A compiled SDF assembly with reviewed filters applied, ready for clearance queries."""

    def __init__(
        self,
        scene: DrakeScene,
        ignored_pairs: frozenset[tuple[str, str]] = frozenset(),
        part_labels: Mapping[str, str] | None = None,
        decomposition_dir: str | Path | None = None,
        collision_excluded_parts: frozenset[str] = frozenset(),
        home_ignored_pairs: frozenset[tuple[str, str]] = frozenset(),
    ):
        self.scene = scene
        self.ignored_pairs = ignored_pairs
        self.home_ignored_pairs = frozenset(
            tuple(sorted((first.upper(), second.upper()))) for first, second in home_ignored_pairs
        )
        self.part_labels = dict(part_labels or {})
        self.collision_excluded_parts = frozenset(
            reference.upper() for reference in collision_excluded_parts
        )
        self.context = scene.create_context()
        self._reviewed_home_positions: np.ndarray | None = None
        self._home_geometry_poses: dict[str, np.ndarray] | None = None
        self.reopened_joints = self._reopen_joint_adjacent_pairs()
        self._configure_stack_interference_filters()
        report_memory("reviewed collision filters applied")
        self.refiner = (
            ClearanceRefiner(decomposition_dir) if decomposition_dir is not None else None
        )
        self._exclude_collision_parts()

    def _exclude_collision_parts(self) -> None:
        if not self.collision_excluded_parts:
            return

        from pydrake.geometry import CollisionFilterDeclaration, GeometrySet, Role

        scene_graph = self.scene.scene_graph
        inspector = scene_graph.model_inspector()
        geometry_ids = list(inspector.GetAllGeometryIds(Role.kProximity))
        excluded = [
            geometry_id
            for geometry_id in geometry_ids
            if part_of(inspector.GetName(geometry_id)) in self.collision_excluded_parts
        ]
        found = {part_of(inspector.GetName(geometry_id)) for geometry_id in excluded}
        missing = self.collision_excluded_parts - found
        if missing:
            raise ValueError(
                f"Collision-excluded parts have no collision geometry: {sorted(missing)}"
            )

        declaration = CollisionFilterDeclaration()
        declaration.ExcludeBetween(GeometrySet(excluded), GeometrySet(geometry_ids))
        scene_context = scene_graph.GetMyContextFromRoot(self.context)
        scene_graph.collision_filter_manager(scene_context).Apply(declaration)

    @property
    def supports_verification(self) -> bool:
        return self.refiner is not None

    def _reopen_joint_adjacent_pairs(self) -> int:
        """Restore clearance checking across every joint except the bearing it represents.

        Drake filters the two bodies either side of a joint outright, and each of those
        bodies carries far more than the joint. The parent holds the stage's own rail
        *and* whatever that rail is bolted to; the child holds the carriage *and*
        everything riding on it. Two different holes follow, and each needs its own rule.

        The payload is hidden from the stage it rides on. A part bolted to the carriage
        can be driven into that stage's own rail, or into the stage below, and the joint
        does not explain those pairs at all - only the carriage-on-rail bearing.

        The first moving link is hidden from the room, because the compiled assembly holds
        the whole static environment in one anchored body, so the same filter also hides
        the chamber, the enclosure and every neighbouring stage.

        What stays filtered is the stage's own structure against the body it is journalled
        to: a carriage rides its rail, and anything bolted through that interface is in
        designed contact with it.

        Returns the number of joints that had anything reopened.
        """

        from pydrake.geometry import CollisionFilterDeclaration, GeometrySet, Role
        from pydrake.multibody.tree import JointIndex

        plant = self.scene.plant
        scene_graph = self.scene.scene_graph
        inspector = scene_graph.model_inspector()
        anchored = {body.name() for body in plant.GetBodiesWeldedTo(plant.world_body())}

        def split(body, prefix: str) -> tuple[list, list]:
            frame_id = plant.GetBodyFrameIdOrThrow(body.index())
            own, rest = [], []
            for geometry_id in inspector.GetGeometries(frame_id, Role.kProximity):
                target = own if _leaf(inspector.GetName(geometry_id)).startswith(prefix) else rest
                target.append(geometry_id)
            return own, rest

        declaration = CollisionFilterDeclaration()
        reopened = 0
        for index in range(plant.num_joints()):
            joint = plant.get_joint(JointIndex(index))
            if joint.num_positions() == 0:
                continue
            stage = STAGE_PATTERN.search(joint.name())
            if stage is None:
                continue
            token = stage.group(1).lower()
            rail, below = split(joint.parent_body(), f"{token}_fixed")
            # Only geometry named as an attachment is payload. The rest of the child is
            # the stage's own structure - a compound stage names its carriages after the
            # axis they drive (``a059_y``), not ``moving``, so a role whitelist would
            # quietly reclassify those bearings as payload and report them every pose.
            payload, structure = split(joint.child_body(), f"{token}_attachment")
            pairs = [(rail + below, payload)]
            if joint.parent_body().name() in anchored:
                pairs.append((below, structure))
            allowed = False
            for first, second in pairs:
                if first and second:
                    declaration.AllowBetween(GeometrySet(first), GeometrySet(second))
                    allowed = True
            reopened += allowed
        if reopened:
            scene_context = scene_graph.GetMyContextFromRoot(self.context)
            scene_graph.collision_filter_manager(scene_context).Apply(declaration)
        return reopened

    def _configure_stack_interference_filters(self) -> None:
        """Exclude linear same-stack contacts but retain interference across rotary joints."""

        from pydrake.geometry import CollisionFilterDeclaration, GeometrySet, Role
        from pydrake.multibody.tree import JointIndex, RevoluteJoint

        plant = self.scene.plant
        scene_graph = self.scene.scene_graph
        inspector = scene_graph.model_inspector()
        parent_joint: dict[int, tuple[int, int]] = {}
        stack_by_stage: dict[str, str] = {}
        revolute_joints: dict[int, bool] = {}
        for index in range(plant.num_joints()):
            joint = plant.get_joint(JointIndex(index))
            parent_joint[joint.child_body().index()] = (joint.parent_body().index(), index)
            revolute_joints[index] = isinstance(joint, RevoluteJoint)
            stage = STAGE_PATTERN.search(joint.name())
            if stage is not None and joint.num_positions() > 0:
                stack_by_stage[stage.group(1).upper()] = joint.name()[: stage.start()].rstrip("_")

        body_paths: dict[int, tuple[int, ...]] = {}

        def path_to_body(body_index: int) -> tuple[int, ...]:
            original_index = body_index
            if original_index not in body_paths:
                path = []
                while body_index in parent_joint:
                    body_index, joint_index = parent_joint[body_index]
                    path.append(joint_index)
                body_paths[original_index] = tuple(reversed(path))
            return body_paths[original_index]

        groups: dict[str, dict[tuple[int, str, str], list]] = {}
        for geometry_id in inspector.GetAllGeometryIds(Role.kProximity):
            leaf = _leaf(inspector.GetName(geometry_id))
            body = plant.GetBodyFromFrameId(inspector.GetFrameId(geometry_id))
            stage = STAGE_PATTERN.match(leaf)
            if stage is None:
                continue
            reference = stage.group(1).upper()
            stack = stack_by_stage.get(reference)
            if stack is None:
                continue
            if leaf.startswith(f"{reference.lower()}_fixed_"):
                role = "fixed"
            elif leaf.startswith(f"{reference.lower()}_attachment_"):
                role = "attachment"
            else:
                role = "moving"
            key = (body.index(), reference, role)
            groups.setdefault(stack, {}).setdefault(key, []).append(geometry_id)

        declaration = CollisionFilterDeclaration()
        changed = False
        for entries in groups.values():
            items = list(entries.items())
            for first_index, ((first_body, first_ref, first_role), first_ids) in enumerate(items):
                for (second_body, second_ref, second_role), second_ids in items[first_index + 1 :]:
                    if first_body == second_body:
                        continue
                    first_path = path_to_body(first_body)
                    second_path = path_to_body(second_body)
                    separating = _separating_joints(first_path, second_path)
                    roles = {first_role, second_role}
                    own_bearing = (
                        first_ref == second_ref
                        and "fixed" in roles
                        and bool(roles & {"moving", "attachment"})
                    )
                    crosses_rotary = any(revolute_joints[index] for index in separating)
                    first_set, second_set = GeometrySet(first_ids), GeometrySet(second_ids)
                    if own_bearing or not crosses_rotary:
                        declaration.ExcludeBetween(first_set, second_set)
                    else:
                        declaration.AllowBetween(first_set, second_set)
                    changed = True

        if changed:
            scene_context = scene_graph.GetMyContextFromRoot(self.context)
            scene_graph.collision_filter_manager(scene_context).Apply(declaration)

    @classmethod
    def load(
        cls,
        sdf_path: str | Path,
        *,
        ignore_file: str | Path | None = None,
        label_source: str | Path | None = None,
        decomposition_dir: str | Path | None = None,
    ) -> CollisionModel:
        scene = load_scene(sdf_path)
        ignored = read_ignored_pairs(ignore_file) if ignore_file is not None else frozenset()
        labels = read_part_labels(label_source) if label_source is not None else {}
        excluded = (
            read_collision_excluded_parts(ignore_file) if ignore_file is not None else frozenset()
        )
        home_ignored = (
            read_home_ignored_pairs(ignore_file) if ignore_file is not None else frozenset()
        )
        return cls(scene, ignored, labels, decomposition_dir, excluded, home_ignored)

    def joint_names(self) -> list[str]:
        from pydrake.multibody.tree import JointIndex

        plant = self.scene.plant
        return [
            plant.get_joint(JointIndex(index)).name()
            for index in range(plant.num_joints())
            if plant.get_joint(JointIndex(index)).num_positions() == 1
        ]

    def set_positions(
        self, positions: Mapping[str, float], *, plant_context: Context | None = None
    ) -> None:
        """Set clamped scalar joints in the query or a standalone kinematic context."""

        plant = self.scene.plant
        if plant_context is None:
            plant_context = plant.GetMyMutableContextFromRoot(self.context)
        values = plant.GetPositions(plant_context).copy()
        for name, value in positions.items():
            joint = plant.GetJointByName(name)
            lower = float(joint.position_lower_limits()[0])
            upper = float(joint.position_upper_limits()[0])
            values[joint.position_start()] = min(max(float(value), lower), upper)
        plant.SetPositions(plant_context, values)

    def set_reviewed_home(self, positions: Mapping[str, float]) -> None:
        """Set and remember the reviewed home pose for baseline-contact suppression."""

        self.set_positions(positions)
        plant_context = self.scene.plant.GetMyContextFromRoot(self.context)
        self._reviewed_home_positions = self.scene.plant.GetPositions(plant_context).copy()
        self._home_geometry_poses = self._proximity_poses()

    def _proximity_poses(self) -> dict[str, np.ndarray]:
        from pydrake.geometry import Role

        scene_graph = self.scene.scene_graph
        scene_context = scene_graph.GetMyContextFromRoot(self.context)
        query = scene_graph.get_query_output_port().Eval(scene_context)
        inspector = query.inspector()
        return {
            self.scene.geometry_name(inspector, geometry_id): query.GetPoseInWorld(
                geometry_id
            ).GetAsMatrix4()
            for geometry_id in inspector.GetAllGeometryIds(Role.kProximity)
        }

    def _at_reviewed_home(self) -> bool:
        if self._reviewed_home_positions is None:
            return False
        plant_context = self.scene.plant.GetMyContextFromRoot(self.context)
        positions = self.scene.plant.GetPositions(plant_context)
        return bool(np.allclose(positions, self._reviewed_home_positions, rtol=0.0, atol=1e-9))

    def _keeps_home_relative_pose(self, item) -> bool:
        """True while a geometry pair sits exactly as it did, relative to each other, at home.

        Moving a joint that carries both parts, or neither, cannot change their contact, so
        the reviewed home baseline still describes it.
        """

        home = self._home_geometry_poses
        if home is None or item.pose_a is None or item.pose_b is None:
            return False
        home_a, home_b = home.get(item.a), home.get(item.b)
        if home_a is None or home_b is None:
            return False
        return bool(
            np.allclose(
                np.linalg.solve(home_a, home_b),
                np.linalg.solve(item.pose_a, item.pose_b),
                rtol=0.0,
                atol=1e-9,
            )
        )

    def report(
        self, *, warn_m: float = 0.005, max_distance_m: float | None = None
    ) -> ClearanceReport:
        at_home = self._at_reviewed_home()
        distances = self.scene.signed_distances(
            self.context, max_distance_m=max_distance_m if max_distance_m is not None else warn_m
        )
        clearances = []
        for item in distances:
            pair = _pair_key(item.a, item.b)
            if pair in self.ignored_pairs:
                continue
            # Home contacts and reviewed home pairs are the accepted baseline for as long as
            # the two parts have not moved relative to each other.
            if (item.distance_m <= 0.0 or pair in self.home_ignored_pairs) and (
                at_home or self._keeps_home_relative_pose(item)
            ):
                continue
            clearances.append(
                Clearance(
                    a=item.a,
                    b=item.b,
                    distance_m=item.distance_m,
                    witness_a_m=item.witness_a_m,
                    witness_b_m=item.witness_b_m,
                    pose_a=item.pose_a,
                    pose_b=item.pose_b,
                )
            )
        return ClearanceReport(
            clearances=tuple(clearances), warn_m=warn_m, part_labels=self.part_labels
        )

    def refine(
        self, report: ClearanceReport, *, limit: int = 12, with_mesh: bool = True
    ) -> tuple[Refinement, ...]:
        """Re-check the reported pairs against the CAD behind the hulls, worst first.

        Every pair inside the band is checked, not only the ones already in contact: the
        same hull proudness that turns a clear pair into a contact turns a clear pair into
        a near miss, and both readings mislead the reviewer.
        """

        if self.refiner is None:
            return ()
        seen: set[tuple[str, str]] = set()
        refinements = []
        for clearance in report.clearances:
            if clearance.parts in seen:
                continue
            seen.add(clearance.parts)
            refinements.append(self.refiner.refine(clearance, with_mesh=with_mesh))
            if len(refinements) >= limit:
                break
        return tuple(refinements)

    def verify(
        self, report: ClearanceReport, *, limit: int = 12, with_mesh: bool = True
    ) -> tuple[ClearanceReport, tuple[Refinement, ...]]:
        """The report with the CAD re-check folded in, alongside the evidence for it.

        ``with_mesh`` false keeps only the proudness correction, which is a table lookup;
        measuring the tessellated parts themselves costs tens of milliseconds a pair.
        """

        refinements = self.refine(report, limit=limit, with_mesh=with_mesh)
        return report.corrected(refinements), refinements


def read_ignored_pairs(path: str | Path) -> frozenset[tuple[str, str]]:
    """Read reviewed part pairs that are permanently in contact by design."""

    data = yaml.safe_load(resolve_repo_path(path).read_text(encoding="utf-8")) or {}
    pairs = set()
    for entry in data.get("ignored_pairs", []):
        first, second = (str(value) for value in entry["pair"])
        pairs.add(tuple(sorted((first.upper(), second.upper()))))
    return frozenset(pairs)


def read_collision_excluded_parts(path: str | Path) -> frozenset[str]:
    """Read reviewed occurrences that should never enter collision queries."""

    data = yaml.safe_load(resolve_repo_path(path).read_text(encoding="utf-8")) or {}
    return frozenset(
        str(reference).upper() for reference in data.get("collision_excluded_parts", [])
    )


def read_home_ignored_pairs(path: str | Path) -> frozenset[tuple[str, str]]:
    """Read reviewed pairs suppressed while they keep their home relative pose."""

    data = yaml.safe_load(resolve_repo_path(path).read_text(encoding="utf-8")) or {}
    return frozenset(
        tuple(sorted(str(value).upper() for value in entry["pair"]))
        for entry in data.get("home_ignored_pairs", [])
    )


def read_part_labels(inventory_path: str | Path) -> dict[str, str]:
    """Map each reviewed occurrence ref to its Teamcenter number, read from the CAD manifest."""

    inventory_file = resolve_repo_path(inventory_path)
    inventory = yaml.safe_load(inventory_file.read_text(encoding="utf-8")) or {}
    manifest_ref = inventory.get("cad_manifest")
    if not manifest_ref:
        return {}
    manifest_path = inventory_file.parent / manifest_ref
    if not manifest_path.exists():
        manifest_path = resolve_repo_path(manifest_ref, relative_to=inventory_file.parent)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    labels: dict[str, str] = {}
    for occurrence in manifest.get("occurrences", []):
        ref = occurrence.get("ref")
        teamcenter = _teamcenter_id(occurrence.get("name", ""))
        if ref and teamcenter:
            labels[str(ref).upper()] = teamcenter
    return labels


def _pair_key(a: str, b: str) -> tuple[str, str]:
    first, second = sorted((part_of(a), part_of(b)))
    return first, second


def _separating_joints(first: tuple[int, ...], second: tuple[int, ...]) -> tuple[int, ...]:
    shared = 0
    while shared < min(len(first), len(second)) and first[shared] == second[shared]:
        shared += 1
    return (*first[shared:], *second[shared:])


def _leaf(scoped_name: str) -> str:
    return scoped_name.rsplit("::", 1)[-1].lower()


def part_of(geometry_name: str) -> str:
    """Recover the reviewed occurrence reference baked into a collision geometry name."""

    matches = PART_PATTERN.findall(geometry_name)
    return matches[-1].upper() if matches else geometry_name.rsplit("::", 1)[-1]


_TEAMCENTER_PATTERN = re.compile(r"^[A-Z]{2,}[0-9]*-[0-9]+")


def _teamcenter_id(name: str) -> str | None:
    """Reviewed CAD names lead with a Teamcenter number; fasteners carry a shape description."""

    match = _TEAMCENTER_PATTERN.match(name.strip())
    return match.group(0) if match else None


def _short(geometry_name: str, labels: Mapping[str, str] | None = None) -> str:
    """Name a geometry by its owning link and reviewed part, as a Teamcenter number when known."""

    segments = geometry_name.split("::")
    link = segments[1] if len(segments) > 2 else segments[0]
    ref = part_of(geometry_name)
    return f"{link}/{labels.get(ref, ref) if labels else ref}"
