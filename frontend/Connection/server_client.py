"""Synchronous client for the messenger WebSocket server.

The GUI is synchronous (Tkinter), so this small adapter deliberately uses the
sync API exposed by ``websockets`` rather than making UI callers manage an
asyncio event loop. Keep one instance alive after login so it can receive live
messages as well as messages queued by the server while the user was offline.
"""

import ipaddress
import json
import os
import socket
import time
from collections import deque
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from dotenv import load_dotenv
from nacl.exceptions import CryptoError
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI
from websockets.sync.client import connect

from invitation import PREFIX, Channel, parse_code

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


class ServerConnectionError(ConnectionError):
    """The messenger server could not be reached or closed the connection."""


class MessengerServerClient:
    def __new__(cls, url=None):
        configured = os.getenv("MONGO_URI") or os.getenv("MONGODB_URI")
        direct = url == "mongodb" or (url and url.startswith(("mongodb://", "mongodb+srv://")))
        if direct or (not url and configured and os.getenv("MESSENGER_TRANSPORT") != "websocket"):
            from frontend.Connection.mongo_client import MongoMessengerClient

            return MongoMessengerClient(url if url and url != "mongodb" else None)
        return super().__new__(cls)

    def __init__(self, url=None):
        self.url = (url or os.getenv("MESSENGER_SERVER_URL") or "ws://localhost:8765").strip()
        self.channel = None
        self.invited = self.url.startswith(PREFIX)
        self.members = {}
        self._socket = None
        self._connection = ExitStack()
        self._pending_messages = deque()
        self.history_unavailable = False

    @property
    def connected(self):
        return self._socket is not None

    def _open_invitation(self, endpoint):
        options = dict(open_timeout=12, close_timeout=3, compression=None, max_size=8_000_000)
        try:
            return self._connection.enter_context(connect(endpoint, **options))
        except socket.gaierror:
            # New Quick Tunnel names may still be negatively cached locally.
            # Only resolve the generated hostname. The code never goes to DNS.
            host = urlparse(endpoint).hostname
            query = Request(
                f"https://cloudflare-dns.com/dns-query?name={host}&type=A",
                headers={"accept": "application/dns-json"},
            )
            with urlopen(query, timeout=5) as response:
                answers = json.load(response).get("Answer", [])
            for answer in answers:
                if answer.get("type") != 1:
                    continue
                ip = ipaddress.IPv4Address(answer["data"])
                if ip.is_global and not ip.is_multicast:
                    sock = socket.create_connection((str(ip), 443), timeout=8)
                    self._connection.callback(sock.close)
                    # TLS validation and the HTTP Host still use the original name.
                    return self._connection.enter_context(
                        connect(endpoint, sock=sock, server_hostname=host, **options)
                    )
            raise

    def open(self):
        if self._socket is None:
            if self.invited:
                try:
                    endpoint, _, secret = parse_code(self.url)
                    self._socket = self._open_invitation(endpoint)
                    self.channel = Channel(secret, server=False)
                    self.channel.connect(self._socket)
                except (
                    OSError,
                    InvalidHandshake,
                    InvalidURI,
                    ConnectionClosed,
                    CryptoError,
                    ValueError,
                ):
                    self.close()
                    raise ServerConnectionError(
                        "Не вдалося приєднатися. Перевірте код і чи відкрито програму на головному ПК."
                    ) from None
                return self
            try:
                self._socket = self._connection.enter_context(
                    connect(self.url, open_timeout=10, max_size=8_000_000)
                )
            except (OSError, InvalidHandshake, InvalidURI) as exc:
                raise ServerConnectionError(
                    f"Cannot connect to {self.url}. Check the server address and network. "
                    "On another laptop, localhost points to that laptop; use the server computer’s IP address."
                ) from exc
        return self

    def close(self):
        self._socket = None
        self.channel = None
        self.members.clear()
        self._connection.close()
        self._pending_messages.clear()

    def _receive(self, timeout=None):
        self.open()
        try:
            raw = self._socket.recv(timeout=timeout)
            return json.loads(self.channel.decrypt(raw) if self.channel else raw)
        except TimeoutError:
            # A zero-timeout UI poll simply means no message has arrived yet.
            # TimeoutError is an OSError subclass, so handle it before the
            # connection-error branch below.
            raise
        except (ConnectionClosed, OSError, ValueError, CryptoError) as exc:
            self.close()
            raise ServerConnectionError("The messenger server connection was closed.") from exc

    def request(self, payload):
        """Send a request and return its response, queueing incoming messages."""
        self.open()
        try:
            frame = json.dumps(payload)
            self._socket.send(self.channel.encrypt(frame) if self.channel else frame)
        except (ConnectionClosed, OSError) as exc:
            self.close()
            raise ServerConnectionError("The messenger server connection was closed.") from exc

        parts = []
        deadline = time.monotonic() + 15
        while True:
            try:
                response = self._receive(max(0, deadline - time.monotonic()))
            except TimeoutError as exc:
                self.close()
                raise ServerConnectionError(
                    "The server did not respond within 15 seconds. Try again."
                ) from exc
            if response.get("type") == "history_part":
                parts.extend(response["messages"])
                deadline = time.monotonic() + 15
                continue
            if parts and response.get("type") == "history":
                response["messages"] = parts + response["messages"]
            if response.get("type") == "new_message":
                self._pending_messages.append(response)
                continue
            return response

    def _login_secret(self, username, password):
        if not self.invited:
            return password
        # The host verifies a room-specific credential. The original password
        # stays on the client and protects the local private key.
        import hashlib

        from frontend.Connection.login_and_register.key_generator import GenerateKey

        if not 16 <= len(password) <= 256:
            raise ValueError("Пароль має містити 16–256 символів.")
        _, room_id, _ = parse_code(self.url)
        salt = hashlib.blake2b(
            room_id + username.strip().lower().encode("utf-8"), person=b"tg-room-login", digest_size=16
        ).digest()
        return GenerateKey.derive(password, salt).hex()

    def register(self, username, login_secret, public_key):
        return self.request(
            {
                "type": "register",
                "user": username,
                "login_secret": self._login_secret(username, login_secret),
                "public_key": public_key,
            }
        )

    def login(self, username, login_secret):
        return self.request(
            {
                "type": "login",
                "user": username,
                "login_secret": self._login_secret(username, login_secret),
            }
        )

    def public_key_for(self, username):
        if self.invited and username in self.members:
            return {"type": "key", "user": username, "public_key": self.members[username]}
        return self.request({"type": "get_key", "user": username})

    def send_ciphertext(self, recipient, ciphertext, message_id=None):
        payload = {"type": "send", "to": recipient, "ciphertext": ciphertext}
        if message_id is not None:
            payload["id"] = message_id
        return self.request(payload)

    def history_updates(self, since=None):
        """Fetch all conversations involving the signed-in account.

        The server returns encrypted content only; decryption remains on this
        device in ``MessageWorker``.
        """
        payload = {"type": "history"}
        if since is not None:
            payload["since"] = since
        response = self.request(payload)
        if response.get("type") == "history":
            # History includes pushed messages queued before this response.
            self._pending_messages.clear()
            if self.invited:
                self.members = response["members"]
            return response.get("messages", [])
        # Older servers predate launch history.  Keep their live-message
        # transport working instead of reporting a misleading connection error.
        if response.get("type") == "error" and response.get("message") == "Unknown request.":
            self.history_unavailable = True
            return None
        raise ServerConnectionError(response.get("message", "Could not load message history."))

    def delete_conversation(self, peer):
        """Permanently delete all encrypted messages shared with ``peer``."""
        response = self.request({"type": "delete_conversation", "peer": peer})
        if response.get("type") == "conversation_deleted":
            return response
        raise ServerConnectionError(response.get("message", "Could not delete the conversation."))

    def receive_message(self, timeout=None):
        """Return the next server-delivered encrypted message, or ``None`` on timeout."""
        if self._pending_messages:
            return self._pending_messages.popleft()
        try:
            while True:
                response = self._receive(timeout)
                if response.get("type") == "new_message":
                    return response
                if response.get("type") == "error":
                    raise ServerConnectionError(response.get("message", "Server error."))
        except TimeoutError:
            return None
