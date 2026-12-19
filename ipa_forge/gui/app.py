# SPDX-License-Identifier: GPL-3.0-or-later
"""Local web GUI wrapping the same ipa_forge.pipeline used by the CLI.

Novice flow: pick an IPA file -> the GUI auto-detects the app and the
matching patch set, warns (non-blocking) if the patch set targets a
different version, then one "Patch" button produces an unsigned IPA for
AltStore. No signing identity, no profiles, no YAML editing required.

Single-user, local-only: request state lives in module-level app state. The
page is a self-contained static template with an inline fetch flow -- no build
step, works offline.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from ipa_forge import package_version
from ipa_forge.analysis.classdump import render_analysis
from ipa_forge.analysis.diff import diff_analyses, render_diff
from ipa_forge.analysis.il2cpp import Il2CppError
from ipa_forge.analysis.security import analyze_security, render_security_posture
from ipa_forge.analysis.strings import strings_in_bundle
from ipa_forge.bundle.ipa import load_bundle
from ipa_forge.bundle.models import AppBundle
from ipa_forge.errors import IpaForgeError
from ipa_forge.machO.arch import AmbiguousArchError, ArchNotFoundError, NotMachOError
from ipa_forge.machO.objc import analyze_bundle
from ipa_forge.patch.loader import PatchLoadError, load_patch_definition
from ipa_forge.patch.resolver import target_matches
from ipa_forge.patches import discover_patch_sets, find_patch_sets_for_bundle
from ipa_forge.pipeline import run_pipeline
from ipa_forge.validators.bundle_validator import validate_bundle
from ipa_forge.validators.ipa_validator import validate_and_extract

logger = logging.getLogger(__name__)

app = FastAPI(title="ipa-forge")

_STATE_LOCK = threading.Lock()
_WORK_DIR: Path | None = None
_OUTPUTS_LOCK = threading.Lock()
_outputs: dict[str, tuple[Path, str]] = {}
_OUTPUTS_MAX = 20
_STRINGS_GUI_LIMIT = 2000
_MAX_UPLOAD_BYTES = int(os.environ.get("IPA_FORGE_GUI_MAX_UPLOAD_MB", "2048")) * 1024 * 1024

_ANALYSIS_ERRORS = (
    IpaForgeError,
    ValueError,
    OSError,
    KeyError,
    TypeError,
    UnicodeError,
    subprocess.CalledProcessError,
    Il2CppError,
    AmbiguousArchError,
    ArchNotFoundError,
    NotMachOError,
    re.error,
)


def _work_dir() -> Path:
    global _WORK_DIR
    with _STATE_LOCK:
        if _WORK_DIR is None:
            _WORK_DIR = Path(tempfile.mkdtemp(prefix="ipa_forge_gui_"))
            atexit.register(shutil.rmtree, _WORK_DIR, True)
        return _WORK_DIR


@lru_cache(maxsize=4)
def _template(name: str) -> str:
    return (Path(__file__).parent / name).read_text(encoding="utf-8").replace("__VERSION__", package_version())


def _error(message: object, status_code: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": " ".join(str(message).splitlines())})


def _safe_upload_name(filename: str | None, fallback: str = "upload.ipa") -> str:
    raw = filename or fallback
    name = Path(raw).name
    if not name or name in (".", ".."):
        return fallback
    return name


async def _save_upload(upload: UploadFile, dest: Path, *, max_bytes: int | None = None) -> None:
    limit = _MAX_UPLOAD_BYTES if max_bytes is None else max_bytes
    total = 0
    try:
        with dest.open("wb") as handle:
            while True:
                chunk = await upload.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise ValueError(f"uploaded file exceeds the {limit / (1024 * 1024):g} MB limit")
                handle.write(chunk)
    except OSError as e:
        raise ValueError(f"cannot save uploaded file: {e}") from e


@app.exception_handler(Exception)
async def _unhandled_exception(_request: Request, exc: Exception) -> JSONResponse:
    logger.error("unhandled GUI error", exc_info=exc)
    return _error("internal error", status_code=500)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return _template("index.html")


@app.get("/analysis", response_class=HTMLResponse)
def analysis_page() -> str:
    return _template("analysis.html")


def _load_validated_bundle(app_path: Path) -> AppBundle:
    bundle = load_bundle(app_path)
    validate_bundle(bundle)
    return bundle


def _detect_payload(ipa_path: Path, extracted_dir: Path) -> dict[str, object]:
    app_path = validate_and_extract(ipa_path, extracted_dir)
    bundle = _load_validated_bundle(app_path)
    patch_sets = []
    for ps in find_patch_sets_for_bundle(bundle.bundle_id):
        try:
            definition = load_patch_definition(ps.definition)
            match = target_matches(bundle, definition)
        except (PatchLoadError, OSError, ValueError):
            match = False
        patch_sets.append(
            {
                "name": ps.name,
                "target_version": ps.version_exact or ps.version_spec,
                "matches": match,
            }
        )
    return {
        "bundle_id": bundle.bundle_id,
        "version": bundle.version,
        "build": bundle.build,
        "patch_sets": patch_sets,
        "mismatch": bool(patch_sets) and not any(p["matches"] for p in patch_sets),
    }


@app.post("/detect")
async def detect(ipa: UploadFile = File(...)) -> JSONResponse:
    """Analyze an uploaded IPA: bundle id, version, matching patch sets, and
    a version-mismatch warning (informational — patching is still allowed)."""
    request_dir = _work_dir() / uuid.uuid4().hex
    request_dir.mkdir(parents=True)
    try:
        ipa_path = request_dir / _safe_upload_name(ipa.filename)
        try:
            await _save_upload(ipa, ipa_path)
            payload = await run_in_threadpool(_detect_payload, ipa_path, request_dir / "extracted")
        except (IpaForgeError, ValueError, OSError, KeyError) as e:
            return _error(e)
        return JSONResponse(payload)
    finally:
        shutil.rmtree(request_dir, ignore_errors=True)


def _select_definition(patch_set: str) -> Path | None:
    for ps in discover_patch_sets():
        if ps.name == patch_set:
            return ps.definition
    return None


@app.post("/patch")
async def patch(
    ipa: UploadFile = File(...),
    patch_set: str = Form(...),
    identity: str | None = Form(None),
    profile: list[UploadFile] | None = File(None),
    dry_run: bool = Form(False),
    no_sign: bool = Form(True),
) -> JSONResponse:
    """Patch an IPA with a discovered patch set. Defaults to unsigned output
    for AltStore; dry-run and signed output remain available to API callers."""
    request_dir = _work_dir() / uuid.uuid4().hex
    request_dir.mkdir(parents=True)
    try:
        ipa_path = request_dir / _safe_upload_name(ipa.filename)
        try:
            await _save_upload(ipa, ipa_path)
        except (ValueError, OSError) as e:
            return _error(e)

        definition = await run_in_threadpool(_select_definition, patch_set)
        if definition is None:
            return _error(f"unknown patch set '{patch_set}'")

        profile_paths: list[Path] = []
        if not dry_run and not no_sign:
            if not identity or not identity.strip():
                return _error("identity is required for signed output")
            if not profile:
                return _error("at least one profile is required for signed output")
            profile_dir = request_dir / "profiles"
            profile_dir.mkdir()
            for i, upload in enumerate(profile or []):
                dest = profile_dir / f"{i}_{_safe_upload_name(upload.filename, 'profile.mobileprovision')}"
                try:
                    await _save_upload(upload, dest)
                except (ValueError, OSError) as e:
                    return _error(e)
                profile_paths.append(dest)

        output_path = request_dir / f"patched_{ipa_path.name}"
        try:
            result = await run_in_threadpool(
                run_pipeline,
                ipa_path,
                definition,
                identity or "",
                profile_paths,
                output_path,
                dry_run=dry_run,
                no_sign=no_sign,
                allow_version_mismatch=True,
            )
        except (IpaForgeError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
            return _error(e)

        response: dict = {"manifest": json.loads(result.manifest.to_json())}
        if result.output_path is not None:
            token = uuid.uuid4().hex
            final_path = _work_dir() / f"{token}.ipa"
            try:
                result.output_path.replace(final_path)
            except OSError as e:
                return _error(e)
            with _OUTPUTS_LOCK:
                _outputs[token] = (final_path, f"patched_{ipa_path.name}")
                _evict_outputs_locked()
            response["download_url"] = f"/download/{token}"
        return JSONResponse(response)
    finally:
        shutil.rmtree(request_dir, ignore_errors=True)


def _evict_outputs_locked() -> None:
    while len(_outputs) > _OUTPUTS_MAX:
        token = next(iter(_outputs))
        path, _ = _outputs.pop(token)
        path.unlink(missing_ok=True)


@app.get("/download/{token}", response_model=None)
def download(token: str) -> FileResponse | JSONResponse:
    with _OUTPUTS_LOCK:
        entry = _outputs.get(token)
    if entry is None:
        return _error("not found", 404)
    path, display_name = entry
    if not path.is_file():
        return _error("not found", 404)
    return FileResponse(path, filename=display_name)


async def _extract_uploaded(request_dir: Path, ipa: UploadFile, name: str = "upload.ipa") -> AppBundle | JSONResponse:
    """Save + validate + extract an uploaded IPA; returns its bundle or a 400."""
    ipa_path = request_dir / _safe_upload_name(ipa.filename, name)
    try:
        await _save_upload(ipa, ipa_path)
        app_path = await run_in_threadpool(validate_and_extract, ipa_path, request_dir / "extracted")
        return await run_in_threadpool(_load_validated_bundle, app_path)
    except (IpaForgeError, ValueError, OSError, KeyError) as e:
        return _error(e)


@app.post("/analysis/classdump")
async def analysis_classdump(
    ipa: UploadFile = File(...),
    class_name: str | None = Form(None),
    search: str | None = Form(None),
) -> JSONResponse:
    """Read-only Objective-C class-dump view — same engine as `forge analysis classdump`."""
    request_dir = _work_dir() / uuid.uuid4().hex
    request_dir.mkdir(parents=True)
    try:
        bundle = await _extract_uploaded(request_dir, ipa)
        if isinstance(bundle, JSONResponse):
            return bundle
        try:
            analysis = await run_in_threadpool(analyze_bundle, bundle)
            text = await run_in_threadpool(
                render_analysis, analysis, class_filter=class_name or None, search=search or None
            )
        except _ANALYSIS_ERRORS as e:
            return _error(e)
        return JSONResponse({"text": text or "no matching classes/protocols/categories found"})
    finally:
        shutil.rmtree(request_dir, ignore_errors=True)


@app.post("/analysis/strings")
async def analysis_strings(
    ipa: UploadFile = File(...),
    min_len: int = Form(4),
    search: str | None = Form(None),
) -> JSONResponse:
    """Printable-string extraction across every executable in the bundle."""
    request_dir = _work_dir() / uuid.uuid4().hex
    request_dir.mkdir(parents=True)
    try:
        bundle = await _extract_uploaded(request_dir, ipa)
        if isinstance(bundle, JSONResponse):
            return bundle

        def extract() -> list[str]:
            found = strings_in_bundle(bundle, min_len=min_len)
            if search:
                pat = re.compile(search)
                found = [s for s in found if pat.search(s.value)]
            return [f"[{s.binary}] {s.value}" for s in found]

        try:
            lines = await run_in_threadpool(extract)
        except _ANALYSIS_ERRORS as e:
            return _error(e)
        total = len(lines)
        shown = lines[:_STRINGS_GUI_LIMIT]
        text = "\n".join(shown)
        if total > len(shown):
            text += f"\n… truncated ({total} total; use the CLI for the full list)"
        return JSONResponse({"text": text or "no strings found"})
    finally:
        shutil.rmtree(request_dir, ignore_errors=True)


@app.post("/analysis/security")
async def analysis_security(ipa: UploadFile = File(...), arch: str | None = Form(None)) -> JSONResponse:
    """PIE/encryption-flag/stack-protector/ARC posture of the main executable."""
    request_dir = _work_dir() / uuid.uuid4().hex
    request_dir.mkdir(parents=True)
    try:
        bundle = await _extract_uploaded(request_dir, ipa)
        if isinstance(bundle, JSONResponse):
            return bundle
        try:
            posture = await run_in_threadpool(analyze_security, bundle.root / bundle.main_executable_name, arch or None)
            return JSONResponse({"text": render_security_posture(posture)})
        except _ANALYSIS_ERRORS as e:
            return _error(e)
    finally:
        shutil.rmtree(request_dir, ignore_errors=True)


@app.post("/analysis/diff")
async def analysis_diff(old: UploadFile = File(...), new: UploadFile = File(...)) -> JSONResponse:
    """Version-to-version survey between two uploaded builds."""
    request_dir = _work_dir() / uuid.uuid4().hex
    (request_dir / "old").mkdir(parents=True)
    (request_dir / "new").mkdir(parents=True)
    try:
        bundle_old = await _extract_uploaded(request_dir / "old", old, "old.ipa")
        if isinstance(bundle_old, JSONResponse):
            return bundle_old
        bundle_new = await _extract_uploaded(request_dir / "new", new, "new.ipa")
        if isinstance(bundle_new, JSONResponse):
            return bundle_new

        def compute() -> str:
            diff = diff_analyses(
                analyze_bundle(bundle_old), analyze_bundle(bundle_new), bundle_old.info_plist, bundle_new.info_plist
            )
            return f"{bundle_old.bundle_id} {bundle_old.version} -> {bundle_new.version}\n" + render_diff(diff)

        try:
            text = await run_in_threadpool(compute)
        except _ANALYSIS_ERRORS as e:
            return _error(e)
        return JSONResponse({"text": text})
    finally:
        shutil.rmtree(request_dir, ignore_errors=True)
