"""Non-blocking playback of validated PCM voice messages."""
import wave
from io import BytesIO
from queue import Queue
from threading import Event, Lock, Thread


# Voice messages are deliberately single-player.  A later click cancels the
# earlier clip instead of mixing two conversations through the speakers.
_playback_lock = Lock()
_active_stop = None
CANCELLED = object()


def play_audio(data, output_device=None):
    """Play ``data`` without blocking the UI and return completion results.

    The queue receives ``None`` on success or a readable error string.  The
    caller owns presenting it on the UI thread.
    """
    global _active_stop
    results = Queue(maxsize=1)
    stop = Event()
    with _playback_lock:
        if _active_stop is not None:
            _active_stop.set()
        _active_stop = stop

    def run():
        try:
            import sounddevice as sd
            with wave.open(BytesIO(data), "rb") as recording:
                with sd.RawOutputStream(
                    samplerate=recording.getframerate(), channels=recording.getnchannels(),
                    dtype="int16", device=output_device,
                ) as output:
                    while frames := recording.readframes(4096):
                        if stop.is_set():
                            results.put(CANCELLED)
                            return
                        output.write(frames)
        except Exception as exc:
            results.put(CANCELLED if stop.is_set() else f"Could not play the voice message: {exc}")
        else:
            results.put(CANCELLED if stop.is_set() else None)
        finally:
            global _active_stop
            with _playback_lock:
                if _active_stop is stop:
                    _active_stop = None

    Thread(target=run, daemon=True).start()
    return results
