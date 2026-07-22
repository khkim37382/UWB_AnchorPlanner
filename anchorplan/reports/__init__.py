"""PDF report generation (matplotlib figures + ReportLab page layout).

Public API:
    from anchorplan.reports import generate_pdf

generate_pdf(site, hardware, materials, optimization, mc, blueprint_bytes,
             output_path) produces a 9-section deliverable: cover,
assumptions, annotated blueprint, p90 heatmap, worst-case + outage map,
anchor placement table, weak-zone summary, BOM/cost summary, installer
notes.
"""

from anchorplan.reports.pdf import generate_pdf

__all__ = ["generate_pdf"]
