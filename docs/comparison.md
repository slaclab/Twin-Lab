# Compare two revisions

Open two independent collision viewers side by side. First decide what changes:

* **CAD/bundle comparison:** one software worktree and interpreter; choose the
  exact CAD revision and bundle for each side.
* **Software comparison:** choose two existing worktrees and their separate
  interpreters. To isolate software, select the same CAD revision and bundle
  on both sides. Different selections compare both software and geometry.

Neither mode synchronizes cameras, sliders, poses, or replay. Comparing the
images alone is not a clearance measurement. Opening two large models can
require substantial memory and time.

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
