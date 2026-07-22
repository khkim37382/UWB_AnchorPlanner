"""Project tab — new / open / save .anchorproj."""
from __future__ import annotations

import io

import streamlit as st

from anchorplan.app import state as S
from anchorplan.persistence import ProjectFileError, load_project, save_project


def render() -> None:
    site = S.get_site(st.session_state)

    st.subheader("Project")

    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("New project", use_container_width=True):
            S.reset_project(st.session_state)
            st.success("Started a fresh project.")
            st.rerun()
    with col2:
        opened = st.file_uploader(
            "Open .anchorproj",
            type=["anchorproj", "zip"],
            label_visibility="collapsed",
            key="open_project_uploader",
        )
        if opened is not None and st.button(
            "Load uploaded project", use_container_width=True
        ):
            try:
                tmp_path = io.BytesIO(opened.read())
                # `load_project` expects a Path; write to /tmp first so the
                # zipfile module's seek/tell semantics work cleanly.
                import tempfile

                with tempfile.NamedTemporaryFile(
                    suffix=".anchorproj", delete=False
                ) as f:
                    f.write(tmp_path.getvalue())
                    tmp_filename = f.name
                site2, bp, ext, _artifacts = load_project(tmp_filename)
                S.reset_project(st.session_state)
                S.set_site(st.session_state, site2)
                S.set_blueprint(st.session_state, bp, ext)
                st.success(f"Loaded {site2.project_name!r}")
                st.rerun()
            except ProjectFileError as e:
                st.error(f"Could not open project: {e}")

    with col3:
        if st.button("Save .anchorproj", use_container_width=True, type="primary"):
            blueprint_bytes, blueprint_ext = S.get_blueprint(st.session_state)
            if blueprint_bytes is None:
                # Streamlit will still let us save, but warn the user that the
                # archive will have an empty blueprint slot.
                st.warning(
                    "No blueprint uploaded — saving an empty image inside the archive."
                )
                blueprint_bytes = b""
                blueprint_ext = "png"
            try:
                import tempfile

                with tempfile.NamedTemporaryFile(
                    suffix=".anchorproj", delete=False
                ) as f:
                    tmp_path = f.name
                out = save_project(site, blueprint_bytes, blueprint_ext, tmp_path)
                with open(out, "rb") as f:
                    st.download_button(
                        "Download .anchorproj",
                        data=f.read(),
                        file_name=f"{_sanitize(site.project_name)}.anchorproj",
                        mime="application/zip",
                        use_container_width=True,
                    )
            except Exception as e:  # pragma: no cover — UI surface only
                st.error(f"Save failed: {e}")

    st.divider()

    # ---- Project metadata --------------------------------------------------
    st.markdown("### Project metadata")
    col1, col2, col3 = st.columns(3)
    with col1:
        name = st.text_input("Project name", value=site.project_name)
        if name != site.project_name:
            S.set_site(st.session_state, site.model_copy(update={"project_name": name}))
    with col2:
        units = st.selectbox(
            "Units",
            options=["m", "ft"],
            index=0 if site.units == "m" else 1,
        )
        if units != site.units:
            S.set_site(st.session_state, site.model_copy(update={"units": units}))
    with col3:
        st.text_input(
            "Schema version", value=str(site.schema_version), disabled=True
        )

    # ---- Current state quick stats ----------------------------------------
    st.markdown("### Current state")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Tracking zones", len(site.tracking_zones))
    col2.metric("Walls", len(site.walls))
    col3.metric("Obstacles", len(site.obstacles))
    col4.metric(
        "Mount points",
        len(site.columns) + len(site.manual_candidates),
    )

    opt = S.get_optimization(st.session_state)
    if opt is not None and opt.evaluation is not None:
        st.markdown("### Last optimization")
        col1, col2, col3 = st.columns(3)
        col1.metric("Anchors", opt.evaluation.num_anchors)
        col2.metric(
            "Cost",
            f"{opt.evaluation.total_cost:.0f} {opt.evaluation.currency}",
        )
        col3.metric(
            "Pass rate",
            f"{opt.evaluation.overall_pass_pct:.1f}%",
            delta="passing" if opt.evaluation.passes_site else "failing",
            delta_color="normal" if opt.evaluation.passes_site else "inverse",
        )


def _sanitize(name: str) -> str:
    """Make a project name filesystem-safe for the download filename."""
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name) or "project"
