# AGENTS.md

Repository guidance for coding agents. Read the task-specific documents below
before changing the engine or patch definitions.

## What this is

A generic, data-driven iOS IPA patcher: extract a user-supplied `.ipa`, apply
version-aware patches from external YAML (binary byte patches, resource
replace/add/remove, dylib injection), and re-sign the result into a
standard-structure `.ipa` that AltStore Classic can install/refresh.

## Documentation map

`docs/` is a published Fumadocs site running on vinext — source content lives in
`docs/content/docs/*.mdx`, deployed separately from the Python package as the
Cloudflare Worker `ipa-forge-docs` at `ipa-forge.nandan.fyi` (`cd docs && npm run deploy`, its
own `docs/package.json`, not part of `pip install`). Route by task, don't
read everything:

| Task | Read |
| --- | --- |
| Finding the right doc for anything else | [`docs/content/docs/index.mdx`](docs/content/docs/index.mdx) — the full doc index, table-of-contents style |
| Port a **new app** end-to-end | [`docs/content/docs/adding-an-app.mdx`](docs/content/docs/adding-an-app.mdx) |
| Add a **feature** to an existing hook dylib | [`docs/content/docs/adding-a-feature.mdx`](docs/content/docs/adding-a-feature.mdx) |
| The **YAML patch-definition** contract | [`docs/content/docs/patch-reference.mdx`](docs/content/docs/patch-reference.mdx) |
| The **CLI/GUI** reference | [`docs/content/docs/usage.mdx`](docs/content/docs/usage.mdx) |
| **Reverse-engineer** any IPA (`forge analysis`: class-dump, strings, symbols, security, diff) | [`docs/content/docs/reverse-engineering.mdx`](docs/content/docs/reverse-engineering.mdx) |
| An **error message** | [`docs/content/docs/troubleshooting.mdx`](docs/content/docs/troubleshooting.mdx) — message → cause → fix |
| **Installing on the user's iPhone** (default: build → sign → install → smoke-test) | [`docs/content/docs/device-install.mdx`](docs/content/docs/device-install.mdx) |
| Testing on a **real device** via AltStore | [`docs/content/docs/altstore-device-testing.mdx`](docs/content/docs/altstore-device-testing.mdx) |
| **Engine internals** before touching `pipeline.py`/`signing/` | [`docs/content/docs/architecture.mdx`](docs/content/docs/architecture.mdx) — component map, the 17-stage pipeline, two real bugs found empirically |
| **Extending** the engine (new operation type, new provider) | [`docs/content/docs/extensibility.mdx`](docs/content/docs/extensibility.mdx) |
| Cutting a **release** (PyPI + GitHub Release) | [`docs/content/docs/releasing.mdx`](docs/content/docs/releasing.mdx) |
| A specific app's **runbook** (build/apply/verify commands, gotchas) | `patches/<app>/PLAYBOOK.md` |

Any app-specific patch sets under `patches/<app>/` are private git
submodules (run `ls patches/` to see which are currently present) —
`git clone --recursive` to get them, and **commit inside each submodule
directory separately** before committing the updated submodule pointer in
this repo; a plain top-level `git add -A` will silently skip submodule
content changes.

## Commands

```bash
# Setup (macOS with Xcode CLT; Python 3.11+)
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

# Run all tests (includes real codesign signing against your local Keychain identity)
pytest tests/

# Run only tests that don't need macOS signing tools (e.g. to check Linux-safe code paths)
pytest tests/ -m "not macos"

# Run a single test
pytest tests/unit/test_binary_patch.py::test_binary_replace_apply_mutates_file -v

# CLI (installed as `forge` via pyproject.toml's [project.scripts])
forge doctor [--objc] [--signing] [--gui] [--definition patches.yaml] [--json]
forge demo [--json]   # offline synthetic lint/dry-run/unsigned-patch/verify
forge schema          # editor JSON Schema matching the installed package
forge inspect path/to/App.ipa
forge validate path/to/App.ipa
forge lint patches.yaml
forge cache [--clear]   # FORGE_NO_CACHE=1 bypasses content-addressed Mach-O analysis caching
forge patch --ipa <ipa> --patches <patches.yaml> --identity <id> --profile <profile> --output <out.ipa> [--dry-run] [--verbose] [--manifest manifest.json]
forge verify-output --base <base.ipa> --output <patched.ipa> --manifest manifest.json
forge export-source --ipa <patched.ipa> --download-url <url> --output source.json
forge gui   # launches the local FastAPI GUI on 127.0.0.1:8765 (+ /analysis RE viewer)

# Hook verification (forge hooks --help): verify | audit | find | manifest | diff
forge hooks verify --ipa <ipa> --patches <patches.yaml>
# Real signature per hook (type encoding decoded): write each hook block with
# exactly these types; `hooks audit` also fails on inline blocks that mismatch
forge hooks verify --ipa <ipa> --patches <patches.yaml> --types
# Cross-check tweak source against the declared hooks: block -- catches a hook
# the source calls but the YAML forgot to declare (invisible to --dry-run
# otherwise; this is how real gaps were found in two of the three patch sets)
forge hooks audit --ipa <ipa> --dir dylib/ --patches <patches.yaml>

# General-purpose IPA reverse engineering (forge analysis --help), see docs/content/docs/reverse-engineering.mdx
forge analysis classdump --ipa <ipa> [--class NAME | --search REGEX]
forge analysis diff --old <old.ipa> --new <new.ipa>
forge analysis il2cpp --app-dir Payload/Game.app --methods 'NameRegex'
forge analysis il2cpp --app-dir Payload/Game.app --literal 'StringRegex'
forge analysis il2cpp --app-dir Payload/Game.app --callers 'NameRegex'

# Install on the user's iPhone, hands-free (no AltStore/Apple ID login):
# builds the dylib, signs with the local dev identity + a dev profile listing
# the device, re-ids as <bundle id>.<TEAMID> (AltStore-style), installs over
# Wi-Fi, launches attached to the console for 15s. Apps/base IPAs live in the
# gitignored devices.local.json; logs + crash reports in build/device/.
scripts/device-install spotify [--device "Nandan's iPhone"] [--seconds 30] [--no-launch]

# Regenerate the synthetic test fixture (only needed if changing its shape)
scripts/rebuild_fixture.sh
```

Lint and typecheck (config lives in `pyproject.toml`): `ruff check .`,
`ruff format --check .`, `mypy ipa_forge/`.

## Architecture

**Hard constraint, never violate it**: Apple's code signature format
(CodeDirectory, CMS, SuperBlob, DER entitlements) is never reimplemented.
`ipa_forge/signing/backend.py` is the *only* module allowed to invoke
`codesign`/`security`; everything else shells out through it.

**Dependency direction is one-way and enforced by convention, not tooling**:
`patch/` and `signing/` both depend on `bundle/` but never on each other.
`machO/` (arch selection, dylib injection, and the shared ObjC/Mach-O
analysis engine in `machO/objc.py`) also depends on `bundle/`. `hooks/` and
`analysis/` are siblings that both depend on `machO/objc.py`'s
`MachOAnalysis` and never import each other. `pipeline.py` orchestrates
`patch/`, `signing/`, `hooks/`, `validators/`, and `manifest.py`.

**Hook verification (`ipa_forge/hooks/`)**: the `hooks:` block in a patch
definition declares the dylib's runtime hook targets; `pipeline.py` verifies
them against the app's main binary (class table + method lists + selrefs,
chained-fixup aware — parsed by `machO/objc.py`, shared with `analysis/`)
during the dry-run gate and fails when a `required` hook can't attach. This
is the safety net for version drift — a renamed/removed class silently
kills a hook otherwise, **but only for hooks actually declared in the
`hooks:` block** — a hook the dylib source calls but the block never
mentions is invisible to the dry-run gate by construction. `forge hooks
audit --patches <yaml>` closes that specific gap by cross-checking the
source scan against the declaration (`ipa_forge/hooks/scan.py` +
`ipa_forge/cli/hooks.py::hooks_audit`); it isn't run automatically by
`--dry-run`; run it as a standard part of the verify loop, not just when a
hook seems broken. The CLI surface is `forge hooks
verify|audit|find|manifest|diff`. `cli/` and `gui/` call into
`pipeline.py` for patching — neither touches `patch/` or `signing/`
directly; `cli/` additionally uses `altstore/` (export-source) and
`validators/` (inspect/validate) directly, and structural IPA validation
(stage 1) is run by the pipeline, not by `bundle/`.

**General-purpose reverse engineering (`ipa_forge/analysis/`)**:
class-dump, strings, symbols, security posture, and version diffing for
*any* IPA — not tied to a patch definition. Built on the same
`machO/objc.py` engine `hooks/` uses; CLI surface is `forge analysis
classdump|strings|symbols|security|diff`, plus a read-only `/analysis`
page in the GUI. FairPlay decryption and instruction-level disassembly are
deliberately out of scope — see `ipa_forge/analysis/__init__.py`'s
docstring.

For Unity IL2CPP apps with metadata v31, `forge analysis il2cpp` indexes
method addresses, metadata/string references, and direct callers from the
arm64 binary and `global-metadata.dat`. Run it on an extracted app with
`--app-dir` while iterating; it caches by binary and metadata content. Its
ARM64 reference scan is approximate: confirm the relevant instructions in
a disassembler before committing a binary patch. Other metadata versions
need Cpp2IL or a separately validated parser update.

**The core engine is app-agnostic**: it understands patch operation *types*
(`binary_replace`, `resource_replace`, `dylib_inject`, ...) via the
`PatchOperation` protocol (`patch/base.py`), never a specific bundle id or
byte pattern — those only ever come from user-supplied YAML parsed by
`patch/schema.py` (pydantic) and `patch/loader.py`.

### The pipeline (`ipa_forge/pipeline.py`)

A fixed 17-stage sequence: extract → bottom-up inventory → parse Info.plist
→ resolve applicable patch definitions → **dry-run gate** (every op must
pass before anything mutates) → apply resources → apply binary patches →
apply dylib injection (deliberately last — LIEF rewrites can shift binary
offsets) → re-validate → **emit manifest** (pre-signing, for debugging) →
load/validate provisioning profile → reconcile entitlements → embed profile
→ recursive bottom-up codesign → verify → repackage → final re-validation
(re-extract from scratch). The ordering encodes real dependencies; see
`docs/content/docs/architecture.mdx` for why each ordering constraint exists.

### Two non-obvious things found empirically (both documented + tested)

1. **`codesign` must target bundle *directories*, not raw executable
   files**, for anything that is itself a bundle (main app, `.framework`,
   `.appex`, watch app) — otherwise the `_CodeSignature/CodeResources` seal
   covering `Info.plist` never gets created and a later
   `codesign --verify --strict` fails. See
   `signing/pipeline.py::sign_target_path`.
2. **LIEF's `Binary.write()` on a single arch slice of a fat/universal
   Mach-O silently discards every other architecture.** Injection code must
   always write back through the parent `FatBinary` object
   (`fat.write(path)`), never the extracted slice directly. See
   `machO/injector.py`. `patch/binary.py`'s raw byte-offset read/write is
   unaffected since it never goes through LIEF's write path.

### Signing abstraction

`signing/provider.py::SigningProvider` is an ABC with `LocalIdentityProvider`
(signs via a Keychain identity — the only implementation that exists today)
and `AltStoreCredentialProvider` (deliberate `NotImplementedError` stub for
future AltServer-account-based signing — see `docs/content/docs/extensibility.mdx` before
implementing it).

### Linux support boundary

Objective-C and IL2CPP metadata analysis read the arm64 Mach-O slice directly
in Python (no `lipo`/`otool`), so hooks verification, classdump, diffs, and
patches with declared hooks work on Linux too. Strings, symbols, security
posture, and IL2CPP analysis are also pure Python/LIEF. `signing/` still
requires macOS `codesign`/`security`. IPA extraction/repacking needs
`unzip`/`zip`.
See `docs/content/docs/installation.mdx` for per-command requirements.

### Test fixture

`fixtures/synthetic_app.ipa` is a real, from-scratch arm64 iOS Mach-O app —
main executable + linked framework + an
*unlinked* standalone dylib (the dylib-injection target) + a resource file —
built via `scripts/rebuild_fixture.sh` directly against the iOS SDK rather
than a hand-authored Xcode project. It's checked in as a binary artifact;
tests consume it as-is. `tests/conftest.py` also has fixtures for compiling
throwaway Mach-O binaries on the fly (`compiled_macho_binary`,
`fat_macho_binary`) and for generating a self-signed test
`.mobileprovision` (`synthetic_profile`) using whatever real Apple
Development identity is in the local Keychain — tests requiring real
signing are marked `@pytest.mark.macos` and skip gracefully if no suitable
local identity/profile exists.


### Packaged demo and documentation checks

`ipa_forge/demo_data/` contains copies of the synthetic IPA, example YAML,
and replacement asset for offline installed-package demos. When rebuilding
or changing the canonical `fixtures/` files, update the three packaged copies;
`tests/unit/test_demo.py` checks that they match.

For docs changes, run these from `docs/`: `npm ci`, `npm run build`,
`npm run lint:links`, and `npm run test:smoke`. The smoke check starts and
stops its own production server. `forge schema` must exactly match
`docs/public/schema/patch-definition.json`; regenerate it after schema edits.
Core command JSON envelopes and compatibility limits are documented in
`docs/content/docs/usage.mdx` under Automation output.
