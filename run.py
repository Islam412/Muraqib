#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
import threading
import time
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
BIN = "Scripts" if os.name == "nt" else "bin"
PY = VENV / BIN / ("python.exe" if os.name == "nt" else "python")
PORT = int(os.environ.get("APP_PORT", "8000"))
HOST = os.environ.get("APP_HOST", "127.0.0.1")
REQS = ROOT / "requirements.txt"
MIN_PY = (3, 10)


def _print(msg: str) -> None:
    print(msg, flush=True)


def _in_venv() -> bool:
    return getattr(sys, "base_prefix", sys.prefix) != sys.prefix or bool(os.environ.get("VIRTUAL_ENV"))


def _venv_python() -> Path | None:
    candidates = [PY]
    if os.name != "nt":
        candidates.append(VENV / "bin" / "python3")
        candidates.append(VENV / "bin" / "python")
    else:
        candidates.append(VENV / "Scripts" / "python")
    for p in candidates:
        if p.exists():
            return p
    return None


def _version_ok(cmd: list[str]) -> bool:
    try:
        out = subprocess.check_output(cmd + ["-c", "import sys; print(sys.version_info[:2] >= (3,10))"], text=True, timeout=10).strip()
        return out == "True"
    except Exception:
        return False


def _system_python_cmd() -> list[str]:
    candidates: list[list[str]] = []
    # prefer current interpreter if it meets version
    if sys.executable:
        candidates.append([sys.executable])
    if os.name == "nt":
        if shutil.which("py"):
            candidates.append(["py", "-3"])
        if shutil.which("python"):
            candidates.append(["python"])
        if shutil.which("python3"):
            candidates.append(["python3"])
    else:
        for name in ("python3", "python"):
            p = shutil.which(name)
            if p:
                candidates.append([p])

    for cmd in candidates:
        if _version_ok(cmd):
            return cmd
    raise RuntimeError("Python 3.10+ is required but was not found. Install Python 3.10+ and retry.")


def _run(cmd: list[str]) -> None:
    subprocess.check_call(cmd)


def _pip_works(py: Path) -> bool:
    try:
        subprocess.check_call([str(py), "-m", "pip", "--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _ensure_pip(py: Path) -> None:
    if _pip_works(py):
        return
    _print("pip not found in environment; bootstrapping ensurepip...")
    try:
        _run([str(py), "-m", "ensurepip", "--upgrade"])
    except Exception:
        # last resort: try system python to bootstrap via get-pip is risky; surface clear error
        pass
    if not _pip_works(py):
        raise RuntimeError(
            "pip is not available in the virtual environment. On Debian/Ubuntu install: sudo apt install python3-venv python3-pip"
        )


def ensure_venv() -> Path:
    py = _venv_python()

    # If we're already inside a venv, use it.
    if not py and _in_venv():
        py = Path(sys.executable)
        _print("Using active virtual environment.")

    # Recreate broken venv (common when folder moved between systems)
    if py and not _version_ok([str(py)]):
        _print("Existing .venv is broken or uses wrong Python; recreating...")
        try:
            shutil.rmtree(VENV)
        except Exception:
            pass
        py = None

    if not py:
        _print("Creating virtual environment (.venv)...")
        try:
            venv.create(VENV, with_pip=True)
        except Exception as e:
            _print(f"venv creation failed ({e}); trying virtualenv...")
            base = _system_python_cmd()
            _run(base + ["-m", "pip", "install", "--user", "virtualenv"])
            _run(base + ["-m", "virtualenv", str(VENV)])
        py = _venv_python()
        if not py:
            raise RuntimeError("Virtual environment was created but Python executable was not found.")

    _ensure_pip(py)
    _pip_install_if_needed(py)
    return py


def _reqs_stamp(py: Path) -> Path:
    # store stamp inside venv
    venv_root = py.parent.parent if py.parent.name in ("Scripts", "bin") else VENV
    return venv_root / ".muraqib_deps_stamp"


def _pip_install_if_needed(py: Path) -> None:
    if not REQS.exists():
        return
    stamp = _reqs_stamp(py)
    reqs_hash = str(REQS.stat().st_mtime_ns) + ":" + str(REQS.stat().st_size) + ":" + sys.platform
    if stamp.exists():
        try:
            if stamp.read_text(encoding="utf-8").strip() == reqs_hash:
                return
        except Exception:
            pass
    _print("Installing dependencies (first run may take a minute)...")
    try:
        _run([str(py), "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"])
    except Exception:
        pass
    _run([str(py), "-m", "pip", "install", "-r", str(REQS)])
    try:
        stamp.write_text(reqs_hash, encoding="utf-8")
    except Exception:
        pass


def _is_muraqib_health(url: str) -> bool:
    try:
        import json
        import urllib.request

        with urllib.request.urlopen(url, timeout=1.5) as r:
            if not (200 <= r.status < 500):
                return False
            data = json.loads(r.read().decode("utf-8", "ignore") or "{}")
            return str(data.get("name") or "") == "Muraqib"
    except Exception:
        return False


def _port_in_use(host: str, port: int) -> bool:
    import socket

    probe = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            return s.connect_ex((probe, int(port))) == 0
    except Exception:
        return False


def wait_for_server(url: str, timeout_s: float = 25.0) -> bool:
    try:
        import urllib.request
    except Exception:
        return False
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as r:
                if 200 <= r.status < 500:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


def open_browser_when_ready() -> None:
    url = f"http://{HOST}:{PORT}"
    wait_for_server(url + "/api/health", timeout_s=25)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> int:
    os.chdir(ROOT)
    url = f"http://{HOST}:{PORT}"
    # Windows allows multiple processes to bind the same port with SO_REUSEADDR,
    # which leaves stale workers and SQLite write locks behind. Never start a
    # second instance on a port that is already serving (or occupied).
    if _is_muraqib_health(url + "/api/health"):
        _print(f"Muraqib is already running on {url}; opening the existing instance.")
        try:
            webbrowser.open(url)
        except Exception:
            pass
        return 0
    if _port_in_use(HOST, PORT):
        _print(f"Port {PORT} is already in use by another process; stop it before starting Muraqib.")
        return 1
    py = ensure_venv()
    _print(f"Starting Muraqib on {url}")
    threading.Thread(target=open_browser_when_ready, daemon=True).start()
    cmd = [str(py), "-m", "uvicorn", "app.main:app", "--host", HOST, "--port", str(PORT)]
    try:
        return subprocess.call(cmd)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
