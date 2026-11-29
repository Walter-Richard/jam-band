"""Scales to solo with: one set for the whole tune, and one per chord.

Scales are written as degrees ("1 b3 4 b5 5 b7") so the interval labels on the
fretboard come out right (a lydian #4 is shown as #4, not b5).
"""

from __future__ import annotations

from jam.chart import FLAT_NAMES, SHARP_NAMES, Chart, Chord, Key

MAJOR_STEPS = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}

# id -> (display name, category, degrees)
SCALES: dict[str, tuple[str, str, str]] = {
    "minor_pentatonic": ("minor pentatonic", "pentatonic", "1 b3 4 5 b7"),
    "major_pentatonic": ("major pentatonic", "pentatonic", "1 2 3 5 6"),
    "blues":            ("blues scale", "blues", "1 b3 4 b5 5 b7"),
    "major_blues":      ("major blues", "blues", "1 2 b3 3 5 6"),
    "major":            ("major (ionian)", "mode", "1 2 3 4 5 6 7"),
    "dorian":           ("dorian", "mode", "1 2 b3 4 5 6 b7"),
    "phrygian":         ("phrygian", "mode", "1 b2 b3 4 5 b6 b7"),
    "lydian":           ("lydian", "mode", "1 2 3 #4 5 6 7"),
    "mixolydian":       ("mixolydian", "mode", "1 2 3 4 5 6 b7"),
    "aeolian":          ("natural minor (aeolian)", "mode", "1 2 b3 4 5 b6 b7"),
    "locrian":          ("locrian", "mode", "1 b2 b3 4 b5 b6 b7"),
    "harmonic_minor":   ("harmonic minor", "mode", "1 2 b3 4 5 b6 7"),
    "melodic_minor":    ("melodic minor", "mode", "1 2 b3 4 5 6 7"),
    "diminished":       ("diminished (whole-half)", "mode", "1 2 b3 4 b5 b6 6 7"),
    "altered":          ("altered", "mode", "1 b2 #2 3 #4 b6 b7"),
}

# Chord quality -> scales that fit, best first. The first "mode" is the chord
# scale; the first "pentatonic" is the pentatonic for following the changes.
CHORD_SCALES: dict[str, list[str]] = {
    "7":     ["mixolydian", "major_pentatonic", "blues", "minor_pentatonic", "major_blues"],
    "9":     ["mixolydian", "major_pentatonic", "blues", "minor_pentatonic"],
    "13":    ["mixolydian", "major_pentatonic", "blues", "minor_pentatonic"],
    "7#9":   ["altered", "minor_pentatonic", "blues", "mixolydian"],
    "sus":   ["mixolydian", "minor_pentatonic", "major_pentatonic"],
    "maj":   ["major", "major_pentatonic", "lydian"],
    "maj7":  ["major", "major_pentatonic", "lydian"],
    "6":     ["major", "major_pentatonic", "major_blues"],
    "m":     ["aeolian", "minor_pentatonic", "dorian", "blues"],
    "m7":    ["dorian", "minor_pentatonic", "aeolian", "blues"],
    "m9":    ["dorian", "minor_pentatonic", "aeolian"],
    "m6":    ["melodic_minor", "minor_pentatonic", "dorian"],
    "mmaj7": ["melodic_minor", "minor_pentatonic", "harmonic_minor"],
    "m7b5":  ["locrian", "minor_pentatonic"],
    "dim7":  ["diminished"],
}

DEFAULT_KEY_SCALES = {False: ["major_pentatonic", "major"], True: ["minor_pentatonic", "aeolian"]}


def degree_semitones(degree: str) -> int:
    acc = degree.count("#") - degree.count("b")
    return (MAJOR_STEPS[int(degree.strip("#b"))] + acc) % 12


def scale(scale_id: str, root: int, key: Key, chord_tones: list[int] | None = None) -> dict:
    name, category, degrees = SCALES[scale_id]
    notes = []
    for d in degrees.split():
        pc = (root + degree_semitones(d)) % 12
        natural = (root + MAJOR_STEPS[int(d.strip("#b"))]) % 12
        if pc == natural:
            spelled = key.pc_name(pc)
        else:  # altered degree: spell it the way it's written (b5 = Eb in A, not D#)
            spelled = (FLAT_NAMES if "b" in d else SHARP_NAMES)[pc]
        notes.append({"pc": pc, "degree": d, "name": spelled})
    return {
        "id": scale_id,
        "name": f"{key.pc_name(root)} {name}",
        "short": name,
        "category": category,
        "root": root,
        "notes": notes,
        "chord_tones": chord_tones or [],
    }


def chord_info(chord: Chord, key: Key) -> dict:
    tones = [(chord.root + i) % 12 for i in chord.chord_tones()]
    return {
        "name": chord.name,
        "numeral": chord.numeral,
        "root": chord.root,
        "tones": tones,
        "tone_names": [key.pc_name(p) for p in tones],
        "scales": [scale(s, chord.root, key, tones) for s in CHORD_SCALES[chord.quality]],
    }


def key_scales(chart: Chart, scale_ids: list[str] | None = None) -> list[dict]:
    ids = scale_ids or DEFAULT_KEY_SCALES[chart.key.minor]
    tonic_chord = chart.bars[0].chord_at(0)
    tones = [(tonic_chord.root + i) % 12 for i in tonic_chord.chord_tones()]
    return [scale(s, chart.key.tonic, chart.key, tones) for s in ids]
