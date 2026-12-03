"""Unified viewer where manual sliders drive both the render and clearance reporting.

The stage-CAD viewer computes poses by hand for speed. This viewer instead drives
a Drake plant compiled from the same reviewed inventory, so the geometry on screen
and the geometry being checked for interference are the same kinematics.
"""

from __future__ import annotations

import csv
import json
import math
import os
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import numpy as np

from .collision import (
    CollisionModel,
    part_of,
    read_collision_excluded_parts,
    read_home_ignored_pairs,
)
from .memory import report_memory
from .meshcat_ui import (
    FRAMING_DISTANCE,
    ISOMETRIC_DIRECTION,
    comparison_page,
    stage_stack_label,
)
from .paths import resolve_repo_path

WARN_LABEL = "Clearance warning band (mm)"
AUTO_RANGE_LABEL = "Auto motion range (% of travel)"
AUTO_PERIOD_LABEL = "Auto motion period (s)"
# Drake can publish a slider but not a checkbox, so the on/off controls step 0 to 1 and
# meshcat_ui.TOGGLE_JS swaps a real checkbox into their row.
COLLISION_LABEL = "Collision detection"
ANIMATION_LABEL = "Animation"
ISOLATE_LABEL = "Isolate worst pair"
# No apostrophes; Drake evals control names.
VERIFY_LABEL = "Collision accuracy check"
ISOMETRIC_LABEL = "Isometric view"
BEAM_LABEL = "X-ray beam path"
# Four states, because "stopped" is not the same as "blocked": a ray ending on the crystal
# it reflects from, its diode, or the detector has done its job. Only a ray stopped by
# something off the intended optical path is a fault, and that is the one that goes red.
# Amber is a reflection off the crystal HOLDER rather than its face - the leg is drawn so
# it can be steered, but its direction is not trustworthy until the ray is on the face.
BEAM_RGBA = (0.20, 0.85, 1.00, 0.25)
EXPECTED_BEAM_RGBA = (0.20, 0.90, 0.40, 0.30)
OFF_FACE_BEAM_RGBA = (1.00, 0.72, 0.10, 0.35)
OBSTRUCTED_BEAM_RGBA = (1.00, 0.10, 0.10, 0.55)
# Its own subtree, so it is never touched by the highlighter or the visualizer's republish.
BEAM_PREFIX = "/drake/xray"
# Re-uploading a cylinder costs about 3 ms, and its length changes with every pose, so the
# geometry is only replaced once the change is visible at all.
BEAM_LENGTH_QUANTUM_M = 5.0e-4
# The beam is meant to be read as a diagnostic overlay, not an object standing in the
# scene, so it draws through everything rather than merely being translucent - a
# translucent enclosure still writes the depth buffer, which without this would let it
# visually occlude a beam that is genuinely behind it. `renderOrder` only reorders within
# three.js's own transparent pass, so `depthTest` also has to go for the beam to survive
# being drawn before an enclosure that is nearer the camera.
BEAM_RENDER_ORDER = 999.0
STATUS_RGB = {
    "clear": [0.13, 0.42, 0.18],
    "close": [0.72, 0.60, 0.05],
    "interference": [0.60, 0.08, 0.08],
}
# Off while the parts themselves carry the state; the tint fought the highlight colours.
PAINT_STATUS_BACKGROUND = False
# Highlights sit on top of the reviewed colours, so they are saturated rather than tinted.
# They must be fully opaque: three.js draws translucent meshes in a depth-sorted pass, so a
# translucent highlight inside the translucent enclosure appears or vanishes with the camera.
HIGHLIGHT_RGBA = {
    "close": (1.0, 0.80, 0.0, 1.0),
    "interference": (0.95, 0.10, 0.10, 1.0),
}
# Drake's MeshcatVisualizer publishes each body at this prefix, with "::" written as "/".
VISUALIZER_PREFIX = "/drake/visualizer"
# Highlights hang under the body they belong to, so they follow it without per-frame updates.
HIGHLIGHT_GROUP = "clearance"
# Drake's own sky gradient, restored when clearance checking is switched off.
DEFAULT_TOP_RGB = [0.53, 0.81, 0.98]
DEFAULT_BOTTOM_RGB = [0.10, 0.10, 0.44]
OFFENDER_LIMIT = 12
# The signed-distance query measures 49 ms on the 43841 package, so a 20 Hz throttle never
# engaged and every frame paid for it. Held well under the achievable rate so the render
# keeps a budget of its own.
DETECTOR_HZ = 10.0
DETECT_DUTY = 3.0
# Republishing the offender buttons is by far the most expensive thing this viewer sends:
# Drake destroys and recreates a dat.GUI row per label, and the panel hooks reflow on each
# one. While animating, the offending pairs change every frame, which measured 25 control
# rebuilds a frame - enough to bury the browser under a message backlog minutes deep.
READOUT_HZ = 2.0
# The sliders report the animated pose rather than drive it, so they only have to keep up
# with the eye; pushing all 22 every frame costs a dat.GUI redraw each.
SLIDER_PUSH_HZ = 5.0
# Measuring the tessellated parts costs 5-240 ms a pair, far too much to drag a slider
# through. It waits for the pose to hold still this long; until then the reading is the
# hull distance with only the proudness correction, which errs towards reporting contact.
VERIFY_SETTLE_S = 0.3


@dataclass(frozen=True)
class SliderJoint:
    """One SDF joint presented in millimetres or degrees around its logical home."""

    joint_name: str
    stack: str
    stage_ref: str
    joint_type: str
    sdf_lower: float
    sdf_upper: float
    logical_offset: float
    reviewed_home: float

    @property
    def scale(self) -> float:
        return 1000.0 if self.joint_type == "prismatic" else 180.0 / math.pi

    @property
    def unit(self) -> str:
        return "mm" if self.joint_type == "prismatic" else "deg"

    @property
    def label(self) -> str:
        stack = stage_stack_label(self.stack)
        name = self.joint_name
        if stack != self.stack:
            legacy_prefix = f"{self.stack.lower().replace(' ', '_')}_{self.stage_ref.lower()}_"
            name = name.removeprefix(legacy_prefix)
        return f"{stack} / {self.stage_ref} {name} ({self.unit})"

    def to_sdf(self, slider_value: float) -> float:
        return slider_value / self.scale - self.logical_offset

    def slider_bounds(self) -> tuple[float, float, float]:
        lower = (self.sdf_lower + self.logical_offset) * self.scale
        upper = (self.sdf_upper + self.logical_offset) * self.scale
        return lower, upper, self.reviewed_home * self.scale


def read_joint_metadata(package_dir: Path) -> list[SliderJoint]:
    """Read the compiled joint table so sliders match the reviewed operating window."""

    with (package_dir / "joint_metadata.csv").open(encoding="utf-8") as stream:
        return [
            SliderJoint(
                joint_name=row["joint_name"],
                stack=row["stack"],
                stage_ref=row["stage_ref"],
                joint_type=row["type"],
                sdf_lower=float(row["sdf_lower"]),
                sdf_upper=float(row["sdf_upper"]),
                logical_offset=float(row["logical_home_offset"]),
                reviewed_home=float(row["reviewed_home"]),
            )
            for row in csv.DictReader(stream)
        ]


class _KinematicView:
    """Render from joint state alone, without cloning SceneGraph's collision engine."""

    def __init__(self, model: CollisionModel):
        self._model = model
        plant = model.scene.plant
        self._context = plant.CreateDefaultContext()
        plant.SetPositions(
            self._context,
            plant.GetPositions(plant.GetMyContextFromRoot(model.context)),
        )
        self._inspector = model.scene.scene_graph.model_inspector()
        self._frames = [
            (frame, plant.GetBodyFromFrameId(frame))
            for frame in self._inspector.GetAllFrameIds()
            if frame != model.scene.scene_graph.world_frame_id()
        ]

    def set_positions(self, positions):
        self._model.set_positions(positions, plant_context=self._context)

    def inspector(self):
        return self._inspector

    def GetPoseInWorld(self, geometry_id):
        plant = self._model.scene.plant
        body = plant.GetBodyFromFrameId(self._inspector.GetFrameId(geometry_id))
        return body.EvalPoseInWorld(self._context) @ self._inspector.GetPoseInFrame(
            geometry_id
        )

    def publish(self, meshcat):
        for frame, body in self._frames:
            path = self._inspector.GetName(frame).replace("::", "/")
            meshcat.SetTransform(
                f"{VISUALIZER_PREFIX}/{path}",
                body.EvalPoseInWorld(self._context),
            )


class _CollisionWorker:
    """Own the full query context; rendering never reads or mutates it after handoff."""

    def __init__(self, model):
        self._model = model
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="collision")
        self._future = None
        self._key = None

    @property
    def busy(self):
        return self._future is not None

    def submit(
        self, key, positions, *, warn_m, verify=False, with_mesh=False, detect=True, beams=()
    ):
        if self.busy:
            raise RuntimeError("A collision query is already running")
        self._key = key
        self._future = self._executor.submit(
            self._check, dict(positions), warn_m, verify, with_mesh, detect, beams
        )

    def _check(self, positions, warn_m, verify, with_mesh, detect, beams):
        started = time.monotonic()
        self._model.set_positions(positions)
        report = self._model.report(warn_m=warn_m) if detect else None
        refinements = ()
        if verify and report is not None:
            report, refinements = self._model.verify(
                report, limit=OFFENDER_LIMIT, with_mesh=with_mesh
            )
        check_seconds = time.monotonic() - started
        beam_result = None
        if beams:
            beam_start = time.monotonic()
            beam_result = (_trace_beams(self._model, beams), time.monotonic() - beam_start)
        return report, refinements, check_seconds, beam_result

    def poll(self, key):
        if self._future is None or not self._future.done():
            return None
        future, self._future = self._future, None
        result = future.result()
        return result if self._key == key else None

    def invalidate(self):
        self._key = None

    def close(self):
        self._executor.shutdown(wait=True, cancel_futures=True)


def run_collision_viewer(
    package_dir: str | Path,
    *,
    warn_mm: float = 5.0,
    ignore_file: str | Path | None = None,
    label_source: str | Path | None = None,
    decomposition_dir: str | Path | None = None,
    beam_inventory: str | Path | None = None,
    beam_cache_dir: str | Path | None = None,
    beam_manifest: str | Path | None = None,
    fps: float = 30.0,
    port: int | None = None,
) -> None:
    """Drive the compiled assembly from sliders and report clearance at every pose."""

    from pydrake.geometry import Meshcat

    from .meshcat_ui import (
        announce_viewer,
        patch_meshcat_page,
        print_view_help,
        viewer_params,
    )
    from .scene import load_scene

    package = Path(package_dir).resolve()
    sdf_path = next(
        path for path in sorted(package.glob("*.sdf")) if not path.stem.endswith("_matlab")
    )
    joints = read_joint_metadata(package)

    # Nothing here publishes a realtime rate, so the stats plot only ever covers the view.
    patch_meshcat_page()
    meshcat = Meshcat(viewer_params(port=port))

    announce_viewer("Collision viewer", meshcat)
    print(f"Model: {sdf_path}")
    print("Loading collision geometry into Drake; the viewer stays blank until this finishes.")
    load_start = time.monotonic()
    scene = load_scene(sdf_path, meshcat=meshcat)
    model = CollisionModel(
        scene,
        _read_ignored(ignore_file),
        _read_part_labels(label_source),
        decomposition_dir,
        read_collision_excluded_parts(ignore_file) if ignore_file is not None else frozenset(),
        read_home_ignored_pairs(ignore_file) if ignore_file is not None else frozenset(),
    )
    model.set_reviewed_home(
        {joint.joint_name: joint.to_sdf(joint.slider_bounds()[2]) for joint in joints}
    )
    print(
        f"Loaded {_proximity_geometry_count(model)} collision geometries "
        f"in {time.monotonic() - load_start:.0f} s"
    )
    if model.collision_excluded_parts:
        print(
            "Excluded non-rigid parts from collision detection: "
            + ", ".join(sorted(model.collision_excluded_parts))
        )
    print(
        f"Reopened the surroundings of {model.reopened_joints} joints that Drake's "
        "joint-adjacency filter had hidden from the static environment."
    )

    for joint in joints:
        lower, upper, home = joint.slider_bounds()
        meshcat.AddSlider(joint.label, lower, upper, 0.05, home)
    # Panel order: the two clearance toggles sit together above the band they act on, then
    # the animation toggle above the motion it drives. CONTROLS_JS drops the zoom-limit
    # toggle in behind ANIMATION_LABEL.
    meshcat.AddSlider(COLLISION_LABEL, 0.0, 1.0, 1.0, 1.0)
    meshcat.AddSlider(ISOLATE_LABEL, 0.0, 1.0, 1.0, 0.0)
    if model.supports_verification:
        meshcat.AddSlider(VERIFY_LABEL, 0.0, 1.0, 1.0, 0.0)
    meshcat.AddSlider(WARN_LABEL, 0.0, 50.0, 0.5, warn_mm)
    beam_specs = _resolve_beams(model, beam_inventory, beam_cache_dir, beam_manifest)
    if beam_specs:
        meshcat.AddSlider(BEAM_LABEL, 0.0, 1.0, 1.0, 1.0)
    meshcat.AddSlider(ANIMATION_LABEL, 0.0, 1.0, 1.0, 0.0)
    meshcat.AddSlider(AUTO_RANGE_LABEL, 0.0, 100.0, 1.0, 25.0)
    meshcat.AddSlider(AUTO_PERIOD_LABEL, 2.0, 60.0, 0.5, 12.0)
    meshcat.AddButton("Reset to home")
    meshcat.AddButton(ISOMETRIC_LABEL)
    meshcat.AddButton("Log clearance report")
    meshcat.AddButton("Stop viewer", "Escape")
    stamp = package / ".slac-sdf-package"
    package_stamp = json.loads(stamp.read_text(encoding="utf-8")) if stamp.exists() else {}
    highlighter = _Highlighter(
        meshcat, model, frozenset(package_stamp.get("collision_only_parts", []))
    )
    view = _KinematicView(model)
    scene.diagram.ForcedPublish(model.context)
    checker = _CollisionWorker(model)
    beam_drawer = _BeamDrawer(meshcat) if beam_specs else None
    report_memory("viewer ready with full collision worker")

    print(f"{len(joints)} joints")
    print("Offending parts light up: YELLOW inside the warning band, RED where they touch.")
    print("Clear 'Collision detection' to turn checking off and use this as a plain viewer.")
    print("Tick 'Isolate worst pair' to hide the assembly and leave only that pair on screen.")
    print("Tick 'Animation' to cycle every joint about its reviewed home.")
    print(f"'{ISOMETRIC_LABEL}' frames the whole assembly down the corner diagonal.")
    if beam_specs:
        print(
            f"'{BEAM_LABEL}' shoots {len(beam_specs)} beam(s) out of the collimating optics and "
            "reflects them off the Bragg crystal faces; each stops at the first part it meets."
        )
        print(
            "Each beam is split into sub-beams across its cross-section, so an edge that "
            "clips part of the aperture stops only the rays it covers. RED marks a ray "
            "stopped off the intended path; green marks one landing on a crystal or diode; "
            "amber marks a leg reflected off the crystal HOLDER rather than its face."
        )
        print(
            "The beam is a line-of-sight check on the collision hulls, which enclose the "
            "parts, so it stops early rather than late - it cannot miss an obstruction."
        )
    if model.supports_verification:
        print(
            f"'{VERIFY_LABEL}' is off by default. Enable it to refine hull candidates "
            "against CAD; these checks can take longer."
        )
    print_view_help()
    print("Press Escape in Meshcat or Ctrl-C here to stop.")

    frame_period = 1.0 / max(fps, 1.0)
    detector_period = 1.0 / DETECTOR_HZ
    readout_period = 1.0 / READOUT_HZ
    slider_period = 1.0 / SLIDER_PUSH_HZ
    reset_clicks = 0
    isometric_clicks = 0
    log_clicks = 0
    collision_on = True
    animating = False
    show_all = True
    phase = 0.0
    previous_tick = time.monotonic()
    previous_pose: tuple[list[float], float, bool] | None = None
    previous_status: str | None = None
    readout: list[str] = []
    previous_summary = ""
    next_detect = 0.0
    check_seconds = None
    log_requested = False
    last_readout = 0.0
    last_slider_push = 0.0
    settled_at = 0.0
    mesh_pending = False
    detect_pending = False
    beam_on = bool(beam_specs)
    beam_pending = bool(beam_specs)
    next_beam = 0.0
    previous_beam_summary = ""
    pending_report = None
    assembly_bounds: tuple[np.ndarray, np.ndarray] | None = None
    values = [joint.slider_bounds()[2] for joint in joints]
    while meshcat.GetButtonClicks("Stop viewer") == 0:
        tick = time.monotonic()
        elapsed = tick - previous_tick
        previous_tick = tick

        wanted_collision = meshcat.GetSliderValue(COLLISION_LABEL) >= 0.5
        wanted_animating = meshcat.GetSliderValue(ANIMATION_LABEL) >= 0.5
        wanted_show_all = meshcat.GetSliderValue(ISOLATE_LABEL) < 0.5
        wanted_beam = bool(beam_specs) and meshcat.GetSliderValue(BEAM_LABEL) >= 0.5
        if wanted_beam != beam_on:
            beam_on = wanted_beam
            beam_pending = beam_on
            if not beam_on and beam_drawer is not None:
                beam_drawer.clear()
                previous_beam_summary = ""
        new_reset = meshcat.GetButtonClicks("Reset to home")
        if new_reset != reset_clicks:
            reset_clicks = new_reset
            wanted_animating = False
            meshcat.SetSliderValue(ANIMATION_LABEL, 0.0)
            phase = 0.0
            values = [joint.slider_bounds()[2] for joint in joints]
            _push_sliders(meshcat, joints, values)

        new_isometric = meshcat.GetButtonClicks(ISOMETRIC_LABEL)
        if new_isometric != isometric_clicks:
            isometric_clicks = new_isometric
            # Measuring every hull takes the best part of a second, which stalls the loop
            # long enough to swallow whatever is clicked next. The framing only has to
            # contain the assembly, so the first measurement is kept.
            if assembly_bounds is None:
                assembly_bounds = _assembly_bounds(model, query=view)
            _look_isometric(meshcat, assembly_bounds)

        if (wanted_collision, wanted_animating, wanted_show_all) != (
            collision_on,
            animating,
            show_all,
        ):
            if wanted_collision != collision_on:
                print(f"Collision detection {'ON' if wanted_collision else 'OFF'}.")
            if animating and not wanted_animating:
                # The sliders only catch up a few times a second while animating, so hand
                # them the pose that is actually on screen before they become the input.
                _push_sliders(meshcat, joints, values)
            if not wanted_collision:
                checker.invalidate()
                _reset_status(meshcat)
                highlighter.clear()
                readout = _clear_readout(meshcat, readout)
                pending_report = None
            if not wanted_collision or wanted_show_all:
                highlighter.isolate(False)
            collision_on, animating, show_all = (
                wanted_collision,
                wanted_animating,
                wanted_show_all,
            )
            previous_pose = None
            previous_status = None
            previous_summary = ""
            last_readout = 0.0

        if animating:
            period = max(meshcat.GetSliderValue(AUTO_PERIOD_LABEL), 0.1)
            span_fraction = meshcat.GetSliderValue(AUTO_RANGE_LABEL) / 100.0
            phase = math.fmod(phase + 2.0 * math.pi * elapsed / period, 2.0 * math.pi)
            values = []
            for index, joint in enumerate(joints):
                lower, upper, home = joint.slider_bounds()
                amplitude = max(min(home - lower, upper - home), 0.0) * span_fraction
                offset = 2.0 * math.pi * index / max(len(joints), 1)
                values.append(home + amplitude * math.sin(phase + offset))
            if tick - last_slider_push >= slider_period:
                last_slider_push = tick
                _push_sliders(meshcat, joints, values)
        else:
            values = [meshcat.GetSliderValue(joint.label) for joint in joints]

        warn_m = max(meshcat.GetSliderValue(WARN_LABEL), 0.0) / 1000.0
        verify_on = model.supports_verification and meshcat.GetSliderValue(VERIFY_LABEL) >= 0.5
        new_log = meshcat.GetButtonClicks("Log clearance report")
        asked = new_log != log_clicks
        log_clicks = new_log
        log_requested = collision_on and (log_requested or asked)
        pose = (values, warn_m, verify_on)
        request_key = (tuple(values), warn_m, verify_on, collision_on)
        moved = pose != previous_pose
        if moved:
            previous_pose = pose
            settled_at = tick + VERIFY_SETTLE_S
            mesh_pending = verify_on and collision_on
            detect_pending = True
            beam_pending = beam_on
            view.set_positions(
                {
                    joint.joint_name: joint.to_sdf(value)
                    for joint, value in zip(joints, values, strict=True)
                }
            )
            view.publish(meshcat)
            if collision_on:
                highlighter.clear()
                highlighter.isolate(False)
                pending_report = None
                readout = _set_readout(meshcat, ["Checking current pose..."], readout)
        mesh_due = mesh_pending and not animating and tick >= settled_at
        result = checker.poll(request_key if collision_on or beam_on else None)
        if result is not None:
            report, refinements, check_seconds, beam_result = result
            if beam_on and beam_drawer is not None and beam_result is not None:
                paths, beam_seconds = beam_result
                beam_drawer.update(paths)
                summary = "; ".join(path.summary() for path in paths)
                if summary != previous_beam_summary:
                    previous_beam_summary = summary
                    for path in paths:
                        print(path.summary())
                next_beam = time.monotonic() + DETECT_DUTY * beam_seconds
        else:
            report = None
        if collision_on and report is not None:
            if report.status != previous_status:
                previous_status = report.status
                _set_status(meshcat, report.status)
            selected = None if show_all else _isolated_parts(report)
            highlighter.isolate(selected is not None)
            highlighter.update(report, selected)
            pending_report = report
            last_readout = 0.0
            if log_requested:
                log_requested = False
                _print_report(report)
                _print_refinements(refinements)
                print(f"Collision check: {check_seconds:.3f} s")
            elif report.summary() != previous_summary:
                previous_summary = report.summary()
                print(report.summary())
        detect_due = collision_on and (
            log_requested or mesh_due or (detect_pending and tick >= next_detect)
        )
        beam_due = beam_on and beam_pending and tick >= next_beam
        if (detect_due or beam_due) and not checker.busy:
            if collision_on:
                detect_pending = False
            if beam_due:
                beam_pending = False
            with_mesh = collision_on and (mesh_due or log_requested)
            mesh_pending = collision_on and verify_on and not with_mesh
            checker.submit(
                request_key,
                {joint.joint_name: joint.to_sdf(value)
                 for joint, value in zip(joints, values, strict=True)},
                warn_m=warn_m,
                verify=verify_on,
                with_mesh=with_mesh,
                detect=collision_on,
                beams=beam_specs if beam_due else (),
            )
            next_detect = tick + detector_period
            if collision_on:
                pending_report = None
                readout = _set_readout(meshcat, ["Checking current pose..."], readout)
        # Republishing the labels is the most expensive thing this viewer sends, so it is
        # rate limited against every pose source and then flushed from whichever report is
        # newest - publishing in the detect block instead would leave the settled pose
        # showing the readout of the pose before it.
        if pending_report is not None and (asked or tick - last_readout >= readout_period):
            last_readout = tick
            readout = _set_offender_readout(
                meshcat, pending_report, readout, show_all=show_all, check_seconds=check_seconds
            )
            pending_report = None
        # Backpressure. Meshcat buffers without limit, so a loop that publishes faster than
        # the browser can draw builds a queue that never drains - and a stop request cannot
        # be seen until the browser has chewed through it. Waiting for the send to land caps
        # this loop at the rate the viewer can actually keep up with.
        meshcat.Flush()
        frame_cost = time.monotonic() - tick
        # The loop paces at the frame rate whether or not it is animating: input is only
        # looked at once around, so a slower idle pace is also the delay before a click or
        # a slider step is noticed, and an idle pass is only a handful of map lookups.
        time.sleep(max(0.0, frame_period - frame_cost))

    # Releasing thousands of collision geometries takes seconds and says nothing while it
    # runs, which reads as the stop request having been missed.
    print("Stopping; releasing the collision geometry takes a few seconds.")
    checker.close()

def _push_sliders(meshcat, joints: list[SliderJoint], values: list[float]) -> None:
    for joint, value in zip(joints, values, strict=True):
        meshcat.SetSliderValue(joint.label, value)


def _resolve_beams(model, inventory, cache_dir, manifest):
    """Bind the reviewed ``beam_paths`` block, or return an empty list when it is absent."""

    if inventory is None or cache_dir is None or manifest is None:
        return []
    from .beam import read_beam_config, resolve_beams

    config = read_beam_config(inventory)
    if not config:
        return []
    try:
        return resolve_beams(model, config, cache_dir=cache_dir, manifest_path=manifest)
    except (KeyError, FileNotFoundError, ValueError) as error:
        print(f"Beam paths are configured but could not be resolved, so they are off: {error}")
        return []


def _trace_beams(model, specs):
    from .beam import trace

    return trace(model, specs)


class _BeamDrawer:
    """Draws every sub-beam as a translucent cylinder per straight run.

    A cylinder's length is baked into its geometry, so a segment that changes length has
    to be uploaded again rather than just moved. That is the expensive part, so it is
    skipped while the length and the colour are both unchanged.
    """

    def __init__(self, meshcat):
        self._meshcat = meshcat
        self._uploaded: dict[str, tuple[int, int]] = {}
        self._shown: set[str] = set()

    def update(self, paths) -> None:
        from pydrake.geometry import Cylinder, Rgba
        from pydrake.math import RigidTransform

        from .beam import cylinder_pose

        live = set()
        for path in paths:
            for ray_index, ray in enumerate(path.rays):
                for index, segment in enumerate(ray.segments):
                    name = f"{BEAM_PREFIX}/{path.name}/{ray_index}/{index}"
                    if segment.length_m <= 0.0:
                        continue
                    live.add(name)
                    if segment.obstructed:
                        rgba, tone = OBSTRUCTED_BEAM_RGBA, 3
                    elif segment.reflected and not segment.on_face:
                        rgba, tone = OFF_FACE_BEAM_RGBA, 2
                    elif segment.blocker is not None:
                        rgba, tone = EXPECTED_BEAM_RGBA, 1
                    else:
                        rgba, tone = BEAM_RGBA, 0
                    state = (round(segment.length_m / BEAM_LENGTH_QUANTUM_M), tone)
                    if self._uploaded.get(name) != state:
                        self._uploaded[name] = state
                        self._meshcat.SetObject(
                            name, Cylinder(segment.radius_m, segment.length_m), Rgba(*rgba)
                        )
                        # The actual mesh (and its material) is Meshcat's synthetic
                        # "<object>" child of the path a plain SetObject uploads to; a
                        # fresh SetObject replaces that mesh, so this has to be resent
                        # every time, not just once.
                        self._meshcat.SetProperty(f"{name}/<object>", "material.depthTest", False)
                        self._meshcat.SetProperty(
                            f"{name}/<object>", "material.depthWrite", False
                        )
                        self._meshcat.SetProperty(name, "renderOrder", BEAM_RENDER_ORDER)
                    pose = cylinder_pose(segment.start_m, segment.direction, segment.length_m)
                    self._meshcat.SetTransform(name, RigidTransform(pose))

        for name in live - self._shown:
            self._meshcat.SetProperty(name, "visible", True)
        for name in self._shown - live:
            self._meshcat.SetProperty(name, "visible", False)
        self._shown = live

    def clear(self) -> None:
        for name in self._shown:
            self._meshcat.SetProperty(name, "visible", False)
        self._shown = set()


def _reset_status(meshcat) -> None:
    if not PAINT_STATUS_BACKGROUND:
        return
    meshcat.SetProperty("/Background/<object>", "top_color", DEFAULT_TOP_RGB)
    meshcat.SetProperty("/Background/<object>", "bottom_color", DEFAULT_BOTTOM_RGB)


class _Highlighter:
    """Repaints the original CAD tessellations for parts flagged by collision hulls."""

    def __init__(
        self, meshcat, model: CollisionModel,
        collision_only_parts: frozenset[str] = frozenset(),
    ):
        from pydrake.geometry import Role

        self._meshcat = meshcat
        self._collision_only_parts = collision_only_parts
        self._refiner = model.refiner
        inspector = _inspector(model)
        self._geometry_parts: dict[str, str] = {}
        self._parts: dict[str, tuple[str, str, object]] = {}
        self._part_meshes: dict[str, tuple[np.ndarray, np.ndarray] | None] = {}
        self._hulls: dict[str, list[tuple[object, object]]] = {}
        for geometry_id in inspector.GetAllGeometryIds(Role.kProximity):
            frame_path = inspector.GetName(inspector.GetFrameId(geometry_id)).replace("::", "/")
            geometry_name = model.scene.geometry_name(inspector, geometry_id)
            reference = part_of(geometry_name)
            part_key = f"{frame_path}/{reference}"
            self._geometry_parts[geometry_name] = part_key
            self._hulls.setdefault(part_key, []).append(
                (inspector.GetShape(geometry_id), inspector.GetPoseInFrame(geometry_id))
            )
            self._parts.setdefault(
                part_key,
                (
                    f"{VISUALIZER_PREFIX}/{frame_path}/{HIGHLIGHT_GROUP}/{reference}",
                    reference,
                    inspector.GetPoseInFrame(geometry_id),
                ),
            )
        self._visuals: list[str] = []
        for geometry_id in inspector.GetAllGeometryIds(Role.kIllustration):
            frame_path = inspector.GetName(inspector.GetFrameId(geometry_id)).replace("::", "/")
            # Drake publishes the scoped geometry name as further path levels, not one leaf.
            leaf = inspector.GetName(geometry_id).replace("::", "/")
            self._visuals.append(f"{VISUALIZER_PREFIX}/{frame_path}/{leaf}")
        self._shown: dict[str, str] = {}
        self._uploaded: dict[str, str] = {}
        self._hidden: frozenset[str] = frozenset()

    def _paint(self, part_key: str, state: str) -> str:
        """Upload the source tessellation, or the hulls without one, when the colour changes."""

        from pydrake.geometry import Rgba

        path, reference, pose = self._parts[part_key]
        if part_key not in self._part_meshes:
            self._part_meshes[part_key] = (
                None if self._refiner is None else self._refiner.part_mesh(reference)
            )
        mesh = self._part_meshes[part_key]
        if self._uploaded.get(part_key) != state:
            rgba = HIGHLIGHT_RGBA[state]
            if reference in self._collision_only_parts:
                rgba = (*rgba[:3], 0.42)
            if mesh is None:
                # No CAD tessellation (e.g. no refiner), so mark the part by its hulls instead.
                for index, (shape, hull_pose) in enumerate(self._hulls[part_key]):
                    self._meshcat.SetObject(f"{path}/{index}", shape, Rgba(*rgba))
                    self._meshcat.SetTransform(f"{path}/{index}", hull_pose)
            else:
                vertices, faces = mesh
                self._meshcat.SetTriangleMesh(
                    path,
                    np.asfortranarray(vertices.T.astype(np.float64)),
                    np.asfortranarray(faces.T.astype(np.int32)),
                    Rgba(*rgba),
                )
                self._meshcat.SetTransform(path, pose)
                self._meshcat.SetProperty(f"{path}/<object>", "material.polygonOffset", True)
                self._meshcat.SetProperty(f"{path}/<object>", "material.polygonOffsetFactor", -1)
                self._meshcat.SetProperty(f"{path}/<object>", "material.polygonOffsetUnits", -1)
            self._uploaded[part_key] = state
        return path

    def update(self, report, parts: frozenset[str] | None = None) -> None:
        """Light up every offending hull, or only those of ``parts`` when given."""

        priority = {"close": 0, "interference": 1}
        wanted = {}
        for name, state in report.geometry_states().items():
            part_key = self._geometry_parts.get(name)
            if part_key is None or (parts is not None and part_of(name) not in parts):
                continue
            current = wanted.get(part_key)
            if current is None or priority[state] > priority[current]:
                wanted[part_key] = state

        for part_key in self._shown.keys() - wanted.keys():
            self._meshcat.SetProperty(self._parts[part_key][0], "visible", False)
        shown = {}
        for part_key, state in wanted.items():
            path = self._paint(part_key, state)
            if part_key not in self._shown:
                self._meshcat.SetProperty(path, "visible", True)
            shown[part_key] = state
        self._shown = shown

    def isolate(self, isolated: bool) -> None:
        """Drop the illustration meshes so only the highlighted hulls are left on screen.

        The compiled visuals are one mesh per sub-assembly OBJ, not per reviewed part, so
        hiding them all and leaving the per-part hulls is the only exact way to isolate.
        """

        hidden = frozenset(self._visuals) if isolated else frozenset()
        for path in hidden - self._hidden:
            self._meshcat.SetProperty(path, "visible", False)
        for path in self._hidden - hidden:
            self._meshcat.SetProperty(path, "visible", True)
        self._hidden = hidden

    def clear(self) -> None:
        for part_key in self._shown:
            self._meshcat.SetProperty(self._parts[part_key][0], "visible", False)
        self._shown = {}


def _set_status(meshcat, status: str) -> None:
    """Paint the whole viewport by clearance state so the pose is readable at a glance."""

    print(status.upper())
    if not PAINT_STATUS_BACKGROUND:
        return
    color = STATUS_RGB[status]
    # Meshcat wants the property on the Background's object, not the group path.
    meshcat.SetProperty("/Background/<object>", "top_color", color)
    meshcat.SetProperty("/Background/<object>", "bottom_color", color)


def _isolated_parts(report) -> frozenset[str] | None:
    """The worst offending pair, or the whole assembly when nothing is inside the band."""

    worst = report.offenders(1)
    return frozenset(worst[0].parts) if worst else None


def _offender_labels(report, limit: int) -> list[str]:
    """Name the worst part pairs as Meshcat control labels, worst first.

    Each label carries its own state: a pose can hold one pair in contact while the rest of
    the list is merely inside the band, and calling those TOUCHING too made the readout
    disagree with the highlights on screen.

    Distances are deliberately left out so the labels only change when the offending
    pairs change; a live number would rebuild the controls on every slider step.
    """

    if report.status == "clear":
        return [f"clear: nothing within {report.warn_m * 1000:.0f} mm"]
    labels = []
    counts = {"TOUCHING": 0, "CLOSE": 0}
    for item in report.offenders(limit):
        heading = "TOUCHING" if item.distance_m <= 0.0 else "CLOSE"
        counts[heading] += 1
        first, second = report.labeled_parts(item)
        labels.append(f"{heading} {counts[heading]}: {first} <-> {second}")
    hidden = len(report.touching_pairs) + len(report.warning_pairs) - len(labels)
    if hidden > 0:
        # No apostrophes: Drake builds each control's JS callback by pasting the name into
        # a single-quoted string literal and eval-ing it, so a quote drops the control.
        labels.append(f"+{hidden} more part pairs (see Log clearance report)")
    return labels


def _set_offender_readout(
    meshcat, report, previous: list[str], *, show_all: bool, check_seconds: float | None = None
) -> list[str]:
    """Republish the offending part IDs as buttons, the only text Meshcat can show."""

    labels = _offender_labels(report, OFFENDER_LIMIT if show_all else 1)
    if check_seconds is not None:
        labels.append(f"Collision check: {check_seconds:.2f} s")
    return _set_readout(meshcat, labels, previous)


def _set_readout(meshcat, labels: list[str], previous: list[str]) -> list[str]:
    if labels == previous:
        return previous
    _clear_readout(meshcat, previous)
    for name in labels:
        meshcat.AddButton(name)
    return labels


def _clear_readout(meshcat, previous: list[str]) -> list[str]:
    for name in previous:
        meshcat.DeleteButton(name)
    return []


def _read_ignored(ignore_file: str | Path | None) -> frozenset[tuple[str, str]]:
    if ignore_file is None:
        return frozenset()
    from .collision import read_ignored_pairs

    return read_ignored_pairs(ignore_file)


def _read_part_labels(label_source: str | Path | None) -> dict[str, str]:
    if label_source is None:
        return {}
    from .collision import read_part_labels

    return read_part_labels(label_source)


def _needs_recompile(package_dir: Path, scene_path: Path, collision_mode: str) -> bool:
    """Recompile whenever the package no longer matches the scene meshes and review settings."""

    from .sdf_compiler import package_is_current

    return not package_is_current(
        package_dir,
        scene_path,
        include_collisions=True,
        collision_mode=collision_mode,
        neutral_visuals=True,
    )


def _query_object(model: CollisionModel):
    from pydrake.geometry import QueryObject

    scene_context = model.scene.scene_graph.GetMyContextFromRoot(model.context)
    return cast(QueryObject, model.scene.scene_graph.get_query_output_port().Eval(scene_context))


def _inspector(model: CollisionModel):
    return _query_object(model).inspector()


def isometric_camera(lower: np.ndarray, upper: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where to stand, and what to look at, to photograph a box isometrically.

    The target is the centre of the box and the camera sits back along
    ``ISOMETRIC_DIRECTION``, far enough out that a sphere around the box is still in frame.
    """
    lower = np.asarray(lower, dtype=float)
    upper = np.asarray(upper, dtype=float)
    target = (lower + upper) / 2.0
    # A degenerate box would put the camera inside its own subject, so keep a floor on the
    # radius; the value only has to be small next to anything worth photographing.
    radius = max(float(np.linalg.norm(upper - lower)) / 2.0, 1e-3)
    direction = np.asarray(ISOMETRIC_DIRECTION, dtype=float)
    direction = direction / np.linalg.norm(direction)
    return target + direction * radius * FRAMING_DISTANCE, target


def _assembly_bounds(model: CollisionModel, *, query=None) -> tuple[np.ndarray, np.ndarray] | None:
    """The world-frame bounding box of everything the plant collides with, or ``None``.

    The compiled package bakes each part's transform into its hull meshes rather than
    carrying a per-geometry pose, so the geometry origins all collapse onto a handful of
    link frames and say nothing about how far the assembly reaches. The extents have to
    come from the meshes. Asking a convex-declared geometry for its convex hull hands back
    the mesh Drake already loaded, which makes this cheap enough to run on a click.
    """
    from pydrake.geometry import Role

    if query is None:
        query = _query_object(model)
    inspector = query.inspector()
    lower = np.full(3, np.inf)
    upper = np.full(3, -np.inf)
    for geometry_id in inspector.GetAllGeometryIds(Role.kProximity):
        shape = inspector.GetShape(geometry_id)
        if not hasattr(shape, "GetConvexHull"):
            continue
        box_lower, box_upper = shape.GetConvexHull().CalcBoundingBox()
        # Rotating an axis-aligned box does not leave it axis-aligned, so carry all eight
        # corners across rather than just the two. The result is loose on a tilted part,
        # which only ever frames a little wider than needed.
        corners = np.array(
            [
                [box_lower[0], box_upper[0]],
                [box_lower[1], box_upper[1]],
                [box_lower[2], box_upper[2]],
            ]
        )
        grid = np.array(np.meshgrid(*corners)).reshape(3, -1)
        pose = query.GetPoseInWorld(geometry_id)
        world = pose.rotation().matrix() @ grid + pose.translation().reshape(3, 1)
        lower = np.minimum(lower, world.min(axis=1))
        upper = np.maximum(upper, world.max(axis=1))
    return None if not np.isfinite(lower).all() else (lower, upper)


def _look_isometric(meshcat, bounds: tuple[np.ndarray, np.ndarray] | None) -> None:
    """Point the camera at the whole assembly from the corner diagonal."""
    if bounds is None:
        print("Nothing to frame: the plant has no collision geometry.")
        return
    camera, target = isometric_camera(*bounds)
    meshcat.SetCameraPose(camera, target)


def _proximity_geometry_count(model: CollisionModel) -> int:
    from pydrake.geometry import Role

    return _inspector(model).NumGeometriesWithRole(Role.kProximity)


def _print_report(report) -> None:
    print(f"\n--- clearance report ({report.warn_m * 1000:.1f} mm band) ---")
    if not report.clearances:
        print("  nothing within the warning band")
    for item in report.clearances[:25]:
        state = "TOUCH" if item.distance_m <= 0.0 else "close"
        first, second = report.described(item)
        part_a, part_b = report.labeled_parts(item)
        print(
            f"  {state} {item.distance_m * 1000:+8.2f} mm  {part_a} <-> {part_b}"
            f"   ({first}  <->  {second})"
        )
    print(
        f"  {len(report.touching_pairs)} part pairs touching, "
        f"{len(report.warning_pairs)} more within band, "
        f"{len(report.clearances)} hull pairs reported"
    )


def _print_refinements(refinements) -> None:
    """Print what the CAD re-check found behind the hulls of each reported pair."""

    if not refinements:
        return
    print("\n--- CAD re-check ---")
    for refinement in refinements:
        print(f"  {refinement.describe()}")
    print(
        "  'explained' means the overlap fits inside the decomposition error and the CAD "
        "underneath is clear; it is evidence for review, not a clearance measurement."
    )


def main() -> None:
    import argparse

    from .cache_lifecycle import bundle_in_use
    from .collision_artifacts import resolve_runtime

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage_inventory", nargs="?")
    parser.add_argument(
        "--revision", help="Select a registered CAD revision without file discovery"
    )
    parser.add_argument(
        "--bundle", help="Select an exact catalog bundle when a revision has several"
    )
    parser.add_argument("--package-dir", type=Path)
    parser.add_argument("--artifact-ref", type=Path, help="Override the committed bundle reference")
    parser.add_argument(
        "--offline", action="store_true", help="Require an installed verified bundle"
    )
    parser.add_argument("--port", type=int, help="Pin the browser port for side-by-side reviews")
    parser.add_argument("--warn-mm", type=float, default=5.0)
    parser.add_argument(
        "--ignore-file",
        type=Path,
        help="YAML holding an `ignored_pairs` block; defaults to the stage inventory itself",
    )
    parser.add_argument(
        "--collision-mode",
        choices=("hull", "convex"),
        default=None,
        help="Require this collision mode in the selected bundle; never rebuilds geometry",
    )
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument(
        "--decomposition-workers",
        type=int,
        default=None,
        help="Parallel CoACD workers for the one-time convex build",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=30.0,
        help="Animation frame rate; raise for smoother motion (e.g. 120)",
    )
    args = parser.parse_args()

    if args.rebuild or args.package_dir is not None or args.decomposition_workers is not None:
        parser.error(
            "Geometry building is explicit: use slac-artifacts build or slac-artifacts capture. "
            "The viewer never overwrites cached geometry."
        )
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if bool(args.stage_inventory) == bool(args.revision):
        parser.error("Select either an inventory path or --revision, not both")
    if args.bundle and not args.revision:
        parser.error("--bundle requires --revision")
    if args.artifact_ref and args.revision:
        parser.error("--artifact-ref cannot override a catalog revision's binding")
    old_handler = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        revision = args.revision
        if args.revision:
            from .cad_catalog import read_revision, resolve_revision_runtime

            root = resolve_revision_runtime(
                args.revision, bundle_id=args.bundle, offline=args.offline,
            )
            if os.environ.get("TWIN_LAB_COMPARISON_SIDE") is not None:
                revision = read_revision(args.revision)["revision_id"]
        else:
            inventory = resolve_repo_path(args.stage_inventory).resolve()
            root = resolve_runtime(inventory, reference=args.artifact_ref, offline=args.offline)
        with bundle_in_use(root), comparison_page(
            side=os.environ.get("TWIN_LAB_COMPARISON_SIDE"),
            revision=revision, bundle=root.name,
            software=os.environ.get("TWIN_LAB_COMPARISON_SOFTWARE"),
        ):
            runtime = json.loads((root / "runtime.json").read_text(encoding="utf-8"))
            if args.collision_mode is not None and args.collision_mode != runtime["collision_mode"]:
                parser.error(
                    "Selected bundle has a different collision mode; select another reference"
                )
            print(f"Verified immutable geometry: {root.name}")
            decomposition_dir = root / "decomposition"
            run_collision_viewer(
                root / "package", warn_mm=args.warn_mm,
                ignore_file=args.ignore_file or root / "review" / "inventory.yaml",
                label_source=root / "review" / "inventory.yaml",
                decomposition_dir=decomposition_dir if decomposition_dir.is_dir() else None,
                beam_inventory=root / "review" / "inventory.yaml",
                beam_cache_dir=root / "tessellations",
                beam_manifest=root / "review" / "manifest.json",
                fps=args.fps, port=args.port,
            )
    except (OSError, ValueError) as error:
        parser.exit(2, f"Collision viewer: {error}\n")
    except KeyboardInterrupt:
        print("\nCollision viewer stopped.")
    finally:
        signal.signal(signal.SIGTERM, old_handler)


if __name__ == "__main__":
    main()
