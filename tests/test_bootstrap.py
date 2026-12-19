"""Dependency bootstrap: a script run installs missing packages; an import never does."""
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _run_hiding(tmp_path, hidden, *args, env_extra=None):
    hide = tmp_path / "hide"
    hide.mkdir()
    (hide / "sitecustomize.py").write_text(
        "import importlib.util as u\n_o = u.find_spec\n"
        f"def find_spec(n, *a, **k):\n    return None if n == {hidden!r} else _o(n, *a, **k)\nu.find_spec = find_spec\n"
    )
    env = {**os.environ, "PYTHONPATH": str(hide), "OPENBLAS_CORETYPE": "ARMV8", **(env_extra or {})}
    return subprocess.run([sys.executable, str(REPO / "MirrorLab.py"), *args], capture_output=True, text=True, env=env, timeout=120)


def test_no_auto_install_flag_names_the_package_and_the_command(tmp_path):
    res = _run_hiding(tmp_path, "uvicorn", "--no-auto-install")
    assert res.returncode == 1
    assert "missing packages: uvicorn" in res.stderr and "pip install uvicorn" in res.stderr
    assert not (REPO / ".mirrorlab-venv").exists()


def test_env_var_turns_auto_install_off(tmp_path):
    res = _run_hiding(tmp_path, "uvicorn", env_extra={"MIRRORLAB_AUTO_INSTALL": "0"})
    assert res.returncode == 1 and "auto-install is off" in res.stderr


def test_importing_the_module_never_installs(M):
    # The session fixture imported MirrorLab as a module; the bootstrap is guarded by __main__.
    assert hasattr(M, "_bootstrap_dependencies")
    assert not (REPO / ".mirrorlab-venv").exists()


def test_missing_dependency_probe(M):
    assert M._missing_deps(((("numpy",), "numpy"),)) == []
    assert M._missing_deps(((("definitely_not_a_module_xyz",), "somepkg"),)) == ["somepkg"]
    assert M._missing_deps(((("numpy",), "numpy"), (("definitely_not_a_module_xyz",), "somepkg")), sys.executable) == ["somepkg"]
