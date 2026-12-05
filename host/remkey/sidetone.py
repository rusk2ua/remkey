"""Mac sidetone: play the CW tone on the computer's own audio output.

The travel Nano reports every key-down and key-up over USB ("Y:1" / "Y:0", after
the client sends "Z:1"), and this module turns those into a tone with soft edges.
No hardware is needed, and the tone plays in the same headphones as the receive
audio. It's the client's default (mac_sidetone = true).

Needs the optional audio packages:  pip install -e '.[sidetone]'

Latency: USB from the Nano adds 1-16 ms and the Mac's audio output adds a few ms
more on the built-in jack or speakers. Bluetooth earbuds (AirPods) add roughly
150-250 ms; that has proved fine for sending at 18 WPM, and wired earbuds are the
option if it ever bothers you.
"""

from __future__ import annotations

import math
import threading
import time

STUCK_S = 3.0        # a key-down longer than this is a lost "Y:0": go quiet


class ToneGen:
    """Keyed sine generator with raised-cosine edges. Pure numpy, no audio device."""

    def __init__(self, hz: float, volume: float, samplerate: int, rise_ms: float = 5.0):
        import numpy as np

        self.np = np
        self.sr = samplerate
        self.hz = float(hz)
        self.volume = max(0.0, min(1.0, float(volume)))
        self.step = 1.0 / max(1.0, rise_ms * samplerate / 1000.0)  # envelope change per sample
        self.phase = 0.0          # radians, kept between blocks so there's no click
        self.env = 0.0            # 0..1 linear ramp position
        self.down = False
        self.down_at = 0.0
        self._lock = threading.Lock()

    def key(self, down: bool) -> None:
        with self._lock:
            if down and not self.down:
                self.down_at = time.monotonic()
            self.down = down

    def render(self, frames: int):
        np = self.np
        with self._lock:
            down = self.down
            if down and time.monotonic() - self.down_at > STUCK_S:
                down = self.down = False
        n = np.arange(1, frames + 1, dtype=np.float64)
        if down:
            env = np.minimum(1.0, self.env + self.step * n)
        else:
            env = np.maximum(0.0, self.env - self.step * n)
        self.env = float(env[-1])
        w = 2.0 * math.pi * self.hz / self.sr
        ph = self.phase + w * n
        self.phase = float(ph[-1] % (2.0 * math.pi))
        if not env.any():
            return np.zeros(frames, dtype=np.float32)
        shaped = 0.5 - 0.5 * np.cos(math.pi * env)          # raised cosine: no key clicks
        return (self.volume * shaped * np.sin(ph)).astype(np.float32)


class MacSidetone:
    """The tone generator on a low-latency audio output stream."""

    def __init__(self, hz: float, volume: float, device: str = ""):
        self.hz = hz
        self.volume = volume
        self.device = device or None
        self.gen: ToneGen | None = None
        self.stream = None
        self.latency_ms: float | None = None
        self.device_name = ""

    def start(self) -> None:
        """Open the audio output. Raises ImportError or a sounddevice error on failure."""
        import sounddevice as sd

        info = sd.query_devices(self.device, "output")
        sr = int(info["default_samplerate"])
        self.gen = ToneGen(self.hz, self.volume, sr)

        def callback(outdata, frames, _time, _status):
            outdata[:, 0] = self.gen.render(frames)

        self.stream = sd.OutputStream(device=self.device, samplerate=sr, channels=1,
                                      dtype="float32", blocksize=128, latency="low",
                                      callback=callback)
        self.stream.start()
        self.latency_ms = float(self.stream.latency) * 1000.0
        self.device_name = info["name"]

    def key(self, down: bool) -> None:
        if self.gen is not None:
            self.gen.key(down)

    def stop(self) -> None:
        if self.gen is not None:
            self.gen.key(False)
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:  # noqa: BLE001  (device already gone)
                pass
        self.stream = None
        self.gen = None
