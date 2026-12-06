import asyncio
import base64
import certifi
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import gridfs
import socket
import websockets
from pymongo import MongoClient
from dotenv import load_dotenv
from websockets.exceptions import ConnectionClosed

class MongoConnection:
    def __init__(self, uri=None):
        self.uri = uri or os.getenv("MONGO_URI") or os.getenv("MONGODB_URI")
        self.client = None
        self.db = None
        self.fs = None

    def connect(self):
        if self.client is not None:
            return
        if not self.uri:
            raise ConnectionError("Set MONGO_URI in .env on this device.")
        try:
            options = dict(serverSelectionTimeoutMS=5000, connectTimeoutMS=5000,
                           socketTimeoutMS=5000)
            if self.uri.lower().startswith("mongodb+srv://"):
                options["tlsCAFile"] = certifi.where()
            self.client = MongoClient(self.uri, **options)
            self.client.admin.command("ping")
            db_name = os.getenv("MONGO_DB") or os.getenv("MONGODB_DB", "Messenger")
            self.db = self.client[db_name]
            self.fs = gridfs.GridFS(self.db)
        except Exception as e:
            print(f"Failed to connect to MongoDB: {e}")
            self.close()

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None
            self.db = None
            self.fs = None

class ImageUploader:
    def __init__(self, mongo_connection):
        self.mongo_connection = mongo_connection

    def upload_image(self, image_path):
        self.mongo_connection.connect()
        if self.mongo_connection.fs is None:
            raise ConnectionError("MongoDB connection is not established.")
        with open(image_path, "rb") as image_file:
            image_data = image_file.read()
            file_id = self.mongo_connection.fs.put(image_data, filename=os.path.basename(image_path))
            return file_id
        