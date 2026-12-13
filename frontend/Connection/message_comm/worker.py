"""Network operations and retries; widgets are only updated by Tkinter."""

import base64
import hmac
import uuid
from queue import Empty, Queue
from threading import Event, Thread

from nacl.exceptions import CryptoError
from nacl.public import Box, PublicKey
from nacl.secret import SecretBox
from pymongo.errors import PyMongoError

from frontend.Connection.login_and_register.key_generator import GenerateKey
from frontend.Connection.message_comm.audio_payload import (
    MIN_AUDIBLE_RMS,
    audio_rms,
    unpack_audio,
)
from frontend.Connection.message_comm.image_payload import unpack_image
from frontend.Connection.message_comm.recieve_message import ReceiveMessage
from frontend.Connection.message_comm.send_message import SendMessage
from invitation import ROOM


class MessageWorker:
    def __init__(self, login):
        self.login = login
        self.events = Queue()
        self.commands = Queue()
        self.stopped = Event()
        self.thread = Thread(target=self._run, daemon=True)
        self.thread.start()

    def check_contact(self, name):
        self.commands.put(("check_contact", name))

    def send(self, recipient, message):
        message_id = str(uuid.uuid4())
        self.commands.put(("send", message_id, recipient, message))
        return message_id

    def send_image(self, recipient, image_path):
        message_id = str(uuid.uuid4())
        self.commands.put(("image", message_id, recipient, image_path))
        return message_id

    def send_audio(self, recipient, audio_bytes):
        message_id = str(uuid.uuid4())
        self.commands.put(("audio", message_id, recipient, audio_bytes))
        return message_id

    def read(self, ids):
        self.commands.put(("read", ids))

    def delete_conversation(self, peer):
        self.commands.put(("delete_conversation", peer))

    def close(self):
        self.stopped.set()

    def _sync(self, client, since, known):
        if self.login.private_key is None:
            # Even a device that cannot decrypt yet can show the conversation
            # destinations discovered at launch, ready for key import.
            documents = client.history_updates(since)
            if documents is None:
                return since
            for doc in documents:
                sender_name = doc.get("from", doc.get("sender"))
                recipient_name = doc.get("to", doc.get("recipient"))
                peer = recipient_name if sender_name == self.login.username else sender_name
                if peer:
                    self.events.put(("contact", peer))
                updated = doc.get("updated_at", doc.get("time"))
                if updated is not None and (since is None or updated > since):
                    since = updated
            return since
        docs = client.history_updates(since)
        if docs is None:
            return since
        delivered = []
        for doc in docs:
            # Keep the cursor moving even if an old message has a missing key.
            updated = doc.get("updated_at", doc.get("time"))
            if updated is not None and (since is None or updated > since):
                since = updated
            message_id = str(doc.get("id", doc.get("_id")))
            sender_name = doc.get("from", doc.get("sender"))
            recipient_name = doc.get("to", doc.get("recipient"))
            outgoing = sender_name == self.login.username
            room = recipient_name == ROOM and getattr(client, "invited", False)
            peer = ROOM if room else (recipient_name if outgoing else sender_name)
            key = client.public_key_for(sender_name if room else peer)
            if key["type"] == "error":
                continue
            try:
                box = Box(self.login.private_key, PublicKey(base64.b64decode(key["public_key"])))
                if room:
                    wrapped = base64.b64decode(doc["room_key"], validate=True)
                    box = SecretBox(box.decrypt(wrapped))
                plaintext_bytes = box.decrypt(base64.b64decode(doc["ciphertext"]))
            except (CryptoError, ValueError, KeyError, TypeError):
                self.events.put(
                    ("notice", "Не вдалося розшифрувати повідомлення. Перевірте приватний ключ.")
                )
                continue
            image = unpack_image(plaintext_bytes)
            if image:
                name, image_bytes = image
                content = {"text": f"[Image: {name}]", "image_bytes": image_bytes, "image_name": name}
            else:
                audio = unpack_audio(plaintext_bytes)
                if audio:
                    audio_bytes, duration = audio
                    silent = audio_rms(audio_bytes) < MIN_AUDIBLE_RMS
                    content = {
                        "text": (
                            f"[Voice message: {duration:.0f}s"
                            + (" — no audio captured]" if silent else "]")
                        ),
                        "audio_bytes": audio_bytes,
                        "audio_duration": duration,
                    }
                else:
                    try:
                        content = {"text": plaintext_bytes.decode("utf-8")}
                    except UnicodeDecodeError:
                        self.events.put(("notice", "Could not decode a received message."))
                        continue
            row = dict(
                id=message_id,
                peer=peer,
                author=sender_name,
                outgoing=outgoing,
                **content,
                time=doc["time"],
                status="message_read_status"
                if doc.get("read")
                else "message_delivered_status"
                if doc.get("delivered")
                else "message_sent_status",
            )
            if known.get(message_id) != row:
                known[message_id] = row
                self.events.put(("message", row))
            if not outgoing and not doc.get("delivered") and hasattr(client, "acknowledge"):
                delivered.append(message_id)
        if delivered and hasattr(client, "acknowledge"):
            client.acknowledge(delivered)
        return since

    def _run(self):
        client = self.login.server_client
        sender = SendMessage(client)
        receiver = ReceiveMessage(client)
        # Both MongoDB and WebSocket clients now support history sync.  This
        # first pass is the launch ping that builds the conversation list.
        direct = hasattr(client, "history_updates")
        since, known, pending = None, {}, None
        delay = 1
        members = set()
        try:
            while not self.stopped.is_set():
                try:
                    if pending is None:
                        try:
                            pending = self.commands.get_nowait()
                        except Empty:
                            pass
                    if pending:
                        if pending[0] == "check_contact":
                            name = pending[1]
                            result = client.public_key_for(name)
                            error = (
                                None
                                if result.get("public_key")
                                else result.get("message", "Invalid public key.")
                            )
                            self.events.put(("contact_checked", name, error))
                        elif pending[0] == "export":
                            _, destination, password = pending
                            try:
                                GenerateKey.export_key(
                                    self.login.private_key, self.login.username, password, destination
                                )
                                self.events.put(("notice", "Зашифрований ключ експортовано."))
                            except (ValueError, OSError) as exc:
                                self.events.put(("notice", str(exc)))
                        elif pending[0] == "import":
                            _, source, password, account_password = pending
                            if not hmac.compare_digest(
                                GenerateKey.derive_settings_key(account_password, self.login.username),
                                self.login.settings_key,
                            ):
                                self.events.put(
                                    ("notice", "Неправильний пароль входу. Ключ не збережено.")
                                )
                                pending = None
                                continue
                            key = client.public_key_for(self.login.username)
                            try:
                                self.login.private_key = GenerateKey.import_key(
                                    source,
                                    password,
                                    self.login.username,
                                    key["public_key"],
                                    account_password,
                                )
                                since, known = None, {}
                                self.events.put(("notice", "Ключ імпортовано. Історію відновлено."))
                            except (ValueError, OSError) as exc:
                                self.events.put(("notice", str(exc)))
                        elif pending[0] == "read":
                            if direct and hasattr(client, "acknowledge"):
                                client.acknowledge(pending[1], read=True)
                        elif pending[0] == "delete_conversation":
                            _, peer = pending
                            result = client.delete_conversation(peer)
                            if result.get("type") == "conversation_deleted":
                                # Drop cached history too: otherwise a later
                                # sync could keep stale UI rows alive.
                                known = {
                                    message_id: row
                                    for message_id, row in known.items()
                                    if row.get("peer") != peer
                                }
                                since = None
                                self.events.put(("conversation_deleted", peer, result["deleted"]))
                            else:
                                self.events.put(
                                    (
                                        "conversation_delete_failed",
                                        result.get("message", "Could not delete the conversation."),
                                    )
                                )
                        elif pending[0] == "image":
                            _, message_id, recipient, image_path = pending
                            result = sender.image_to_db(self.login, recipient, image_path, message_id)
                            self.events.put(("sent", message_id, recipient, image_path, result))
                        elif pending[0] == "audio":
                            _, message_id, recipient, audio_bytes = pending
                            result = sender.audio_to_db(self.login, recipient, audio_bytes, message_id)
                            self.events.put(("sent", message_id, recipient, audio_bytes, result))
                        else:
                            _, message_id, recipient, message = pending
                            result = sender.message_to_db(self.login, recipient, message, message_id)
                            self.events.put(("sent", message_id, recipient, message, result))
                        pending = None
                    if direct:
                        since = self._sync(client, since, known)
                        if getattr(client, "invited", False) and set(client.members) != members:
                            members = set(client.members)
                            self.events.put(("members", sorted(members - {self.login.username})))
                        if getattr(client, "history_unavailable", False):
                            direct = False
                        self.stopped.wait(0.5)
                    elif self.login.private_key is not None:
                        result = receiver.next_message(self.login.private_key, timeout=0.1)
                        if result is not None:
                            self.events.put(("received", result))
                    else:
                        self.stopped.wait(0.1)
                    if delay != 1:
                        self.events.put(("notice", "З’єднання відновлено."))
                    delay = 1
                except (PyMongoError, ConnectionError, OSError):
                    self.events.put(("notice", f"Немає з’єднання. Повторна спроба через {delay} с…"))
                    if self.stopped.wait(delay):
                        break
                    delay = min(delay * 2, 15)
                    # PyMongo reconnects its pool automatically. Keep the current
                    # command and its stable ID if an insert's outcome is unknown.
                    if hasattr(client, "_socket"):
                        self.events.put(("error", "Увійдіть повторно для відновлення WebSocket-сеансу."))
                        break
                except (CryptoError, ValueError, KeyError, TypeError, RuntimeError):
                    failure = "Не вдалося виконати операцію."
                    if pending and pending[0] in {"send", "image", "audio"}:
                        self.events.put(("sent", *pending[1:], [failure, False]))
                    elif pending and pending[0] == "check_contact":
                        self.events.put(("contact_checked", pending[1], failure))
                    elif pending and pending[0] == "delete_conversation":
                        self.events.put(("conversation_delete_failed", failure))
                    else:
                        self.events.put(("notice", failure))
                    pending = None
                    self.stopped.wait(0.5)
        finally:
            client.close()
