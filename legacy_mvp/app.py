\
from __future__ import annotations

import io
from pathlib import Path
import json

import streamlit as st
import pandas as pd
import numpy as np
from PIL import Image, ImageDraw
from shapely.geometry import Polygon

try:
    import fitz  # PyMuPDF
except Exception:
    fitz = None

from streamlit_drawable_canvas import st_canvas
from optimizer import optimize_anchors_greedy, anchor_measurements_from_reference


st.set_page_config(page_title="AnchorPlan MVP", layout="wide")

st.title("AnchorPlan MVP: Blueprint-to-UWB Anchor Layout")
st.caption("One-story factory anchor placement optimizer. Upload a blueprint, draw the tracking region and obstacles, then generate anchor locations.")


def load_uploaded_file(uploaded):
    if uploaded is None:
        return None

    suffix = Path(uploaded.name).suffix.lower()
    data = uploaded.read()

    if suffix == ".pdf":
        if fitz is None:
            st.error("PDF support requires PyMuPDF. Install with: pip install PyMuPDF")
            return None
        doc = fitz.open(stream=data, filetype="pdf")
        page = doc[0]
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        return img

    return Image.open(io.BytesIO(data)).convert("RGB")


def get_polygons_from_canvas(canvas_json, scale_real_per_px: float):
    """
    Convert canvas polygons/rectangles into real-world coordinate polygons.
    The first polygon is treated as the tracking area.
    Later polygons are treated as obstacles.
    """
    if not canvas_json or "objects" not in canvas_json:
        return None, []

    polygons = []

    for obj in canvas_json["objects"]:
        obj_type = obj.get("type")
        left = obj.get("left", 0)
        top = obj.get("top", 0)
        scale_x = obj.get("scaleX", 1)
        scale_y = obj.get("scaleY", 1)

        if obj_type == "rect":
            w = obj.get("width", 0) * scale_x
            h = obj.get("height", 0) * scale_y
            pts_px = [
                (left, top),
                (left + w, top),
                (left + w, top + h),
                (left, top + h),
            ]

        elif obj_type == "path":
            # Path support is intentionally basic. Rectangles are more reliable for MVP.
            continue

        elif obj_type == "polygon":
            pts = obj.get("points", [])
            pts_px = [
                ((p["x"] * scale_x) + left, (p["y"] * scale_y) + top)
                for p in pts
            ]

        else:
            continue

        pts_real = [(x * scale_real_per_px, y * scale_real_per_px) for x, y in pts_px]
        if len(pts_real) >= 3:
            poly = Polygon(pts_real)
            if poly.is_valid and poly.area > 0:
                polygons.append(poly)

    if not polygons:
        return None, []

    return polygons[0], polygons[1:]


def draw_results(base_img, tracking_poly, obstacles, selected, sample_points, visibility_counts, scale_real_per_px, required_visible):
    img = base_img.copy().convert("RGBA")
    overlay = Image.new("RGBA", img.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)

    def to_px(pt):
        return (pt[0] / scale_real_per_px, pt[1] / scale_real_per_px)

    # Coverage sample dots.
    if sample_points and visibility_counts:
        for p, vc in zip(sample_points, visibility_counts):
            x, y = to_px(p)
            if vc >= required_visible:
                color = (0, 170, 0, 90)
            elif vc >= max(1, required_visible - 1):
                color = (255, 190, 0, 120)
            else:
                color = (255, 0, 0, 130)
            r = 2
            draw.ellipse((x-r, y-r, x+r, y+r), fill=color)

    # Tracking boundary.
    if tracking_poly:
        pts = [to_px(p) for p in list(tracking_poly.exterior.coords)]
        draw.line(pts, fill=(0, 80, 255, 210), width=4)

    # Obstacles.
    for obs in obstacles:
        pts = [to_px(p) for p in list(obs.exterior.coords)]
        draw.polygon(pts, fill=(255, 0, 0, 70), outline=(255, 0, 0, 180))

    # Anchors.
    for idx, a in enumerate(selected, start=1):
        x, y = to_px((a.x, a.y))
        r = 9
        draw.ellipse((x-r, y-r, x+r, y+r), fill=(0, 0, 255, 255), outline=(255, 255, 255, 255), width=3)
        draw.text((x + 12, y - 8), f"A{idx}", fill=(0, 0, 255, 255))

    return Image.alpha_composite(img, overlay).convert("RGB")


with st.sidebar:
    st.header("1. Upload")
    uploaded = st.file_uploader("Upload blueprint image/PDF", type=["png", "jpg", "jpeg", "pdf"])

    st.header("2. Scale")
    st.write("Enter a known blueprint distance using two pixel coordinates.")
    st.caption("For MVP: use the image coordinates shown by your image viewer, or estimate. Later version should support click-to-scale.")
    x1 = st.number_input("Point 1 X px", value=100.0)
    y1 = st.number_input("Point 1 Y px", value=100.0)
    x2 = st.number_input("Point 2 X px", value=500.0)
    y2 = st.number_input("Point 2 Y px", value=100.0)
    real_distance = st.number_input("Real distance between those points", value=100.0, min_value=0.01)
    unit = st.selectbox("Unit", ["ft", "m"], index=0)

    pixel_distance = float(np.hypot(x2 - x1, y2 - y1))
    scale_real_per_px = real_distance / pixel_distance if pixel_distance > 0 else 1.0
    st.metric("Scale", f"{scale_real_per_px:.4f} {unit}/px")

    st.header("3. Optimizer settings")
    candidate_spacing = st.number_input(f"Candidate anchor spacing ({unit})", value=20.0, min_value=1.0)
    grid_spacing = st.number_input(f"Coverage grid spacing ({unit})", value=8.0, min_value=1.0)
    max_range = st.number_input(f"Max useful UWB range ({unit})", value=150.0, min_value=1.0)
    required_visible = st.number_input("Required visible anchors per point", value=4, min_value=3, max_value=8)
    gdop_threshold = st.number_input("GDOP threshold", value=4.0, min_value=0.1)
    max_anchors = st.number_input("Maximum anchors allowed", value=40, min_value=3, max_value=200)

    st.header("4. Reference corner")
    ref_x = st.number_input(f"Reference X ({unit})", value=0.0)
    ref_y = st.number_input(f"Reference Y ({unit})", value=0.0)

img = load_uploaded_file(uploaded)

if img is None:
    sample_path = Path(__file__).parent / "sample_factory_blueprint.png"
    if sample_path.exists():
        img = Image.open(sample_path).convert("RGB")
        st.info("No blueprint uploaded. Using the included sample blueprint.")
    else:
        st.warning("Upload a blueprint to start.")
        st.stop()

# Resize if huge for browser performance.
max_width = 1200
display_img = img.copy()
if display_img.width > max_width:
    ratio = max_width / display_img.width
    display_img = display_img.resize((max_width, int(display_img.height * ratio)))
    # Adjust scale because canvas coordinates are on resized image.
    # Original real/px * original_px/display_px = real/display_px
    scale_real_per_px = scale_real_per_px / ratio

st.subheader("Draw Input Geometry")
st.write(
    "Draw the **tracking region first**. Then draw obstacles/walls/machinery as additional shapes. "
    "Use rectangles/polygons. The first shape is treated as the tracking area."
)

canvas_result = st_canvas(
    fill_color="rgba(0, 100, 255, 0.15)",
    stroke_width=3,
    stroke_color="#0055ff",
    background_image=display_img,
    update_streamlit=True,
    height=display_img.height,
    width=display_img.width,
    drawing_mode=st.selectbox("Drawing mode", ["rect", "polygon", "transform"], index=0),
    key="canvas",
)

tracking_poly, obstacles = get_polygons_from_canvas(canvas_result.json_data, scale_real_per_px)

col1, col2 = st.columns([1, 1])

with col1:
    run = st.button("Run Anchor Optimization", type="primary")

with col2:
    st.write(f"Detected tracking area: {'yes' if tracking_poly else 'no'}")
    st.write(f"Detected obstacles: {len(obstacles)}")

if run:
    if tracking_poly is None:
        st.error("Draw the tracking area first. The first shape on the canvas is treated as the tracking polygon.")
        st.stop()

    with st.spinner("Optimizing anchor placement..."):
        result = optimize_anchors_greedy(
            tracking_polygon=tracking_poly,
            obstacles=obstacles,
            candidate_spacing=candidate_spacing,
            grid_spacing=grid_spacing,
            max_range=max_range,
            required_visible_anchors=int(required_visible),
            gdop_threshold=gdop_threshold,
            max_anchors=int(max_anchors),
        )

    if "error" in result:
        st.error(result["error"])
        st.stop()

    selected = result["selected"]

    st.subheader("Results")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Selected anchors", len(selected))
    m2.metric("Coverage", f"{result['coverage_pct']:.1f}%")
    m3.metric("Good GDOP area", f"{result['gdop_good_pct']:.1f}%")
    m4.metric("Sample points", result["total_sample_points"])

    annotated = draw_results(
        base_img=display_img,
        tracking_poly=tracking_poly,
        obstacles=obstacles,
        selected=selected,
        sample_points=result["sample_points"],
        visibility_counts=result["visibility_counts"],
        scale_real_per_px=scale_real_per_px,
        required_visible=int(required_visible),
    )

    st.image(annotated, caption="Green = covered, yellow/red = weak or uncovered, blue dots = selected anchors")

    rows = anchor_measurements_from_reference(
        selected,
        reference_origin=(ref_x, ref_y),
        x_axis_label=f"{unit} right/east",
        y_axis_label=f"{unit} down/south",
    )
    df = pd.DataFrame(rows)
    st.subheader("Anchor Placement Instructions")
    st.dataframe(df, use_container_width=True)

    csv = df.to_csv(index=False).encode("utf-8")
    st.download_button("Download anchor placement CSV", csv, "anchor_placement.csv", "text/csv")

    st.subheader("Important engineering note")
    st.info(
        "This is a planning estimate. Real UWB deployment still needs field validation because metal, pallets, people, "
        "antenna orientation, and multipath can change actual performance. Use this to create the first-pass deployment plan."
    )
