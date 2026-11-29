"""Sound output behind one small interface, so a MIDI-out backend (Ableton,
Logic) can be added later without touching the band parts."""

from __future__ import annotations

import time
from pathlib import Path

from jam.config import CH_BASS, CH_DRUMS, CH_KEYS


class Output:
    def note_on(self, ch: int, pitch: int, vel: int) -> None: ...
    def note_off(self, ch: int, pitch: int) -> None: ...
    def cc(self, ch: int, num: int, val: int) -> None: ...
    def program(self, ch: int, program: int) -> None: ...
    def all_notes_off(self) -> None: ...
    def close(self) -> None: ...


class NullOutput(Output):
    """Silent backend for --listen mode and tests."""


class RecordingOutput(Output):
    """Collects messages, used by tests to check for stuck notes."""

    def __init__(self):
        self.messages: list[tuple] = []
        self.sounding: set[tuple[int, int]] = set()

    def note_on(self, ch, pitch, vel):
        self.messages.append(("on", ch, pitch, vel))
        self.sounding.add((ch, pitch))

    def note_off(self, ch, pitch):
        self.messages.append(("off", ch, pitch))
        self.sounding.discard((ch, pitch))

    def cc(self, ch, num, val):
        self.messages.append(("cc", ch, num, val))

    def all_notes_off(self):
        self.sounding.clear()


def find_soundfont(explicit: str | None = None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    root = Path(__file__).resolve().parent.parent
    candidates += sorted((root / "soundfonts").glob("*.sf2"))
    candidates += [
        Path("/opt/homebrew/share/soundfonts/default.sf2"),
        Path("/usr/local/share/soundfonts/default.sf2"),
        Path.home() / "Library/Audio/Sounds/Banks/GeneralUser.sf2",
    ]
    for c in candidates:
        if c.exists():
            return c
    raise FileNotFoundError(
        "No soundfont found. Put a GM .sf2 (GeneralUser GS) in soundfonts/ or pass --soundfont."
    )


class FluidSynthOutput(Output):
    def __init__(self, soundfont: Path, bass_program: int, keys_program: int,
                 gain: float = 0.55, driver: str | None = "coreaudio",
                 sample_rate: int = 48_000):
        import fluidsynth

        settings = {"synth.polyphony": 128, "audio.period-size": 256, "audio.periods": 2}
        self.fs = fluidsynth.Synth(gain=gain, samplerate=sample_rate, **settings)
        self._pump_stop = None
        self.rendered_peak = 0.0
        if driver:
            self.fs.start(driver=driver)
        else:
            self._start_pump(sample_rate)
        self.sfid = self.fs.sfload(str(soundfont))
        if self.sfid < 0:
            raise RuntimeError(f"FluidSynth could not load {soundfont}")
        self.fs.program_select(CH_BASS, self.sfid, 0, bass_program)
        self.fs.program_select(CH_KEYS, self.sfid, 0, keys_program)
        self.fs.program_select(CH_DRUMS, self.sfid, 128, 0)
        self.fs.set_reverb(roomsize=0.35, damping=0.5, width=0.8, level=0.6)
        self.fs.set_chorus(nr=3, level=0.6, speed=0.3, depth=6.0, type=0)  # 0 = sine
        # Per-channel mix: reverb send (CC91), chorus send (CC93), volume (CC7), pan (CC10).
        for ch, rev, cho, vol, pan in ((CH_BASS, 10, 0, 112, 64), (CH_KEYS, 45, 35, 92, 72),
                                       (CH_DRUMS, 30, 0, 110, 64)):
            self.fs.cc(ch, 91, rev)
            self.fs.cc(ch, 93, cho)
            self.fs.cc(ch, 7, vol)
            self.fs.cc(ch, 10, pan)

    def _start_pump(self, sample_rate: int) -> None:
        """No audio device: render (and discard) samples in real time, so the
        synth keeps draining its event queue. Used by the silent smoke test."""
        import threading

        import numpy as np

        self._pump_stop = threading.Event()
        frames = 1024

        def pump():
            nxt = time.perf_counter()
            while not self._pump_stop.is_set():
                buf = np.asarray(self.fs.get_samples(frames), dtype=np.float32)
                if buf.size:
                    self.rendered_peak = max(self.rendered_peak, float(np.abs(buf).max()) / 32768)
                nxt += frames / sample_rate
                time.sleep(max(0.0, nxt - time.perf_counter()))

        threading.Thread(target=pump, daemon=True, name="synth-pump").start()

    def note_on(self, ch, pitch, vel):
        self.fs.noteon(ch, pitch, vel)

    def note_off(self, ch, pitch):
        self.fs.noteoff(ch, pitch)

    def cc(self, ch, num, val):
        self.fs.cc(ch, num, val)

    def program(self, ch, program):
        self.fs.program_select(ch, self.sfid, 128 if ch == CH_DRUMS else 0, program)

    def all_notes_off(self):
        for ch in range(16):
            self.fs.cc(ch, 123, 0)  # all notes off

    def close(self):
        try:
            if self._pump_stop:
                self._pump_stop.set()
                time.sleep(0.05)
            self.all_notes_off()
            self.fs.delete()
        except Exception:
            pass
