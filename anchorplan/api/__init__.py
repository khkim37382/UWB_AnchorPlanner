"""Thin HTTP API over the AnchorPlan backend.

This package is ADDITIVE. It imports and calls the existing backend
functions (optimize, load_project, run_preflight, ...) without changing
any algorithm. It exists so the new React front-end (`web/`) can drive
the exact same physics/optimizer code the Streamlit app used.
"""
