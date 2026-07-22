"""pc3d — the 3D geometry + physics layer for the point-cloud planner.

The *algorithm* is the blueprint one: this package reuses
``anchorplan.optimize`` (greedy construction → local-search refine → N-1
redundancy) and ``anchorplan.optimize.evaluate_layout`` **verbatim**. The only
thing that changes is the geometry layer that fills the ``PhysicsTable``:

  - blueprint: 2D Hough walls → ``traverse_path`` tests line-of-sight by 2D
    segment intersection; coverage is a 2D grid at tag height.
  - point cloud: the raw scan is voxelized into a 3D occupancy grid; LOS is a
    3D ray-march through that grid; anchors mount on real scanned surfaces and
    the coverage grid is a true 3D volume capped by a synthesized roof.

So ``evaluate_layout`` / ``greedy_construct`` / ``local_search`` /
``patch_for_redundancy`` are imported and called unchanged — we just hand them
a ``PhysicsTable`` built from voxel LOS instead of one built from walls.
"""
