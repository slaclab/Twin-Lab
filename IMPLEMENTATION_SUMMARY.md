# Implementation Summary: Mesh/Catalog Version Display in Dual Viewers

## Objective
Display the mesh/catalog bundle version in the status area of the collision viewer so that when running multiple versions simultaneously, each window clearly shows which version it's running.

## Implementation Overview

### Core Changes

#### 1. **meshcat_ui.py** - Frontend Display System
Added a new badge to the viewer's readout area that displays the mesh version.

**New Function:**
```python
def set_mesh_version(meshcat, version: str) -> None:
    """Display the mesh/catalog bundle version in the readout."""
    escaped_version = json.dumps(version)
    js_code = f"window.TWINLAB_MESH_VERSION = {escaped_version};"
    meshcat.JsExecute(js_code)
```

**JavaScript Updates:**
- Added `versionBadge` to the readout badges (created at page load)
- Added `meshVersion()` function to read `window.TWINLAB_MESH_VERSION`
- Updated the 500ms interval to display the version badge

#### 2. **collision_viewer.py** - Backend Integration
Modified to capture and pass the bundle version information through the viewer pipeline.

**Function Signature Update:**
```python
def run_collision_viewer(
    package_dir: str | Path,
    *,
    # ... existing parameters ...
    mesh_version: str | None = None,
) -> None:
```

**Integration:**
```python
announce_viewer("Collision viewer", meshcat)
if mesh_version is not None:
    set_mesh_version(meshcat, mesh_version)
```

**Main Entry Point:**
The CLI automatically passes the bundle name:
```python
run_collision_viewer(
    # ... other args ...
    mesh_version=root.name,  # e.g., "43841-baseline"
)
```

### Helper Scripts

#### 3. **run_dual_viewers.py** - Convenience Launcher
Python script that launches both versions simultaneously on different ports:
- Port 7000: baseline v1
- Port 7001: complete-baseline v2

Usage:
```bash
python3 run_dual_viewers.py
```

### Documentation

#### 4. **DUAL_VIEWERS_GUIDE.md** - User Guide
Step-by-step instructions for:
- Quick start with the convenience script
- Manual launching of individual viewers
- Understanding the version display
- Technical implementation details

## How It Works

```
1. User runs collision viewer (via CLI or run_dual_viewers.py)
   ↓
2. collision_viewer.main() determines the bundle (root.name)
   ↓
3. run_collision_viewer() is called with mesh_version parameter
   ↓
4. set_mesh_version(meshcat, version) is called
   ↓
5. Python executes JavaScript: window.TWINLAB_MESH_VERSION = "bundle-name"
   ↓
6. Browser's FPS readout reads the global variable
   ↓
7. Version badge displays in status area (top-left of viewer)
```

## Display Location

The version appears in the readout area at the top-left corner of the viewer window, in the same area that shows:
- Playback mode (if applicable)
- Status messages
- FPS counter
- Motor activity

Example display:
```
43841-baseline
live
68 fps  |  2026-11-10 13:46:56
```

## Files Changed

| File | Changes |
|------|---------|
| `src/twin_lab/meshcat_ui.py` | Added `set_mesh_version()` function, version badge in JavaScript |
| `src/twin_lab/collision_viewer.py` | Added `mesh_version` parameter, pass to `set_mesh_version()` |
| `run_dual_viewers.py` | NEW - Convenience script for launching both versions |
| `DUAL_VIEWERS_GUIDE.md` | NEW - User documentation |

## Testing

**Syntax Validation:**
```bash
python3 -m py_compile src/twin_lab/meshcat_ui.py
python3 -m py_compile src/twin_lab/collision_viewer.py
python3 -m py_compile run_dual_viewers.py
```

**Runtime Usage:**
```bash
# Quick start - launches both viewers
python3 run_dual_viewers.py

# Manual - launch individual versions
python3 -m twin_lab.collision_viewer --offline --revision dsg-000043841-... --port 7000
```

## Backward Compatibility

- The `mesh_version` parameter is optional (defaults to `None`)
- If not provided, no version is displayed (graceful degradation)
- Existing code that calls `run_collision_viewer()` without the parameter continues to work
- The JavaScript safely handles `window.TWINLAB_MESH_VERSION` being undefined

## Future Enhancements

Potential improvements for later:
1. Include additional metadata (runtime version, timestamp)
2. Color-code the version badge by version type (baseline vs. complete)
3. Add version comparison tooltips
4. Export version info to logs
5. Integrate with automated comparison scripts
