"""denoise_app — clean a scanned point cloud, then look at what was removed.

Load a ``.las`` / ``.laz`` scan, strip the noise (statistical outlier removal —
position-preserving, so surviving points keep their exact scanned coordinates),
write the cleaned cloud back out, and open an interactive 3D viewer that can
overlay the original so you can see precisely which points were dropped.

No geometry is reconstructed: the point cloud in, a cleaner point cloud out.
"""
from .denoise import DenoiseParams, DenoiseResult, denoise, run

__all__ = ["DenoiseParams", "DenoiseResult", "denoise", "run"]
