# Published Collision Geometry

## Meeting Launcher on This Workstation

Open the original `Twin-Lab` folder in VS Code. In **Run and Debug**, select
**Meeting: verified baseline (offline)** and click the green Run button. The
default build task, **Meeting: start verified baseline**, runs the same model
without the debugger and is also available with **Ctrl+Shift+B**.

The baseline Run configuration and default task use `../Twin-Lab-review-old`,
its own Python environment, and the exact complete baseline bundle. They verify
the saved data offline first and never run CAD ingestion, tessellation, or hull
generation. The browser address is `http://localhost:7000`.

Allow roughly 60-90 seconds for Drake to load the saved geometry. The canvas can
be blank until the terminal reports that collision geometry is loaded. This is
model loading, not rebuilding the CAD cache. Use **Isometric view** to frame the
assembly if the initial camera is too far away. The model exposes 31 manual
joints, collision detection, and CAD verification.

The recovered new revision is a separate Run choice:
**Meeting: new CAD 2026-11-03 (offline)**. It uses `../Twin-Lab-review-new`,
its own saved bundle and interpreter, and port `http://localhost:7001`.
Its task is **Meeting: start verified new CAD**. Both models retain 31 DOFs;
the new revision keeps the newly exported camera stages fixed, as recorded in
its reviewed inventory. The baseline remains the default presentation fallback.

Each viewer requires several GiB of RAM. Load them sequentially, check available
memory before keeping both open, and stop the new viewer first if the machine
becomes memory constrained. Loading saved geometry is still required after a
restart, but no CoACD or STEP tessellation runs from either meeting launcher.

Leave this baseline separate from `../Twin-Lab-review-new` on branch
`cad/43841-next`. Do not replace its STEP, bundle, interpreter, or worktree before
the meeting. If a browser tab is closed, reopen the URL; if VS Code or WSL
restarts, use the Run button again. If port 7000 is occupied by a working baseline,
reuse that browser session instead of starting another copy. To restart
deliberately, stop the existing viewer first.

These workstation launchers require the two worktrees and environments prepared
here. Other machines should follow the published-bundle setup below rather than
assuming the sibling directory already exists.

Collision geometry is a versioned build artifact, not a disposable startup cache.
A small `*.artifacts.json` reference next to each reviewed inventory selects an
exact bundle. Commit that reference with its CAD review. Branch names are not
cache keys: branches with identical references can use the same published bytes,
and a new build never replaces the previous revision.

## Complete Simulation Revisions

A simulation is more than a STEP file or a directory of hulls. New v2 bundles
contain the exact STEP bytes, stage catalog, reviewed source inventory, assembly
to stage-instance mapping, resolved motion chains, home/limit overrides, compiled
joint table, and generated SDF/meshes. The reviewed inventory is necessary because
catalog entries describe reusable hardware while assembly-specific chains,
directions, attachments, and home positions describe how that hardware is used.

`review/simulation.json` links these components by SHA-256 and records the DOF
count and full compiled joint definitions. Loading validates the saved STEP,
catalog, source inventory, and joint table. The viewer restores DOFs from the
saved compiled model; it does not infer them again from whatever catalog happens
to be in the current branch. Drake still needs to load its plant and geometry.

Each catalog bundle binding exposes a `simulation` object with a simulation ID
that incorporates STEP, stage-catalog, reviewed-inventory, and bundle identities.
It also lists saved metadata paths and the DOF count. One STEP can therefore have
multiple explicitly distinguished reviewed simulations. A hash mismatch fails
closed instead of silently adopting new stage definitions.

Legacy v1 bundles remain readable as compiled-only snapshots. Enriching a legacy
baseline uses a new archive and reference, not an in-place rewrite. The catalog
marks new snapshots `complete` and older registrations `legacy_compiled_only`.
If a CAD revision has several bundles, select the intended `--bundle ID` from
catalog JSON; do not infer it from filesystem ordering or a "latest" filename.

For reproducible execution, retain the framework commit and dependency lockfile
as well. The data bundle isolates assembly state; Git and each worktree's own
environment isolate the software that interprets it.

## Run a Published Review

For a cataloged model, no file discovery is necessary:

```bash
uv run slac-cad-catalog list
uv run slac-cad-catalog list --json
uv run slac-cad-catalog show dsg-000043841-948f9e9f8820
uv run slac-cache fetch 4a977e1d80898540f6801b04c2fb7f3479a528b541a5ce2eea359b1e87d22989
uv run slac-collision --revision dsg-000043841-948f9e9f8820 \
  --bundle 4a977e1d80898540f6801b04c2fb7f3479a528b541a5ce2eea359b1e87d22989 \
  --offline --port 7000
```

Selectors may use a unique hash prefix; ambiguous selectors are rejected. The
JSON form contains the full revision ID, assembly identity and display name,
timestamps, original filename, saved STEP path and hash, parent revision, bundle
IDs, collision modes, verified input hashes, archive URLs, and binding dates.
Agents should query this metadata rather than infer relationships from filenames.

Each revision lives under `cad/revisions/<revision-id>/`. Its `source.stp` is a
managed read-only copy; `revision.json` records its provenance and `bundles/`
contains its verified artifact associations. Commit these records and the STEP
using the repository's existing Git LFS rule. Local archives and installed
bundles remain ignored. Existing revisions are not removed when new ones arrive.

`uploaded_at` means the UTC time of import into this repository, not the CAD
authoring time. For a legacy baseline, the original upload time is unknown:
`uploaded_at` is null, `timestamp_basis` is `registered_existing`, and
`ingested_at` records when this catalog registered it. File modification times
are never passed off as upload provenance.

New build/capture commands automatically create the catalog association and embed
the CAD revision metadata inside the bundle manifest. Registering a legacy bundle
adds metadata to its catalog/reference without changing that archive's bytes.
A STEP may have several reviewed collision configurations; each binding names an
exact bundle, and the viewer requires `--bundle ID` if selection is ambiguous.

After the normal repository setup:

```bash
inventory=cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml
uv run slac-collision "$inventory"
```

The viewer checks the reference against the CAD review, downloads a missing
bundle, verifies every file, and loads the saved SDF and meshes. It does not
tessellate STEP, run CoACD, or rewrite an installed bundle. Drake scene
loading still takes time; publishing removes geometry generation, not loading.

A checkout with Git LFS pointer files can run a published review without
downloading the STEP: its LFS object ID is checked against the pinned source
hash. Explicit CAD builds still require `git lfs pull` to materialize the STEP.

The reference for this example is
`cad/DSG-000040389/reviews/43841-stage-stack.artifacts.json`. If no reference has
been published for a review, startup stops with capture/build instructions;
there is no silent fallback to computation.

Prepare for a meeting while online, then verify availability without networking:

```bash
uv run slac-artifacts fetch "$inventory"
uv run slac-artifacts verify "$inventory"
uv run slac-collision "$inventory" --offline --port 7000
```

`verify` is an offline integrity and portability preflight. It is not a clearance
certification: review the actual poses and contacts in the viewer.

## What Is Preserved

Each bundle contains:

- The source STEP, exact stage catalog, and reviewed assembly/DOF snapshot (v2).
- The collision-enabled SDF, joint metadata, and portable mesh package.
- Saved tessellations, including the meshes used by beam and contact checks.
- Active convex hulls and their source manifests, with bundle-relative paths.
- Existing hull audits, when available, and reviewed labels and beam metadata.
- Generator versions, generator source hashes, and tessellation settings when
  recorded by the original build.

The reference records the bundle identity, archive SHA-256, download URL,
collision mode, and content hashes of the inventory, STEP, CAD manifest, catalog,
selection review, and supplemental inputs. File modification times and checkout
paths do not select a bundle. Unrelated feature-code changes do not force a
geometry rebuild. An incompatible runtime format must use a new schema version.

Archives are reproducible for identical bundle contents. Installation verifies
the archive and its complete file manifest in a temporary directory, then
atomically installs the per-user durable store's `artifacts/<bundle-id>/`.
New durable downloads also retain verified compressed recovery archives.
Existing checkout-local installations remain usable until explicitly migrated;
see [durable storage and recovery](storage.md). Installed files are read-only.
Path traversal, links, missing files, and checksum mismatches are
rejected. Corrupt installed data is reported, not silently rebuilt or overwritten.

Keep the published archive available independently of local caches. Installed
files and local archives remain ignored by Git; the committed reference is what
connects source history to the saved geometry.

## Inspect Local Storage Without Changing It

```bash
uv run slac-cache list
uv run slac-cache usage
uv run slac-cache list --json
```

The defaults inspect the configured durable store, this checkout's
`.cache/twin_lab`, and `exports`. The list
shows individual installed bundles, tessellation/decomposition groups, archive
files, build workspaces, and unclassified legacy directories. Committed references
identify missing bundles and provide assembly/revision labels and source URLs.
Embedded bundle metadata supplies labels for installed experimental bundles too.
Local recovery references also identify preserved experimental bundles.
Other worktrees are not scanned automatically. Select storage roots explicitly:

```bash
uv run slac-cache list \
  --root ../Twin-Lab-review-old/.cache/twin_lab \
  --root ../Twin-Lab-review-new/.cache/twin_lab \
  --root ../Twin-Lab-review-new/exports
```

Root paths must be non-overlapping directories, not symlinks. Links within a
store are counted but never followed. Missing roots are reported, not created.
Unreadable files or a scan interrupted by filesystem changes cause an explicit
error; rerun after resolving the problem.

Logical bytes count regular files and symlink targets' path text, including each
hard-link pathname. Allocated bytes use filesystem block counts, include directory
allocation, and deduplicate hard links within each entry/root and across overall
totals. Entry allocations may therefore sum to more than root totals, while root
totals may sum to more than the overall total. Allocated size is `null` in JSON
(`unavailable` in text) on platforms without block counts. These are observed
allocations, **not guaranteed reclaimable space**, especially with shared files or
copy-on-write storage. JSON reports raw byte counts, file counts, and link counts.

This is a read-only inventory, not an integrity check or deletion plan.
`present-unverified` does not mean a bundle is valid, backed up, safe to delete,
or unused. Source URLs are recorded references; their availability is not checked.
`missing`, `incomplete`, and `invalid-metadata` distinguish absent data and obvious
manifest problems. Use `slac-artifacts verify` or the catalog's offline `verify`
for full bundle integrity checks. No caches are fetched, rebuilt, repaired,
moved, or deleted by either inventory command.

## Migrate a Validated Existing Cache

Capture avoids tessellation and decomposition. The existing SDF build stamp must
match its scene. New scenes also carry content fingerprints that must match the
review. Older scenes lack those fingerprints, so use `--accept-legacy` only after
manually validating that the working cache represents the intended review:

```bash
uv run slac-artifacts capture "$inventory" \
  --archive exports/artifacts/43841-baseline.tar.gz \
  --accept-legacy
```

Only decompositions referenced by the scene are captured. Obsolete working-cache
entries are excluded; active source checksums are still checked. For nonstandard
locations, capture accepts `--scene`, `--package-dir`, and `--decomposition-dir`.

Capture writes the default sidecar reference after successful installation.
Initially its URL is local to this machine. Do not commit a local file URL as a
shared demo reference. Publish first, as described below.

To keep a migration reference entirely local until publishing, add
`--reference .cache/twin_lab/43841-baseline.artifacts.json`. Pass that same
`--reference` to artifact commands and `--artifact-ref` to the collision viewer.

## Revise CAD Intentionally

Download a replacement STEP under a new filename anywhere accessible to the
workspace, such as a Downloads directory. Do not copy it over the baseline's
`source.stp`. Ingest it without changing any existing CAD or cache:

```bash
uv run slac-cad-catalog ingest /path/to/new-revision.step \
  --assembly DSG-000043841 --name "43841 stage stack (DSG-000040389)" \
  --parent dsg-000043841-948f9e9f8820
```

The command copies the file into a new content-identified revision directory,
timestamps the import, records its parent, and returns all metadata as JSON.
Re-importing identical bytes reuses the same record and original ingestion time.
The new revision is `awaiting_review` and cannot accidentally launch with the
old revision's cache.

Give the returned revision selector to the reviewing agent. Prepare a separate
manifest and inventory for that saved STEP under its revision directory; remap
and review occurrences, selection rules, motion chains, and attachments there.
Do not run the fixed-path 43841 replacement command in the baseline checkout.
Then build using the new revision's inventory path. Build/capture automatically
registers its successful bundle and changes the derived status to `cached`.
Assembly identity in the inventory must match the ingestion assembly identity.

Use a development worktree so the presentation checkout, environment, CAD, and
artifact reference remain unchanged. Import and review the new STEP there. The
existing `slac-refresh-43841` workflow remains available for the reviewed 43841
assembly; resolve its occurrence-remapping and static-selection warnings before
building geometry.

Build a new artifact explicitly:

```bash
uv run slac-artifacts build "$inventory" \
  --archive exports/artifacts/43841-revision-two.tar.gz \
  --workers 2
```

This command uses a persistent, local-only job under
`<storage-root>/build-jobs/<full-job-id>/`, separate from installed bundles and
checkout-local authoring caches. By default the storage root is
`~/.local/share/twin-lab`, or `$XDG_DATA_HOME/twin-lab` when `XDG_DATA_HOME` is
set. `TWIN_LAB_STORAGE_ROOT` overrides it with an absolute path outside the
checkout. Builds and job commands read this configuration at invocation time;
use the same root for listing, recovery, and retry. Jobs are not published,
synchronized to other devices, or included in artifact recovery archives.

Existing `.cache/twin_lab/build-jobs/` jobs from earlier versions are left
untouched: new builds and the job CLI neither migrate nor list them. There is
no supported automatic recovery or migration of those older jobs.

The job ID includes input file
contents and resolved paths, collision mode, requested and effective workers,
available CPUs, CAD metadata, Python, platform, package versions and the Python
generator sources. The inventory
includes decomposition settings. Changing any of these selects a different job.
In particular, moving or recreating a checkout at a different path selects a new
job, even with identical inputs. Keep the original checkout path and generator
environment to resume; external storage survives cleanup but does not make jobs
portable across paths or code changes.
Automatic worker selection may change with available memory; specify `--workers`
consistently when retrying to avoid creating a different job.
The archive path is not part of the job identity and must be outside the jobs
directory.

On an ordinary error or Ctrl-C, repeat the same build command to reuse completed
work. A completed tessellation is reused after checking its files; a partial
tessellation is restarted, not resumed per mesh. CoACD's validated per-part
markers allow completed parts to resume; the SDF package is rebuilt. Inputs and
generators are checked again before capture and at job completion. A detected
change during a build taints that job and prevents its reuse even if the input is
later restored. Keep inputs unchanged until the command exits. Changes restored
between checks, including after an interruption, cannot be detected.

List local jobs and their recorded identities and statuses:

```bash
uv run python -m twin_lab.build_workspace list
```

`active` means the exclusive job lock is held, `interrupted` means a build
terminated without recording an outcome, and `completed` means bundle capture
completed, not that installation or reference publication succeeded. Status is
a point-in-time observation. **`interrupted` does not mean all workers have
exited**: orphaned CoACD workers may still be writing after the parent dies.
An interrupted job is deliberately not reused automatically.
First verify **all** processes from that build have exited; then acknowledge that
fact and retry the original build:

```bash
uv run python -m twin_lab.build_workspace recover FULL_JOB_ID --confirm-stopped
```

Recovery refuses a held lock but does not independently verify worker termination:
`--confirm-stopped` is the operator's attestation. Do not recover while old
workers remain; doing so can corrupt the workspace. Locks require a filesystem supporting POSIX `flock`
and cooperating processes; do not edit jobs while building. Jobs are not
automatically evicted, and may consume substantial space. Generator identity
does not fingerprint native libraries replaced in place under the same version
or arbitrary environment changes: use a consistent environment. Existing
archive filenames are never overwritten; if a failed attempt left an archive,
choose a new name and inspect the old one separately. The reference is updated
only after successful capture and installation.

Inspect the new model, verify its contacts, publish the archive, and commit its
reference with the reviewed CAD changes. Changing CAD or review inputs without
updating the reference causes a clear startup error, not an expensive rebuild.
Changing slider positions never rebuilds geometry.

The older `slac-stage-cad`, compiler, hull audit, and decomposition tools remain
authoring tools using working caches. Their outputs are not presentation
artifacts until captured. Collision-viewer `--rebuild`, `--package-dir`, and
`--decomposition-workers` no longer trigger implicit generation; use the artifact
commands instead.

### Native interruption/resume acceptance, 2026-12-02

A bounded rehearsal on framework commit `6b267a7` used two disposable OpenCascade
boxes, exported as real STEP and processed by the normal STEP importer,
tessellator, native CoACD and SDF compiler. All job and installation paths were
isolated from the workstation's geometry stores.

- A rehearsal-only wrapper paused the parent **after real compilation and worker
  pool shutdown, before bundle capture**. Killing that owned parent left the job
  `interrupted`; an immediate retry was refused.
- Recovery without `--confirm-stopped` was refused. After confirming the workers
  had exited, explicit recovery and the original build completed successfully.
- All **eight checkpoint files** retained their hashes, nanosecond modification
  times and inodes. The resumed build made **zero tessellation calls** and rebuilt
  the package once, reusing both completed native hulls.
- A separate uninterrupted build in a fresh store produced identical bytes for
  all **seven mesh/SDF/joint-metadata files**. Both archives passed integrity and
  runtime validation; Drake loaded the resumed model with exactly **two proximity
  geometries**.
- Full bundle/archive IDs differed: the fresh build recorded different source
  modification timestamps in its package and decomposition provenance. Geometry
  equality is not a claim of byte-identical complete archives.

The fixture was static, with zero DOFs. This verifies recovery after completed
checkpoints, not interruption inside native tessellation/CoACD, orphan-worker
recovery, disk failure, or large moving assemblies. Test copies were removed
after validation; original caches and published bundles were not changed.

### Live-worker interruption rehearsal, 2026-12-15

A second isolated two-box STEP build used real tessellation and CoACD with one
worker. Rehearsal instrumentation paused the worker after entering the CoACD
call wrapper and before it returned, then killed the build parent. The worker
was still alive and stopped while the job listed as `interrupted`; an immediate
retry was refused. After the owned worker was terminated and confirmed stopped,
explicit recovery and retry succeeded without repeating tessellation. The
installed result validated, and Drake loaded two proximity geometries.

The instrumentation does not prove the exact C-level instruction at the
interruption. This static fixture does not establish safe recovery while an
orphan is still writing, or certify power loss, disk failure, or large moving
assemblies. The operator confirmation remains essential.

## Publish to GitHub Releases

Publishing means uploading an **immutable, reviewed geometry bundle** and sharing
its matching repository reference. It does not upload your entire cache folder,
unfinished decompositions, local recovery store, or arbitrary experimental files.
Unpublished experiments may remain local; label them as such.

### Author checklist

1. Work on a feature branch with the correct reviewed inventory. Confirm that the
   CAD and bundled data are approved for the destination's visibility. A public
   GitHub release makes the archive's STEP and review data public. Do not upload
   restricted data, credentials, or unrelated files.
2. Capture an already validated working package, or explicitly build missing
   geometry. Choose a **new archive filename**, never overwrite an earlier one:

   ```bash
   inventory=cad/DSG-000040389/reviews/43841-stage-stack.inventory.yaml
   archive=exports/artifacts/43841-reviewed-YYYYMMDD.tar.gz
   uv run slac-artifacts capture "$inventory" --archive "$archive"
   ```

   Replace `YYYYMMDD` with a unique revision/date label. Capture avoids meshing
   and decomposition but rejects stale packages. If no validated package exists,
   use `slac-artifacts build "$inventory" --archive "$archive" --workers 2`
   **instead**; that intentionally performs expensive generation. Use
   `--accept-legacy` only under the earlier legacy-cache guidance. Capture/build
   writes a local sidecar and catalog binding; this is not publication.
3. Authenticate the GitHub CLI with write access and choose an approved existing
   release, or create one using GitHub/`gh release create`. Check access with
   `gh auth status`. Keep the release tag and asset name stable; do not use
   `--clobber`. Upload to the existing release:

   ```bash
   uv run slac-artifacts publish "$inventory" \
     --archive "$archive" --repo OWNER/REPOSITORY --tag RELEASE_TAG
   ```

   Replace `OWNER/REPOSITORY` and `RELEASE_TAG` with the destination and existing
   release tag. If capture/build used `--reference PATH`, pass that same argument
   here. Publication checks inputs and the archive checksum, uploads without
   replacing an asset, then updates the reference to its HTTPS URL and registers
   the matching catalog binding. Upload failure leaves the reference unchanged.
   A later registration failure may leave an uploaded asset: inspect the error
   and repository state rather than re-uploading or deleting it blindly.
4. Discover the exact ID, check the actual remote contents, and verify your
   installation offline:

   ```bash
   uv run slac-cache availability
   uv run slac-cache check-remote BUNDLE_ID
   uv run slac-artifacts verify "$inventory"
   ```

   Replace `BUNDLE_ID` with the exact new bundle ID. `check-remote` uses a fresh
   temporary store, not your cached installation. With a custom reference,
   ensure its publication reference is in the reviewed sidecar/catalog before
   checking, and pass `--reference PATH` to `slac-artifacts verify`.
5. Review `git diff` and commit the updated sidecar, corresponding catalog
   binding/revision metadata, STEP via Git LFS, and matching CAD review. Do not
   commit archives or cache directories. If a reference was kept under ignored
   local storage, place the approved publication reference in the normal
   reviewed sidecar before sharing it. Submit the branch through a pull request.
   Tell recipients the framework branch/tag/commit, CAD revision ID, and exact
   bundle ID. An asset URL alone does not supply catalog metadata to their clone.
6. Before calling the review ready, have a recipient or an empty-store check
   fetch it using the shared reference. Keep the release asset and a verified
   independent backup for as long as any supported revision uses it.

### Recipient checklist

Clone/update to the shared branch/tag and install its locked dependencies
([quick start](../README.md#collision-viewer-quick-start-published-geometry)).
For public published bundles, no GitHub login or manual file copying is required:

```bash
uv run slac-cache availability
uv run slac-cache fetch BUNDLE_ID
uv run slac-cad-catalog verify REVISION_ID --bundle BUNDLE_ID --offline
uv run slac-collision --revision REVISION_ID --bundle BUNDLE_ID --offline --port 7000
```

Choose the exact IDs supplied by the author. Ordinary online viewer startup also
fetches a missing published bundle automatically. The explicit preparation path
checks access before a meeting. If the source is `local-only` or `unknown`, ask
the author to publish it; signing into the same GitHub account does not copy
another workstation's local files. Do not regenerate geometry as a workaround.
See [cross-device readiness](storage.md#cross-device-access-and-readiness)
for report labels, live checks, and retained-archive behavior.

### Private assets and other stores

The downloader supports public HTTPS assets and local file URLs. Private release
assets need a separate authenticated download, for example `gh release download`;
use a local reference copy whose `url` points to that downloaded archive. Never
put access tokens in committed references. Private automatic authenticated asset
retrieval is not provided by this workflow.

For other object stores, upload the unchanged archive and set its HTTPS URL using
the build/capture `--url` option. Make the object immutable and accessible to the
intended audience. A changed object fails checksum verification even if its URL
is reused. Respect the storage provider's asset-size and retention limits.

## Branch and Merge Workflow

Do not use mutable branch names as simulation versions. Use tagged, verified
baseline commits and immutable catalog/bundle identities. Keep `main` as the
reviewed integration branch, not the workspace where replacement CAD is tried.

1. Finish this framework feature branch, publish the complete baseline artifact,
  and commit its matching catalog/reference metadata. Submit a PR to `main`.
2. After tests and review, merge that framework PR once. Tag the integrated
  baseline, for example `review/43841-baseline`; retain its release artifacts.
3. Use a detached worktree at that tag for the old-CAD presentation. It needs no
  long-lived `old-cad` development branch.
4. Create `cad/43841-next` and a separate worktree from the same tagged framework
  commit. Ingest and review the new CAD there, with an independent environment.
5. Test both saved simulations offline and side by side. Only after design review
  should a second PR integrate the new catalog revision. Retain the old CAD,
  bundle binding, and presentation tag when merging the new revision.

Example commands after the framework PR has been integrated and the baseline
artifacts published:

```bash
git tag review/43841-baseline main
git worktree add --detach ../Twin-Lab-review-old review/43841-baseline
git worktree add -b cad/43841-next ../Twin-Lab-review-new review/43841-baseline
code -n ../Twin-Lab-review-old
code -n ../Twin-Lab-review-new
```

Run the normal environment setup in each worktree, then fetch/verify its selected
bundle. Worktrees do not copy ignored virtual environments or installed caches.
No branch switch or writable shared cache is needed during a live presentation.
Keep both reviews on a compatible framework baseline when comparing CAD; make
framework changes on a separate feature branch rather than conflating them with
geometry changes. Do not move an existing presentation tag to a newer commit.

## Compare Two Revisions

After both selected bundles are cached, verify each exact revision and bundle
without networking:

```bash
uv run slac-cad-catalog verify OLD_REVISION --bundle OLD_BUNDLE --offline
uv run slac-cad-catalog verify NEW_REVISION --bundle NEW_BUNDLE --offline
uv run slac-collision --revision OLD_REVISION --bundle OLD_BUNDLE --offline --port 7000
uv run slac-collision --revision NEW_REVISION --bundle NEW_BUNDLE --offline --port 7001
```

`slac-cad-catalog compare OLD_REVISION NEW_REVISION` checks **every** registered
bundle for both revisions, including local-only and legacy bindings, not just
the two selected above. It can therefore fail on another device even when the
two intended published bundles are installed. For supervised startup of exact
selections, use [two-side comparison](comparison.md).

For independent software worktrees, prepare a separate environment in each.
Compatible current worktrees can share the configured durable artifact store;
older worktrees may use legacy stores. In the old revision's terminal:

```bash
uv run slac-collision "$inventory" --offline --port 7000
```

In the new revision's terminal:

```bash
uv run slac-collision "$inventory" --offline --port 7001
```

Forward both ports in VS Code when working remotely. Inputs are independent;
corresponding joint poses must currently be set manually. Preload both models
before the meeting and check available memory. Do not switch a running review's
checkout to another branch or share a writable authoring cache between worktrees.

## Ingest Another Assembly

The artifact commands take an inventory path; they are not tied to drawing
43841. Create the new assembly's STEP manifest, stage inventory, reviewed
kinematics, attachment selections, and collision exceptions using the existing
CAD review tools. Validate that review, then use the same `build`, `verify`, and
`publish` commands with its inventory path. Keep a separate sidecar per reviewed
setup. The assembly-specific 43841 refresh script is not a generic importer.

## Recovery

Catalog listing reports a damaged entry as `invalid` while keeping healthy
revisions discoverable. Catalog-based launch verifies both the managed STEP (or
matching LFS pointer) and its selected bundle. Reassigning a reference to another
STEP fails verification. There is no automatic deletion or cleanup operation.

A failed download or build does not update the selected reference or replace an
installed revision. Correct a stale reference by selecting the intended Git
revision, or intentionally build and publish a new bundle after reviewing the
changed inputs.

If local files were deliberately modified despite read-only permissions, keep
the diagnostic and restore the exact bundle into a clean worktree using its
committed reference. Do not patch installed geometry or change checksums to hide
corruption. Other worktrees and published artifacts remain independent.