"""Microphone capture for short voice messages, isolated from Tkinter."""
import wave
from io import BytesIO
from queue import Empty, Queue
from threading import Event, Thread

from frontend.Connection.message_comm.audio_payload import (
    CHANNELS, MAX_DURATION_SECONDS, MIN_AUDIBLE_RMS, SAMPLE_RATE, SAMPLE_WIDTH,
    audio_rms,
)


class AudioRecorder:
    def __init__(self, input_device=None):
        # ``None`` tells PortAudio to use the system default microphone.
        self.input_device = input_device
        self._chunks = Queue()
        self._stop = Event()
        self._thread = None
        self.error = None

    @property
    def recording(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.recording:
            return
        self.error = None
        self._stop.clear()
        self._chunks = Queue()
        self._thread = Thread(target=self._capture, daemon=True)
        self._thread.start()

    def _capture(self):
        try:
            import sounddevice as sd

            def received(indata, frames, time_info, status):
                if status:
                    self.error = "Microphone recording was interrupted."
                self._chunks.put(bytes(indata))

            with sd.RawInputStream(samplerate=SAMPLE_RATE, channels=CHANNELS,
                                   dtype="int16", device=self.input_device,
                                   callback=received):
                self._stop.wait(MAX_DURATION_SECONDS)
        except Exception as exc:
            self.error = f"Could not access the microphone: {exc}"

    def stop(self):
        if self._thread is None:
            return None
        self._stop.set()
        self._thread.join(timeout=2)
        self._thread = None
        chunks = []
        while True:
            try:
                chunks.append(self._chunks.get_nowait())
            except Empty:
                break
        if self.error:
            raise ValueError(self.error)
        if not chunks:
            raise ValueError("No audio was recorded.")
        output = BytesIO()
        with wave.open(output, "wb") as recording:
            recording.setnchannels(CHANNELS)
            recording.setsampwidth(SAMPLE_WIDTH)
            recording.setframerate(SAMPLE_RATE)
            recording.writeframes(b"".join(chunks))
        data = output.getvalue()
        if audio_rms(data) < MIN_AUDIBLE_RMS:
            raise ValueError(
                "No audible microphone signal was recorded. Choose a microphone in Settings and try again."
            )
        return data
