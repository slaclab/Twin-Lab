# Running on Rocky Linux 9

The [README](../README.md) setup path targets Ubuntu, on WSL or bare metal. This
page covers only what differs on Rocky Linux 9. Everything after the environment
is created is identical: the same `uv` commands, the same entry points, the same
cache layout.

Verified on Rocky Linux 9.8 (Blue Onyx), glibc 2.34, Python 3.13, uv 0.12.3.

## Install the prerequisites

Rocky ships every package this project needs in AppStream, so no EPEL repository
is required.

```bash
sudo dnf install -y git git-lfs mesa-libGL libX11
git lfs install
```

Substitutions from the README's Ubuntu instructions:

| Ubuntu (`apt`) | Rocky 9 (`dnf`) |
| --- | --- |
| `git git-lfs` | `git git-lfs` |
| `libgl1` | `mesa-libGL` |
| `libx11-6` | `libX11` |
| `pipx` | needs EPEL; see below |

`pipx` is not in AppStream. Either enable EPEL with
`sudo dnf install -y epel-release` and follow the README, or install `uv` from
its standalone binary. `uv` manages its own Python, so the system `python3`
version does not matter.

## Native libraries for the CAD kernel

`mesa-libGL` and `libX11` are not optional, and they are not about rendering. The
`OCP` OpenCascade bindings link against them at import time, so a machine without
them fails before any geometry is read:

```text
ImportError: libGL.so.1: cannot open shared object file: No such file or directory
```

The failure surfaces as a pytest collection error in three test modules rather
than as a clear missing-dependency message. `pytest.importorskip("OCP")` does not
absorb it, because recent pytest only auto-skips on `ModuleNotFoundError` and
this is a plain `ImportError`.

To list what is still missing on a given machine:

```bash
ldd .venv/lib/python3.13/site-packages/OCP/OCP*.so | grep "not found"
```

The `OCP` wheel is a manylinux build, so the distribution itself is not a
compatibility concern. Rocky 9's glibc 2.34 is well above the wheel's baseline.

## Fetch CAD from Git LFS for authoring

STEP files are stored in Git LFS. Published geometry can be run with LFS
pointers, as described in the [quick start](../README.md#collision-viewer-quick-start-published-geometry);
only fetch the raw CAD when an authoring workflow needs it. If the working tree
holds pointers instead of CAD, some authoring commands can report a parser
problem:

```text
ValueError: Failed to read STEP file: cad/DSG-000046520/source.stp
**** ERR StepFile : Undefined Parsing: Line 2: Incorrect syntax: unexpected TYPE
```

Line 2 is the `oid sha256:` line of the pointer file. Fix it in place:

```bash
git lfs install
git lfs pull
```

Confirm real geometry rather than pointers:

```bash
ls -lh cad/*/source.stp
```

Files near 130 bytes are pointers, not the underlying STEP geometry.

## Create the environment and verify

```bash
uv sync --all-extras
uv run pytest -q
```

The full suite is broader than the [scoped cache regression gate](cache-ci.md)
and can require additional CAD inputs or system resources. Check failures and
available inputs rather than assuming a fixed test count.

## Under WSL with interop disabled

A Rocky distro imported into WSL often has Windows interop switched off, which
means `/proc/sys/fs/binfmt_misc/WSLInterop` is absent and no `.exe` can be
executed even though `/mnt/c` is mounted and the files look executable.

Two consequences:

- The viewers do not open a browser tab by themselves. They print the URL
  instead, along with a LAN address, and `gio: Operation not supported` on the
  fallback attempt is harmless. Click the printed `http://localhost:7000`.
- `wsl.exe` cannot be used to reach a sibling distro. Prefer fetching and
  verifying a published bundle in the receiving distro using the
  [fresh-device checklist](storage.md#fresh-device-checklist). Local authoring
  caches and build jobs are not automatically synchronized, and build jobs
  depend on their original paths and environment. Preserve and inspect any
  existing caches before moving or deleting them.

To enable interop instead, add the following to `/etc/wsl.conf` in the distro and
run `wsl --shutdown` from Windows:

```ini
[interop]
enabled = true
appendWindowsPath = true
```
