"""T1.4: concurrent callers must wait for the GPU self-test, not read a half-initialised state."""

import threading
import time


def test_kernel_enabled_waits_for_self_test(M, monkeypatch):
    helper = M.VulkanHelper()
    release = threading.Event()

    def fake_start():
        helper._proc = object()  # truthy: lets ensure_started proceed to the self-test
        helper._set(backend="vulkan-termux", status="self-testing")

    def fake_self_test():
        release.wait(5)
        with helper._state_lock:
            helper._state["kernels"]["b4post"] = {"enabled": True}
        helper._set(status="ready")

    monkeypatch.setattr(helper, "_start_locked", fake_start)
    monkeypatch.setattr(helper, "_self_test", fake_self_test)
    monkeypatch.setattr(helper, "_shm_setup", lambda d: None)
    monkeypatch.setattr(helper, "close", lambda: None)

    first = threading.Thread(target=helper.ensure_started)
    first.start()
    time.sleep(0.2)  # the first caller is now inside the self-test

    results = []
    second = threading.Thread(target=lambda: results.append(helper.kernel_enabled("b4post")))
    second.start()
    time.sleep(0.2)
    assert results == [], "kernel_enabled returned before the self-test finished"
    assert not helper._ready.is_set()

    release.set()
    first.join(5)
    second.join(5)
    assert results == [True]
    assert helper.status()["status"] == "ready"


def test_vulkan_loader_prefers_android_then_desktop(M, monkeypatch, tmp_path):
    android = tmp_path / "libvulkan.so"
    desktop = tmp_path / "libvulkan.so.1"
    monkeypatch.setattr(M, "ANDROID_VULKAN_LOADER", android)
    monkeypatch.setattr(M, "DESKTOP_VULKAN_LOADERS", (desktop,))
    monkeypatch.setattr("ctypes.util.find_library", lambda name: None)
    assert M.find_vulkan_loader() == (None, False)
    desktop.write_bytes(b"x")
    assert M.find_vulkan_loader() == (desktop, False)
    android.write_bytes(b"x")
    assert M.find_vulkan_loader() == (android, True)


def test_vulkan_loader_falls_back_to_ctypes_lookup(M, monkeypatch, tmp_path):
    monkeypatch.setattr(M, "ANDROID_VULKAN_LOADER", tmp_path / "none")
    monkeypatch.setattr(M, "DESKTOP_VULKAN_LOADERS", ())
    monkeypatch.setattr("ctypes.util.find_library", lambda name: "libvulkan.so.1")
    loader, is_android = M.find_vulkan_loader()
    assert str(loader) == "libvulkan.so.1" and is_android is False


def test_startup_error_still_marks_ready(M, monkeypatch):
    helper = M.VulkanHelper()

    def boom():
        raise RuntimeError("no gpu")

    monkeypatch.setattr(helper, "_start_locked", boom)
    monkeypatch.setattr(helper, "close", lambda: None)
    assert helper.kernel_enabled("b4post") is False
    assert helper._ready.is_set()
    assert "no gpu" in helper.status()["status"]
