"""Streamlit app shell — six-tab interactive workflow.

Entry point: `streamlit run anchorplan/app/main.py`

Tabs (each in its own module under `tabs/`):
  - Project: new / open / save .anchorproj
  - Annotate: blueprint upload + CV wall detection + the React/Konva editor
  - Settings: accuracy targets, visibility mode, redundancy, spacings
  - Optimize: pre-flight + run optimization
  - Results: anchor table + heatmap + weak zones + MC validation
  - Export: .anchorproj + CSV downloads (PDF lands in Phase 14)
"""
