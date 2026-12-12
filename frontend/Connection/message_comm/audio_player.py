"""Non-blocking playback of validated PCM voice messages."""
import wave
from io import BytesIO
from queue import Queue
from threading import Thread


def play_audio(data, output_device=None):
    """Play ``data`` without blocking the UI and return completion results.

    The queue receives ``None`` on success or a readable error string.  The
    caller owns presenting it on the UI thread.
    """
    results = Queue(maxsize=1)

    def run():
        try:
            import sounddevice as sd
            with wave.open(BytesIO(data), "rb") as recording:
                with sd.RawOutputStream(
                    samplerate=recording.getframerate(), channels=recording.getnchannels(),
                    dtype="int16", device=output_device,
                ) as output:
                    while frames := recording.readframes(4096):
                        output.write(frames)
        except Exception as exc:
            results.put(f"Could not play the voice message: {exc}")
        else:
            results.put(None)

    Thread(target=run, daemon=True).start()
    return results
