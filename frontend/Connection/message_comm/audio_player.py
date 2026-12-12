"""Non-blocking playback of validated PCM voice messages."""
import wave
from io import BytesIO
from threading import Thread


def play_audio(data):
    """Play ``data`` in a daemon thread so Tkinter remains responsive."""
    def run():
        try:
            import sounddevice as sd
            with wave.open(BytesIO(data), "rb") as recording:
                with sd.RawOutputStream(
                    samplerate=recording.getframerate(), channels=recording.getnchannels(),
                    dtype="int16",
                ) as output:
                    while frames := recording.readframes(4096):
                        output.write(frames)
        except Exception:
            # Playback failures are surfaced by the caller's UI only when the
            # audio backend can report one synchronously.  Never crash the UI
            # thread because a device disappeared during playback.
            pass

    Thread(target=run, daemon=True).start()
