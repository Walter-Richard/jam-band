"""Keys, the comper: rootless shell voicings with voice leading, and a rhythm
chosen each bar from what you just played:

  fill      you left space  -> busier figures that answer you
  lay back  you're busy     -> one quiet held pad under you
  support   in between      -> comping that gets busier as you dig in

Rhodes and piano comp with rhythmic hits; organ holds chords (stabs on an
organ sound bad), so it gets its own sustained rhythm menu.
"""

from __future__ import annotations

from jam.chart import Chord
from jam.conductor import COMP_FILL, COMP_LAY_BACK
from jam.config import CH_KEYS
from jam.parts.base import BeatContext, Note, Part

LOW, HIGH = 52, 72
CENTER = 62
ANTIC = -1.0  # duration marker: anticipation of the next bar's chord

# name -> list of (position in bar, duration in beats or ANTIC)
RHYTHMS: dict[str, list[tuple[float, float]]] = {
    "rest":         [],
    "single":       [(0, 1.0)],
    "single_late":  [(2.5, 0.8)],
    "pad":          [(0, 3.9)],
    "antic":        [(3.5, ANTIC)],
    "charleston":   [(0, 0.9), (1.5, 1.2)],
    "stabs24":      [(1, 0.45), (3, 0.45)],
    "pad_antic":    [(0, 3.3), (3.5, ANTIC)],
    "charl_antic":  [(0, 0.9), (1.5, 0.9), (3.5, ANTIC)],
    "stabs_and":    [(1, 0.45), (2.5, 0.4), (3, 0.45)],
    "busy":         [(0, 0.45), (1, 0.45), (2.5, 0.4), (3.5, ANTIC)],
    # sustained shapes for organ
    "halves":       [(0, 1.95), (2, 1.95)],
    "halves_antic": [(0, 1.95), (2, 1.45), (3.5, ANTIC)],
    "pad_push":     [(0, 1.45), (1.5, 2.4)],
}

# style -> comp mode -> list of (rhythm, weight). "low"/"high" = band level <= 2 / >= 3.
MENUS = {
    "rhythmic": {
        "lay_back": {"low": [("pad", 3), ("single", 1)], "high": [("pad", 3), ("single", 1)]},
        "support":  {"low": [("charleston", 3), ("pad_antic", 2), ("stabs24", 1), ("single_late", 1)],
                     "high": [("charleston", 2), ("stabs24", 2), ("charl_antic", 1)]},
        "fill":     {"low": [("charleston", 2), ("charl_antic", 2), ("stabs_and", 1)],
                     "high": [("charl_antic", 2), ("stabs_and", 2), ("busy", 2)]},
    },
    "sustained": {
        "lay_back": {"low": [("pad", 1)], "high": [("pad", 1)]},
        "support":  {"low": [("pad", 2), ("pad_antic", 2)], "high": [("pad_antic", 2), ("halves", 2)]},
        "fill":     {"low": [("halves", 2), ("pad_push", 2)], "high": [("halves_antic", 2), ("pad_push", 1)]},
    },
}
STYLE_FOR_SOUND = {"rhodes": "rhythmic", "piano": "rhythmic", "organ": "sustained"}


def voicing_sets(chord: Chord, size: int) -> list[list[int]]:
    """Pitch-class sets: 3rd + 7th (the shell) plus colour tones."""
    shell = [chord.third, chord.seventh if chord.seventh is not None else chord.fifth]
    colours = list(chord.colours)
    if size <= 3:
        return [[(chord.root + i) % 12 for i in shell + [c]] for c in colours]
    extra = colours[:2] if len(colours) >= 2 else colours + [chord.fifth]
    return [[(chord.root + i) % 12 for i in shell + extra]]


def placements(pcs: list[int], lo: int = LOW, hi: int = HIGH) -> list[tuple[int, ...]]:
    """Every close-position placement of the pitch classes within [lo, hi]."""
    pcs = sorted(set(p % 12 for p in pcs))
    out = []
    for start in range(len(pcs)):
        order = pcs[start:] + pcs[:start]
        for base in range(lo, lo + 12):
            if base % 12 != order[0]:
                continue
            for octave in (0, 12):
                notes = [base + octave]
                for pc in order[1:]:
                    n = notes[-1] + 1
                    while n % 12 != pc:
                        n += 1
                    notes.append(n)
                if notes[-1] <= hi:
                    out.append(tuple(notes))
    # Also open (drop-2) shapes for 4-note sets, which sit better on a Rhodes.
    if len(pcs) == 4:
        for v in list(out):
            drop = sorted([v[2] - 12] + [v[0], v[1], v[3]])
            if drop[0] >= lo:
                out.append(tuple(drop))
    return sorted(set(out))


def movement(new: tuple[int, ...], old: tuple[int, ...] | None) -> float:
    if not old:
        return abs(sum(new) / len(new) - CENTER)
    cost = sum(min(abs(n - o) for o in old) for n in new)
    cost += sum(min(abs(o - n) for n in new) for o in old)
    return cost + 0.3 * abs(sum(new) / len(new) - CENTER)


def best_voicing(chord: Chord, size: int, prev: tuple[int, ...] | None) -> tuple[int, ...]:
    cands = [v for pcs in voicing_sets(chord, size) for v in placements(pcs)]
    return min(cands, key=lambda v: movement(v, prev))


class Keys(Part):
    role = "keys"
    channel = CH_KEYS

    def __init__(self, sound: str = "rhodes"):
        self.prev_voicing: tuple[int, ...] | None = None
        self.style = STYLE_FOR_SOUND.get(sound, "rhythmic")
        self.rhythm_name = "pad"
        self.mode = "support"
        self.hits: list[tuple[float, float]] = []
        self._anticipated = False      # last bar already hit this bar's chord on the and of 4
        self._played_beat = set()
        self.hits_this_bar = 0
        self.hit_log: list[int] = []   # hits per finished bar (tests / UI)

    def set_sound(self, sound: str) -> None:
        self.style = STYLE_FOR_SOUND.get(sound, "rhythmic")

    def _choose_rhythm(self, ctx: BeatContext) -> str:
        s, rng = ctx.state, ctx.rng
        band = "high" if s.level >= 3 else "low"
        menu = MENUS[self.style][s.comp_mode][band]
        if s.level == 0 and s.comp_mode != COMP_FILL:
            return "pad"
        names, weights = zip(*menu)
        return rng.choices(names, weights=weights)[0]

    def bar_start(self, ctx: BeatContext) -> None:
        if ctx.pos.bar > 0:
            self.hit_log.append(self.hits_this_bar)
        self.hits_this_bar = 0
        self.mode = ctx.state.comp_mode
        self.rhythm_name = self._choose_rhythm(ctx)
        hits = list(RHYTHMS[self.rhythm_name])
        if self._anticipated:
            hits = [h for h in hits if h[0] != 0]
        self._anticipated = False
        self.hits = hits
        self._played_beat = set()

    def _vel(self, ctx: BeatContext) -> float:
        s = ctx.state
        v = 52 + 44 * s.energy
        if self.mode == COMP_LAY_BACK:
            v *= 0.8           # stay under the soloist
        return v * (0.85 if s.level == 0 else 1.0)

    def _voice(self, chord: Chord, ctx: BeatContext, pos: float, dur: float) -> list[Note]:
        size = 3 if ctx.state.energy < 0.5 and self.style == "rhythmic" else 4
        v = best_voicing(chord, size, self.prev_voicing)
        self.prev_voicing = v
        vel = self._vel(ctx)
        self.hits_this_bar += 1
        self._played_beat.add(ctx.beat)
        return [Note(pos, p, vel - 4 * i, dur, self.channel) for i, p in enumerate(reversed(v))]

    def beat(self, ctx: BeatContext) -> list[Note]:
        s, rng, b = ctx.state, ctx.rng, ctx.beat
        if s.layout:
            return []
        notes: list[Note] = []
        for pos, dur in self.hits:
            if not (b <= pos < b + 1):
                continue
            # You got busy mid-bar: drop the rest of this bar's hits.
            if (b != 0 and self.style == "rhythmic" and s.density_norm > 0.6
                    and rng.random() < (s.density_norm - 0.45) * 1.5):
                continue
            if dur == ANTIC:
                ending_next = s.ending != "none" and ctx.pos.is_last_bar_of_form
                if b == ctx.pos.beats_per_bar - 1 and not ending_next:
                    notes += self._voice(ctx.next_bar_chord, ctx, pos - b, 1.6)
                    self._anticipated = True
                continue
            notes += self._voice(ctx.bar.chord_at(int(pos)), ctx, pos - b, dur)
        # You stopped mid-bar: answer within the beat.
        if s.resting and not notes and b not in self._played_beat:
            if self.style == "rhythmic" and rng.random() < 0.6:
                notes += self._voice(ctx.chord, ctx, rng.choice([0.0, 0.5]), 0.45)
            elif self.style == "sustained" and b in (0, 2) and rng.random() < 0.5:
                notes += self._voice(ctx.chord, ctx, 0.0, 1.9)
        return notes

    def ending(self, ctx: BeatContext) -> list[Note]:
        v = best_voicing(ctx.chord, 4, self.prev_voicing)
        return [Note(0, p, 92, 3.5, self.channel) for p in v]
