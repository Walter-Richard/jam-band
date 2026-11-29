"""The interface every band part implements."""

from __future__ import annotations

import random
from dataclasses import dataclass

from jam.chart import Bar, Chart, Chord
from jam.conductor import BandState, Position


@dataclass
class Note:
    pos: float          # beats from the start of the current beat (0..1, may exceed)
    pitch: int
    vel: float
    dur: float          # beats
    ch: int
    swing: bool = True  # False for triplets/16ths that are already placed exactly


@dataclass
class BeatContext:
    pos: Position
    chart: Chart
    bar: Bar
    chord: Chord            # chord sounding on this beat
    next_chord: Chord       # chord on the next beat
    next_bar_chord: Chord   # chord on beat 1 of the next bar
    state: BandState
    feel: str
    rng: random.Random

    @property
    def beat(self) -> int:
        return self.pos.beat

    @property
    def change_here(self) -> bool:
        return self.bar.changes_at(self.pos.beat)

    @property
    def change_next(self) -> bool:
        """Does a new chord start on the next beat?"""
        nb = self.pos.beat + 1
        if nb >= self.pos.beats_per_bar:
            return True  # treat every bar line as a target for the bass
        return self.bar.changes_at(nb)


class Part:
    role: str = "part"
    channel: int = 0

    def bar_start(self, ctx: BeatContext) -> None:
        """Choose this bar's pattern. Called on beat 1 before beat()."""

    def beat(self, ctx: BeatContext) -> list[Note]:
        """Notes for this beat."""
        return []

    def count_in(self, beat: int, beats_per_bar: int) -> list[Note]:
        return []

    def ending(self, ctx: BeatContext) -> list[Note]:
        """The final hit on beat 1 of the ending bar."""
        return []


def nearest_pitch(pc: int, ref: float, lo: int, hi: int) -> int:
    """The pitch with pitch class pc in [lo, hi] closest to ref (ties go low)."""
    best = None
    for p in range(lo, hi + 1):
        if p % 12 == pc % 12 and (best is None or abs(p - ref) < abs(best - ref)):
            best = p
    if best is None:
        raise ValueError(f"No pitch class {pc} in range {lo}..{hi}")
    return best
