"""Run an invitation-only server and temporary tunnel for one desktop session."""

import asyncio
import hashlib
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

import websockets
from websockets.exceptions import ConnectionClosed

from backend import server
from invitation import MAX_FRAME, make_code, serve_guest

VERSION = "2026.12.0"
SHA256 = "d0e5ea55d46d0d28e5b55029f5a960b08751594634eb75e43652aeeb0082bcba"
DOWNLOAD = f"https://github.com/cloudflare/cloudflared/releases/download/{VERSION}/cloudflared-windows-amd64.exe"


def tunnel_binary(directory):
    """Only execute the pinned Windows release, never a PATH or chat-provided binary."""
    if sys.platform != "win32":
        raise RuntimeError("This host requires Windows x64.")
    target = directory / f"cloudflared-{VERSION}.exe"
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == SHA256:
        return target
    with urlopen(DOWNLOAD, timeout=30) as response:
        binary = response.read(80_000_000)
    if hashlib.sha256(binary).hexdigest() != SHA256:
        raise RuntimeError("Cloudflared checksum mismatch")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as output:
        output.write(binary)
    Path(output.name).replace(target)
    return target


@contextmanager
def host_lock(directory):
    # Prevent two launchers writing the same conversations concurrently.
    import msvcrt

    with (directory / "host.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


class InternetHost:
    def __init__(self, directory, *, cache=None):
        self.cache = cache or directory
        self.stage = "start"
        self.directory = directory
        self.ready = Future()
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()
        code = self.ready.result()
        from frontend.Connection.server_client import MessengerServerClient

        # Verify the public route as a guest before offering the invitation.
        last_error = None
        self.stage = "WSS"
        # Registration precedes DNS propagation. Allow time for negative
        # caches to expire without continuously polling the new name.
        deadline = time.monotonic() + 105
        while time.monotonic() < deadline and not self.stopped.wait(5):
            client = MessengerServerClient(code)
            try:
                client.open()
                return code
            except ConnectionError as exc:
                last_error = exc
                continue
            finally:
                client.close()
        self.close()
        raise ConnectionError("Tunnel not reachable") from last_error

    def close(self):
        self.stopped.set()
        if self.thread.is_alive():
            self.thread.join(timeout=5)

    def _run(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.stage = "lock"
            with host_lock(self.directory):
                self.stage = "download"
                self.cache.mkdir(parents=True, exist_ok=True)
                executable = tunnel_binary(self.cache)
                self.stage = "tunnel"
                if not self.stopped.is_set():
                    asyncio.run(self._serve(executable))
        except Exception as exc:
            if not self.ready.done():
                self.ready.set_exception(exc)
        finally:
            self.stopped.set()
            if not self.ready.done():
                self.ready.set_exception(RuntimeError("Host closed"))

    async def _serve(self, executable):
        path = self.directory / "room.id"
        if not path.exists():
            path.write_bytes(secrets.token_bytes(16))
        room_id = path.read_bytes()
        if len(room_id) != 16:
            raise ValueError("Invalid room identifier")
        secret = secrets.token_bytes(32)
        server.store = server.FileStore(str(self.directory / "server_data.json"))
        server.connected.clear()

        async def accept(socket):
            try:
                await serve_guest(socket, secret, server.handler)
            except ConnectionClosed:
                pass

        async with websockets.serve(
            accept, "127.0.0.1", 0, compression=None, close_timeout=2, max_size=MAX_FRAME
        ) as listener:
            port = listener.sockets[0].getsockname()[1]
            # Avoid passing application or database credentials to the helper.
            env = {
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in {
                    "SYSTEMROOT",
                    "WINDIR",
                    "USERPROFILE",
                    "TEMP",
                    "TMP",
                    "LOCALAPPDATA",
                    "APPDATA",
                    "HOMEDRIVE",
                    "HOMEPATH",
                    "PATH",
                    "PROGRAMDATA",
                }
            }
            proc = await asyncio.create_subprocess_exec(
                str(executable),
                "tunnel",
                "--no-autoupdate",
                "--protocol",
                "http2",
                "--url",
                f"http://127.0.0.1:{port}",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env=env,
            )
            try:
                await asyncio.wait_for(self._wait_for_address(proc, room_id, secret), 50)
                while not self.stopped.is_set() and proc.returncode is None:
                    try:
                        await asyncio.wait_for(proc.stdout.readline(), 0.25)
                    except asyncio.TimeoutError:
                        continue
            finally:
                if proc.returncode is None:
                    proc.terminate()
                await proc.communicate()

    async def _wait_for_address(self, proc, room_id, secret):
        host = None
        registered = False
        while not self.stopped.is_set():
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), 0.5)
            except asyncio.TimeoutError:
                continue
            if not line:
                raise ConnectionError("Tunnel stopped")
            match = re.search(rb"https://([a-z0-9-]+)\.trycloudflare\.com\b", line)
            if match:
                host = match[1].decode("ascii")
            if b"Registered tunnel connection" in line:
                registered = True
            if host and registered:
                self.ready.set_result(make_code(host, room_id, secret))
                return
