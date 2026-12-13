import asyncio
import base64
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from queue import Queue
from tkinter import TclError
from types import SimpleNamespace
from unittest.mock import patch

import mongomock
import websockets

from nacl.public import PrivateKey

from backend import server
from frontend.Connection.mongo_client import MongoMessengerClient
from frontend.Connection.login_and_register.key_generator import GenerateKey
from frontend.Connection.login_and_register.register import UserLoginRegister
from frontend.Connection.message_comm.send_message import SendMessage
from frontend.Connection.message_comm.worker import MessageWorker
from frontend.Connection.server_client import MessengerServerClient
from frontend.interface.interface import MessengerInterface
from frontend.interface.login_interface import LoginInterface
from frontend.interface.settings import UserSettings


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.stack.enter_context(patch.object(UserSettings, "DIRECTORY", Path(temp.name)))
        self.stack.enter_context(patch.dict(os.environ, MONGO_URI="", MONGODB_URI=""))
        self.login = SimpleNamespace(username="alice", settings_key=b"x" * 32, private_key=True)

    def test_local_settings(self):
        store = UserSettings(self.login)
        store.update(contacts=["testcontact"], theme="dark")
        store.save()
        self.assertNotIn(b"testcontact", store.local_path.read_bytes())
        self.assertEqual(UserSettings(self.login).get("contacts"), ["testcontact"])

    def test_unreadable_settings_are_preserved(self):
        store = UserSettings(self.login)
        store.update(contacts=["bob"])
        store.save()
        original = store.local_path.read_bytes()
        self.login.settings_key = b"y" * 32
        second = UserSettings(self.login)
        with self.assertRaises(OSError):
            second.save()
        self.assertEqual(store.local_path.read_bytes(), original)

    def test_cloud_settings(self):
        db = mongomock.MongoClient()
        with (
            patch.dict(os.environ, MONGO_URI="mongodb://localhost"),
            patch("frontend.interface.settings.MongoClient", return_value=db),
        ):
            store = UserSettings(self.login)
            store.update(theme="dark")
            store.save()
            self.assertEqual(UserSettings(self.login).get("theme"), "dark")

    def desktop(self):
        try:
            app = LoginInterface()
        except TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        self.addCleanup(app.root.destroy)
        app.root.update()
        return app

    def chat(self):
        app = self.desktop()
        worker = self.stack.enter_context(
            patch("frontend.interface.interface.MessageWorker")
        ).return_value
        worker.events = Queue()
        worker.send.return_value = "msg"
        ui = MessengerInterface(app.root, self.login, "ukr")
        self.addCleanup(ui.close)
        ui.contacts.update(("bob", "carol"))
        ui.select_contact("bob")
        return ui

    def test_form_layout_and_registration(self):
        app = self.desktop()
        self.assertGreaterEqual(app.register_button.winfo_width(), app.register_button.winfo_reqwidth())
        app.toggle_language()
        app.open_register_window()
        dialog = app.register_window
        dialog.username_entry.insert(0, "alice")
        dialog.password_entry.insert(0, "short123")
        dialog.register()
        self.assertIn("16", dialog.status.cget("text"))
        dialog.window.update()
        self.assertTrue(dialog.status.winfo_ismapped())
        dialog.close()

    def test_drafts_and_late_receipt(self):
        ui = self.chat()
        ui.message_entry.insert(0, "hello")
        ui.send()
        ui.worker.send.assert_called_once_with("bob", "hello")
        ui.select_contact("carol")
        self.assertEqual(ui.message_entry.get(), "")
        ui.message_entry.insert(0, "hello")
        ui.worker.events.put(("sent", "msg", "bob", "hello", ["ok", True]))
        ui.window.after_cancel(ui.poll_id)
        ui.poll_messages()
        self.assertEqual(ui.message_entry.get(), "hello")
        ui.select_contact("bob")
        self.assertEqual(ui.message_entry.get(), "")
        self.assertIn("Відправлено", ui.history.get("1.0", "end"))

    def test_search_and_settings(self):
        ui = self.chat()
        ui.query.set("ca")
        self.assertEqual(ui.contacts_view.get_children(), ("carol",))
        ui.query.set("alice")
        ui.add_contact()
        self.assertNotIn("alice", ui.contacts)
        ui.query.set("CAROL")
        ui.add_contact()
        ui.settings()
        dialog = ui.setting_window
        dialog.theme_value.set(dialog.label_by_theme["dark"])
        dialog.save()
        self.assertEqual(ui.conversation_label.cget("text"), "carol")
        ui.worker.set_server_url.assert_not_called()
        for size in ("790x480", "1120x720"):
            ui.window.geometry(size)
            ui.window.update()
            self.assertGreater(ui.message_entry.winfo_width(), 80)
            self.assertGreater(ui.history.winfo_height(), 100)

    def test_check_contact_before_send(self):
        ui = self.chat()
        ui.query.set("@DAVE")
        ui.add_contact()
        ui.worker.check_contact.assert_called_once_with("dave")
        ui.message_entry.insert(0, "keep this draft")
        ui.send()
        ui.worker.send.assert_not_called()
        ui.worker.events.put(("contact_checked", "dave", "No such user."))
        ui.window.after_cancel(ui.poll_id)
        ui.poll_messages()
        self.assertNotIn("dave", ui.contacts)
        self.assertIn("@dave", ui.status.cget("text"))
        ui.add_contact()
        ui.worker.events.put(("contact_checked", "dave", None))
        ui.window.after_cancel(ui.poll_id)
        ui.poll_messages()
        self.assertEqual(ui.selected_contact, "dave")
        self.assertEqual(ui.drafts["bob"], "keep this draft")
        ui.message_entry.insert(0, "hello")
        ui.send()
        ui.worker.send.assert_called_once_with("dave", "hello")

    def test_cancel_recording(self):
        ui = self.chat()
        with patch.object(ui, "recorder") as recorder:
            ui.record_audio()
            ui.cancel_recording()
            recorder.stop.assert_called_once()
            ui.worker.send_audio.assert_not_called()
            self.assertIsNone(ui.recording_peer)
            self.assertTrue(ui.send_button.instate(["!disabled"]))

    def test_voice_recipient(self):
        ui = self.chat()
        with patch.object(ui, "recorder") as recorder:
            ui.record_audio()
            ui.select_contact("carol")
            self.assertEqual(ui.selected_contact, "bob")
            recorder.stop.return_value = b"clip"
            ui.record_audio()
            ui.worker.send_audio.assert_called_once_with("bob", b"clip")


class MongoDeliveryTests(unittest.TestCase):
    def test_direct_send_rejects_message_id_collision(self):
        db = mongomock.MongoClient().db
        client = MongoMessengerClient("mongodb://localhost")
        client.user, client.users, client.messages = "alice", db.users, db.messages
        first_key, second_key = PrivateKey.generate(), PrivateKey.generate()
        db.users.insert_many([
            {"username": "alice", "public_key": base64.b64encode(bytes(first_key.public_key)).decode()},
            {"username": "bob", "public_key": base64.b64encode(bytes(second_key.public_key)).decode()},
        ])
        message_id = "a" * 32
        self.assertEqual(client.send_ciphertext("bob", "one", message_id)["type"], "sent")
        self.assertEqual(client.send_ciphertext("bob", "one", message_id)["type"], "sent")
        collision = client.send_ciphertext("bob", "two", message_id)
        self.assertEqual(collision["type"], "error")
        self.assertEqual(db.messages.count_documents({"_id": message_id}), 1)

    def test_mixed_history_and_later_delivery(self):
        db = mongomock.MongoClient().db
        clients = {}
        for name in ("alice", "bob"):
            client = MongoMessengerClient("mongodb://localhost")
            client.user, client.users, client.messages = name, db.users, db.messages
            key = PrivateKey.generate()
            clients[name] = SimpleNamespace(username=name, private_key=key, server_client=client)
            db.users.insert_one({"username": name, "public_key": base64.b64encode(bytes(key.public_key)).decode()})
        alice, bob = clients["alice"], clients["bob"]
        sender = SendMessage(alice.server_client)
        worker = MessageWorker.__new__(MessageWorker)
        worker.login, worker.events = bob, Queue()
        known = {}
        message_ids = {"old": "a" * 32, "new": "b" * 32, "later": "c" * 32}
        for mid in ("old", "new"):
            self.assertTrue(sender.message_to_db(alice, "bob", mid, message_ids[mid])[1])
        db.messages.update_one({"_id": message_ids["old"]}, {"$unset": {"updated_at": ""}})
        cursor = worker._sync(bob.server_client, None, known)
        self.assertEqual(set(known), {message_ids["old"], message_ids["new"]})
        self.assertTrue(sender.message_to_db(alice, "bob", "Привіт", message_ids["later"])[1])
        db.messages.update_one({"_id": message_ids["later"]}, {"$unset": {"updated_at": ""}})
        worker._sync(bob.server_client, cursor, known)
        self.assertEqual(known[message_ids["later"]]["text"], "Привіт")
        self.assertTrue(db.messages.find_one({"_id": message_ids["later"]})["delivered"])


class WebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_encrypted_history(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(GenerateKey, "KEY_DIRECTORY", Path(directory)),
            patch.object(server, "store", server.FileStore(str(Path(directory) / "db.json"))),
        ):
            async with websockets.serve(server.handler, "127.0.0.1", 0) as listener:
                port = listener.sockets[0].getsockname()[1]
                await asyncio.to_thread(self.exchange, f"ws://127.0.0.1:{port}")

    def exchange(self, url):
        alice, bob = (UserLoginRegister(MessengerServerClient(url)) for _ in range(2))
        try:
            for account, name in ((alice, "alice"), (bob, "bob")):
                self.assertTrue(account.register_user(name, "temporary test password")[1])
            sender = SendMessage(alice.server_client)
            self.assertTrue(sender.message_to_db(alice, "bob", "Привіт!", "abc123abc123abc123")[1])
            worker = MessageWorker.__new__(MessageWorker)
            worker.login, worker.events = bob, Queue()
            worker._sync(bob.server_client, None, {})
            self.assertEqual(worker.events.get_nowait()[1]["text"], "Привіт!")
            self.assertFalse(bob.server_client._pending_messages)
        finally:
            alice.server_client.close()
            bob.server_client.close()
