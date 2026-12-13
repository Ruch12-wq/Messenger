"""Standalone Windows entry point. No pip, venv or system Python at runtime."""
import asyncio
import os
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv


@contextmanager
def local_server():
    from backend import server

    ready = Future()

    async def run():
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        try:
            await server.main(lambda: ready.set_result((loop, task)))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
            raise

    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(asyncio.run, run())
        loop, task = ready.result()
        try:
            yield
        finally:
            if not running.done():
                loop.call_soon_threadsafe(task.cancel)
            running.result()


def main():
    from contextlib import nullcontext

    directory = Path(sys.executable).parent
    load_dotenv(directory / ".env")
    data = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Telegraph"
    data.mkdir(parents=True, exist_ok=True)
    os.chdir(data)

    from frontend.Connection.login_and_register.key_generator import GenerateKey
    from frontend.interface.settings import UserSettings
    from frontend.interface.login_interface import LoginInterface

    GenerateKey.KEY_DIRECTORY = data / "keys"
    UserSettings.DIRECTORY = data / "settings"
    mongo = os.getenv("MONGO_URI") or os.getenv("MONGODB_URI")
    direct = mongo and os.getenv("MESSENGER_TRANSPORT") != "websocket"
    client_only = direct or "frontend" in sys.argv[1:]
    with nullcontext() if client_only else local_server():
        app = LoginInterface()
        if "--smoke-test" in sys.argv:
            import sounddevice
            from frontend.interface.interface import MessengerInterface
            from frontend.Connection.server_client import MessengerServerClient

            app.root.withdraw()
            app.toggle_language()
            app.root.update()
            if not client_only:
                client = MessengerServerClient()
                try:
                    client.open()
                finally:
                    client.close()
            app.root.destroy()
            return
        app.root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if "--smoke-test" in sys.argv:
            Path(sys.executable).with_suffix(".error.txt").write_text(
                f"{type(exc).__name__}: {exc}", encoding="utf-8"
            )
        else:
            from tkinter import messagebox
            messagebox.showerror("Telegraph", f"Не вдалося запустити програму.\n{exc}")
        sys.exit(1)
