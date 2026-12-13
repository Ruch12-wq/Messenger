"""Install dependencies in an isolated environment and launch Messenger."""
import argparse
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import venv

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def configure_console_encoding():
    """Allow Ukrainian status messages to work in older Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def prepare(component):
    if not PYTHON.exists():
        print("Створення віртуального середовища…", flush=True)
        venv.EnvBuilder(with_pip=True).create(ENV)
    requirements = ROOT / "requirements.txt" if component == "all" else ROOT / component / "requirements.txt"
    # Include nested requirement files and interpreter identity in the cache.
    digest = hashlib.sha256()
    for path in (ROOT / "requirements.txt", ROOT / "frontend/requirements.txt", ROOT / "backend/requirements.txt", ENV / "pyvenv.cfg"):
        digest.update(path.read_bytes())
    digest.update(component.encode())
    fingerprint = digest.hexdigest()
    marker = ENV / f".dependencies-{component}"
    if marker.is_file() and marker.read_text() == fingerprint:
        return
    print("Перевірка та встановлення залежностей…", flush=True)
    subprocess.run(
        [str(PYTHON), "-m", "pip", "install", "-r", str(requirements)],
        cwd=ROOT, check=True,
    )
    marker.write_text(fingerprint)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def frontend_environment():
    """Return an environment that lets a venv-based Tkinter find Tcl/Tk.

    Some Windows Python installations do not pass their Tcl/Tk library paths
    through to virtual environments.  Tkinter then fails at startup even when
    Tcl/Tk is installed alongside the base interpreter.
    """
    env = os.environ.copy()
    if os.name != "nt":
        return env

    base = Path(sys.base_prefix)
    config = ENV / "pyvenv.cfg"
    if config.is_file():
        for line in config.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip().lower() == "home":
                base = Path(value.strip())
                break
    tcl = base / "tcl"
    tcl_library = tcl / "tcl8.6"
    tk_library = tcl / "tk8.6"
    if tcl_library.is_dir() and tk_library.is_dir():
        env["TCL_LIBRARY"] = str(tcl_library)
        env["TK_LIBRARY"] = str(tk_library)
    return env


def wait_for_backend(process):
    # Read the same .env and defaults as the backend, using its environment.
    config = subprocess.check_output(
        [str(PYTHON), "-c", "from dotenv import load_dotenv; import os, json; "
         "load_dotenv('.env'); print(json.dumps([os.getenv('HOST', 'localhost'), "
         "int(os.getenv('PORT', '8765'))]))"], cwd=ROOT, text=True,
    )
    import json
    host, port = json.loads(config)
    if host in ("0.0.0.0", "::"):
        host = "localhost"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Backend завершився до запуску інтерфейсу. Перевірте повідомлення сервера.")
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Backend не запустився протягом 20 секунд.")


def build_exe(internet=False):
    """Build the standalone Windows client and embedded local server."""
    if os.name != "nt":
        raise RuntimeError("Для збірки Telegraph.exe запустіть команду у Windows.")
    name = "Telegraph-Internet" if internet else "Telegraph"
    script = "internet_desktop.py" if internet else "desktop.py"
    prepare("all")
    subprocess.run(
        [str(PYTHON), "-m", "pip", "install", "pyinstaller>=6.11,<7"],
        cwd=ROOT, check=True,
    )
    subprocess.run(
        [
            str(PYTHON), "-m", "PyInstaller", "--onefile", "--windowed",
            "--name", name, "--noconfirm", "--noupx", "--specpath", "build",
            "--add-data", f"{ROOT / 'frontend' / 'translation' / '*.json'};frontend/translation",
            "--collect-submodules", "websockets", "--collect-submodules", "dns",
            str(ROOT / script),
        ],
        cwd=ROOT, check=True, env=frontend_environment(),
    )
    print(f"Готово: {ROOT / 'dist' / (name + '.exe')}")


def main():
    configure_console_encoding()
    parser = argparse.ArgumentParser(description="Messenger: автоматичне встановлення бібліотек і запуск")
    parser.add_argument("component", nargs="?", choices=("all", "frontend", "backend", "build", "internet", "build-internet"), default="all",
                        help="internet — чат за кодом, build-internet — зібрати Telegraph-Internet.exe")
    parser.add_argument("--install-only", action="store_true", help="лише встановити залежності")
    args = parser.parse_args()
    processes = []
    try:
        if args.component in ("build", "build-internet"):
            build_exe(args.component == "build-internet")
            return 0
        if args.component == "internet":
            prepare("all")
            if args.install_only:
                return 0
            return subprocess.call([str(PYTHON), "internet_desktop.py"], cwd=ROOT, env=frontend_environment())
        prepare(args.component)
        if args.install_only:
            return 0
        if args.component == "all":
            mode = subprocess.check_output(
                [str(PYTHON), "-c", "from dotenv import load_dotenv; import os; "
                 "load_dotenv('.env'); print('mongo' if (os.getenv('MONGO_URI') or "
                 "os.getenv('MONGODB_URI')) and os.getenv('MESSENGER_TRANSPORT') != 'websocket' else 'websocket')"],
                cwd=ROOT, text=True,
            ).strip()
            if mode == "mongo":
                args.component = "frontend"
        if args.component in ("all", "backend"):
            server = subprocess.Popen([str(PYTHON), "-m", "backend.server"], cwd=ROOT)
            processes.append(server)
            if args.component == "backend":
                return server.wait()
            wait_for_backend(server)
        client = subprocess.Popen(
            [str(PYTHON), "-m", "frontend.main"],
            cwd=ROOT,
            env=frontend_environment(),
        )
        processes.append(client)
        while client.poll() is None:
            if args.component == "all" and server.poll() is not None:
                raise RuntimeError("Backend несподівано завершив роботу.")
            time.sleep(0.2)
        return client.returncode
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Помилка: {exc}", file=sys.stderr)
        return 1
    finally:
        for process in reversed(processes):
            stop(process)


if __name__ == "__main__":
    sys.exit(main())
