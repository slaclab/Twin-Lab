# SDF sharing and MATLAB handoff

The SDF compiler converts the reviewed stage scene into a portable rigid-body
tree. It does not modify or replace the fast STEP viewer.

## Build the package

```bash
uv run slac-compile-sdf \
  cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml
```

Outputs:

```text
exports/DSG-000040389.43841-stage-stack.sdf-package/
  dsg_000040389_43841_stage_stack.sdf
  dsg_000040389_43841_stage_stack_matlab.sdf
  joint_metadata.csv
  load_in_matlab.m
  meshes/*.obj
  meshes/*.stl
  README.md
exports/DSG-000040389.43841-stage-stack.sdf-package.zip
```

All mesh paths inside the SDF are relative. Share the ZIP rather than an isolated
SDF file.

## MATLAB Robotics System Toolbox

Unzip the package, make its directory current in MATLAB, and run:

```matlab
load_in_matlab
```

Equivalent direct import:

```matlab
robot = importrobot("dsg_000040389_43841_stage_stack_matlab.sdf", ...
                    "DataFormat", "row");
show(robot, "Visuals", "on", "Collisions", "off");
```

`joint_metadata.csv` maps SDF joint names to stack names, STEP stage references,
axes, limits, and logical home offsets. SDF coordinates are zero at the reviewed
CAD pose. For `A048` and `A053`, the logical display angle is the SDF coordinate
plus 180 degrees. These references follow the STEP revision, so read the offsets
from the generated `joint_metadata.csv` rather than from this page.

## Drake validation

Load the exported SDF directly:

```bash
uv run slac-view \
  exports/DSG-000040389.43841-stage-stack.sdf-package/dsg_000040389_43841_stage_stack.sdf
```

The package has a welded assembly base; joint counts depend on the reviewed
inventory and revision. Inspect the exported joint metadata for the chosen
package. The normal export carries visual geometry but no collision geometry. It
ships two matched SDFs: the canonical one references OBJ meshes because Drake's
Meshcat cannot render STL, and `_matlab.sdf` references the same geometry as
binary STL for MATLAB. `load_in_matlab.m` already points at the right one.

## Collision export status

`--with-collisions` is an authoring option, not a substitute for a reviewed
collision artifact. A single hull around a concave or separated rigid group can
produce false interferences. The published collision workflow uses reviewed
per-part convex decomposition and collision filters; see
[artifact bundles](artifact-bundles.md) for building and validating it.
