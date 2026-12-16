# Automated cache and artifact regression checks

The `Cache and artifact regressions` GitHub Actions workflow runs on pull
requests, pushes to `main`/`feat/**`, and manual dispatch. It tests each currently
declared Python runtime (3.12, 3.13, 3.14) on Ubuntu, using the committed lockfile.
Action revisions are pinned to verified commit hashes, permissions are read-only,
checkout credentials are not persisted, and a newer push cancels the older run.

The selected tests cover archive integrity, corruption isolation, source
preservation, independent migration, recovery, catalog bindings, cross-device
discovery/download failures, and inventory accounting. Lifecycle/comparison tests
and module lint are included when those feature files exist in the checked-out
revision; the workflow explicitly reports features not yet present.
The stage-catalog suite also runs normally, including the reviewed 43841 CAD,
attachment, styling, motion-chain and mechanical-limit checks; these no longer
carry the historical whole-test expected-failure exemption.
The collision/scene/memory suites also cover render/query context isolation,
reviewed filters, allocation-cache semantics, and memory-pressure admission
and owned-process cleanup. Real published two-window RAM measurements are
manual acceptance evidence, not inferred from these small fixtures.
Meshcat UI checks cover per-viewer comparison identity, isolated page resources,
escaped metadata and cleanup. Comparison tests also cover identity transport
and explicit warnings for historical viewers without browser labels.
SDF compiler checks include the installed command's prepared-scene export and
its Drake/MATLAB files and ZIP. They do not certify MATLAB import itself.

CI skips Git LFS materialization and uses disposable fixture geometry. It does
not download published geometry, rebuild real CAD, delete a workstation's caches,
upload data, or certify visual collision accuracy. Each runner's durable store
is isolated under its temporary directory. `setup-uv` caches dependency downloads,
not expensive geometry or recovery archives.

For the same focused check locally, use your installed environment:

```bash
uv run --extra dev --extra cad --extra drake --extra collision python -m pytest -q \
  tests/test_artifacts.py tests/test_storage.py tests/test_cad_catalog.py \
  tests/test_cache_inventory.py tests/test_stage_catalog.py \
  tests/test_collision.py tests/test_scene.py tests/test_memory.py tests/test_meshcat_ui.py \
  tests/test_cache_lifecycle.py tests/test_comparison.py tests/test_sdf_compiler.py
```

Run
`slac-cache check-remote BUNDLE_ID` separately when approving a publication; mocked
network failures in CI do not certify the live release service.

This is intentionally a scoped regression gate, not the full CAD/beamline suite.
It does not alter 95835-specific code or define repository branch-protection
settings. Maintainers can require its matrix checks after observing successful
hosted runs. See PR checks for actual runner results; local Python 3.13 validation
alone does not prove the other matrix runtimes.

Local validation: 69 targeted tests passed on Python 3.13, the workflow's initial
Ruff selectors passed, and `actionlint` 1.7.12 validated workflow syntax/contexts.
Hosted matrix outcomes are recorded in the PR checks, not inferred from this run.
