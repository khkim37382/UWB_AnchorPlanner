"""`.anchorproj` project-file persistence.

An .anchorproj is a zip archive containing:

    project.json                          # SiteModel JSON (canonical)
    blueprint.<ext>                       # the original blueprint bitmap/PDF
    artifacts/<filename>                  # optional caches / Monte Carlo .npy
                                          #   referenced by Scenario.monte_carlo_results_filename

Versioning lives inside project.json (SiteModel.schema_version). The zip
itself is intentionally a dumb container so users can `unzip -l` a project
file and inspect what's in it.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Mapping

from anchorplan.schema.site import SCHEMA_VERSION, SiteModel

PROJECT_JSON = "project.json"
BLUEPRINT_BASENAME = "blueprint"
ARTIFACTS_DIR = "artifacts"

_ALLOWED_BLUEPRINT_EXTS = {"png", "jpg", "jpeg", "pdf"}


class ProjectFileError(Exception):
    """Raised on malformed or incompatible .anchorproj files."""


def _normalize_ext(ext: str) -> str:
    e = ext.lstrip(".").lower()
    if e not in _ALLOWED_BLUEPRINT_EXTS:
        raise ProjectFileError(
            f"blueprint extension {ext!r} not supported "
            f"(allowed: {sorted(_ALLOWED_BLUEPRINT_EXTS)})"
        )
    return e


def save_project(
    site: SiteModel,
    blueprint_bytes: bytes,
    blueprint_ext: str,
    output_path: Path | str,
    artifacts: Mapping[str, bytes] | None = None,
) -> Path:
    """Write a `.anchorproj` zip.

    Parameters
    ----------
    site
        The SiteModel to serialize. `site.blueprint.image_filename` is
        overwritten with the canonical `blueprint.<ext>` so the editor
        cannot accidentally desync.
    blueprint_bytes
        Raw image/PDF bytes.
    blueprint_ext
        File extension (with or without leading dot) — must be png/jpg/jpeg/pdf.
    output_path
        Destination path. `.anchorproj` is appended if missing.
    artifacts
        Optional map of `<filename> → bytes` to embed under `artifacts/`.
        Use this for Monte Carlo `.npy` files referenced by
        `Scenario.monte_carlo_results_filename`.
    """
    ext = _normalize_ext(blueprint_ext)
    canonical_blueprint = f"{BLUEPRINT_BASENAME}.{ext}"

    # Force consistency between the site model and what's actually in the zip.
    site_to_save = site.model_copy(deep=True)
    site_to_save.blueprint.image_filename = canonical_blueprint

    # Validate referenced artifact files exist
    artifacts = dict(artifacts or {})
    for s in site_to_save.scenarios:
        if s.monte_carlo_results_filename and s.monte_carlo_results_filename not in artifacts:
            raise ProjectFileError(
                f"scenario {s.id!r} references "
                f"monte_carlo_results_filename={s.monte_carlo_results_filename!r} "
                "but no matching artifact was provided to save_project()"
            )

    out = Path(output_path)
    if out.suffix.lower() != ".anchorproj":
        out = out.with_suffix(".anchorproj")
    out.parent.mkdir(parents=True, exist_ok=True)

    payload = site_to_save.model_dump_json(indent=2)

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(PROJECT_JSON, payload)
        z.writestr(canonical_blueprint, blueprint_bytes)
        for name, data in artifacts.items():
            zinfo_name = f"{ARTIFACTS_DIR}/{name}"
            z.writestr(zinfo_name, data)

    return out


def load_project(
    path: Path | str,
) -> tuple[SiteModel, bytes, str, dict[str, bytes]]:
    """Read a `.anchorproj` zip.

    Returns
    -------
    site
        Validated SiteModel.
    blueprint_bytes
        Raw image/PDF bytes.
    blueprint_ext
        Extension (`png` / `jpg` / `jpeg` / `pdf`), without leading dot.
    artifacts
        Map of `<filename> → bytes` for every entry under `artifacts/`.

    Raises ProjectFileError if the zip is malformed, the project JSON is
    missing/invalid, or the blueprint file is missing.
    """
    p = Path(path)
    if not p.exists():
        raise ProjectFileError(f"project file does not exist: {p}")

    try:
        zf = zipfile.ZipFile(p, "r")
    except zipfile.BadZipFile as e:
        raise ProjectFileError(f"not a valid zip: {p}") from e

    with zf:
        names = set(zf.namelist())
        if PROJECT_JSON not in names:
            raise ProjectFileError(
                f"{p.name}: missing {PROJECT_JSON} (got {sorted(names)})"
            )

        try:
            raw = zf.read(PROJECT_JSON).decode("utf-8")
            data = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ProjectFileError(f"{p.name}: project.json is not valid JSON: {e}") from e

        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise ProjectFileError(
                f"{p.name}: schema_version {version!r} is not supported "
                f"(this build understands {SCHEMA_VERSION})"
            )

        try:
            site = SiteModel.model_validate(data)
        except Exception as e:
            # Pydantic ValidationError; wrap to keep callers from depending on it
            raise ProjectFileError(f"{p.name}: project.json failed validation: {e}") from e

        blueprint_name = site.blueprint.image_filename
        if blueprint_name not in names:
            raise ProjectFileError(
                f"{p.name}: blueprint file {blueprint_name!r} missing from archive"
            )
        blueprint_bytes = zf.read(blueprint_name)
        ext = blueprint_name.rsplit(".", 1)[-1].lower()

        artifacts: dict[str, bytes] = {}
        for n in names:
            if n.startswith(f"{ARTIFACTS_DIR}/") and not n.endswith("/"):
                artifacts[n[len(ARTIFACTS_DIR) + 1 :]] = zf.read(n)

    return site, blueprint_bytes, ext, artifacts
