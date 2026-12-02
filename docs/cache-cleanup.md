# Intentional durable-cache cleanup

This workflow manages **only installed bundles in the configured durable store**.
It never automatically evicts data, deletes a working tessellation/decomposition,
removes a recovery archive, or changes an older worktree's legacy caches.
Use [storage reporting](artifact-bundles.md#inspect-local-storage-without-changing-it)
to see where space is used first.

## Inspect and protect

```bash
uv run slac-cache list
uv run slac-cache usage
uv run slac-cache plan BUNDLE_ID
uv run slac-cache pin BUNDLE_ID --reason "Keep for the next demonstration"
```

Use an exact 64-character bundle ID. `plan` is a read-only snapshot of its
installation/quarantine, observed bytes, pin, cooperating-reader activity, and
retained archive location. It creates no missing directories and does not verify
archive contents. It is not a deletion authorization.

Pins protect against quarantine and permanent removal. Remove a pin only
intentionally:

```bash
uv run slac-cache unpin BUNDLE_ID
```

The updated collision viewer holds a shared OS lock while using a durable
installation, including initialization and the viewer loop. Cleanup takes an
exclusive lock and refuses an active bundle. Locks release automatically on
normal exit, errors, Ctrl-C, or process termination; there is no stale PID guess
or timeout-based eviction. Multiple compatible viewers may read the same bundle.
Pinning is allowed while those readers are active.

This protection uses advisory filesystem locks on **Linux/WSL**. It does not
detect arbitrary external readers, older software, or manual filesystem deletion.
Stop those readers yourself before cleanup. Do not delete the store's `locks/`
directory or move its lock files while clients are running; supported lifecycle
commands retain them.

## Quarantine first; undo without regenerating

```bash
uv run slac-cache quarantine BUNDLE_ID --confirm BUNDLE_ID
uv run slac-cache plan BUNDLE_ID
uv run slac-cache undo BUNDLE_ID
```

Repeat the exact selected ID after `--confirm`; a mismatch fails. Quarantine
renames the verified-manifest installation to `quarantine/<bundle-id>/`, preserving
payload bytes and permissions. It does **not free their storage**. Inventory
reports quarantined bundles separately. Normal artifact lookup no longer selects
that directory, so explicitly undo before an offline session.
Persistent `build-jobs/` directories, when present, are also reported individually
as build workspaces, but are not eligible for these installation cleanup commands.

Undo moves it back and refuses to overwrite another installation. Online
fetch/restore may have recreated that installation in the meantime; inspect both
copies rather than expecting undo to replace one. Quarantine does not certify
payload integrity and cannot repair corrupt data. Invalid manifest identities,
symlinked targets, and existing destinations fail explicitly.

## Permanently remove only a recoverable quarantined copy

```bash
uv run slac-cache purge BUNDLE_ID --confirm BUNDLE_ID
uv run slac-cache restore BUNDLE_ID
```

`purge` requires:

1. The exact confirmation and an existing quarantined bundle.
2. No pin or cooperating active-reader/lifecycle lock.
3. A matching saved local recovery reference and retained archive.
4. A fresh, successful local-archive installation into disposable staging:
   archive checksum, bundle identity, inputs, and every payload file must verify.

Only then is **that exact quarantine directory** removed. The verified archive
and recovery reference stay intact. No networking, rebuilding, or unrelated
cleanup occurs. A remote URL alone is not enough to authorize removal: the
remote service may be unavailable tomorrow. If no archive exists, first preserve
the bundle with [explicit migration](storage.md#preserve-an-existing-installed-bundle).

Restoration unpacks the retained archive instead of performing hours of geometry
generation. It is explicit and still requires enough installation space. Purge
verification also needs temporary space for a compressed copy and expanded files.
Disk/permission errors stop clearly; a partially removed quarantine after an
external filesystem failure can be recovered from the already verified archive.
The remaining same-disk archive is not protection against disk loss: keep an
independent backup or publication too.

All lifecycle commands accept `--json`. Reported allocated bytes are observations,
not guaranteed reclaimable bytes on hard-linked or copy-on-write filesystems.
There is no archive purge, bulk wildcard selection, automatic LRU eviction, or
mutable-build cleanup in this feature.

## Validation

Focused small fixtures prove pin/confirmation/reader refusal, viewer-lifetime
locks, byte-and-mode-preserving quarantine/undo, destination refusal, read-only
planning, symlink/ID guards, and recovery after purge. Missing/corrupt/wrong-bundle
archives prevent removal. No existing development-workstation cache was
quarantined or deleted during this work.

Validation passed 78 targeted lifecycle, storage, artifact, catalog, and inventory
tests, including cross-process reader locks and failed-move permission restoration.
Ruff and editor diagnostics passed. A real baseline `plan` demonstrated read-only
reporting of 15,259 files (manifest included); its installation remained intact.
