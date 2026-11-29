"""Bass: two feel at levels 0-1, walking quarter notes at level 2 and up."""

from __future__ import annotations

from jam.chart import Chord
from jam.config import CH_BASS
from jam.parts.base import BeatContext, Note, Part, nearest_pitch

LOW, HIGH = 28, 55          # E1 .. G3
ROOT_LOW, ROOT_HIGH = 28, 47


class Bass(Part):
    role = "bass"
    channel = CH_BASS

    def __init__(self):
        self.last = 38.0
        self.walking = False
        self._target: int | None = None    # planned root of the next chord
        self._shape: list[int] = []        # walking offsets from the root
        self._root = 40
        self._fifth_next = True

    # -- helpers -----------------------------------------------------------

    def _root_pitch(self, chord: Chord) -> int:
        return nearest_pitch(chord.root, self.last, ROOT_LOW, ROOT_HIGH)

    def _vel(self, ctx: BeatContext, accent: float = 0) -> float:
        s = ctx.state
        v = 74 + 36 * s.energy + accent
        return v * (0.65 if s.layout else 1.0)

    def _start_chord(self, ctx: BeatContext) -> int:
        """Root on a chord change, honouring the root we approached."""
        root = self._target if self._target is not None and self._target % 12 == ctx.chord.root \
            else self._root_pitch(ctx.chord)
        self._target = None
        self._root = root
        self._pick_shape(ctx, root)
        return root

    def _pick_shape(self, ctx: BeatContext, root: int) -> None:
        c, rng = ctx.chord, ctx.rng
        sev = c.seventh if c.seventh is not None else 12
        up = [[c.third, c.fifth], [2, c.third], [c.fifth, 9 if c.third == 4 else 10],
              [12, sev]]
        down = [[sev - 12, c.fifth - 12], [c.fifth - 12, (9 if c.third == 4 else 10) - 12],
                [c.fifth - 12, c.third - 12]]
        options = []
        if root + 9 <= HIGH:
            options += up
        if root - 7 >= LOW:
            options += down
        if root > 42:
            options = [o for o in options if o[0] < 0] or options
        elif root < 33:
            options = [o for o in options if o[0] > 0] or options
        self._shape = rng.choice(options)

    def _approach(self, ctx: BeatContext, target_chord: Chord) -> int:
        target = nearest_pitch(target_chord.root, self.last, ROOT_LOW, ROOT_HIGH)
        self._target = target
        rng = ctx.rng
        r = rng.random()
        options = []
        if r < 0.55:
            options = [target - 1, target + 1]           # chromatic
        elif r < 0.8:
            options = [target + 2, target - 2]           # scale step
        else:
            options = [target + 7, target - 5]           # fifth above/below
        options = [p for p in options if LOW <= p <= HIGH and p != int(self.last)] or [target - 1]
        return min(options, key=lambda p: abs(p - self.last) + rng.random() * 2)

    def _play(self, pitch: int, ctx: BeatContext, dur: float, pos: float = 0.0,
              accent: float = 0) -> Note:
        pitch = max(LOW, min(HIGH, pitch))
        self.last = pitch
        return Note(pos, pitch, self._vel(ctx, accent), dur, self.channel)

    # -- Part interface ------------------------------------------------------

    def bar_start(self, ctx: BeatContext) -> None:
        self.walking = ctx.state.level >= 2

    def beat(self, ctx: BeatContext) -> list[Note]:
        return self._walk(ctx) if self.walking else self._two_feel(ctx)

    def _two_feel(self, ctx: BeatContext) -> list[Note]:
        b, rng = ctx.beat, ctx.rng
        notes = []
        if ctx.change_here and b != 2:
            notes.append(self._play(self._start_chord(ctx), ctx, 1.85, accent=4))
        elif b == 2:
            if ctx.change_here:
                pitch = self._start_chord(ctx)
            elif self._fifth_next:
                pitch = nearest_pitch(ctx.chord.root + ctx.chord.fifth, self.last, LOW, HIGH - 7)
            else:
                pitch = self._root
            self._fifth_next = rng.random() < 0.7
            notes.append(self._play(pitch, ctx, 1.85))
        if b == ctx.pos.beats_per_bar - 1 and ctx.state.level == 1 and rng.random() < 0.35:
            notes.append(self._play(self._approach(ctx, ctx.next_bar_chord), ctx, 0.45, pos=0.5))
        return notes

    def _walk(self, ctx: BeatContext) -> list[Note]:
        b = ctx.beat
        if ctx.change_here:
            return [self._play(self._start_chord(ctx), ctx, 0.92, accent=5)]
        if ctx.change_next:
            return [self._play(self._approach(ctx, ctx.next_chord), ctx, 0.9)]
        # Chord tone or passing tone from the chosen shape.
        slot = max(0, min(len(self._shape) - 1, b - 1))
        return [self._play(self._root + self._shape[slot], ctx, 0.9)]

    def ending(self, ctx: BeatContext) -> list[Note]:
        root = nearest_pitch(ctx.chord.root, 33, LOW, 40)
        return [Note(0, root, 108, 3.5, self.channel)]
