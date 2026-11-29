"""A jam session, shared by the terminal UI and the web UI.

The mic and listener run for the whole session. Each press of Start opens the
synth on the current audio output (so headphones plugged in later just work),
counts in, and plays a take until Stop, the ending, or quit.
"""

from __future__ import annotations

import math
import queue
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import json
import subprocess
import wave
from datetime import datetime

import numpy as np

from jam.audio_in import FilePlayer, MicInput, SimulatedPlayer, input_devices
from jam.band import Band, BandRunner, build_parts
from jam.chart import NOTE_PCS, SHARP_NAMES, available_forms, load_chart, parse_key
from jam.clock import Scheduler
from jam.conductor import Conductor
from jam.config import (BASS_PATCHES, CH_BASS, CH_DRUMS, CH_KEYS, INSTRUMENTS,
                        KEYS_PATCHES, LEVEL_THRESHOLDS)
from jam.listener import Calibration, Listener, ListenerThread
from jam.output import FluidSynthOutput, NullOutput, Output, find_soundfont
from jam.scales import SCALES, chord_info, key_scales

ROOT = Path(__file__).resolve().parent.parent
CALIBRATION_PATH = ROOT / "calibration.json"
SIM_CALIBRATION = {"noise_db": -80.0, "soft_db": -38.0, "hard_db": -18.0}

CALIB_PHASES = [
    ("quiet", 3.0, "Stay quiet: measuring the room"),
    ("get_ready_soft", 3.0, "Get ready to play SOFT"),
    ("soft", 15.0, "Play SOFT: gentle single notes"),
    ("get_ready_hard", 3.0, "Get ready to play HARD"),
    ("hard", 15.0, "Play HARD: dig in"),
]
RECORDINGS_DIR = ROOT / "recordings"
PLAYING_MODES = ("countin", "playing", "ending")


def current_output_device() -> str | None:
    """The macOS default output device's name, read fresh (PortAudio caches it)."""
    try:
        out = subprocess.run(["system_profiler", "SPAudioDataType"], capture_output=True,
                             text=True, timeout=8).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    name = None
    for line in out.splitlines():
        s = line.strip()
        if s.endswith(":") and line.startswith(" " * 8) and not line.startswith(" " * 9):
            name = s[:-1]
        elif s == "Default Output Device: Yes":
            return name
    return None


def is_speaker(device: str | None) -> bool:
    return bool(device) and "speaker" in device.lower()
ROLE_CHANNELS = {"drums": CH_DRUMS, "bass": CH_BASS, "keys": CH_KEYS}
MUSICAL = ("key", "tempo", "form", "feel")


@dataclass
class Settings:
    key: str = "A"
    tempo: float = 100.0
    form: str = "blues12"
    feel: str | None = None              # None = the form's own feel
    instrument: str = "guitar"
    keys_sound: str = "rhodes"
    bass_sound: str = "fingered"
    volumes: dict = field(default_factory=lambda: {"drums": 110, "bass": 112, "keys": 104})
    gain: float = 0.55


def pc_name(pc: int, flats: bool) -> str:
    from jam.chart import FLAT_NAMES

    return (FLAT_NAMES if flats else SHARP_NAMES)[pc % 12]


class Engine:
    def __init__(self, settings: Settings, *, sim: bool = False, device=None,
                 soundfont: str | None = None, no_audio: bool = False,
                 listen_only: bool = False, seed: int | None = None,
                 calibration_path: Path = CALIBRATION_PATH, play_file: str | None = None,
                 check_output: bool = True):
        self.settings = settings
        self.sim, self.no_audio, self.listen_only, self.seed = sim, no_audio, listen_only, seed
        self.profile = INSTRUMENTS[settings.instrument]
        if not self.profile.ships:
            raise ValueError(
                f"Playing {settings.instrument} is designed for but not built yet "
                f"(the band would be {', '.join(self.profile.band_roles)}). Use guitar."
            )
        self.lock = threading.RLock()
        self.key = parse_key(settings.key)
        self.chart = load_chart(settings.form, self.key, settings.feel)
        self.chart_version = 1

        self.cal = Calibration(calibration_path, settings.instrument)
        self.listener = Listener(self.profile.listener,
                                 SIM_CALIBRATION if sim else self.cal.values, settings.tempo)
        self.stop_event = threading.Event()
        self.audio_q: queue.Queue = queue.Queue(maxsize=400)
        if play_file:
            self.input = FilePlayer(self.audio_q, play_file)
        elif sim:
            self.input = SimulatedPlayer(self.audio_q, settings.tempo)
        else:
            self.input = MicInput(self.audio_q, device)
        self._inputs = input_devices() if isinstance(self.input, MicInput) else []
        self.check_output = check_output and not no_audio
        self.output_device: str | None = None
        self.recording: dict | None = None
        self.recordings_dir = RECORDINGS_DIR
        self.listener_thread = ListenerThread(self.listener, self.audio_q, self.stop_event)
        self.soundfont = None if listen_only else find_soundfont(soundfont)

        self.output: Output = NullOutput()
        self.scheduler: Scheduler | None = None
        self.conductor: Conductor | None = None
        self.band: Band | None = None
        self.runner: BandRunner | None = None
        self.take = 0

        self.mode = "listen" if listen_only else "ready"
        self.message = ""
        self.warning = ""
        self.calib: dict | None = None
        self.calib_samples: dict = {}
        self.opened_at = time.perf_counter()
        self.max_db_seen = -200.0
        self._close_after: float | None = None
        self._tick_thread = threading.Thread(target=self._tick_loop, daemon=True, name="engine")

    # -- lifecycle ---------------------------------------------------------------

    def open(self) -> None:
        self.listener_thread.start()
        self.input.start()
        self._tick_thread.start()
        self.refresh_output_device()
        if not self.sim and not self.cal.loaded:
            self.message = "First run: calibrate so the band knows your soft and hard."

    def refresh_output_device(self) -> None:
        """Look up where the band will play, in the background (~0.4 s)."""
        if not self.check_output:
            return

        def look():
            self.output_device = current_output_device()

        threading.Thread(target=look, daemon=True, name="output-check").start()

    def close(self) -> None:
        self.stop()
        self.stop_event.set()
        try:
            self.input.stop()
        except Exception:
            pass

    @property
    def playing(self) -> bool:
        return self.mode in PLAYING_MODES

    # -- settings ----------------------------------------------------------------

    def update_settings(self, changes: dict) -> None:
        if "input_device" in changes:
            self.set_input(changes.pop("input_device"))
        with self.lock:
            s = self.settings
            musical = {k: v for k, v in changes.items() if k in MUSICAL and v != getattr(s, k)}
            if musical and self.playing:
                raise ValueError("Stop the band to change the key, tempo, form or feel.")
            if "keys_sound" in changes and changes["keys_sound"] not in KEYS_PATCHES:
                raise ValueError(f"Unknown keys sound {changes['keys_sound']!r}")
            if "bass_sound" in changes and changes["bass_sound"] not in BASS_PATCHES:
                raise ValueError(f"Unknown bass sound {changes['bass_sound']!r}")
            if musical:
                key = parse_key(str(changes.get("key", s.key)))
                tempo = float(changes.get("tempo", s.tempo))
                if not 40 <= tempo <= 260:
                    raise ValueError("Tempo must be between 40 and 260 BPM")
                feel = changes.get("feel", s.feel) or None
                if feel not in (None, "shuffle", "straight"):
                    raise ValueError(f"Unknown feel {feel!r}")
                form = str(changes.get("form", s.form))
                chart = load_chart(form, key, feel)        # raises on bad form
                s.key, s.tempo, s.form, s.feel = str(changes.get("key", s.key)), tempo, form, feel
                self.key, self.chart = key, chart
                self.chart_version += 1
                self.listener.set_tempo(tempo)
                if isinstance(self.input, SimulatedPlayer):
                    self.input.beat_s = 60.0 / tempo
            if "keys_sound" in changes:
                s.keys_sound = changes["keys_sound"]
                self.output.program(CH_KEYS, KEYS_PATCHES[s.keys_sound])
                if self.band:
                    for p in self.band.parts:
                        if p.role == "keys":
                            p.set_sound(s.keys_sound)
            if "bass_sound" in changes:
                s.bass_sound = changes["bass_sound"]
                self.output.program(CH_BASS, BASS_PATCHES[s.bass_sound])
            for role, val in (changes.get("volumes") or {}).items():
                if role in ROLE_CHANNELS:
                    s.volumes[role] = max(0, min(127, int(val)))
                    self.output.cc(ROLE_CHANNELS[role], 7, s.volumes[role])

    def set_input(self, device: int) -> None:
        """Switch the mic while running."""
        with self.lock:
            if not isinstance(self.input, MicInput):
                raise ValueError("This session uses a simulated or recorded player, not a mic.")
            if self.mode == "calibrating" or self.recording:
                raise ValueError("Wait for calibration or recording to finish.")
            new = MicInput(self.audio_q, int(device))
            self.input.stop()
            new.start()
            self.input = new
            self.opened_at, self.max_db_seen = time.perf_counter(), -200.0
            self.message = (f"Now listening to {new.device_name}. "
                            "Recalibrate if the meters look off for this mic.")

    # -- takes -------------------------------------------------------------------

    def start(self) -> None:
        with self.lock:
            if self.playing or self.mode == "calibrating":
                return
            if self.listen_only:
                raise ValueError("Started with --listen: no band in this session.")
            self._close_after = None
            self._close_audio()
            s = self.settings
            self.output = FluidSynthOutput(
                self.soundfont, BASS_PATCHES[s.bass_sound], KEYS_PATCHES[s.keys_sound],
                gain=s.gain, driver=None if self.no_audio else "coreaudio",
            )
            for role, ch in ROLE_CHANNELS.items():
                self.output.cc(ch, 7, s.volumes.get(role, 100))
            self.scheduler = Scheduler(self.output)
            self.scheduler.start()
            self.refresh_output_device()
            self.conductor = Conductor(self.listener, s.tempo, self.chart.beats_per_bar,
                                       busy_notes_per_beat=self.profile.listener.busy_notes_per_beat)
            parts = build_parts(self.profile.band_roles)
            for p in parts:
                if p.role == "keys":
                    p.set_sound(s.keys_sound)
            self.band = Band(self.chart, self.conductor, parts, s.tempo, seed=self.seed)
            self.runner = BandRunner(self.band, self.scheduler)
            self.runner.start()
            self.take += 1
            self.mode = "countin"
            self.message = ""

    def stop(self) -> None:
        with self.lock:
            if self.runner:
                self.runner.stop_event.set()
                self.runner.join(timeout=1)
            self._close_audio()
            if self.playing:
                self.mode = "ready"
                self.message = "Stopped."

    def _close_audio(self) -> None:
        if self.scheduler:
            self.scheduler.stop()
            self.scheduler = None
        self.output.close()
        self.output = NullOutput()

    def ending(self) -> None:
        if self.conductor and self.playing:
            self.conductor.request_ending()

    def push(self) -> None:
        if self.conductor and self.playing:
            self.conductor.push()

    def layout(self) -> None:
        if self.conductor and self.playing:
            self.conductor.toggle_layout()

    # -- calibration -------------------------------------------------------------

    def calibrate(self) -> None:
        with self.lock:
            if self.sim:
                self.message = "Calibration is skipped with the simulated player."
                return
            if self.playing:
                raise ValueError("Stop the band before calibrating.")
            self.calib = {"phase": 0, "t": time.perf_counter()}
            self.calib_samples = {}
            self.listener.raw_db_tap = []
            self.mode = "calibrating"
            self.message = ""

    def cancel_calibration(self) -> None:
        with self.lock:
            if self.mode == "calibrating":
                self.calib = None
                self.listener.raw_db_tap = None
                self.mode = "listen" if self.listen_only else "ready"
                self.message = "Calibration cancelled."

    def _tick_calibration(self) -> None:
        c = self.calib
        name, dur, _ = CALIB_PHASES[c["phase"]]
        if time.perf_counter() - c["t"] < dur:
            return
        self.calib_samples[name] = self.listener.raw_db_tap or []
        self.listener.raw_db_tap = []
        c["phase"] += 1
        c["t"] = time.perf_counter()
        if c["phase"] < len(CALIB_PHASES):
            return
        s = self.calib_samples
        values = Calibration.from_samples(s.get("quiet", []), s.get("soft", []),
                                          s.get("hard", []), self.profile.listener)
        self.cal.values = values
        self.cal.save()
        self.listener.set_calibration(values)
        self.listener.raw_db_tap = None
        self.calib = None
        self.mode = "listen" if self.listen_only else "ready"
        self.message = (f"Calibrated: room {values['noise_db']:.0f} dB, soft "
                        f"{values['soft_db']:.0f} dB, hard {values['hard_db']:.0f} dB.")
        if Calibration.room_too_loud(s.get("quiet", []), values):
            self.message += " The room was louder than your soft playing; redo it when it's quieter."

    # -- recording a clip (to tune the listener on real playing) ------------------

    def record(self, seconds: float = 30.0) -> None:
        with self.lock:
            if self.recording:
                raise ValueError("Already recording.")
            if self.mode == "calibrating":
                raise ValueError("Finish calibrating first.")
            self.listener.audio_tap = []
            self.recording = {"start": time.perf_counter(), "seconds": float(seconds),
                              "with_band": self.playing, "output": self.output_device}
            self.message = ""

    def _tick_recording(self) -> None:
        r = self.recording
        if time.perf_counter() - r["start"] < r["seconds"]:
            return
        blocks = self.listener.audio_tap or []
        self.listener.audio_tap = None
        self.recording = None
        if not blocks:
            self.message = "Recording was empty (is the mic working?)."
            return
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        wav_path = self.recordings_dir / f"clip-{stamp}.wav"
        audio = np.clip(np.concatenate(blocks), -1, 1)
        with wave.open(str(wav_path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.listener.sr)
            w.writeframes((audio * 32767).astype("<i2").tobytes())
        onsets = [round(t - r["start"], 3) for t in self.listener.recent_onsets(r["start"])]
        info = {
            "seconds": round(len(audio) / self.listener.sr, 2),
            "settings": asdict(self.settings), "calibration": self.cal.values,
            "band_was_playing": r["with_band"], "output_device": r["output"],
            "onsets_detected_live": onsets,
        }
        wav_path.with_suffix(".json").write_text(json.dumps(info, indent=2) + "\n")
        self.message = (f"Saved recordings/{wav_path.name} ({info['seconds']:.0f} s, "
                        f"{len(onsets)} notes heard). Ask Claude to look at it to tune the listener.")

    # -- background tick ---------------------------------------------------------

    def _tick_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # never let the UI thread die
                self.message = f"Error: {exc}"
            time.sleep(1 / 30)

    def tick(self) -> None:
        with self.lock:
            snap = self.listener.snapshot
            self.max_db_seen = max(self.max_db_seen, snap.rms_db)
            if (isinstance(self.input, MicInput) and time.perf_counter() - self.opened_at > 3
                    and self.max_db_seen < -100):
                self.warning = ("The mic is silent. Give your terminal app microphone access "
                                "(System Settings › Privacy & Security › Microphone), then restart.")
            elif isinstance(self.input, MicInput) and is_speaker(self.output_device):
                self.warning = (f"The band is playing through the {self.output_device}. The mic hears "
                                "it and mistakes the drums for your notes, so the comping can't follow "
                                "you. Plug in headphones, then press Start again.")
            else:
                self.warning = ""
            if self.mode == "calibrating" and self.calib:
                self._tick_calibration()
            if self.recording:
                self._tick_recording()
            if self._close_after and time.perf_counter() > self._close_after and not self.playing:
                self._close_after = None
                self._close_audio()
            r = self.runner
            if r and self.playing:
                if r.error:
                    self.message = f"Band stopped with an error: {r.error!r}"
                    self.stop()
                    self.mode = "ready"
                elif r.done.is_set():
                    self._close_after = time.perf_counter() + 2.5  # let the last crash ring
                    self.mode = "ready"
                    self.message = "That's the end. Start again whenever you're ready."
                else:
                    pos = self.sounding_position()
                    if pos is not None:
                        self.mode = "ending" if self.band.ending_bar is not None else "playing"

    def sounding_position(self):
        """The bar and beat you're hearing now (the band plans ~120 ms ahead)."""
        r, b = self.runner, self.band
        if not r or not b or r.t0 is None:
            return None
        k = math.floor((time.perf_counter() - r.t0) / b.beat_s)
        return b.position(max(0, k))

    # -- views -------------------------------------------------------------------

    def status(self) -> dict:
        snap = self.listener.snapshot
        now = time.perf_counter()
        rec = self.recording
        out = {
            "mode": self.mode, "message": self.message, "warning": self.warning,
            "sim": self.sim, "take": self.take, "chart_version": self.chart_version,
            "calibrated": self.cal.loaded or not isinstance(self.input, MicInput),
            "input": self.input.device_name, "output_device": self.output_device,
            "input_index": getattr(self.input, "device_index", None),
            "inputs": self._inputs,
            "settings": asdict(self.settings),
            "listener": {
                "energy": round(snap.energy, 3), "loudness": round(snap.loudness, 3),
                "density": round(snap.density, 2), "density_norm": round(snap.density_norm, 3),
                "resting": snap.resting, "rms_db": round(max(-120.0, snap.rms_db), 1),
                "onsets": snap.onsets,
                "soft_db": round(self.listener.soft_db, 1), "hard_db": round(self.listener.hard_db, 1),
                "range": self.listener.range_source,
                "onset_ages": [round(now - t, 3) for t in self.listener.recent_onsets(now - 6)],
            },
            "recording": None if not rec else {
                "left": round(max(0.0, rec["seconds"] - (now - rec["start"])), 1),
                "seconds": rec["seconds"]},
            "position": None, "band": None, "parts": None, "calibration": None,
        }
        if self.mode == "calibrating" and self.calib:
            name, dur, label = CALIB_PHASES[self.calib["phase"]]
            out["calibration"] = {
                "phase": name, "label": label, "step": self.calib["phase"] + 1,
                "steps": len(CALIB_PHASES),
                "left": round(max(0.0, dur - (time.perf_counter() - self.calib["t"])), 1),
            }
        if self.band and self.playing:
            pos = self.sounding_position()
            if pos is not None:
                out["position"] = {"bar_in_form": pos.bar_in_form, "chorus": pos.chorus,
                                   "beat": pos.beat, "bar": pos.bar}
            st = self.band.state
            out["band"] = {
                "level": st.level, "base_level": st.base_level, "pending_level": st.pending_level,
                "building": st.building, "layout": st.layout, "push_bars": st.push_bars,
                "push_pending": self.conductor.push_pending,
                "ending": "requested" if (self.conductor.ending_requested and st.ending == "none")
                else st.ending,
                "comp_amount": round(st.comp_amount, 2), "fill": st.fill,
                "comp_mode": st.comp_mode, "comp_reason": st.comp_reason,
                "bar_notes_per_beat": round(st.bar_notes_per_beat, 2),
                "bar_playing": round(st.bar_playing, 2),
                "counting_in": self.band.counting_in,
            }
            parts = {p.role: p for p in self.band.parts}
            flats = self.key.use_flats
            info = {}
            if "keys" in parts:
                k = parts["keys"]
                info["keys"] = {
                    "rhythm": k.rhythm_name.replace("_", " "), "style": k.style,
                    "hits_this_bar": k.hits_this_bar,
                    "recent_hits": k.hit_log[-16:],
                    "voicing": [pc_name(p, flats) for p in (k.prev_voicing or ())],
                }
            if "bass" in parts:
                b = parts["bass"]
                info["bass"] = {"mode": "walking" if b.walking else "two feel",
                                "note": pc_name(int(b.last), flats)}
            if "drums" in parts:
                info["drums"] = {"groove": parts["drums"].groove}
            out["parts"] = info
        return out

    def chart_payload(self) -> dict:
        chart, key = self.chart, self.key
        tune = key_scales(chart, list(chart.scales) or None)
        main_pcs = {n["pc"] for n in tune[0]["notes"]}
        chords: dict[str, dict] = {}
        bars = []
        for bar in chart.bars:
            slots = []
            for slot in bar.slots:
                cid = slot.chord.name
                if cid not in chords:
                    info = chord_info(slot.chord, key)
                    # If the chord fits inside the tune's main scale, that scale comes
                    # first: one set of notes for every chord (e.g. B mixolydian over B and A).
                    if set(info["tones"]) <= main_pcs:
                        shared = dict(tune[0], chord_tones=info["tones"])
                        shared["name"] = f"{tune[0]['name']} (same as the tune)"
                        info["scales"] = [shared] + info["scales"]
                    chords[cid] = info
                slots.append({"chord": cid, "start": slot.start_beat, "beats": slot.beats})
            bars.append({"label": bar.label, "slots": slots})
        return {
            "version": self.chart_version, "name": chart.name, "form": chart.form_id,
            "key": key.name, "feel": chart.feel, "tempo": self.settings.tempo,
            "beats_per_bar": chart.beats_per_bar, "bars": bars, "chords": chords,
            "key_scales": tune,
        }

    @staticmethod
    def options() -> dict:
        from jam.chart import CHARTS_DIR
        import yaml

        forms = []
        for f in available_forms():
            data = yaml.safe_load((CHARTS_DIR / f"{f}.yaml").read_text())
            forms.append({"id": f, "name": data.get("name", f), "feel": data.get("feel", "straight")})
        tonics = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
        return {
            "tonics": tonics, "forms": forms, "feels": ["shuffle", "straight"],
            "keys_sounds": sorted(KEYS_PATCHES), "bass_sounds": sorted(BASS_PATCHES),
            "scales": {k: v[0] for k, v in SCALES.items()},
            "level_thresholds": list(LEVEL_THRESHOLDS),
            "note_pcs": {k: v for k, v in NOTE_PCS.items()},
        }
