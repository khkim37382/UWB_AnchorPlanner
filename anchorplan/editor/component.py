"""Streamlit custom component: AnchorPlan annotation editor.

Two modes:

  - dev:   import-time env `ANCHORPLAN_EDITOR_DEV=1` makes the component
           connect to a running Vite dev server (default
           http://localhost:3001). Live-reload + sourcemaps. Run

               cd anchorplan/editor/frontend
               npm run dev

           in a separate terminal.

  - prod:  default. Component loads from `frontend/dist/`, populated by
           `npm run build`. No dev-server dependency.

The component passes Python-side state in via keyword args:

    site_model_json      — JSON string of the current SiteModel
    blueprint_data_url   — data: URI of the blueprint bitmap (or None)

It returns a JSON string (the new SiteModel) when the user has made changes,
or the input string otherwise. Callers should `json.loads()` the result and
validate it with `SiteModel.model_validate(...)` before persisting.
"""
from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Final

import streamlit.components.v1 as components

from anchorplan.schema.site import SiteModel

_COMPONENT_NAME: Final = "anchorplan_editor"
_DEV_URL_DEFAULT: Final = "http://localhost:3001"

_FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"
_BUILD_DIR = _FRONTEND_DIR / "dist"


def _declare_component():
    """Pick dev URL vs. build path based on environment.

    Dev mode requires the Vite dev server to be running on the configured URL.
    Prod mode requires `npm run build` to have produced `frontend/dist/`.
    """
    dev = os.environ.get("ANCHORPLAN_EDITOR_DEV", "").strip() == "1"
    if dev:
        url = os.environ.get("ANCHORPLAN_EDITOR_DEV_URL", _DEV_URL_DEFAULT)
        return components.declare_component(_COMPONENT_NAME, url=url)

    if not _BUILD_DIR.exists():
        raise RuntimeError(
            "AnchorPlan editor frontend has not been built. "
            f"Either run `npm run build` in {_FRONTEND_DIR} or set "
            "ANCHORPLAN_EDITOR_DEV=1 and run `npm run dev`."
        )
    return components.declare_component(_COMPONENT_NAME, path=str(_BUILD_DIR))


_component_func = None


def _ensure_declared():
    global _component_func
    if _component_func is None:
        _component_func = _declare_component()
    return _component_func


def blueprint_bytes_to_data_url(blueprint_bytes: bytes, ext: str) -> str:
    """Encode raw image bytes (png/jpg/pdf) as a base64 data: URL."""
    ext = ext.lstrip(".").lower()
    mime = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "pdf": "application/pdf",
    }.get(ext, "application/octet-stream")
    b64 = base64.b64encode(blueprint_bytes).decode("ascii")
    return f"data:{mime};base64,{b64}"


def anchorplan_editor(
    site: SiteModel,
    blueprint_bytes: bytes | None = None,
    blueprint_ext: str = "png",
    width: int = 900,
    height: int = 600,
    key: str | None = None,
    simple_mode: bool = False,
) -> SiteModel:
    """Render the editor and return the (possibly edited) SiteModel.

    Parameters
    ----------
    site
        Current state of the SiteModel. Serialized to JSON for the React side.
    blueprint_bytes
        Raw image bytes for the blueprint background. None to omit (e.g.
        before the user has uploaded one).
    blueprint_ext
        Image extension — drives the data: URL MIME type.
    width / height
        Canvas size in pixels. Affects iframe height.
    key
        Streamlit component key. Pass a stable value per project.
    simple_mode
        Trim the toolbar to Select / Wall / Obstacle — the annotation-only
        toolset the training workbench uses.

    Returns
    -------
    SiteModel
        The model the user produced. Identical to `site` if there were no
        edits this run.
    """
    func = _ensure_declared()
    payload = site.model_dump_json()
    bp_url = (
        blueprint_bytes_to_data_url(blueprint_bytes, blueprint_ext)
        if blueprint_bytes
        else None
    )

    result_json = func(
        site_model_json=payload,
        blueprint_data_url=bp_url,
        width=width,
        height=height,
        simple_mode=simple_mode,
        default=payload,
        key=key,
    )

    if not result_json or result_json == payload:
        return site

    try:
        return SiteModel.model_validate_json(result_json)
    except Exception:
        # Editor returned malformed JSON or an invalid SiteModel; fall back
        # to the input rather than crashing the host app. The caller can
        # surface a toast / log.
        return site
