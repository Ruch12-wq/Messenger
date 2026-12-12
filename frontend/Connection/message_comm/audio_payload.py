"""Encrypted voice-message envelope helpers."""
import base64
import json
import math
import sys
import wave
from array import array
from io import BytesIO


PREFIX = b"MESSENGER_AUDIO_V1:"
SAMPLE_RATE = 16_000
CHANNELS = 1
SAMPLE_WIDTH = 2
MAX_AUDIO_BYTES = 2_700_000
MAX_DURATION_SECONDS = 75
MIN_AUDIBLE_RMS = 100


def validate_audio(data):
    """Validate our compact PCM WAV recording and return its duration in seconds."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_AUDIO_BYTES:
        raise ValueError("Voice messages must be no longer than 75 seconds.")
    try:
        with wave.open(BytesIO(data), "rb") as recording:
            if (recording.getnchannels(), recording.getsampwidth(), recording.getframerate(),
                    recording.getcomptype()) != (CHANNELS, SAMPLE_WIDTH, SAMPLE_RATE, "NONE"):
                raise ValueError
            frames = recording.getnframes()
    except (wave.Error, EOFError, ValueError) as exc:
        raise ValueError("Choose a valid voice message.") from exc
    duration = frames / SAMPLE_RATE
    if duration <= 0 or duration > MAX_DURATION_SECONDS:
        raise ValueError("Voice messages must be no longer than 75 seconds.")
    return duration


def audio_rms(data):
    """Return the RMS signal level for a validated PCM WAV recording."""
    validate_audio(data)
    with wave.open(BytesIO(data), "rb") as recording:
        samples = array("h")
        samples.frombytes(recording.readframes(recording.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return 0
    return math.isqrt(sum(sample * sample for sample in samples) // len(samples))


def pack_audio(data):
    duration = validate_audio(data)
    return PREFIX + json.dumps({
        "format": "wav", "duration": round(duration, 1),
        "data": base64.b64encode(data).decode("ascii"),
    }, separators=(",", ":")).encode("utf-8")


def unpack_audio(plaintext):
    """Return ``(wav_bytes, duration)`` for an audio envelope, otherwise ``None``."""
    if not plaintext.startswith(PREFIX):
        return None
    try:
        payload = json.loads(plaintext[len(PREFIX):].decode("utf-8"))
        if payload.get("format") != "wav" or not isinstance(payload.get("data"), str):
            return None
        data = base64.b64decode(payload["data"], validate=True)
        duration = validate_audio(data)
        return data, duration
    except (KeyError, TypeError, ValueError, UnicodeDecodeError):
        return None
