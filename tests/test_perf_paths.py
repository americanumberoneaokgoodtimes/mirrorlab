"""The faster numeric paths must agree with the straightforward versions they replaced."""
import numpy as np


def _reference_solve(G, rhs):
    return np.linalg.solve(G.astype(np.float64), rhs.astype(np.float64)[:, :, None])[:, :, 0]


def _pack(G, k):
    return np.stack([G[:, i, j] for i in range(k) for j in range(i, k)], axis=1).astype(np.float32)


def test_packed_cholesky_matches_lu_on_spd_batches(M):
    rng = np.random.default_rng(5)
    for k in (1, 2, 3, 6):
        n = 400
        B = rng.normal(size=(n, k, k)).astype(np.float32)
        G = B @ B.transpose(0, 2, 1) + 0.5 * np.eye(k, dtype=np.float32)
        rhs = rng.normal(size=(n, k)).astype(np.float32) * 50
        got = M._spd_solve_packed(_pack(G, k), np.zeros(n, np.float32), rhs, k)
        want = _reference_solve(G, rhs)
        assert got.shape == (n, k) and got.dtype == np.float32
        assert np.abs(got - want).max() <= 2e-3 * max(1.0, np.abs(want).max()), k


def test_regularised_weight_gram_is_solved_like_the_refit_does(M):
    """Huber weights at the floor (a pixel that is all outliers) give a tiny Gram; the regulariser keeps it solvable."""
    rng = np.random.default_rng(6)
    T, k, n = 60, 5, 300
    Q = np.linalg.qr(rng.normal(size=(T, k)))[0].astype(np.float32)
    W = rng.uniform(1e-4, 1.0, size=(n, T)).astype(np.float32)
    W[:10] = 1e-4  # nearly all-outlier pixels
    G = np.einsum("nt,ti,tj->nij", W, Q, Q).astype(np.float32)
    reg = (1e-4 * np.trace(G, axis1=1, axis2=2) + 1e-6).astype(np.float32)
    rhs = rng.normal(size=(n, k)).astype(np.float32)
    got = M._spd_solve_packed(_pack(G, k), reg, rhs, k)
    want = _reference_solve(G + reg[:, None, None] * np.eye(k, dtype=np.float32), rhs)
    assert np.isfinite(got).all()
    assert np.abs(got - want).max() <= 1e-2 * max(1.0, np.abs(want).max())


def test_ialm_result_is_deterministic_and_low_rank_plus_sparse(M):
    rng = np.random.default_rng(7)
    p, n = 4000, 40
    low = (rng.uniform(40, 200, (p, 2)) @ rng.uniform(0.5, 1.5, (2, n))).astype(np.float32) / 2
    sparse = np.zeros((p, n), np.float32)
    sparse[rng.random((p, n)) < 0.03] = 80
    X = low + sparse
    L1, S1 = M.rpca_ialm(X, lmbda=1 / np.sqrt(p), max_iter=24)
    L2, S2 = M.rpca_ialm(X, lmbda=1 / np.sqrt(p), max_iter=24)
    assert np.array_equal(L1, L2) and np.array_equal(S1, S2)
    assert np.abs(L1 - low).mean() < 3.0
