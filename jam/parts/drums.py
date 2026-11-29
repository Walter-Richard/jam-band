"""Drums on the GM kit: five grooves (one per intensity level), fills, crashes."""

from __future__ import annotations

from jam.config import CH_DRUMS
from jam.parts.base import BeatContext, Note, Part

KICK, RIM, SNARE = 36, 37, 38
HAT, PEDAL, OPEN_HAT = 42, 44, 46
RIDE, BELL, CRASH, CRASH2 = 51, 53, 49, 57
TOM_HI, TOM_MID, TOM_LOW, TOM_FLOOR = 50, 47, 45, 43

# Each groove: list of (instrument, position in bar in beats, velocity).
# 8th-note offbeats sit at x.5 and get swung by the feel.


def _eighths(inst, on, off):
    hits = []
    for b in range(4):
        hits.append((inst, b, on))
        hits.append((inst, b + 0.5, off))
    return hits


GROOVES: dict[int, list[tuple[int, float, int]]] = {
    # 0: rim and closed hat
    0: [(HAT, b, 48) for b in range(4)]
       + [(RIM, 1, 62), (RIM, 3, 62), (KICK, 0, 52), (KICK, 2, 40)],
    # 1: light hat groove
    1: _eighths(HAT, 62, 40)
       + [(RIM, 1, 74), (RIM, 3, 74), (KICK, 0, 64), (KICK, 2, 56)],
    # 2: full groove on the hat
    2: _eighths(HAT, 76, 52)
       + [(SNARE, 1, 92), (SNARE, 3, 94), (KICK, 0, 86), (KICK, 2, 80)],
    # 3: ride, kick, snare on 2 and 4, foot hat on 2 and 4
    3: _eighths(RIDE, 86, 62)
       + [(PEDAL, 1, 66), (PEDAL, 3, 66), (SNARE, 1, 102), (SNARE, 3, 104),
          (KICK, 0, 94), (KICK, 2, 88)],
    # 4: ride with bell accents, busier kick (crashes added below)
    4: _eighths(RIDE, 94, 70)
       + [(BELL, 1, 70), (BELL, 3, 70), (PEDAL, 1, 70), (PEDAL, 3, 70),
          (SNARE, 1, 112), (SNARE, 3, 114),
          (KICK, 0, 102), (KICK, 1.5, 78), (KICK, 2, 96), (KICK, 3.5, 80)],
}

GROOVE_NAMES = ["rim and hat", "light hat groove", "full groove on hat",
                "ride, 2 and 4", "ride and crashes"]

# Fill voices by number of strokes in the beat (descending around the kit).
FILL_VOICES = {
    3: [SNARE, TOM_HI, TOM_LOW],
    4: [SNARE, SNARE, TOM_HI, TOM_LOW],
    6: [SNARE, SNARE, TOM_HI, TOM_HI, TOM_LOW, TOM_FLOOR],
    8: [SNARE, SNARE, SNARE, TOM_HI, TOM_HI, TOM_MID, TOM_LOW, TOM_FLOOR],
}

# Optional extra kicks, played with a probability that grows with energy.
EXTRA_KICKS = {2: [(1.5, 62)], 3: [(1.5, 70), (3.5, 66)], 4: [(2.5, 70)]}


class Drums(Part):
    role = "drums"
    channel = CH_DRUMS

    def __init__(self):
        self._bar_hits: list[tuple[int, float, int]] = []
        self._ghost_p = 0.0
        self.groove = "rim and hat"

    def bar_start(self, ctx: BeatContext) -> None:
        s, rng = ctx.state, ctx.rng
        level = s.level
        hits = list(GROOVES[level])
        e = s.energy_in_level()
        for pos, vel in EXTRA_KICKS.get(level, []):
            if rng.random() < 0.15 + 0.5 * e:
                hits.append((KICK, pos, vel))
        if level == 4 and ctx.pos.bar % 2 == 0:
            hits.append((CRASH2, 0, 96))
        # Ghost notes on swung offbeats, more with energy.
        self._ghost_p = 0.0 if level < 2 else 0.08 + 0.35 * e
        self._bar_hits = hits
        self.groove = GROOVE_NAMES[level]

    def _scale(self, ctx: BeatContext) -> float:
        s = ctx.state
        scale = 0.84 + 0.3 * s.energy_in_level()
        if s.layout:
            scale *= 0.6
        return scale

    def beat(self, ctx: BeatContext) -> list[Note]:
        s, rng, b = ctx.state, ctx.rng, ctx.beat
        scale = self._scale(ctx)
        if s.fill:
            notes = self._fill(ctx, scale)
        else:
            notes = [Note(pos - b, inst, vel * scale, 0.25, self.channel)
                     for inst, pos, vel in self._bar_hits if b <= pos < b + 1]
            if self._ghost_p and b not in (1, 3) and rng.random() < self._ghost_p:
                notes.append(Note(0.5, SNARE, 30 + 12 * rng.random(), 0.2, self.channel))
        if s.crash:
            vel = 70 if s.level <= 1 else 104
            notes.append(Note(0, CRASH, vel * scale, 1.0, self.channel))
            if not any(n.pitch == KICK and n.pos == 0 for n in notes):
                notes.append(Note(0, KICK, 96 * scale, 0.25, self.channel))
        return notes

    def _fill(self, ctx: BeatContext, scale: float) -> list[Note]:
        level = max(ctx.state.level, ctx.state.pending_level)
        ch = self.channel
        if level <= 1:
            return [Note(0, HAT, 55 * scale, 0.2, ch), Note(0.5, SNARE, 60 * scale, 0.2, ch),
                    Note(0.75 if ctx.feel == "straight" else 5 / 6, SNARE, 70 * scale, 0.2, ch, False)]
        if ctx.feel == "shuffle":
            steps = [i / 3 for i in range(3)] if level == 2 else [i / 6 for i in range(6)]
        else:
            steps = [i / 4 for i in range(4)] if level == 2 else [i / 8 for i in range(8)]
        pick = FILL_VOICES[len(steps)]
        notes = [Note(0, KICK, 90 * scale, 0.2, ch)]
        for i, (p, inst) in enumerate(zip(steps, pick)):
            vel = (72 + 40 * i / max(1, len(steps) - 1)) * scale
            notes.append(Note(p, inst, vel, 0.2, ch, swing=False))
        return notes

    def count_in(self, beat: int, beats_per_bar: int) -> list[Note]:
        return [Note(0, HAT, 100 if beat == 0 else 80, 0.2, self.channel)]

    def ending(self, ctx: BeatContext) -> list[Note]:
        ch = self.channel
        return [Note(0, CRASH, 112, 3.0, ch), Note(0, CRASH2, 100, 3.0, ch),
                Note(0, KICK, 112, 0.5, ch), Note(0, SNARE, 90, 0.3, ch)]
