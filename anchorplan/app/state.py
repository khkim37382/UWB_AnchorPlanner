"""Typed wrappers around `st.session_state`.

Centralizes the keys so tabs don't drift on naming. Each function takes
the `st.session_state` mapping as its first argument so tabs can be unit-
tested without a live Streamlit runtime.
"""
from __future__ import annotations

from typing import Any

from anchorplan.cv import ProposedWall, VisionConfig, config_from_env
from anchorplan.optimize import OptimizationResult
from anchorplan.schema import (
    Blueprint,
    HardwareProfile,
    MaterialLibrary,
    Point2D,
    ReferencePoint,
    Scale,
    ScaleLine,
    SiteModel,
    Tag,
    TrackingZone,
    load_hardware_profile,
    load_material_library,
)
from anchorplan.validate import MCValidationResult

# Stable session_state keys
KEY_SITE = "anchorplan.site"
KEY_BLUEPRINT_BYTES = "anchorplan.blueprint_bytes"
KEY_BLUEPRINT_EXT = "anchorplan.blueprint_ext"
KEY_PROPOSED_WALLS = "anchorplan.proposed_walls"
KEY_OPTIMIZATION = "anchorplan.optimization"
KEY_MC_VALIDATION = "anchorplan.mc_validation"
KEY_HARDWARE = "anchorplan.hardware"
KEY_MATERIALS = "anchorplan.materials"
KEY_VISION_CFG = "anchorplan.vision_cfg"
KEY_VISION_CFG2 = "anchorplan.vision_cfg2"
# Bumped whenever the SiteModel is replaced by a non-editor action (load /
# new project / detection accept). The Annotate editor keys off this so it
# remounts and re-reads the fresh model instead of replaying its last
# (now stale) component value — which would otherwise clobber e.g. a loaded
# project's scale back to the editor's defaults.
KEY_EDITOR_NONCE = "anchorplan.editor_nonce"


def default_site() -> SiteModel:
    """Empty starter SiteModel — enough to mount the editor."""
    return SiteModel(
        project_name="Untitled Project",
        units="m",
        blueprint=Blueprint(
            image_filename="blueprint.png",
            scale=Scale(
                real_per_px=0.05,
                scale_line=ScaleLine(
                    x1=0, y1=0, x2=100, y2=0, real_distance=5.0
                ),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="tz_main",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=20, y=0),
                    Point2D(x=20, y=15),
                    Point2D(x=0, y=15),
                ],
                mount_height_default_m=3.0,
            )
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW corner"),
    )


def ensure_initialized(ss: Any) -> None:
    """Populate any missing session_state keys with their defaults.

    Idempotent — safe to call on every script run.
    """
    if KEY_SITE not in ss:
        ss[KEY_SITE] = default_site()
    if KEY_BLUEPRINT_BYTES not in ss:
        ss[KEY_BLUEPRINT_BYTES] = None
    if KEY_BLUEPRINT_EXT not in ss:
        ss[KEY_BLUEPRINT_EXT] = "png"
    if KEY_PROPOSED_WALLS not in ss:
        ss[KEY_PROPOSED_WALLS] = None
    if KEY_OPTIMIZATION not in ss:
        ss[KEY_OPTIMIZATION] = None
    if KEY_MC_VALIDATION not in ss:
        ss[KEY_MC_VALIDATION] = None
    if KEY_HARDWARE not in ss:
        ss[KEY_HARDWARE] = load_hardware_profile()
    if KEY_MATERIALS not in ss:
        ss[KEY_MATERIALS] = load_material_library()
    if KEY_EDITOR_NONCE not in ss:
        ss[KEY_EDITOR_NONCE] = 0


def reset_project(ss: Any) -> None:
    """Clear every key — used by 'New project' + 'Open project' to avoid
    stale optimization / detection cache."""
    for k in (
        KEY_SITE,
        KEY_BLUEPRINT_BYTES,
        KEY_BLUEPRINT_EXT,
        KEY_PROPOSED_WALLS,
        KEY_OPTIMIZATION,
        KEY_MC_VALIDATION,
    ):
        ss.pop(k, None)
    ensure_initialized(ss)
    bump_editor_nonce(ss)


def invalidate_results(ss: Any) -> None:
    """Drop cached optimization + MC results. Call when the site model
    or settings change so users don't keep looking at stale numbers."""
    ss[KEY_OPTIMIZATION] = None
    ss[KEY_MC_VALIDATION] = None


# ---------------- typed getters/setters ----------------


def get_editor_nonce(ss: Any) -> int:
    return ss.get(KEY_EDITOR_NONCE, 0)


def bump_editor_nonce(ss: Any) -> None:
    """Force the Annotate editor to remount on the next render (so it re-reads
    the current SiteModel instead of replaying its last component value)."""
    ss[KEY_EDITOR_NONCE] = ss.get(KEY_EDITOR_NONCE, 0) + 1


def get_site(ss: Any) -> SiteModel:
    return ss[KEY_SITE]


def set_site(ss: Any, site: SiteModel) -> None:
    # Hash-based change detection so we only invalidate when truly different
    prev = ss.get(KEY_SITE)
    if prev is None or prev.model_dump() != site.model_dump():
        ss[KEY_SITE] = site
        invalidate_results(ss)


def get_blueprint(ss: Any) -> tuple[bytes | None, str]:
    return ss[KEY_BLUEPRINT_BYTES], ss[KEY_BLUEPRINT_EXT]


def set_blueprint(ss: Any, blueprint_bytes: bytes, ext: str) -> None:
    ss[KEY_BLUEPRINT_BYTES] = blueprint_bytes
    ss[KEY_BLUEPRINT_EXT] = ext
    ss[KEY_PROPOSED_WALLS] = None  # stale detection on new image


def get_proposed_walls(ss: Any) -> list[ProposedWall] | None:
    return ss[KEY_PROPOSED_WALLS]


def set_proposed_walls(ss: Any, walls: list[ProposedWall] | None) -> None:
    ss[KEY_PROPOSED_WALLS] = walls


def get_optimization(ss: Any) -> OptimizationResult | None:
    return ss[KEY_OPTIMIZATION]


def set_optimization(ss: Any, result: OptimizationResult | None) -> None:
    ss[KEY_OPTIMIZATION] = result
    # New optimization invalidates the prior MC validation
    ss[KEY_MC_VALIDATION] = None


def get_mc_validation(ss: Any) -> MCValidationResult | None:
    return ss[KEY_MC_VALIDATION]


def set_mc_validation(ss: Any, result: MCValidationResult | None) -> None:
    ss[KEY_MC_VALIDATION] = result


def get_hardware(ss: Any) -> HardwareProfile:
    return ss[KEY_HARDWARE]


def get_materials(ss: Any) -> MaterialLibrary:
    return ss[KEY_MATERIALS]


def get_vision_config(ss: Any) -> VisionConfig:
    """AI-detection provider config. Defaults from environment; the
    Annotate tab's AI settings panel overrides it for the session.
    Deliberately NOT persisted into .anchorproj — keys stay out of
    project files."""
    cfg = ss.get(KEY_VISION_CFG)
    if cfg is None:
        cfg = config_from_env()
        ss[KEY_VISION_CFG] = cfg
    return cfg


def set_vision_config(ss: Any, cfg: VisionConfig) -> None:
    ss[KEY_VISION_CFG] = cfg


def get_vision_config2(ss: Any) -> VisionConfig | None:
    """Optional second provider for consensus mode — None when disabled."""
    return ss.get(KEY_VISION_CFG2)


def set_vision_config2(ss: Any, cfg: VisionConfig | None) -> None:
    ss[KEY_VISION_CFG2] = cfg
