"""End-to-end encrypted message sending through the messenger server."""
import base64

from nacl.public import Box, PublicKey

from frontend.Connection.server_client import MessengerServerClient
from frontend.Connection.message_comm.image_payload import pack_image
from frontend.Connection.message_comm.audio_payload import pack_audio

class SendMessage:
    def __init__(self, server_client=None):
        self.server_client = server_client or MessengerServerClient()

    def _send_bytes(self, sender, recipient, plaintext, message_id=None):
        key_response = self.server_client.public_key_for(recipient)
        if key_response.get("type") == "error":
            return [key_response["message"], False]

        try:
            recipient_key = PublicKey(base64.b64decode(key_response["public_key"], validate=True))
            ciphertext = Box(sender.private_key, recipient_key).encrypt(plaintext)
        except (AttributeError, KeyError, TypeError, ValueError):
            return ["Could not encrypt the message for that recipient.", False]

        encoded = base64.b64encode(ciphertext).decode("ascii")
        if message_id is not None and hasattr(self.server_client, "history_updates"):
            response = self.server_client.send_ciphertext(recipient, encoded, message_id)
        else:
            response = self.server_client.send_ciphertext(recipient, encoded)
        if response.get("type") == "sent":
            return [f"Message sent to '{recipient}'", True]
        return [response.get("message", "The server could not send the message."), False]

    def message_to_db(self, sender, recipient, message, message_id=None):
        """Compatibility name; messages now go to the server, never MongoDB directly."""
        return self._send_bytes(sender, recipient, message.encode("utf-8"), message_id)

    def image_to_db(self, sender, recipient, image_path, message_id=None):
        try:
            plaintext = pack_image(image_path)
        except ValueError as exc:
            return [str(exc), False]
        return self._send_bytes(sender, recipient, plaintext, message_id)

    def audio_to_db(self, sender, recipient, audio_bytes, message_id=None):
        try:
            plaintext = pack_audio(audio_bytes)
        except ValueError as exc:
            return [str(exc), False]
        return self._send_bytes(sender, recipient, plaintext, message_id)
