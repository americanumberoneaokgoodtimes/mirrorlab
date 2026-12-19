"""T3.4: the B2 strain map includes the cross terms, so pure du/dy shear is visible."""

import numpy as np


def test_horizontal_shear_boundary_is_a_ridge(M):
    h, w = 60, 80
    flow = np.zeros((h, w, 2), np.float32)
    flow[: h // 2, :, 0] = 6.0   # top half moves right
    flow[h // 2:, :, 0] = -6.0   # bottom half moves left
    s = M.flow_strain_magnitude(flow)
    old = np.hypot(
        M.cv2.Sobel(flow[:, :, 0], M.cv2.CV_32F, 1, 0, ksize=3),
        M.cv2.Sobel(flow[:, :, 1], M.cv2.CV_32F, 0, 1, ksize=3),
    )
    interior = (slice(5, h - 5), slice(5, w - 5))
    assert old[interior].max() < 1e-3  # the old formula sees nothing here
    rows = np.where(s[interior].max(axis=1) > 0.5 * s[interior].max())[0] + 5
    assert len(rows) and all(abs(int(r) - h // 2) <= 2 for r in rows)
    assert s[interior][:, :].max() > 10.0
    assert s[10, 40] < 1e-3 and s[50, 40] < 1e-3  # flat regions stay quiet


def test_divergence_alone_is_unchanged(M):
    h, w = 40, 40
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    flow = np.stack([0.1 * xx, 0.1 * yy], axis=2)  # pure expansion: du/dx = dv/dy = 0.1
    s = M.flow_strain_magnitude(flow)
    assert abs(float(s[20, 20]) - 8 * 0.1 * np.sqrt(2)) < 1e-3  # Sobel ksize 3 gain is 8
