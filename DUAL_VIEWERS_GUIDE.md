# Running Dual Collision Viewers with Version Display

This guide explains how to run two collision viewers simultaneously to compare different versions of the mesh/catalog bundles.

## Quick Start

Run the convenience script to launch both viewers:

```bash
python3 run_dual_viewers.py
```

This will start:
- **Viewer 1** on `http://localhost:7000` - running the baseline v1 bundle
- **Viewer 2** on `http://localhost:7001` - running the complete-baseline v2 bundle

Each viewer will display the mesh/catalog version in the status area at the top-left corner of the window.

## Manual Usage

You can also launch the viewers manually with different ports:

### Baseline (v1)
```bash
python3 -m twin_lab.collision_viewer \
  --offline \
  --revision dsg-000043841-948f9e9f88204dd7a830cc5660375761bfe9807de72a8d18f8ac879abc2e86c8 \
  --port 7000
```

### Complete-Baseline (v2)
```bash
python3 -m twin_lab.collision_viewer \
  --offline \
  --bundle 4a977e1d80898540f6801b04c2fb7f3479a528b541a5ce2eea359b1e87d22989 \
  --revision dsg-000043841-948f9e9f88204dd7a830cc5660375761bfe9807de72a8d18f8ac879abc2e86c8 \
  --port 7001
```

## Version Display

The mesh/catalog bundle name is displayed at the top-left of each viewer window, in the status readout area. This shows:
- **43841-baseline** for the v1 bundle
- **43841-complete-baseline** for the v2 bundle

This makes it easy to identify which version you're looking at when comparing the two viewers side-by-side.

## Technical Details

The version information is:
1. Read from the bundle name when the collision viewer starts
2. Passed to the `set_mesh_version()` function in `meshcat_ui.py`
3. Executed as JavaScript in the viewer to set `window.TWINLAB_MESH_VERSION`
4. Read and displayed by the FPS/status readout in the browser

The implementation adds:
- `set_mesh_version(meshcat, version: str)` function in `meshcat_ui.py`
- JavaScript badge display in the FPS_JS script
- `mesh_version` parameter to `run_collision_viewer()` function
- Automatic version passing from the main CLI entry point
