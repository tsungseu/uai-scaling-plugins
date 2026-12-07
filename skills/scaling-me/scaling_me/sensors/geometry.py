# @file geometry.py
# @brief Project lidar points with camera geometry checks.
# @author Tsung XU
# @date 2026-10-23T20:39:53+08:00
import numpy as np
from .common import ReplayError


P = np.eye(4, dtype=np.float64)
P[:3, :3] = [[0, 1, 0], [-1, 0, 0], [0, 0, 1]]


def rigid(value, rounded=False, max_adjustment=1e-3):
    t = np.asarray(value, dtype=np.float64)
    if t.shape != (4, 4) or not np.isfinite(t).all() or not np.allclose(t[3], [0, 0, 0, 1], atol=1e-12, rtol=0):
        raise ReplayError('invalid homogeneous transform')
    t = t.copy(); delta = 0.0
    if rounded:
        u, _, vt = np.linalg.svd(t[:3, :3]); r = u @ vt
        delta = float(np.max(np.abs(r-t[:3, :3])))
        if np.linalg.det(t[:3, :3]) <= 0 or np.linalg.det(r) <= 0 or delta > max_adjustment:
            raise ReplayError('invalid rounded mounting')
        t[:3, :3] = r
    if not np.allclose(t[:3, :3].T @ t[:3, :3], np.eye(3), atol=1e-6, rtol=0) or abs(np.linalg.det(t[:3, :3])-1) > 1e-6:
        raise ReplayError('transform rotation is not SO(3)')
    return t, delta


def lidar_mount(value):
    """Hash-pinned M18-12 diagnostic amendment: max 1e-5 polar adjustment.

    The source R is not exactly rigid (orthogonality defect 1.87235e-5).
    Preserve the source bytes; explicitly report the 9.38625e-6 correction.
    This is not permission to repair arbitrary camera calibration.
    """
    return rigid(value, rounded=True, max_adjustment=1e-5)
