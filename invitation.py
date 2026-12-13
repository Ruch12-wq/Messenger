"""Authenticated, ordered WebSocket frames for an invitation-only session.

The invitation secret stays out of URLs. Each direction has a separate libsodium
secretstream. Both endpoints must authenticate the other stream's fresh header
before any application frames (including login data) are accepted.
"""

import asyncio
import base64
import hashlib
import re
import secrets

from nacl.bindings import (
    crypto_secretstream_xchacha20poly1305_HEADERBYTES as HEADER_SIZE,
)
from nacl.bindings import crypto_secretstream_xchacha20poly1305_init_pull as init_pull
from nacl.bindings import crypto_secretstream_xchacha20poly1305_init_push as init_push
from nacl.bindings import crypto_secretstream_xchacha20poly1305_pull as pull
from nacl.bindings import crypto_secretstream_xchacha20poly1305_push as push
from nacl.bindings import crypto_secretstream_xchacha20poly1305_state as State
from nacl.exceptions import CryptoError

ROOM = "#room"
PREFIX = "tg1:"
MAX_FRAME = 8_000_000


def make_code(host, room_id, secret):
    token = base64.urlsafe_b64encode(room_id + secret).decode("ascii")
    return f"{PREFIX}{host}:{token}"


def parse_code(code):
    match = re.fullmatch(r"tg1:([a-z0-9-]{1,63}):([a-zA-Z0-9_-]{64})", code.strip())
    if not match:
        raise ValueError("Invalid Telegraph invitation")
    payload = base64.urlsafe_b64decode(match[2])
    return f"wss://{match[1]}.trycloudflare.com", payload[:16], payload[16:]


class Channel:
    def __init__(self, secret, *, server):
        def key(direction):
            return hashlib.blake2b(direction, key=secret, digest_size=32).digest()

        tx, rx = key(b"host"), key(b"guest")
        if not server:
            tx, rx = rx, tx
        self.sender = State()
        self.receiver = State()
        self.header = init_push(self.sender, tx)
        self.rx_key = rx

    def accept_header(self, header):
        if not isinstance(header, bytes) or len(header) != HEADER_SIZE:
            raise CryptoError("Invalid stream header")
        init_pull(self.receiver, header, self.rx_key)
        return push(self.sender, header)

    def verify(self, frame):
        if not secrets.compare_digest(self.decrypt(frame), self.header):
            raise CryptoError("Invalid invitation")

    def encrypt(self, text):
        return push(self.sender, text.encode("utf-8"))

    def decrypt(self, frame):
        if not isinstance(frame, bytes):
            raise CryptoError("Expected encrypted data")
        return pull(self.receiver, frame)[0]

    def connect(self, socket):
        socket.send(self.header)
        socket.send(self.accept_header(socket.recv(timeout=10)))
        self.verify(socket.recv(timeout=10))


class InvitedSocket:
    """Async adapter exposing authenticated frames to the normal server handler."""

    def __init__(self, socket, secret):
        self.socket = socket
        self.channel = Channel(secret, server=True)

    async def authenticate(self):
        await self.socket.send(self.channel.header)
        proof = self.channel.accept_header(await self.socket.recv())
        self.channel.verify(await self.socket.recv())
        await self.socket.send(proof)

    async def send(self, text):
        await self.socket.send(self.channel.encrypt(text))

    async def __aiter__(self):
        async for frame in self.socket:
            yield self.channel.decrypt(frame)


async def serve_guest(socket, secret, handler):
    guest = InvitedSocket(socket, secret)
    try:
        await asyncio.wait_for(guest.authenticate(), timeout=10)
        await handler(guest)
    except (CryptoError, ValueError, asyncio.TimeoutError):
        await socket.close(code=1008, reason="Invalid invitation")
