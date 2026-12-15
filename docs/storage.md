# Durable geometry storage

## Scope

The durable store protects **installed, validated artifact bundles** from checkout
cleanup and lets compatible worktrees reuse the same geometry bytes. It does not
move existing working tessellations, unfinished builds, or arbitrary exports.
New explicit artifact builds use persistent local jobs under the storage root;
they require their own intentional preservation and are not published or
included in bundle recovery archives. See [build jobs and recovery](artifact-bundles.md#revise-cad-intentionally).

Use [the change log](../CHANGELOG.md) for the chronology and
[artifact bundles](artifact-bundles.md) for authoring and publication.

## Location and contents

On Linux/WSL, the default is `${XDG_DATA_HOME}/twin-lab` when `XDG_DATA_HOME` is
set, otherwise `~/.local/share/twin-lab`. Override it for another local disk:

```bash
export TWIN_LAB_STORAGE_ROOT=/absolute/path/on/persistent-disk/twin-lab
```

Paths must be absolute and separate from the repository: neither inside the
checkout nor a parent containing it. Merely importing the code or running the
inventory does not create storage directories.

```text
twin-lab/
  artifacts/<bundle-id>/       verified, read-only installed files
  archives/<archive-sha>.tar.gz verified, read-only recovery archives
  references/<bundle-id>.json  local references pointing to retained archives
  build-jobs/<job-id>/          local resumable artifact-build workspace
```

Bundle IDs identify contents, not branches. Archive SHA-256 identifies the exact
compressed archive. Recovery references stay local; they do not replace committed
publication references or CAD catalog bindings. Two compatible code worktrees
using this root can load the same installed bundle. Historical worktrees running
older code continue using their original stores; this does not retrofit them.

The configured location must be on storage you intend to keep. A second copy on
the **same filesystem is not a disaster backup**. Keep published archives and/or
an independently stored, verified backup available to survive disk or WSL
filesystem loss. Read-only permissions discourage edits, not every external
deletion command.

The archive store must support hard links for atomic, non-clobbering publication
(normal Linux filesystems do). These links are only between staged archive files
inside the store, never to the original geometry.

## Cross-device access and readiness

**Per-user means the operating-system user on this device, not the GitHub
account.** Signing into GitHub on another computer does not synchronize this
store. Published bundles and their repository references provide cross-device
access; experiments, working caches, and local recovery archives remain local.

After cloning the branch/tag containing the intended review and installing its
dependencies, discover sources without downloading anything:

```bash
uv run slac-cache availability
uv run slac-cache availability --json
uv run slac-cad-catalog list
```

Availability works even when this device has no storage directories. It lists
repository bundle references, locally saved references, and installed bundle IDs.
It does not scan every geometry file. Source labels mean:

| Label | Meaning |
| --- | --- |
| `remote-reference-unchecked` | A repository reference supplies a non-loopback HTTPS source; reachability and permissions have not been tested. |
| `local-only` | Only a local source/recovery reference is known; it is not automatically accessible on another device. |
| `unknown` | No recognized shared source is known; ask the author rather than assume it can be downloaded. |

`local_status` and paths separately describe installed copies; `present-unverified`
does not certify their integrity. Listed retained archives are also unverified.
Catalog bindings and inventory entries expose source labels too. The catalog's
older `cached` revision status still means **registered bundles**, not installed
data or remote readiness. A local recovery reference never replaces a repository
publication reference in the cross-device report.

For a bundle with a remote repository reference, prepare this device:

```bash
uv run slac-cache fetch BUNDLE_ID
uv run slac-cad-catalog verify REVISION_ID --bundle BUNDLE_ID --offline
uv run slac-collision --revision REVISION_ID --bundle BUNDLE_ID --offline --port 7000
```

Use exact bundle IDs from the report, and the matching catalog revision. Fetch
downloads, checks the archive checksum and every payload file, and retains a
durable installation/archive on a fresh device. Existing verified installations
or retained archives may be reused. A legacy copy is announced, not migrated;
use `slac-cache migrate` if one is found. No tessellation or CoACD runs. Local-only
or unknown selections stop with instructions to obtain a publication reference;
there is no substitute-bundle fallback or automatic upload.

To test the **remote source itself**, including before sharing a review:

```bash
uv run slac-cache check-remote BUNDLE_ID
uv run slac-cache check-remote BUNDLE_ID --json
```

This makes a fresh HTTPS download into a disposable temporary store, verifies
the exact archive and every payload file, and removes only that temporary copy.
Existing installations and recovery archives cannot hide missing remote data.
It requires network access and temporary space for the archive plus its expanded
contents. Errors such as missing assets, denied access, and checksum mismatches
are explicit. Success is timestamped and valid **only for that run**; it is not a
future availability guarantee or an offline installation.

Published-model viewer startup still downloads automatically on a fresh device.
Before travel or a meeting, fetch and run the intended viewer's offline preflight
on **that device**. A remote check on another workstation does not certify this
device's connectivity or access permissions.

See the [step-by-step publication workflow](artifact-bundles.md#publish-to-github-releases)
before sharing a local experiment. The current downloader supports public HTTPS
assets, not automatic authenticated private-release downloads. GitHub login alone
does not change that limitation. Do not delete release assets while any supported
revision depends on them, and retain an independent backup.

## Fresh-device checklist

Use this before relying on another laptop or a newly created WSL environment.
GitHub login alone does not prepare a device. Follow the
[repository prerequisites](../README.md#setup), then start with a clean clone:

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/slaclab/Twin-Lab.git
cd Twin-Lab
uv sync --locked --all-extras
uv run slac-cache availability
uv run slac-cad-catalog list --json
```

An empty device should report `local_status: missing` and no installed paths or
retained archives. Catalog `status: cached` means a bundle is **registered**,
not that this device has downloaded it. `remote-reference-unchecked` means
there is a published reference, not that today's download has been tested.
For `local-only` or `unknown` data, obtain a published reference from its author;
do not copy a workstation's cache paths or substitute another bundle.

Choose the exact matching revision and bundle. For the complete published
43841 baseline used in the rehearsal:

```bash
revision=dsg-000043841-948f9e9f88204dd7a830cc5660375761bfe9807de72a8d18f8ac879abc2e86c8
bundle=4a977e1d80898540f6801b04c2fb7f3479a528b541a5ce2eea359b1e87d22989

uv run slac-cache fetch "$bundle"
uv run --offline slac-cad-catalog verify "$revision" --bundle "$bundle" --offline
uv run --offline slac-collision --revision "$revision" --bundle "$bundle" \
  --offline --port 7000
```

The first `--offline` is for **uv's dependency handling**; the viewer/catalog's
own `--offline` prevents fetching geometry. Dependencies and geometry must both
be prepared before going offline. No STEP materialization, tessellation or hull
generation is needed for these published reviews.

In the browser, wait for the assembly, move a slider, confirm a completed
collision report, try **Isometric view** and **Reset to home**, then stop the
viewer. Preflight alone does not prove that native libraries, available RAM,
port forwarding and browser rendering all work on the receiving device.

To independently check the live release rather than reuse installed data:

```bash
uv run slac-cache check-remote "$bundle" --json
```

Keep its timestamped result when sharing a readiness report. It neither installs
an offline copy nor permanently upgrades the availability report's source label.
For a two-revision review, fetch the other exact bundle too and follow the
[comparison guide](comparison.md); both sides keep full collision detection.

### Rehearsal evidence, 2026-12-02

The receiving-device workflow was exercised from merged framework commit
`df38f451d3713454a5a0bd1f271b89230dff5f0e` in a separate public-HTTPS clone,
with an isolated home/data directory, empty dependency and geometry stores, and
a newly downloaded CPython 3.13.15 environment installed from the lockfile.
Both catalog STEP files remained Git LFS pointers.

- Discovery worked before any store existed and did not create one.
- Offline comparison refused both missing bundles before starting viewers.
  Fetching a workstation-only bundle failed with publication instructions.
- The complete baseline and November bundles downloaded from their committed
  public release URLs. Separate fresh remote checks verified their archive
  hashes and all **15,258 / 15,135 payload files**.
- Every installed payload had an independent inode from the workstation's
  original installation. Recovery archives and references were retained in
  the isolated store. Fetching created no checkout-local cache or export.
- Both complete revisions then ran concurrently with full collision detection,
  beam paths and optional CAD-mesh refinement. Independent detector motion,
  completed clearance/CAD reports, isometric framing and reset passed in the
  browser. Observed RSS was about **4.5 GiB per viewer**, with **4.2 GiB** of
  system memory available at the measurement.
- Dependency networking was disabled with `UV_OFFLINE=1`; geometry resolution
  was offline. A rehearsal-only Python audit hook rejected external HTTP/TCP
  requests and simulated an unavailable UDP route while allowing loopback.
  This does not intercept native-library networking or isolate the browser.
- Stopping the November viewer stopped both children; the supervisor exited
  successfully, both ports were released and both bundle leases were inactive.
  Viewer startup created only a small Drake UI resource cache in the checkout,
  not generated geometry or exports.
- The disposable clone, downloaded test copies and audit hook were removed after
  validation; results and logs were retained. Original workstation caches were
  not modified.

This is a **same-host isolated rehearsal**, not certification of another physical
computer, operating system, private-release access, or a physically disconnected
network. The host still supplies its kernel, native system libraries and browser.
Repeat the checklist on the actual receiving device before travel or a meeting.

## Preserve an existing installed bundle

Inspect before migrating:

```bash
uv run slac-cache list
uv run slac-cache usage
```

These commands now include durable storage, checkout-local caches, and exports.
Missing roots are reported without being created. See
[storage accounting](artifact-bundles.md#inspect-local-storage-without-changing-it)
for JSON output and allocation caveats.

Choose an exact 64-character bundle ID:

```bash
uv run slac-cache migrate BUNDLE_ID
```

The default source is this checkout's `.cache/twin_lab/artifacts`. To preserve a
bundle installed in another worktree:

```bash
uv run slac-cache migrate BUNDLE_ID \
  --source ../Twin-Lab-review-new/.cache/twin_lab/artifacts
```

Migration:

1. Verifies the source manifest identity and every source file.
2. Recreates a reproducible archive without editing the source.
3. Validates the archive contents and atomically installs an independent copy.
4. Retains the checksum-identified recovery archive without clobbering an existing one.
5. Verifies source and destination and records a local recovery reference.

The original directory, bytes, permissions, and modification times are preserved.
The destination is **not hard-linked to the original geometry**. Network access,
STEP ingestion, tessellation, and CoACD are not involved.

Allow space for the additional installation, compressed archive, and temporary
staging. Migration does not reclaim space: both copies remain. Repeating migration
verifies/reuses existing destinations; it may recompress the source. Corruption,
permission errors, and storage failures stop explicitly instead of replacing
existing data. Completed immutable artifacts may remain after a later step fails;
the source remains untouched.

## Loading and compatibility

New published-model downloads install into the durable store and retain their
verified compressed archive. If the installation is missing during online
startup, an already retained archive can be reused rather than downloaded again.

When only a legacy checkout-local installation exists, startup verifies and uses
it with an explicit migration message. It does **not** automatically move or copy
it, including when invoked through `slac-artifacts fetch`. Run `slac-cache migrate`
to preserve that installation durably.

An existing corrupt durable installation fails closed; startup does not silently
fall back to another copy or repair it. Explicit `store=` API arguments retain
their original exact-store behavior and do not acquire a legacy fallback.

`--offline` startup and `slac-artifacts verify` remain preflight/load operations:
they require an installed copy and never implicitly restore an archive.

## Restore an absent installation

After a successful durable download or migration, the saved local reference and
archive permit restoration without the original checkout or publication URL:

```bash
uv run slac-cache restore BUNDLE_ID
```

Restoration reads the saved reference, verifies the retained archive checksum,
validates extracted contents, and atomically installs the missing directory.
It uses only the local archive, never networking or geometry generation.
Missing/corrupt archives and mismatched references fail explicitly. An existing
corrupt installation is not overwritten: preserve and review it separately.
For intentional selection, pinning, quarantine/undo, and protected removal of a
recoverable installation, see [cache cleanup](cache-cleanup.md).

Back up both `archives/` and `references/` to retain this restoration path.
The read-only inventory's `present-unverified` status is not proof of integrity,
backup availability, or safe deletion.

## Validation and limits

Focused tests cover unchanged legacy startup, independent migration copies,
source preservation, reproducible archive identity, retained-archive restoration,
corruption and write-failure isolation, concurrent writers, explicit configuration,
and inventory/CLI integration. Existing artifact and catalog tests also run.

The targeted run, including cross-device discovery, fresh remote checks,
publication source labels, and explicit failures, passed 69 tests:

```bash
.venv/bin/python -m pytest -q tests/test_storage.py tests/test_artifacts.py \
  tests/test_cad_catalog.py tests/test_cache_inventory.py
```

A user-approved development-workstation migration verified all 15,258 payload
files in the published 43841 baseline, independent source/destination inodes,
the original published archive SHA-256, and the saved 31-DOF runtime. The durable
copy plus its archive occupies about 877 MiB; the original cache remains intact.
This is a local demonstration, not an automatic migration on other machines.

Fresh HTTPS readiness checks also passed for the published complete 43841
baseline (15,258 payload files) and November revision (15,135 payload files) on
2026-12-02. Each check used a separate empty temporary store, validated the
pinned archive SHA-256 and all files, and cleaned up the temporary installation.
These results do not certify unpublished bundles or future network availability.

The [comparison launcher](comparison.md) and [persistent build jobs](artifact-bundles.md#revise-cad-intentionally)
are available separately. [Cache cleanup](cache-cleanup.md) protects cooperating
viewers and supports intentional installation cleanup; it does not clean mutable
caches, build jobs, or recovery archives. External backups still require an
independent verification process.
