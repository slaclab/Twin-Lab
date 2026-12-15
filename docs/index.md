# Documentation

- [Change log](../CHANGELOG.md): chronological workflow updates and PR references.
- [Maintainer handoff](handoff.md): starting points, preservation boundaries,
  verification limits, and open decisions for the receiving team.
- [Two-side comparison](comparison.md): compare exact CAD/bundles or selected
  software worktrees with offline preflight and independent viewers.
- [Cache regression automation](cache-ci.md): scoped CI coverage, isolated fixture
  storage, supported-runtime matrix, and local validation.
- [Durable storage](storage.md): preserve installed bundles outside checkouts,
  migrate without deleting originals, and restore from local recovery archives.
  Includes a [fresh-device checklist and rehearsal evidence](storage.md#fresh-device-checklist).
- [Intentional cache cleanup](cache-cleanup.md): pin, inspect, quarantine/undo,
  and remove only a recoverable durable installation.
- [Published geometry and local storage](artifact-bundles.md): run verified
  simulation bundles and inspect cache usage without changing stored data.
- [95835 spectroscopy beamline guide](95835-spectroscopy.md): choose an
  analyzer reflection, preview a starting pose, and check energy-band coverage.
- [43841 spectroscopy beamline guide](43841-spectroscopy.md): plan a flat
  graphite analyzer pose for the three polycapillary paths.
- [CAD review workflow](cad-review.md): import STEP, inspect occurrence
  references, and maintain the reviewed stage inventory.
- [Team workflow guide](confluence-twin-lab-guide.md): detailed setup, review,
  replay, and collision-analysis instructions.
- [Rocky Linux 9 setup](rocky-9.md): platform-specific prerequisites and limits.
- [SDF sharing](sdf-sharing.md): build the portable package and load it in Drake
  or MATLAB Robotics System Toolbox.

The repository [README](../README.md) contains the short run/view/export path.
