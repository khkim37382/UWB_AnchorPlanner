"""CV-assisted blueprint annotation.

Two detection paths:

  - **Hybrid (preferred)**: a vision LLM (`vision_detect`) reads the
    drawing semantically — walls, obstacle types, labels, dimension
    annotations, the floor polygon — and `fuse` snaps its geometry to
    the pixel-precise Hough segments from `wall_detect`. Needs an
    OpenAI-compatible API key (OpenAI / xAI Grok / custom endpoint).
  - **CV-only (fallback)**: Canny + Hough walls, rectangle obstacles,
    tesseract OCR labels, bounding-box tracking zone. Works offline.

`scale_estimate` turns dimension annotations into a meters-per-pixel
proposal, replacing the manual scale-line click.

Output flows into `SiteModel` via the Annotate tab's review panel.
"""

from anchorplan.cv.autocrop import (
    AutoCropParams,
    CropBox,
    crop_to_png,
    detect_plan_region,
)
from anchorplan.cv.fuse import (
    TYPE_MATERIALS,
    FusedWall,
    FusionResult,
    fuse,
    merge_visions,
    offset_fusion,
)
from anchorplan.cv.label_llm import classify_labels_llm
from anchorplan.cv.labels import Classification, classify_rectangle
from anchorplan.cv.pdf_render import pdf_page_count, render_pdf_to_png
from anchorplan.cv.rect_detect import (
    ProposedRectangle,
    detect_rectangles_image,
    find_rectangles,
    rect_contains,
)
from anchorplan.cv.scale_estimate import (
    ScaleCandidate,
    ScaleEstimate,
    estimate_scale,
    parse_dimension_text,
)
from anchorplan.cv.simplify import (
    SimplifyParams,
    SimplifyResult,
    simplify_drawing,
)
from anchorplan.cv.tracking_zone import infer_tracking_zone
from anchorplan.cv.vision_detect import (
    PROVIDER_PRESETS,
    VisionConfig,
    VisionDetection,
    VisionUnavailable,
    config_from_env,
    detect_with_vision,
    test_connection,
)
from anchorplan.cv.wall_detect import (
    ProposedWall,
    WallDetectParams,
    dedupe_walls,
    detect_walls,
    drop_short_walls,
    filter_solid_walls,
    merge_collinear_runs,
)

__all__ = [
    "AutoCropParams",
    "Classification",
    "CropBox",
    "FusedWall",
    "FusionResult",
    "PROVIDER_PRESETS",
    "ProposedRectangle",
    "ProposedWall",
    "ScaleCandidate",
    "ScaleEstimate",
    "SimplifyParams",
    "SimplifyResult",
    "TYPE_MATERIALS",
    "VisionConfig",
    "VisionDetection",
    "VisionUnavailable",
    "WallDetectParams",
    "classify_labels_llm",
    "classify_rectangle",
    "config_from_env",
    "crop_to_png",
    "dedupe_walls",
    "detect_plan_region",
    "detect_rectangles_image",
    "drop_short_walls",
    "detect_walls",
    "detect_with_vision",
    "estimate_scale",
    "filter_solid_walls",
    "find_rectangles",
    "fuse",
    "infer_tracking_zone",
    "merge_collinear_runs",
    "merge_visions",
    "rect_contains",
    "offset_fusion",
    "parse_dimension_text",
    "pdf_page_count",
    "render_pdf_to_png",
    "simplify_drawing",
    "test_connection",
]
