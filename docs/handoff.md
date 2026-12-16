# Maintainer handoff

Twin Lab reads reviewed STEP-based assemblies and provides kinematic viewers,
collision analysis, and portable simulation artifacts. Published geometry is
the normal way to run a reviewed model; authoring a new artifact is a separate,
potentially expensive operation. Start with the [README quick start](../README.md#collision-viewer-quick-start-published-geometry)
and [documentation index](index.md).

## Operating and maintaining the project

1. Prepare the receiving computer and test its browser, offline viewer, and
   collision report using the [fresh-device checklist](storage.md#fresh-device-checklist).
   Published bundles, local-only experiments, and GitHub access are distinct;
   a GitHub login does not copy local files.
2. Use [comparison](comparison.md) for side-by-side reviews with full collision
   detection. It does not synchronize poses or cameras. Size each machine for
   the chosen models, not just the published rehearsal's memory measurements.
3. Use [CAD review](cad-review.md) and [artifact authoring and publication](artifact-bundles.md)
   for new geometry. Review the correct revision, retain the original inputs,
   and do not replace release assets referenced by supported models.
4. Inspect [storage](storage.md) and [protected cleanup](cache-cleanup.md)
   before reclaiming space. Published installations, retained archives,
   local build jobs, legacy checkout caches, and exports have different
   preservation and recovery rules. A same-disk copy is not a disaster backup.
5. Run the [scoped CI checks](cache-ci.md) for storage, artifacts, comparison,
   and related collision behavior. These do not replace real-model acceptance
   or the broader project test suite. See the [change log](../CHANGELOG.md)
   for evidence and the history of the latest workflows.

## Before transfer of responsibility

- Confirm the receiving team has the repository, release-asset, and any
  necessary archive-service access. Identify maintainers for code, CAD review,
  release publication, backups, and hardware operating procedures.
- Inventory unpublished work and valuable ignored files before removing a
  checkout, worktree, stash, or cache. Git branches and stashes do not by
  themselves transfer ignored files, environments, or recovery archives.
  Agree which items to publish, back up independently, or retain locally.
- Verify the actual receiving device and retain a dated result. The
  [previous rehearsal](storage.md#rehearsal-evidence-2026-12-02) used an
  isolated environment on the same host, not a second physical computer.
- Treat the [native build recovery rehearsal](artifact-bundles.md#native-interruptionresume-acceptance-2026-12-02)
  as evidence for recovery after completed checkpoints. A later
  [live-worker rehearsal](artifact-bundles.md#live-worker-interruption-rehearsal-2026-12-15)
  also tested recovery after terminating an orphan, but not recovery while
  workers are writing or after power or disk failure. Never confirm an
  interrupted job stopped until all of its old workers have actually exited.
- Review the existing open requests [#13](https://github.com/slaclab/Twin-Lab/issues/13)
  and [#14](https://github.com/slaclab/Twin-Lab/issues/14) with the team.
  The compiler remains part of artifact generation and the SDF-sharing workflow;
  do not remove it solely based on the historical issue without reviewing those
  dependencies and intended support.
- Assign a 43841 CAD/model owner to [issue #37](https://github.com/slaclab/Twin-Lab/issues/37).
  Two inventory comments flag potentially moving ignored pairs, but their exact
  occurrence IDs were not found in the corresponding published SDF collision
  names. Their physical mapping and clearance are not yet established. The
  detector adapter identity and attachment also need review:
  [issue #38](https://github.com/slaclab/Twin-Lab/issues/38).

## 43841 bundle trace, 2026-12-15

The following observations were made from the manifests and SDFs saved inside
the complete published baseline (`4a977e1d...`) and November (`e7fc3f22...`)
bundles. They do not establish physical clearance or replace a CAD review.

- In [#37](https://github.com/slaclab/Twin-Lab/issues/37), baseline `P060`
  and November `P064` name `SL170101-00161`; baseline `P1093` and November
  `P1098` name `REF__mo26110087__EpixFlexCircuit`. Their saved occurrence paths
  are outside the focused 43841 subassembly, but the model deliberately
  includes some outside geometry. None of these four refs was recovered from
  the corresponding SDF's collision names by the viewer's `part_of` function.
  The flagged ignore entries therefore do not match those serialized collision
  names. The same refs were absent from the `o` object names in all visual
  OBJs referenced by those SDFs. Equivalent geometry under other names or
  omission of needed parts remains unverified. A clear report is not evidence
  of clearance for them.
- In [#38](https://github.com/slaclab/Twin-Lab/issues/38), all three adapter
  candidates have collision geometry in both SDFs. `DSG-000112061` is on
  detector link 01, `DSG-000112058` on link 02, and `DSG-000112059` on link
  03; those links form a chain of three prismatic joints. The issue contains
  revision-specific refs and geometry counts. The intended adapter identity
  and correctness of those attachments still require a CAD owner's review.

Collision output is a review aid, not a hardware interlock. Follow approved
hardware operating procedures and independently verify physical clearance.
