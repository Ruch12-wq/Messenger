"""Optional GridFS upload support for media that should live in MongoDB.

The normal messenger transport encrypts audio on the sender's device before it
is sent.  This uploader is deliberately small and reusable for installations
which also archive encrypted audio blobs in GridFS; it never attempts to
decode, transcode, or inspect private message contents.
"""
import os


class AudioUploader:
    """Store an already-validated audio file in the configured GridFS bucket."""

    def __init__(self, mongo_connection):
        self.mongo_connection = mongo_connection

    def upload_audio(self, audio_path, *, content_type="audio/wav", metadata=None):
        self.mongo_connection.connect()
        if self.mongo_connection.fs is None:
            raise ConnectionError("MongoDB connection is not established.")
        with open(audio_path, "rb") as source:
            return self.mongo_connection.fs.put(
                source.read(),
                filename=os.path.basename(audio_path) or "voice-message.wav",
                content_type=content_type,
                metadata=metadata or {},
            )
