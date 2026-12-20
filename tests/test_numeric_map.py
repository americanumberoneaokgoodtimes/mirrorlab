"""numeric_map keeps the matrix library to one thread per task while our own pool provides the parallelism."""

import numpy as np
import pytest


def test_results_and_order_are_those_of_a_plain_map(M):
    assert M.numeric_map(lambda i: i * i, range(50)) == [i * i for i in range(50)]


def test_blas_is_held_to_one_thread_inside_and_restored_after(M):
    threadpoolctl = pytest.importorskip("threadpoolctl")

    def blas_threads():
        return [m["num_threads"] for m in threadpoolctl.threadpool_info() if m["user_api"] == "blas"]

    before = blas_threads()
    seen = M.numeric_map(lambda _: blas_threads(), range(4))
    assert all(set(s) == {1} for s in seen), seen
    assert blas_threads() == before


def test_it_works_without_threadpoolctl(M, monkeypatch):
    monkeypatch.setattr(M, "_blas_limits", None)
    a = np.arange(12.0).reshape(3, 4)
    assert [float(x.sum()) for x in M.numeric_map(lambda i: a[i] @ a[i].T, range(3))] == [14.0, 126.0, 366.0]


def test_the_installer_lists_threadpoolctl_as_optional(M):
    assert any("threadpoolctl" in mods for mods, _req in M._OPTIONAL_DEPS)
