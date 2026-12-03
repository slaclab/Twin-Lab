# Compare two revisions

Open two independent collision viewers side by side. First decide what changes:

* **CAD/bundle comparison:** one software worktree and interpreter; choose the
  exact CAD revision and bundle for each side.
* **Software comparison:** choose two existing worktrees and their separate
  interpreters. To isolate software, select the same CAD revision and bundle
  on both sides. Different selections compare both software and geometry.

Neither mode synchronizes cameras, sliders, poses, or replay. Comparing the
images alone is not a clearance measurement. Opening two large models can
require substantial memory and time. Full collision detection remains enabled
on both sides; the launcher never substitutes a visual-only mode.

## Identify each window

Current viewers launched by `slac-compare` show a persistent **LEFT comparison**
or **RIGHT comparison** card below the status badges. Each card includes the
selected CAD revision, exact installed bundle and software commit. Left/right
text and different accent colors distinguish the sides; the browser tab title
also includes the side and CAD selector.

The compact card shows 12-character hashes. Hover over a value or expand
**Full identities** to inspect and select the complete IDs. The card stays
outside the scrolling control panel, so closing or scrolling that panel does
not hide it. Refreshing a viewer retains its own identity, even after the
other viewer starts. The labels do not synchronize controls or alter collision
geometry, filters or checking.

Software identity is the launcher's startup snapshot: tracked modifications
are explicitly marked **(tracked changes present)**. It is not a live watcher
and does not capture untracked files or dependency versions. Use clean worktrees
and locked environments for a reproducible review.

Historical viewers without this feature still work with the existing CLI.
Their preflight explicitly warns that browser identity labels are unavailable;
use the printed terminal identities rather than assuming an old viewer has a
card. Standalone collision launches do not display comparison cards. CLI
termination is graceful so supervised stops release temporary page resources;
a hard kill can still prevent cleanup.

## Memory protection and profiling

The launcher keeps **2,048 MiB of available RAM** as headroom by default.
It checks before loading, during each startup, and throughout the comparison.
Before starting the second viewer it also budgets the first viewer's observed
process high-water RSS plus 25%. This is an estimate, not a guarantee: another
revision can be larger. If available RAM drops below the reserve, the launcher
reports the shortage, exits nonzero, and stops only its own viewers. It never
reduces collision fidelity, deletes caches, or changes the host's swap settings.

The guard uses Linux `/proc` and honors cgroup v2 memory limits, including
ancestor limits. It does not count swap as available RAM. A plan checks current
headroom only; it cannot certify that two unknown models fit. Polling is not an
OS memory reservation, and cannot guarantee protection from abrupt allocations
or unrelated processes exhausting the host.

Use `--min-available-memory-mib N` to increase the reserve for a busy host.
`--min-available-memory-mib 0` explicitly disables protection and prints a
warning; it is also required on platforms without the supported memory probe.
Disabling protection is **not** a remedy for insufficient RAM. These safeguards
apply while the comparison launcher supervises the viewers, not to independent
`slac-collision` launches.

To collect allocation samples, prefix the comparison command (or a standalone
collision viewer command) with:

```bash
TWIN_LAB_MEMORY_PROFILE=1 slac-compare cad ...
```

Each viewer log then includes `Memory profile:` JSON records with phase,
monotonic time, resident/high-water MiB, and available system RAM. This does not
rebuild geometry or change collision settings. Samples cover parsing,
finalization, context allocation/cache release, reviewed filters and readiness;
they are checkpoints, not a continuous peak-memory trace.

The viewer now keeps one full collision-query context owned by its worker.
Rendering uses a separate **joint-state-only** plant context and publishes body
transforms, retaining the existing illustration meshes and collision highlights.
Clearance, optional CAD refinement, and beam queries run on the worker's full
geometry context; results from obsolete poses are discarded. No collision
geometry or reviewed filter is removed. Drake's unused augmented-model allocation
cache is released by reapplying the unchanged SceneGraph configuration after
context creation. Existing contexts and future context semantics are preserved;
the memory benefit depends on Drake's cache implementation.

### Published-model acceptance, 2026-12-02

On the 15.5 GiB Linux/WSL test environment (Python 3.13, Drake 1.55), the
published complete 43841 baseline (`4a977e1d...`) and November (`e7fc3f22...`)
bundles reached readiness together with all 7,386 / 7,369 collision geometries
and 31 joints on each side.

| Resident memory sample | Before | After |
| --- | ---: | ---: |
| Baseline viewer | 7.66 GiB | 4.43 GiB |
| November viewer | 7.61 GiB | 4.42 GiB |

These are observed process RSS samples, not universal budgets or equivalent
workload peaks. The new processes' high-water RSS reached 4.92 / 4.88 GiB during
loading. Both stayed running with the default guard, about 4.4 GiB available
system RAM, full collision checking, independent detector slider changes,
reset, rendering/highlights, isometric framing, beam tracing and optional CAD
refinement. Stopping one through the browser stopped both with launcher exit 0.
No published bundle, collision settings, cache contents or swap configuration
was changed. Performance and memory still depend on model, workload and Drake
version; repeat this test after geometry or dependency changes.

## Prepare once, while online

Select your worktrees manually: use `git worktree list` and `git -C PATH log -1`
to check their identities. This command never creates worktrees or changes
branches. In **each** worktree, prepare a separate environment using that
revision's documented, locked setup. For revisions with this repository's
`uv.lock`, for example:

```bash
cd /path/to/selected-worktree
uv sync --locked --extra cad --extra drake --extra collision
```

Use the interpreter at `/path/to/selected-worktree/.venv/bin/python`; do not
repoint an existing editable installation to a different checkout. Follow that
revision's own setup instructions if it predates the lockfile or extras.

Discover the full revision and bundle IDs in **each selected worktree**:

```bash
PYTHONPATH=src .venv/bin/python -m twin_lab.cad_catalog list
PYTHONPATH=src .venv/bin/python -m twin_lab.cache_inventory availability
```

The IDs are long on purpose: copy the entire revision ID (including its 64-digit
STEP hash) and exact 64-digit bundle ID. A catalog entry does not imply the
bundle is installed. While online, explicitly prepare each missing published
bundle using that worktree's `slac-cache fetch BUNDLE_ID`, as described in
[durable storage](storage.md). Fetching is not part of comparison. The launcher
verifies both selections offline before launching either viewer; no geometry
is generated or downloaded.

**Do not copy caches between worktrees.** Compatible versions can use the same
configured immutable durable store (`TWIN_LAB_STORAGE_ROOT`, or the per-user
default). Older software that predates durable storage still uses its own legacy
checkout-local store; setting the variable does not upgrade it. Prepare it using
that version's own documented mechanisms. The selected software must support
the catalog's offline revision/bundle API and the collision viewer's corresponding
CLI and readiness message. Unsupported historical versions fail explicitly;
this tool cannot retrofit them.

## Plan, then open

Create a directory for logs yourself, and pick two currently unused ports. For
example, from the comparison feature worktree (substitute every placeholder):

```bash
mkdir -p ./comparison-logs
PYTHONPATH=src .venv/bin/python -m twin_lab.comparison cad \
  --worktree /path/to/selected-worktree \
  --python /path/to/selected-worktree/.venv/bin/python \
  --left-revision FULL_CAD_REVISION_1 --left-bundle BUNDLE_ID_1 --left-port 7000 \
  --right-revision FULL_CAD_REVISION_2 --right-bundle BUNDLE_ID_2 --right-port 7001 \
  --log-dir ./comparison-logs --plan
```

For software comparison, replace the `cad` selection with:

```text
software --left-worktree /path/to/old --left-python /path/to/old/.venv/bin/python \
  --right-worktree /path/to/new --right-python /path/to/new/.venv/bin/python
```

Keep the same left/right revision, bundle, port and log options shown above.
Each side's own code and interpreter perform its offline preflight and run its
viewer. The plan prints commit, tracked-dirty indicator, worktree, interpreter,
CAD ID, bundle ID, port, command, and verified runtime path. Commit labels do not
capture untracked files or interpreter package versions. Use clean worktrees and
locked environments for repeatability.

If both preflights succeed, remove `--plan` to launch. The first viewer must
report its post-geometry-load ready message **and** answer HTTP before the
second starts. Once both show `READY`, open the two printed localhost URLs
in separate browser tabs/windows. Auto-opening is disabled for this workflow.
Ready means the viewer initialized and its HTTP endpoint responded, not that
the browser has rendered every mesh. Wait for the browser to finish loading.

Logs are separate, uniquely named files in the chosen directory. Inspect them
if startup fails; adjust `--preflight-timeout` or `--startup-timeout` in seconds
(defaults 600 each) for slow disks/models. A port check is point-in-time, not a
reservation; a racing bind or dependency error still fails startup. The
underlying Meshcat viewer binds IPv4 on all interfaces, not just localhost:
use a trusted network/firewall or port forwarding as appropriate.

Keep the launcher running. Press Ctrl-C or stop either viewer to end both; it
terminates only the processes it started, escalating after a short grace period.
It never force-kills a process already using a port. A hard kill or machine
failure cannot run cleanup; if necessary inspect the printed PIDs before
manually stopping them. No services are intentionally left running.

After installing this feature in an environment, `slac-compare` is equivalent
to `python -m twin_lab.comparison`. Using the module form does not require
changing shared editable-install metadata.
