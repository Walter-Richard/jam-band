"""Song forms written in Roman numerals, transposed to a key at load time.

Bar syntax in YAML:  "I7"  one chord for the whole bar
                     "ii7 V7"  chords split evenly across the bar
                     "ii7:3 V7:1"  explicit beat counts
Numerals are relative to the major scale of the tonic; use b/# for altered
degrees (bIII, bVI, bVII). Lowercase numerals with no quality default to minor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

CHARTS_DIR = Path(__file__).parent / "charts"

NOTE_PCS = {
    "C": 0, "B#": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3, "E": 4, "FB": 4,
    "F": 5, "E#": 5, "F#": 6, "GB": 6, "G": 7, "G#": 8, "AB": 8, "A": 9,
    "A#": 10, "BB": 10, "B": 11, "CB": 11,
}
SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
FLAT_KEYS_MAJOR = {5, 10, 3, 8, 1, 6}      # F Bb Eb Ab Db Gb
FLAT_KEYS_MINOR = {2, 7, 0, 5, 10, 3}      # Dm Gm Cm Fm Bbm Ebm

MAJOR_SCALE = [0, 2, 4, 5, 7, 9, 11]
NUMERALS = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7}

# Quality -> (third, fifth, seventh or None, colour tones for voicings)
# Intervals are semitones above the root.
QUALITIES: dict[str, tuple[int, int, int | None, tuple[int, ...]]] = {
    "maj":   (4, 7, None, (14, 9)),     # triad: add 9, 6
    "m":     (3, 7, None, (14, 10)),
    "7":     (4, 7, 10, (14, 21)),      # dominant: 9, 13
    "9":     (4, 7, 10, (14, 21)),
    "13":    (4, 7, 10, (21, 14)),
    "maj7":  (4, 7, 11, (14, 21)),
    "6":     (4, 7, 9, (14,)),          # the 6 acts as the "seventh" slot
    "m7":    (3, 7, 10, (14, 17)),      # 9, 11
    "m9":    (3, 7, 10, (14, 17)),
    "m6":    (3, 7, 9, (14,)),
    "mmaj7": (3, 7, 11, (14,)),
    "m7b5":  (3, 6, 10, (17, 14)),
    "dim7":  (3, 6, 9, (14,)),
    "7#9":   (4, 7, 10, (15, 21)),
    "sus":   (5, 7, 10, (14, 21)),      # 7sus4
}
QUALITY_ALIASES = {
    "": None, "M": "maj", "maj": "maj", "min": "m", "-": "m", "m": "m",
    "7": "7", "9": "9", "13": "13", "maj7": "maj7", "M7": "maj7", "^7": "maj7",
    "6": "6", "m7": "m7", "-7": "m7", "min7": "m7", "m9": "m9", "m6": "m6",
    "mmaj7": "mmaj7", "m7b5": "m7b5", "ø": "m7b5", "o7": "dim7", "dim7": "dim7",
    "7#9": "7#9", "7sus": "sus", "sus": "sus", "7sus4": "sus",
}
LOWERCASE_QUALITY = {"7": "m7", "9": "m9", "13": "m7", "6": "m6", "maj7": "mmaj7", "maj": "m"}
QUALITY_DISPLAY = {
    "maj": "", "m": "m", "7": "7", "9": "9", "13": "13", "maj7": "maj7", "6": "6",
    "m7": "m7", "m9": "m9", "m6": "m6", "mmaj7": "m(maj7)", "m7b5": "m7b5",
    "dim7": "dim7", "7#9": "7#9", "sus": "7sus4",
}

ROMAN_RE = re.compile(r"^([b#]?)(VII|VI|V|IV|III|II|I|vii|vi|v|iv|iii|ii|i)(.*)$")


@dataclass(frozen=True)
class Chord:
    root: int           # pitch class 0..11
    quality: str        # key into QUALITIES
    name: str           # display name, e.g. "A7"
    numeral: str        # source numeral, e.g. "I7"

    @property
    def third(self) -> int:
        return QUALITIES[self.quality][0]

    @property
    def fifth(self) -> int:
        return QUALITIES[self.quality][1]

    @property
    def seventh(self) -> int | None:
        return QUALITIES[self.quality][2]

    @property
    def colours(self) -> tuple[int, ...]:
        return QUALITIES[self.quality][3]

    def chord_tones(self) -> list[int]:
        """Pitch-class intervals of root, 3rd, 5th and (if any) 7th."""
        tones = [0, self.third, self.fifth]
        if self.seventh is not None:
            tones.append(self.seventh)
        return tones

    def scale(self) -> list[int]:
        """A chord-scale for passing tones (intervals above the root)."""
        third, fifth, sev = self.third, self.fifth, self.seventh
        if third == 4:
            if sev == 11:
                return [0, 2, 4, 5, 7, 9, 11]  # ionian
            return [0, 2, 4, 5, 7, 9, 10]      # mixolydian
        if third == 5:
            return [0, 2, 5, 7, 9, 10]
        if fifth == 6:
            return [0, 2, 3, 5, 6, 8, 10] if sev == 10 else [0, 2, 3, 5, 6, 8, 9, 11]
        return [0, 2, 3, 5, 7, 9, 10]          # dorian


@dataclass(frozen=True)
class ChordSlot:
    chord: Chord
    start_beat: int
    beats: int


@dataclass(frozen=True)
class Bar:
    slots: tuple[ChordSlot, ...]

    def chord_at(self, beat: int) -> Chord:
        for slot in self.slots:
            if slot.start_beat <= beat < slot.start_beat + slot.beats:
                return slot.chord
        return self.slots[-1].chord

    def changes_at(self, beat: int) -> bool:
        return any(s.start_beat == beat for s in self.slots)

    @property
    def label(self) -> str:
        return " ".join(s.chord.name for s in self.slots)


@dataclass(frozen=True)
class Key:
    tonic: int
    minor: bool

    @property
    def use_flats(self) -> bool:
        return self.tonic in (FLAT_KEYS_MINOR if self.minor else FLAT_KEYS_MAJOR)

    @property
    def name(self) -> str:
        names = FLAT_NAMES if self.use_flats else SHARP_NAMES
        return names[self.tonic] + ("m" if self.minor else "")

    def pc_name(self, pc: int) -> str:
        return (FLAT_NAMES if self.use_flats else SHARP_NAMES)[pc % 12]


@dataclass(frozen=True)
class Chart:
    name: str
    form_id: str
    key: Key
    feel: str
    beats_per_bar: int
    bars: tuple[Bar, ...]
    scales: tuple[str, ...] = ()   # whole-tune scale ids for soloing (see scales.py)

    def __len__(self) -> int:
        return len(self.bars)


def parse_key(text: str) -> Key:
    """'A', 'Bb', 'F#m', 'C minor', 'Ebmin' -> Key."""
    t = text.strip().replace(" ", "")
    minor = False
    for suffix in ("minor", "min", "m"):
        if t.lower().endswith(suffix) and len(t) > len(suffix):
            head = t[: -len(suffix)]
            if head.upper() in NOTE_PCS:
                t, minor = head, True
                break
    for suffix in ("major", "maj"):
        if t.lower().endswith(suffix) and len(t) > len(suffix):
            t = t[: -len(suffix)]
    pc = NOTE_PCS.get(t[:1].upper() + t[1:].upper().replace("♭", "B").replace("♯", "#"))
    if pc is None:
        raise ValueError(f"Unknown key {text!r}. Try A, Bb, F#, Em, C minor ...")
    return Key(pc, minor)


def parse_numeral(token: str, key: Key) -> Chord:
    m = ROMAN_RE.match(token.strip())
    if not m:
        raise ValueError(f"Can't read chord {token!r}; expected a Roman numeral like I7 or bVI7")
    acc, numeral, qual_text = m.groups()
    degree = NUMERALS[numeral.upper()]
    offset = MAJOR_SCALE[degree - 1] + (-1 if acc == "b" else 1 if acc == "#" else 0)
    if qual_text not in QUALITY_ALIASES:
        raise ValueError(f"Unknown chord quality {qual_text!r} in {token!r}")
    quality = QUALITY_ALIASES[qual_text]
    if quality is None:
        quality = "m" if numeral.islower() else "maj"
    elif numeral.islower():
        # Lowercase numerals are minor: ii7 = m7, i6 = m6, i(maj7) = m(maj7).
        quality = LOWERCASE_QUALITY.get(quality, quality)
    root = (key.tonic + offset) % 12
    return Chord(root, quality, key.pc_name(root) + QUALITY_DISPLAY[quality], token.strip())


def parse_bar(text: str, key: Key, beats_per_bar: int) -> Bar:
    parts = str(text).split()
    if not parts:
        raise ValueError("Empty bar in chart")
    explicit = [p.split(":") for p in parts]
    if any(len(e) == 2 for e in explicit):
        beats = [int(e[1]) if len(e) == 2 else 0 for e in explicit]
        rest = beats_per_bar - sum(beats)
        free = [i for i, b in enumerate(beats) if b == 0]
        for i in free:
            beats[i] = rest // len(free)
    else:
        each = beats_per_bar // len(parts)
        beats = [each] * len(parts)
        beats[-1] += beats_per_bar - sum(beats)
    if sum(beats) != beats_per_bar or min(beats) <= 0:
        raise ValueError(f"Bar {text!r} doesn't add up to {beats_per_bar} beats")
    slots, start = [], 0
    for (sym, *_), n in zip(explicit, beats):
        slots.append(ChordSlot(parse_numeral(sym, key), start, n))
        start += n
    return Bar(tuple(slots))


def available_forms() -> list[str]:
    return sorted(p.stem for p in CHARTS_DIR.glob("*.yaml"))


def load_chart(form_id: str, key: Key, feel: str | None = None,
               charts_dir: Path = CHARTS_DIR) -> Chart:
    path = charts_dir / f"{form_id}.yaml"
    if not path.exists():
        raise ValueError(f"No form {form_id!r}. Available: {', '.join(available_forms())}")
    data = yaml.safe_load(path.read_text())
    # A minor key on a major form switches to its minor variant when one exists.
    if key.minor and data.get("minor_form"):
        return load_chart(data["minor_form"], key, feel, charts_dir)
    bpb = int(data.get("beats_per_bar", 4))
    bars_src = data["bars"]
    if isinstance(bars_src, str):
        bars_src = [b for b in bars_src.split("|") if b.strip()]
    bars = tuple(parse_bar(b, key, bpb) for b in bars_src)
    return Chart(
        name=data.get("name", form_id),
        form_id=form_id,
        key=key,
        feel=feel or data.get("feel", "straight"),
        beats_per_bar=bpb,
        bars=bars,
        scales=tuple(data.get("scales") or ()),
    )
