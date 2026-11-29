"""Mic input. The callback only copies blocks into a queue."""

from __future__ import annotations

import math
import queue
import random
import threading
import time

import numpy as np

from jam.config import BLOCK_SIZE, SAMPLE_RATE


def input_devices() -> list[dict]:
    """Input devices as [{index, name}]."""
    import sounddevice as sd

    return [{"index": i, "name": d["name"]} for i, d in enumerate(sd.query_devices())
            if d["max_input_channels"] > 0]


def preferred_input() -> int | None:
    """The laptop's built-in mic, if there is one.

    macOS makes AirPods the default input when they connect. Their mic is tuned
    for voice (it filters out guitar) and using it drops the AirPods into
    low-quality call audio, so Jam prefers the built-in mic.
    """
    for d in input_devices():
        name = d["name"].lower()
        if "microphone" in name and ("macbook" in name or "built-in" in name):
            return d["index"]
    return None


class MicInput:
    def __init__(self, audio_queue: queue.Queue, device: int | str | None = None,
                 sample_rate: int = SAMPLE_RATE, block_size: int = BLOCK_SIZE):
        import sounddevice as sd

        if device is None:
            device = preferred_input()
        self.q = audio_queue
        self.dropped = 0
        self.block_s = block_size / sample_rate
        self.stream = sd.InputStream(
            samplerate=sample_rate, blocksize=block_size, channels=1,
            dtype="float32", device=device, callback=self._callback,
        )
        self.device_index = self.stream.device
        self.device_name = sd.query_devices(self.stream.device, "input")["name"]

    def _callback(self, indata, frames, time_info, status) -> None:
        # Stamp the block with the time its first sample was captured.
        t = time.perf_counter() - frames / self.stream.samplerate
        try:
            self.q.put_nowait((indata[:, 0].copy(), t))
        except queue.Full:
            self.dropped += 1

    def start(self) -> None:
        self.stream.start()

    def stop(self) -> None:
        self.stream.stop()
        self.stream.close()


class FilePlayer:
    """Plays a recorded WAV into the listener in real time, looping (--play-file).

    Lets a real recording of your playing stand in for the mic, so the
    listener and comping can be tuned and tested repeatably.
    """

    def __init__(self, audio_queue: queue.Queue, path: str,
                 sample_rate: int = SAMPLE_RATE, block_size: int = BLOCK_SIZE):
        import wave

        with wave.open(str(path), "rb") as w:
            if w.getframerate() != sample_rate or w.getsampwidth() != 2:
                raise ValueError(f"{path}: need 16-bit {sample_rate} Hz WAV (Jam's own recordings are)")
            raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            raw = raw.reshape(-1, w.getnchannels())[:, 0]
        self.audio = raw.astype(np.float32) / 32768
        self.q = audio_queue
        self.sr, self.block = sample_rate, block_size
        self.dropped = 0
        self.device_name = f"file: {path}"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="file-player")

    def _run(self) -> None:
        start = time.perf_counter()
        k, n = 0, len(self.audio) // self.block
        while not self._stop.is_set() and n:
            t_block = start + k * self.block / self.sr
            delay = t_block + self.block / self.sr - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            i = (k % n) * self.block
            try:
                self.q.put_nowait((self.audio[i:i + self.block].copy(), t_block))
            except queue.Full:
                self.dropped += 1
            k += 1

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


class SimulatedPlayer:
    """Fake guitarist for trying the app without a guitar (--sim).

    Plays plucked notes whose loudness and speed follow a slow cycle:
    quiet and sparse, building to loud and busy, then resting.
    """

    def __init__(self, audio_queue: queue.Queue, tempo: float,
                 sample_rate: int = SAMPLE_RATE, block_size: int = BLOCK_SIZE,
                 cycle_s: float = 48.0, seed: int = 7):
        self.q = audio_queue
        self.sr, self.block = sample_rate, block_size
        self.beat_s = 60.0 / tempo
        self.cycle_s = cycle_s
        self.rng = random.Random(seed)
        self.dropped = 0
        self.device_name = "simulated player"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="sim")

    def intensity(self, t: float) -> tuple[float, float]:
        """(amplitude 0..1, notes per beat) at song time t."""
        phase = (t % self.cycle_s) / self.cycle_s
        if phase > 0.85:
            return 0.0, 0.0                      # resting
        x = 0.5 - 0.5 * math.cos(2 * math.pi * phase / 0.85)
        return 0.08 + 0.92 * x, 1.0 + 3.0 * x

    def _segment(self, state: dict, m: int) -> np.ndarray:
        age = state["age"] + np.arange(m) / self.sr
        seg = 0.25 * state["amp"] * np.exp(-age * 6.0) * np.sin(2 * np.pi * state["freq"] * age)
        state["age"] += m / self.sr
        return seg

    def render(self, t0: float, n: int, state: dict) -> np.ndarray:
        """One block of audio. Notes are >= 60 ms apart, so at most one starts per block."""
        split = n
        if t0 + n / self.sr > state["next"]:
            split = min(n, max(0, int(math.ceil((state["next"] - t0) * self.sr))))
        out = np.empty(n)
        out[:split] = self._segment(state, split)
        if split < n:
            t = t0 + split / self.sr
            amp, rate = self.intensity(t)
            if amp > 0:
                state["amp"] = amp * (0.8 + 0.4 * self.rng.random())
                state["freq"] = 196.0 * 2 ** (self.rng.randrange(0, 15) / 12)
                state["age"] = 0.0
            state["next"] = t + self.beat_s / max(rate, 0.5) * (0.8 + 0.4 * self.rng.random())
            out[split:] = self._segment(state, n - split)
        out += np.random.default_rng().normal(0, 1e-4, n)
        return out.astype(np.float32)

    def _run(self) -> None:
        state = {"next": 0.0, "amp": 0.0, "freq": 220.0, "age": 1.0}
        start = time.perf_counter()
        k = 0
        while not self._stop.is_set():
            t_block = start + k * self.block / self.sr
            delay = t_block + self.block / self.sr - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            block = self.render(t_block - start, self.block, state)
            try:
                self.q.put_nowait((block, t_block))
            except queue.Full:
                self.dropped += 1
            k += 1

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
