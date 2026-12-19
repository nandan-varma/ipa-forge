# Changelog

All notable changes to this project are documented here. Format loosely
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.4.1] - 2026-12-18

### Fixed

- Preserved plist XML/binary format and permissions on edits; shared atomic
  file writes preserve existing modes and run validation before publishing.
  Manifest, exported source, analysis output, resource/binary edits, and
  LIEF dylib rewrites now publish atomically.
- Fixed hook signature verification missing float/double width mismatches and
  added ABI bit-width parameterization for 32/64-bit `NSInteger`/`CGFloat`.
- Unified Mach-O slice selection (thin binaries validate explicit `arch:`;
  unsupported arm64e/non-arm64 thin slices fail cleanly) and added a shared
  read-only arm64 Mach-O image core with section bounds validation.
- Added deterministic patch planning: canonical phase ordering, a single
  planned dry-run gate used by dry-run and apply, conflict detection for
  overlapping add/remove/modify paths, and matching manifest operation order
  and planned file lists.
- Reconciled scalar/list/dict entitlements against profile authorization
  (bool/string/dict/int) instead of copying scalar values blindly.
- Tightened `verify-output`: added files and modified non-binary files require
  a recorded `output_sha256`; binary replay still works without it.
- Split the IL2CPP reader into a package, streamed ARM64 code scans, removed
  dead fields/cache entries (bumped IL2CPP cache format), unified ObjC/IL2CPP
  caching with a restricted unpickler, private cache directories, unique
  atomic temp writes, and shared cache stats/clear helpers.
- Added canonical path helpers across manifests, archive/export paths,
  patch resolution, and executable labels; added a central `IpaForgeError`
  taxonomy and a patch-operation registry (loader no longer uses an
  isinstance chain; apply order comes from each operation's `phase`).
- Hardened the GUI: lazy work directory state, threadpool-offloaded blocking
  work, streamed uploads with size limits, generic 500 responses with logging,
  and optional GUI dependencies via the `ipa-forge[gui]` extra.
- Updated CLI error handling, doctor checks, workflow action versions, docs,
  and scripts; added regression tests for the audit fixes.

## [0.4.0] - 2026-12-18

### Fixed

- Hardened the core engine and validators: IL2CPP v31 metadata layout/bounds
  fixes, strict patch schema/version-range validation, safe bundle-relative
  paths and removing `--no-sign` stale signatures/profiles, nested-bundle
  inventory classification, thin/arm64e architecture checks, ambiguous
  executable detection, and profile wildcard support with correct entitlement
  concretization.
- Hardened archive/output verification and GUI security: IPA archive preflight
  checks for traversal/symlink/size issues, stricter manifest/output path and
  inventory checks, plist type validation, GUI XSS removal, and safer cache
  handling.
- Fixed hook verification and tooling: category method resolution,
  system-class/added-hook checks, scanner comment/Objective-C++ coverage,
  safe atomic `hooks manifest --inplace`, and required-only `hooks diff`
  exit semantics.
- Improved CLI/GUI error handling and reliability with structured errors
  across malformed inputs, GUI request-state handling, architecture input for
  security analysis, atomic manifest/output writes, and clearer script
  failures.
- Added regression coverage for the audit findings and updated the published
  JSON Schema and docs.

## [0.3.0] - 2026-12-08

### Added

- Versioned `--json` results and structured operational errors for core
  inspect/validate/lint/patch/verify-output/export-source/cache commands.
  Existing hook and analysis JSON formats remain unchanged.
- `forge demo` for an offline synthetic lint/dry-run/unsigned-patch/verify
  smoke test with bundled assets and automatic cleanup.
- `forge doctor` for archive-tool and workflow prerequisite checks, with
  optional definition linting, GUI discovery checks, and JSON output.
- `forge schema` and a published JSON Schema for patch-definition editors
  and agents; CI checks that the published schema matches package models.
- Device installation supports release builds and repeatable log sessions.

### Fixed

- Device-install recovery preserves existing app data.
- Updated Spotify and YouTube patch-set references with their latest fixes.
- Installation and automation docs now describe the features shipped in 0.3.0,
  with release-pinned quickstart fixtures and corrected release-guide links.
- Updated the documentation site's Next.js dependency to address the open
  security advisories.
- Relative output paths are resolved before archive repacking changes its
  working directory. Native archive failures retain diagnostics without
  contaminating JSON stdout.
- Platform requirements now distinguish LIEF-backed analysis from Objective-C
  metadata analysis, which invokes Apple's `lipo`/`otool` even in dry-runs.
- GUI patch-set prerequisites are visible in the installation quickstart.
- Agent documentation links use absolute Markdown URLs; sitemap freshness
  no longer uses synthetic timestamps. Documentation builds, links, and
  production HTML/Markdown routes are checked in CI.

## [0.2.0] - 2026-10-17

### Added

- Unity IL2CPP method indexing and metadata-reference analysis.
- Hook block signature checking against Objective-C method type encodings,
  with `hooks verify --types` for inspecting expected types.
- Optional bundle identifier renaming for installation beside the original app.
- One-command device installation tooling for local signing, installation,
  and smoke testing.
- `forge lint` for IPA-free schema, unique-ID, binary-pattern, source, and
  duplicate-hook checks; duplicate operation IDs also fail pipeline loading.
- `forge patch --manifest PATH` for dry-run and applied JSON records, including
  app-relative file paths, binary offsets, before/after bytes, and optional
  `note`/`symbol` rationale. Multiple matches retain each original window.
- `forge verify-output` for Payload inventory checks and exact binary-edit replay.
- Content-addressed Mach-O analysis caching, `forge cache [--clear]`, and
  `FORGE_NO_CACHE` / `FORGE_CACHE_DIR` controls.
- Multi-selector `hooks find`; JSON for `hooks verify/find/audit` and
  `analysis classdump`; class-name and method-selector filters for class dumps.

### Fixed

- Swift class metadata parsing and tracing of shared hook resolvers.
- Dry-run now rejects malformed hex, replacement wildcards, and unequal byte
  lengths before mutation. Match-count messages cap their offset lists.
- Exact byte patterns use native byte searches; bundle hook analysis includes
  standalone dylibs as well as frameworks.
- Hook reports separate attaching, unknown, and blocking outcomes. Parser gaps
  (`unverified`) never fail a run, including required hooks.
- Patch playbooks lint before dry-runs, use the generic CLI replacements for
  retired helper scripts, and resolve the moved guide links. Byte-patch sets
  carry their rationale in YAML; Shadow Fight evidence is generated by the CLI.

### Removed

- `forge hooks extract`; use `forge analysis classdump` for the full metadata view.

## [0.1.1] - 2026-08-26

Documentation-focused release: the docs are now a published site with
AI-agent support, and the PyPI page reflects the corrected install story.
No engine behavior changes.

### Added

- Full documentation site at [ipa-forge.nandan.fyi](https://ipa-forge.nandan.fyi),
  replacing the flat in-repo Markdown docs.
- AI-agent support: `/llms.txt` (site index), `/llms-full.txt` (full site as
  Markdown), `<page>.md` for any doc page, and in-page "Copy Markdown" /
  "Open in ChatGPT/Claude/Cursor" actions.
- `Documentation` and `Changelog` project URLs on PyPI.

### Fixed

- README and docs now lead with `pip`/`pipx install ipa-forge` as the
  primary install path; `pip install -e .` is documented only as the
  from-source path for engine contributors. The previous version only
  documented the editable/source install, with no mention of the published
  package.
- Docs corrected against the actual current CLI/GUI behavior: `forge patch
  --no-sign` is now documented, every `forge hooks`/`forge analysis`
  subcommand has a complete flag reference, and the web GUI docs no longer
  describe a manual YAML/zip-upload flow that was removed from the code
  before 0.1.0 shipped.
- Removed remaining references to specific third-party app names from code
  comments, docstrings, and the GUI.

## [0.1.0] - 2026-08-25

Initial public release.

### Added

- Core patch engine: 17-stage pipeline (extract → dry-run gate → resource
  patches → binary patches → dylib injection → codesign → repackage →
  re-validate) driven entirely by external YAML patch definitions.
- Patch operation types: `binary_replace`, `resource_replace`,
  `resource_add`, `resource_remove`, `plist_edit`, `dylib_inject`.
- Hook verification (`forge hooks verify|extract|audit|find|manifest|diff`):
  cross-checks a dylib's declared runtime hook targets against the actual
  Mach-O class/method tables before signing, and `hooks audit` catches
  hooks a dylib calls but the YAML never declared.
- General-purpose IPA reverse engineering (`forge analysis
  classdump|strings|symbols|security|diff`), plus a read-only `/analysis`
  viewer in the local GUI.
- Per-extension provisioning-profile signing (repeatable `--profile`,
  `ProfilePool`).
- Local FastAPI GUI (`forge gui`) for novice-friendly patch application:
  drop an IPA, auto-detect a matching locally-discovered patch set, produce
  an unsigned output for AltStore.
- GPLv3-or-later license.

### Known limitations

- macOS-only for signing and Mach-O/ObjC analysis (`hooks/`, `analysis/`,
  `signing/`); `bundle/`, `patch/`, and dry-run work cross-platform.
- FairPlay/App Store DRM decryption is explicitly out of scope — every
  command assumes an already-decrypted `.ipa`.
- Instruction-level disassembly, struct field expansion in the type-encoding
  decoder, entitlements diffing, and Swift-native class support are not yet
  implemented.
