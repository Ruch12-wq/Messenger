"""Local regression tests for the Internet edition. No external service required."""

import asyncio
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from queue import Queue
from tkinter import TclError
from types import SimpleNamespace
from unittest.mock import Mock, patch

import websockets
from nacl.exceptions import CryptoError

from backend import server
from frontend.Connection.login_and_register.key_generator import GenerateKey
from frontend.Connection.login_and_register.login import UserLogin
from frontend.Connection.login_and_register.register import UserLoginRegister
from frontend.Connection.message_comm.send_message import SendMessage
from frontend.Connection.message_comm.worker import MessageWorker
from frontend.Connection.server_client import (
    MessengerServerClient,
    ServerConnectionError,
)
from frontend.interface.interface import MessengerInterface
from frontend.interface.login_interface import LoginInterface
from frontend.interface.settings import UserSettings
from invitation import ROOM, Channel, make_code, parse_code, serve_guest


class InvitationTests(unittest.TestCase):
    def test_code_is_restricted_to_tunnel_host(self):
        code = make_code("example", bytes(16), os.urandom(32))
        endpoint, room_id, _ = parse_code(code)
        self.assertEqual(endpoint, "wss://example.trycloudflare.com")
        self.assertEqual(room_id, bytes(16))
        for invalid in (code[:-3], "ws://localhost", code.replace("example", "example.com/path")):
            with self.assertRaises(ValueError):
                parse_code(invalid)

    def test_stream_rejects_replayed_frames(self):
        secret = os.urandom(32)
        host, guest = Channel(secret, server=True), Channel(secret, server=False)
        a, b = host.accept_header(guest.header), guest.accept_header(host.header)
        host.verify(b)
        guest.verify(a)
        frame = guest.encrypt("hello")
        self.assertEqual(host.decrypt(frame), b"hello")
        with self.assertRaises(CryptoError):
            host.decrypt(frame)

    def test_host_does_not_show_invitation_until_verified(self):
        from backend.internet import InternetHost

        host = InternetHost(Path("unused"))
        host.ready.set_result(make_code("example", bytes(16), os.urandom(32)))
        with patch.object(host.thread, "start"), patch.object(
            host.stopped, "wait", return_value=False
        ), patch.object(MessengerServerClient, "open", side_effect=[ConnectionError(), None]) as connect:
            self.assertEqual(host.start(), host.ready.result())
            self.assertEqual(connect.call_count, 2)

    def test_invited_desktop(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(GenerateKey, "KEY_DIRECTORY"),
            patch.object(UserSettings, "DIRECTORY"),
            patch("frontend.interface.interface.MessageWorker") as worker,
        ):
            try:
                app = LoginInterface(internet_dir=Path(temp))
            except TclError as exc:
                if "display" in str(exc):
                    self.skipTest(str(exc))
                raise
            try:
                app.root.update()
                self.assertTrue(app.host_button.winfo_ismapped())
                self.assertFalse(app.valid_connection())
                code = make_code("test", bytes(16), os.urandom(32))
                app.host = Mock()
                app.set_busy(True)
                app.host_started(code, None)
                self.assertEqual(app.server_entry.get(), code)
                self.assertFalse(app.busy)
                self.assertEqual(app.paste_button.cget("text"), app.text["copy_invite"])
                self.assertTrue(app.valid_connection())
                self.assertEqual(GenerateKey.KEY_DIRECTORY.parent, Path(temp) / bytes(16).hex())
                worker.return_value.events = Queue()
                worker.return_value.events.put(("members", ["bob", "cara"]))
                user = SimpleNamespace(
                    username="alice",
                    private_key=True,
                    settings_key=os.urandom(32),
                    server_client=MessengerServerClient(code),
                )
                chat = MessengerInterface(app.root, user, "ukr")
                chat.window.update()
                self.assertEqual(chat.selected_contact, ROOM)
                self.assertTrue(chat.settings_store.local)
                self.assertEqual(chat.contacts, {ROOM, "bob", "cara"})
                self.assertIn("@bob", chat.member_label.cget("text"))
                self.assertTrue(chat.delete_chat_button.instate(["disabled"]))
                chat.select_contact("bob")
                self.assertTrue(chat.delete_chat_button.instate(["!disabled"]))
                chat.close()
            finally:
                app.close()


class InternetExchange(unittest.IsolatedAsyncioTestCase):
    async def test_three_clients_and_relogin(self):
        secret = os.urandom(32)

        async def accept(ws):
            await serve_guest(ws, secret, server.handler)

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(server, "store", server.FileStore(str(Path(temp) / "server_data.json"))),
            patch.object(GenerateKey, "KEY_DIRECTORY", Path(temp) / "keys"),
            patch.object(server, "connected", {}),
        ):
            async with websockets.serve(accept, "127.0.0.1", 0) as listener:
                port = listener.sockets[0].getsockname()[1]

                def loopback(client, _endpoint):
                    from websockets.sync.client import connect

                    return client._connection.enter_context(connect(f"ws://127.0.0.1:{port}"))

                with patch.object(MessengerServerClient, "_open_invitation", loopback):
                    await asyncio.to_thread(self.exchange, secret)

    def exchange(self, secret):
        with self.assertRaises(ServerConnectionError):
            MessengerServerClient(make_code("host", bytes(16), os.urandom(32))).open()
        code = make_code("host", bytes(16), secret)
        password = uuid.uuid4().hex
        accounts = {}
        try:
            for name in ("alice", "bob", "cara"):
                client = MessengerServerClient(code)
                accounts[name] = UserLoginRegister(client)
                self.assertTrue(accounts[name].register_user(name, password)[1])
            alice = accounts["alice"]
            sender = SendMessage(alice.server_client)
            alice.server_client.history_updates()
            accounts["cara"].server_client.close()
            group = str(uuid.uuid4())
            private = str(uuid.uuid4())
            self.assertTrue(sender.message_to_db(alice, ROOM, "Привіт усім!", group)[1])
            self.assertTrue(sender.message_to_db(alice, "bob", "only bob", private)[1])
            # Rejoin after the message was stored while the third client was offline.
            accounts["cara"] = UserLogin(MessengerServerClient(code))
            self.assertTrue(accounts["cara"].login_user("cara", password)[1])
            for name, account in accounts.items():
                worker = MessageWorker.__new__(MessageWorker)
                worker.login, worker.events = account, Queue()
                known = {}
                since = worker._sync(account.server_client, None, known)
                self.assertEqual(known[group]["text"], "Привіт усім!")
                self.assertEqual(known[group]["author"], "alice")
                self.assertEqual(known[group]["peer"], ROOM)
                self.assertEqual(private in known, name != "cara")
                self.assertEqual(account.server_client.history_updates(since), [])
            self.assertNotIn("only bob", str(server.store.data))
            self.assertNotIn(password, str(server.store.data))
        finally:
            for account in accounts.values():
                account.server_client.close()
