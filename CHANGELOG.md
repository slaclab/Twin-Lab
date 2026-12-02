# Change log

User-facing workflow changes are recorded here for maintainers and coding agents.
Entries do not replace the commit history or PR validation records.

## Unreleased - durable artifact storage

- Added configurable per-user storage outside the checkout, shared by compatible
  worktrees. Working caches and assembly-specific builders keep their existing paths.
- Retain verified, checksum-identified recovery archives on new durable downloads.
- Added explicit `slac-cache migrate BUNDLE_ID` copy-and-verify preservation and
  local-only `slac-cache restore BUNDLE_ID`.
- Preserve legacy installations and announce their use; no automatic migration,
  deletion, corruption repair, or offline restoration.
- Inventory defaults now include durable storage and saved recovery references.
- Validation: 56 focused tests passed. A user-approved migration of the published
  43841 baseline verified 15,258 payload files in both independent installations,
  reproduced the published archive SHA-256, and validated the saved 31-DOF runtime.
  The development workstation's original cache remains intact; other bundles
  and other users' stores were not migrated.
- See [storage design, migration, and recovery](docs/storage.md) for exact policies
  and follow-ups.

## 2026-12-02 - read-only cache inventory

Merged through [PR #24](https://github.com/slaclab/Twin-Lab/pull/24).

- Added `slac-cache list` and `usage`, JSON output, and explicit alternate roots.
- Report per-entry and total logical/allocated bytes, file counts, links, artifact
  identities, and missing/invalid metadata without changing geometry.
- Do not follow symlinks; deduplicate hard links in allocation totals.
- Validated with 45 focused tests and exact allocated-byte comparisons against `du`.
- See [inventory commands and limitations](docs/artifact-bundles.md#inspect-local-storage-without-changing-it).
