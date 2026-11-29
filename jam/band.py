"""The band: walks the chart beat by beat, asks the conductor for the band
state, collects notes from each part, and turns them into timed events.

`Band.beat_events` is pure (no sleeping, no audio), so tests can run minutes
of music in milliseconds. `BandRunner` drives it against the real clock.
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass

from jam.chart import Chart
from jam.conductor import BandState, Conductor, Position
from jam.config import HUMANIZE_MS, HUMANIZE_VEL, SWING_RATIO
from jam.parts import PARTS, BeatContext, Note, Part

LOOKAHEAD_S = 0.12


@dataclass(frozen=True)
class TimedNote:
    t: float
    ch: int
    pitch: int
    vel: int
    dur_s: float


def swing(pos: float, ratio: float) -> float:
    """Move offbeat 8ths: [0, .5) -> [0, r), [.5, 1) -> [r, 1) within each beat."""
    whole = int(pos // 1)
    f = pos - whole
    if f < 0.5:
        g = f / 0.5 * ratio
    else:
        g = ratio + (f - 0.5) / 0.5 * (1 - ratio)
    return whole + g


def build_parts(roles: tuple[str, ...]) -> list[Part]:
    missing = [r for r in roles if r not in PARTS]
    if missing:
        raise ValueError(f"No band part for role(s) {missing} yet")
    return [PARTS[r]() for r in roles]


class Band:
    def __init__(self, chart: Chart, conductor: Conductor, parts: list[Part],
                 tempo: float, seed: int | None = None, humanize: bool = True):
        self.chart = chart
        self.conductor = conductor
        self.parts = parts
        self.beat_s = 60.0 / tempo
        self.bpb = chart.beats_per_bar
        self.ratio = SWING_RATIO.get(chart.feel, 0.5)
        self.rng = random.Random(seed)
        self.humanize = humanize
        self.count_in_beats = self.bpb
        self.ending_bar: int | None = None
        self.finished = False
        self.pos: Position | None = None
        self.state: BandState = conductor.state
        self.counting_in = True

    def position(self, k: int) -> Position | None:
        kb = k - self.count_in_beats
        if kb < 0:
            return None
        bar, beat = divmod(kb, self.bpb)
        n = len(self.chart)
        return Position(bar, bar % n, bar // n, beat, self.bpb, n)

    def beat_events(self, k: int, t_beat: float, now: float) -> list[TimedNote]:
        """Everything that sounds during global beat k (count-in included)."""
        if self.finished:
            return []
        pos = self.position(k)
        if pos is None:
            self.counting_in = True
            notes = []
            for p in self.parts:
                notes += p.count_in(k, self.bpb)
            return self._time(notes, t_beat)
        self.counting_in = False

        state = self.conductor.on_beat(pos, now)
        if state.ending == "playing" and self.ending_bar is None:
            self.ending_bar = pos.bar
        self.pos, self.state = pos, state

        bar = self.chart.bars[pos.bar_in_form]
        nxt_bar = self.chart.bars[(pos.bar_in_form + 1) % len(self.chart)]
        chord = bar.chord_at(pos.beat)
        next_chord = bar.chord_at(pos.beat + 1) if pos.beat + 1 < self.bpb else nxt_bar.chord_at(0)
        ctx = BeatContext(pos, self.chart, bar, chord, next_chord, nxt_bar.chord_at(0),
                          state, self.chart.feel, self.rng)

        notes: list[Note] = []
        if self.ending_bar is not None and pos.bar >= self.ending_bar:
            if pos.beat == 0:
                for p in self.parts:
                    notes += p.ending(ctx)
            if pos.is_last_beat:
                self.finished = True
            return self._time(notes, t_beat, humanize=False)

        for p in self.parts:
            if pos.is_bar_line:
                p.bar_start(ctx)
            notes += p.beat(ctx)
        return self._time(notes, t_beat)

    def _time(self, notes: list[Note], t_beat: float, humanize: bool | None = None) -> list[TimedNote]:
        hum = self.humanize if humanize is None else humanize
        out = []
        for n in notes:
            pos = swing(n.pos, self.ratio) if n.swing else n.pos
            t = t_beat + pos * self.beat_s
            vel = n.vel
            if hum:
                t += max(-HUMANIZE_MS, min(HUMANIZE_MS, self.rng.gauss(0, HUMANIZE_MS / 2.5))) / 1000
                vel += max(-HUMANIZE_VEL, min(HUMANIZE_VEL, self.rng.gauss(0, HUMANIZE_VEL / 2)))
            out.append(TimedNote(t, n.ch, int(n.pitch), int(max(1, min(127, round(vel)))),
                                 n.dur * self.beat_s))
        return out


class BandRunner(threading.Thread):
    """Drives the band against the real clock and feeds the scheduler."""

    def __init__(self, band: Band, scheduler, start_delay: float = 0.3, clock=time.perf_counter):
        super().__init__(daemon=True, name="band")
        self.band = band
        self.sched = scheduler
        self.clock = clock
        self.start_delay = start_delay
        self.stop_event = threading.Event()
        self.done = threading.Event()
        self.error: BaseException | None = None
        self.t0: float | None = None
        self.k = 0

    def run(self) -> None:
        try:
            self.t0 = self.clock() + self.start_delay
            while not self.stop_event.is_set() and not self.band.finished:
                t_beat = self.t0 + self.k * self.band.beat_s
                wait = t_beat - LOOKAHEAD_S - self.clock()
                if wait > 0 and self.stop_event.wait(wait):
                    break
                for ev in self.band.beat_events(self.k, t_beat, self.clock()):
                    self.sched.note(ev.t, ev.ch, ev.pitch, ev.vel, ev.dur_s)
                self.k += 1
            # Let the last notes ring out.
            while not self.stop_event.is_set() and self.sched.pending():
                self.stop_event.wait(0.05)
        except BaseException as exc:  # surfaced in the UI
            self.error = exc
        finally:
            self.done.set()

    def song_time(self) -> float:
        return 0.0 if self.t0 is None else self.clock() - self.t0
