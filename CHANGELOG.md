# Change log

User-facing workflow changes are recorded here for maintainers and coding agents.
Entries do not replace the commit history or PR validation records.

## Unreleased - 43841 handoff trace

- Trace the flagged 43841 refs and three detector adapter candidates through
  the published bundles' saved manifests and collision models. Record
  revision-specific evidence in issues #37 and #38 and summarize it in the
  [handoff guide](docs/handoff.md#43841-bundle-trace-2026-12-15).
- The stale ignore entries do not match collision names recovered by the viewer;
  physical geometry coverage and adapter attachment still require CAD review.
  No geometry, filters, or published artifacts changed.

## Unreleased - handoff validation

- Correct model counts and exact-bundle commands, and clarify comparison,
  collision-filter and artifact-store limitations.
- Track the unresolved 43841 collision occurrence mapping in issue #37 and
  detector adapter identity/attachment in issue #38; no pinned inventories,
  collision filters, or geometry changed.
- Exercise the installed SDF compiler CLI with an isolated prepared scene and
  check the exported Drake/MATLAB models and ZIP in the Python CI matrix.
  MATLAB import and the full-size inventory CLI path remain separate checks.
- After the Pillow update, GitHub's dependency graph reports 13.0.0 and all 43
  previously open Pillow alerts were marked fixed on 2026-12-15.

## Unreleased - maintainer handoff

- Add a maintainer handoff entry point covering receiving-device checks,
  preservation boundaries, open decisions and the limits of existing evidence.
- Correct stale storage, collision-build, SDF sharing and Rocky setup guidance;
  distinguish published-bundle startup from explicit geometry generation.
- Rehearse a parent interruption with a live CoACD worker in isolated storage:
  the job reported interrupted and refused retry while the worker was alive.
  After terminating that worker, explicit recovery and resume succeeded without
  retessellation. Record the test's native-boundary and hardware-failure limits.

## Unreleased - native build-resume rehearsal

- Exercise real STEP generation/import, tessellation, native CoACD and SDF
  compilation on a tiny disposable two-box fixture in isolated stores.
- Kill the owned build parent after completed checkpoints and worker shutdown,
  before capture. Verify interrupted-job retry refusal, required explicit
  recovery, and successful resume without repeating tessellation or hull work.
- Eight checkpoint files retained hashes, nanosecond timestamps and inodes.
  Seven geometry/SDF/joint-metadata files matched an uninterrupted control build;
  both runtimes validated and Drake loaded two proximity geometries.
- Record timestamp-provenance differences between full bundles and the limits
  of this static, post-checkpoint rehearsal in the [build guide](docs/artifact-bundles.md#native-interruptionresume-acceptance-2026-12-02).
  No application code, original caches or published geometry changed.

## Unreleased - fresh-device rehearsal

- Add a receiving-device checklist covering discovery, exact published bundle
  downloads, dependency versus geometry offline flags, browser/collision smoke
  checks, and independent remote verification. Link it from the README and docs.
- Exercise merged commit `df38f45` from a separate public-HTTPS clone with an
  isolated home, empty stores and a newly installed locked Python environment.
  Missing and local-only selections failed explicitly without fallback.
- Download and independently verify the complete baseline/November releases:
  15,258 / 15,135 payloads, with no installed payload shared with the original
  workstation installation. Raw STEP files remained LFS pointers.
- Run both revisions together using offline geometry resolution and guarded
  Python networking, retaining full collision detection and CAD-mesh refinement.
  Browser motion, reports, framing, reset and supervised shutdown passed.
  Observed RSS was about 4.5 GiB each, with 4.2 GiB system memory available.
- This is a same-host isolated rehearsal, not physical second-device or
  disconnected-network certification. See the [evidence and limitations](docs/storage.md#rehearsal-evidence-2026-12-02).
  No application code, published artifacts or original caches changed.

## Unreleased - full-collision comparison memory

- Replace the viewer's full collision-context clone with independent lightweight
  joint state for rendering. The worker exclusively owns the full clearance,
  optional CAD refinement and beam-query context; obsolete pose results remain
  suppressed. Collision geometry, reviewed filters and accuracy are unchanged.
- Release Drake's unused augmented-model context-allocation cache by reapplying
  its unchanged configuration. Do not remove roles, simplify hulls, regenerate
  bundles, or delete expensive caches.
- Add opt-in `TWIN_LAB_MEMORY_PROFILE=1` phase measurements and comparison memory
  admission/monitoring with a default 2,048 MiB reserve, cgroup v2 limits,
  second-viewer sizing estimate, explicit failure and owned-viewer cleanup.
- Add focused collision/context, kinematic-transform and memory-pressure tests
  to the supported-Python CI gate. See the [comparison guide](docs/comparison.md)
  for safety boundaries and reproducible profiling.
- Live published-model acceptance: both complete 43841 revisions ran together
  with full collision checking and CAD refinement on the 15.5 GiB host.
  Observed viewer RSS fell from about 7.6 to 4.4 GiB each; loading peaks were
  about 4.9 GiB each. Browser motion/reset/framing and supervised stop passed.
- Local validation: 254 directly affected regression tests passed, Ruff passed,
  and editor diagnostics reported no errors in the changed Python modules.

## Unreleased - persistent comparison identities

- Add persistent left/right identity cards and distinct browser tab titles to
  current comparison viewers. Show CAD revision, installed bundle and software
  commit, including tracked-dirty state; full IDs remain selectable.
- Keep each viewer's HTML in its own temporary resource root, restoring the
  prior resource environment and cleaning up on normal exit. Handle CLI SIGTERM
  gracefully so supervised stops also release page resources.
- Preserve historical viewer compatibility with explicit preflight warnings
  when browser labels are unavailable. Standalone launches do not display
  comparison cards; collision detection behavior is unchanged.
- Add identity transport, canonical selection, escaping and resource-isolation
  regression checks; include Meshcat UI checks in the supported-Python CI gate.
  Local validation: 236 focused tests, Ruff and editor diagnostics passed.
- Both complete published 43841 revisions ran together with full collision
  detection. Browser checks confirmed distinct identities/titles, full IDs,
  panel independence, refresh isolation and unchanged motion/collision feedback.
  Supervised stop exited successfully and released both ports.
  See the [comparison guide](docs/comparison.md#identify-each-window).

## Unreleased - restore reviewed stage-catalog regression checks

- Removed the historical 43841 expected-failure exemption and split its broad
  assertions into focused CAD identity, static geometry, optical styling,
  catalog mechanics, attachment/connection, motion-chain, and reviewed-limit tests.
- Replace obsolete traversal IDs and old stage counts with current reviewed
  CAD names, payload relationships and ordered catalog mechanisms. Preserve
  mechanical limits, component roles and imported-home checks.
- Add the stage-catalog suite to the existing supported-Python CI gate.
- No production code, CAD/review data, artifact identities or caches changed.
- Validation: 32 stage-catalog tests and 208 combined artifact/storage/collision/
  compiler/catalog/comparison tests passed with no expected failures; Ruff passed.

## Unreleased - two-side revision comparison

- Added `slac-compare` / `python -m twin_lab.comparison` for exact CAD/bundle
  selections in one software version or explicitly selected software worktrees.
- Both sides are verified offline before startup; independent ports and logs,
  sequential readiness checks, and owned-process cleanup avoid replacing servers.
- See the [comparison guide](docs/comparison.md) for environment preparation,
  legacy storage limits, and manual side-by-side review.

## Unreleased - protected selective cache cleanup

- Added explicit `slac-cache plan`, `pin`/`unpin`, `quarantine`/`undo`, and
  confirmed `purge` for durable installed bundles only.
- Pins and compatible viewer-lifetime shared filesystem locks prevent cleanup;
  exclusive lifecycle locks serialize moves and removal.
- Quarantine preserves bytes/permissions and reports its storage separately.
  Purge requires a fresh complete verification of a retained local recovery
  archive and leaves that archive/reference intact.
- No automatic eviction, archive/mutable-cache deletion, or workstation-cache
  deletion during validation. See [commands and safety boundaries](docs/cache-cleanup.md).
- Validation: 78 focused tests and Ruff passed; cross-process lock and failed-move
  cases passed. The real baseline was inspected with read-only `plan` only.

## Unreleased - resumable artifact builds

- Keep isolated build jobs keyed by reviewed inputs, settings, and generator identity;
  reuse completed tessellation and validated CoACD part checkpoints on retry.
- Store new local-only jobs under the configured external storage root; preserve
  older checkout-local jobs without migrating or deleting them.
- Refuse concurrent builds of the same job and require explicit recovery after an
  unclean interruption; list local job status with `python -m twin_lab.build_workspace`.
- Keep immutable installations separate; jobs are retained without automatic eviction.

## Unreleased - cache regression automation

- Added a scoped GitHub Actions preservation/integrity regression gate for PRs
  and feature/main pushes across the existing Python 3.12-3.14 support range.
- Use locked dependencies, SHA-pinned actions, read-only permissions, skipped
  LFS downloads, and isolated runner storage; no real geometry generation or uploads.
- Include lifecycle/comparison tests when those feature files exist.
- See [coverage, limits, and local checks](docs/cache-ci.md). Hosted results must
  be checked before treating the matrix as validated.
- Local validation: 69 tests, selected Ruff checks, and actionlint 1.7.12 passed.

## Unreleased - durable artifact storage

- Added configurable per-user storage outside the checkout, shared by compatible
  worktrees. Working caches and assembly-specific builders keep their existing paths.
- Retain verified, checksum-identified recovery archives on new durable downloads.
- Added explicit `slac-cache migrate BUNDLE_ID` copy-and-verify preservation and
  local-only `slac-cache restore BUNDLE_ID`.
- Preserve legacy installations and announce their use; no automatic migration,
  deletion, corruption repair, or offline restoration.
- Inventory defaults now include durable storage and saved recovery references.
- Added cross-device source labels to inventory/catalog output and
  `slac-cache availability`, including discovery on a device with no local store.
- Added exact published-bundle `slac-cache fetch` preparation and fresh-store
  `slac-cache check-remote` archive/payload verification, independent of local
  caches. These do not synchronize or automatically publish local experiments.
- Documented author/recipient publication checklists, point-in-time readiness,
  public/private access limits, and local-only recovery data.
- Cross-device regression validation: 69 focused tests, including empty-device
  discovery, remote download/retention, local-only refusal, and failed remote checks.
- Live fresh-store HTTPS checks passed for the published complete 43841 baseline
  (15,258 payload files) and November revision (15,135 payload files), including
  pinned archive checksums. Temporary copies were cleaned up; existing caches
  were not changed.
- Validation: 56 focused tests passed. A user-approved migration of the published
  43841 baseline verified 15,258 payload files in both independent installations,
  reproduced the published archive SHA-256, and validated the saved 31-DOF runtime.
  The development workstation's original cache remains intact; other bundles
  and other users' stores were not migrated.
- See [storage design, migration, and recovery](docs/storage.md) for exact policies
  and follow-ups.

## Unreleased - Pillow dependency update

- Update the locked transitive Pillow dependency from 12.3.0 to 13.0.0.
  At review time, all 43 open Pillow alerts listed 13.0.0 as their first
  patched version; GitHub's alert status must be checked again after merging.
- Validate the scoped regression suite and SDF compiler, plus Pillow and
  Matplotlib PNG handling. This does not constitute a full security audit.

## 2026-12-02 - read-only cache inventory

Merged through [PR #24](https://github.com/slaclab/Twin-Lab/pull/24).

- Added `slac-cache list` and `usage`, JSON output, and explicit alternate roots.
- Report per-entry and total logical/allocated bytes, file counts, links, artifact
  identities, and missing/invalid metadata without changing geometry.
- Do not follow symlinks; deduplicate hard links in allocation totals.
- Validated with 45 focused tests and exact allocated-byte comparisons against `du`.
- See [inventory commands and limitations](docs/artifact-bundles.md#inspect-local-storage-without-changing-it).
