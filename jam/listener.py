"""Turns mic blocks into two numbers the band can use: energy and density.

Pure numpy, no audio I/O here, so it can be fed synthetic signals in tests.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from jam.config import BLOCK_SIZE, SAMPLE_RATE, ListenerProfile

DEFAULT_CALIBRATION = {"noise_db": -70.0, "soft_db": -42.0, "hard_db": -22.0}


@dataclass(frozen=True)
class Snapshot:
    t: float = 0.0
    rms_db: float = -120.0
    loudness: float = 0.0      # 0..1, instant (per block)
    energy: float = 0.0        # 0..1, smoothed (fast attack, slow release)
    density: float = 0.0       # onsets per beat over the last 2 beats
    density_norm: float = 0.0  # 0..1
    resting: bool = True
    onsets: int = 0            # total onsets since start
    peak_db: float = -120.0


class Calibration:
    """Per-instrument soft/hard levels, saved in calibration.json."""

    def __init__(self, path: Path, instrument: str):
        self.path = path
        self.instrument = instrument
        self.values = dict(DEFAULT_CALIBRATION)
        self.loaded = False
        if path.exists():
            try:
                data = json.loads(path.read_text())
                if instrument in data:
                    self.values.update(data[instrument])
                    self.loaded = True
            except (json.JSONDecodeError, OSError):
                pass

    def save(self) -> None:
        data = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text())
            except (json.JSONDecodeError, OSError):
                data = {}
        data[self.instrument] = {k: round(v, 2) for k, v in self.values.items()}
        self.path.write_text(json.dumps(data, indent=2) + "\n")
        self.loaded = True

    @staticmethod
    def from_samples(quiet_db: list[float], soft_db: list[float], hard_db: list[float],
                     profile: ListenerProfile) -> dict[str, float]:
        """Work out levels from block dB readings collected during calibration."""
        noise = float(np.median(quiet_db)) if quiet_db else DEFAULT_CALIBRATION["noise_db"]
        gate = noise + profile.gate_above_noise_db

        def playing(vals: list[float]) -> np.ndarray:
            arr = np.asarray(vals, dtype=float)
            sel = arr[arr > gate]
            return sel if sel.size >= 10 else arr

        soft = float(np.percentile(playing(soft_db), 75)) if soft_db else noise + 20
        hard = float(np.percentile(playing(hard_db), 75)) if hard_db else soft + 20
        if hard - soft < profile.min_span_db:
            mid = (hard + soft) / 2
            soft, hard = mid - profile.min_span_db / 2, mid + profile.min_span_db / 2
        # A noisy "quiet" phase must not put the onset gate above soft playing.
        noise = min(noise, soft - profile.gate_above_noise_db - 4)
        return {"noise_db": noise, "soft_db": soft, "hard_db": hard}

    @staticmethod
    def room_too_loud(quiet_db: list[float], values: dict[str, float]) -> bool:
        return bool(quiet_db) and float(np.median(quiet_db)) > values["noise_db"] + 1


class Listener:
    def __init__(self, profile: ListenerProfile, calibration: dict[str, float],
                 tempo: float, sample_rate: int = SAMPLE_RATE, block_size: int = BLOCK_SIZE):
        self.profile = profile
        self.sr = sample_rate
        self.block = block_size
        self.block_s = block_size / sample_rate
        # Auto-range: the loudness of your recent notes sets soft and hard, so a
        # moved laptop or a different mic doesn't leave the band stuck.
        self._note_peaks: deque[float] = deque(maxlen=profile.auto_range_notes)
        self._pending_peak: list[float] | None = None   # [onset time, loudest dB since]
        self.range_source = "calibration"
        self.set_calibration(calibration)
        self.set_tempo(tempo)

        self._window = np.hanning(block_size * 2).astype(np.float32)
        self._prev_block = np.zeros(block_size, dtype=np.float32)
        self._prev_mag: np.ndarray | None = None
        self._flux_hist: deque[float] = deque(maxlen=max(8, int(0.6 / self.block_s)))
        self._prev_flux = 0.0
        self._last_onset_t = -1.0
        self._onset_times: deque[float] = deque()
        self._onsets = 0

        self._energy = 0.0
        self._rest_since: float | None = 0.0
        self._a_att = 1 - math.exp(-self.block_s / profile.attack_s)
        self._a_rel = 1 - math.exp(-self.block_s / profile.release_s)

        self._lock = threading.Lock()
        # (time, energy, playing?) per block, for the conductor's windowed questions.
        self._history: deque[tuple[float, float, bool]] = deque(maxlen=int(20 / self.block_s))
        self._recent_onsets: deque[float] = deque(maxlen=1024)  # note strip, recordings
        self.snapshot = Snapshot()
        self.raw_db_tap: list[float] | None = None    # set by calibration to collect readings
        self.audio_tap: list[np.ndarray] | None = None  # set by the recorder to collect audio

    def set_calibration(self, cal: dict[str, float]) -> None:
        self.noise_db = cal["noise_db"]
        self._note_peaks.clear()
        self.range_source = "calibration"
        self._set_range(cal["soft_db"], cal["hard_db"])

    def _set_range(self, soft: float, hard: float) -> None:
        self.soft_db = soft
        self.hard_db = max(hard, soft + 1.0)
        # "You're playing" = clearly above the room: halfway from the room noise
        # to your soft playing (and never closer than the onset gate).
        self.presence_db = max(self.noise_db + self.profile.gate_above_noise_db,
                               (self.noise_db + self.soft_db) / 2)

    def _note_peak(self, peak_db: float) -> None:
        """Record how loud a note got; re-fit soft/hard from recent notes."""
        p = self.profile
        self._note_peaks.append(peak_db)
        n = len(self._note_peaks)
        if not p.auto_range or n < p.auto_range_min_notes or n % 4:
            return
        peaks = np.asarray(self._note_peaks)
        soft, hard = float(np.percentile(peaks, 20)), float(np.percentile(peaks, 90))
        if hard - soft < p.min_span_db:
            mid = (hard + soft) / 2
            soft, hard = mid - p.min_span_db / 2, mid + p.min_span_db / 2
        self._set_range(soft, hard)
        self.range_source = f"auto ({n} notes)"

    def set_tempo(self, tempo: float) -> None:
        self.beat_s = 60.0 / tempo

    # -- processing ------------------------------------------------------

    def process(self, block: np.ndarray, t: float) -> Snapshot:
        """Analyse one mono block captured at time t (seconds, perf_counter)."""
        x = np.asarray(block, dtype=np.float32).reshape(-1)
        rms = float(np.sqrt(np.mean(x * x) + 1e-20))
        db = 20 * math.log10(rms + 1e-10)
        if self.raw_db_tap is not None:
            self.raw_db_tap.append(db)
        if self.audio_tap is not None:
            self.audio_tap.append(x.copy())
        loud = min(1.0, max(0.0, (db - self.soft_db) / (self.hard_db - self.soft_db)))

        # Energy: fast attack, slow release.
        a = self._a_att if loud > self._energy else self._a_rel
        self._energy += a * (loud - self._energy)

        onset = self._detect_onset(x, db, t)
        # Track each note's loudest moment (first 120 ms) for auto-range.
        if self._pending_peak and (onset or t - self._pending_peak[0] > 0.12):
            self._note_peak(self._pending_peak[1])
            self._pending_peak = None
        if onset:
            self._pending_peak = [t, db]
        elif self._pending_peak:
            self._pending_peak[1] = max(self._pending_peak[1], db)

        # Density: onsets per beat over the last two beats.
        horizon = t - 2 * self.beat_s
        while self._onset_times and self._onset_times[0] < horizon:
            self._onset_times.popleft()
        density = len(self._onset_times) / 2.0
        density_norm = min(1.0, density / self.profile.density_full)

        # Resting: nothing above the presence level (and no new note) for more
        # than a beat. Soft playing between peaks still counts as playing.
        playing = onset or db > self.presence_db
        if playing:
            self._rest_since = None
        elif self._rest_since is None:
            self._rest_since = t
        resting = self._rest_since is not None and (t - self._rest_since) > self.beat_s

        snap = Snapshot(t, db, loud, self._energy, density, density_norm, resting,
                        self._onsets, max(db, self.snapshot.peak_db - 0.5))
        with self._lock:
            self._history.append((t, self._energy, playing))
            if onset:
                self._recent_onsets.append(t)
            self.snapshot = snap
        return snap

    def _detect_onset(self, x: np.ndarray, db: float, t: float) -> bool:
        frame = np.concatenate([self._prev_block, x]) * self._window
        self._prev_block = x
        mag = np.log1p(100.0 * np.abs(np.fft.rfft(frame)))
        if self._prev_mag is None:
            self._prev_mag = mag
            return False
        flux = float(np.sum(np.maximum(mag - self._prev_mag, 0.0))) / len(mag) * 10
        self._prev_mag = mag
        hist = self._flux_hist
        thresh = (float(np.median(hist)) if hist else 0.0) * self.profile.onset_k + self.profile.onset_delta
        hist.append(flux)
        gated = db > self.noise_db + self.profile.gate_above_noise_db
        rising = flux > thresh and self._prev_flux <= thresh
        self._prev_flux = flux
        if gated and rising and (t - self._last_onset_t) >= self.profile.onset_min_gap_s:
            self._last_onset_t = t
            self._onset_times.append(t)
            self._onsets += 1
            return True
        return False

    # -- queries for the conductor ----------------------------------------

    def _window_values(self, t0: float, t1: float) -> list[float]:
        with self._lock:
            hist = list(self._history)
        return [e for (t, e, _) in hist if t0 <= t <= t1]

    def activity(self, t0: float, t1: float) -> tuple[float, int]:
        """(fraction of the window you were playing, notes you started in it)."""
        with self._lock:
            hist = [p for (t, _, p) in self._history if t0 <= t <= t1]
            notes = sum(1 for t in self._recent_onsets if t0 <= t <= t1)
        frac = sum(hist) / len(hist) if hist else 0.0
        return frac, notes

    def recent_onsets(self, since: float) -> list[float]:
        with self._lock:
            return [t for t in self._recent_onsets if t >= since]

    def energy_stats(self, t0: float, t1: float) -> tuple[float, float, float]:
        """(min, mean, max) of energy between t0 and t1; current energy if empty."""
        vals = self._window_values(t0, t1)
        if not vals:
            e = self.snapshot.energy
            return e, e, e
        return min(vals), sum(vals) / len(vals), max(vals)


class ListenerThread(threading.Thread):
    """Pulls blocks off the audio queue so the audio callback never blocks."""

    def __init__(self, listener: Listener, audio_queue, stop_event: threading.Event):
        super().__init__(daemon=True, name="listener")
        self.listener = listener
        self.q = audio_queue
        self.stop_event = stop_event

    def run(self) -> None:
        import queue

        while not self.stop_event.is_set():
            try:
                block, t = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            self.listener.process(block, t)


def now() -> float:
    return time.perf_counter()
