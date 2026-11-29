"""Settings that decide who plays what.

The player's instrument is a setting from day one. The band is every role minus
the player's. Only guitar ships in the MVP; the others are listed so adding them
is a config change plus tuning (and, for guitar_comp, a new part).
"""

from __future__ import annotations

from dataclasses import dataclass, field

SAMPLE_RATE = 48_000
BLOCK_SIZE = 512

# MIDI channels (0-indexed; GM drums live on channel 10 = index 9).
CH_BASS = 0
CH_KEYS = 1
CH_GUITAR_COMP = 2
CH_DRUMS = 9

# GM programs (0-indexed).
PROGRAM_FINGERED_BASS = 33
PROGRAM_ACOUSTIC_BASS = 32
PROGRAM_EPIANO = 4  # Electric Piano 1 (Rhodes-like)
PROGRAM_PIANO = 0
PROGRAM_ORGAN = 16  # Drawbar organ (the percussive organ's click made stabs sound bad)

KEYS_PATCHES = {"rhodes": PROGRAM_EPIANO, "piano": PROGRAM_PIANO, "organ": PROGRAM_ORGAN}
BASS_PATCHES = {"fingered": PROGRAM_FINGERED_BASS, "acoustic": PROGRAM_ACOUSTIC_BASS}


@dataclass(frozen=True)
class ListenerProfile:
    """Per-instrument listener thresholds."""

    onset_k: float = 1.6            # adaptive threshold = median * k + delta
    onset_delta: float = 0.6
    onset_min_gap_s: float = 0.050  # ignore onsets closer than this
    gate_above_noise_db: float = 8.0
    density_full: float = 4.0       # onsets/beat that reads as "full" density
    attack_s: float = 0.10
    release_s: float = 1.5
    busy_notes_per_beat: float = 2.0  # at or above this over a bar, the keys lay back
    auto_range: bool = True         # re-fit soft/hard from your recent notes
    auto_range_notes: int = 120     # how many recent notes (about a minute or two of playing)
    auto_range_min_notes: int = 16  # notes needed before the auto range takes over
    min_span_db: float = 8.0        # minimum soft-to-hard calibration span


@dataclass(frozen=True)
class InstrumentProfile:
    name: str
    band_roles: tuple[str, ...]
    ships: bool
    notes: str
    listener: ListenerProfile = field(default_factory=ListenerProfile)


INSTRUMENTS: dict[str, InstrumentProfile] = {
    "guitar": InstrumentProfile(
        "guitar", ("drums", "bass", "keys"), True, "Single note lines, mid register"
    ),
    "bass": InstrumentProfile(
        "bass", ("drums", "keys", "guitar_comp"), False,
        "Low register, onsets matter more than pitch",
        ListenerProfile(onset_k=1.4, density_full=3.0),
    ),
    "piano": InstrumentProfile(
        "piano", ("drums", "bass"), False,
        "Polyphonic, louder transients; recalibrate",
        ListenerProfile(onset_k=1.9),
    ),
    "guitar_comping": InstrumentProfile(
        "guitar_comping", ("drums", "bass", "keys_solo"), False,
        "Strums read as dense; density logic flips",
    ),
}

# Conductor: energy thresholds for intensity levels 1..4.
LEVEL_THRESHOLDS = (0.15, 0.35, 0.55, 0.75)
LEVEL_FALL_MARGIN = 0.05

# Humanizing.
HUMANIZE_VEL = 8
HUMANIZE_MS = 8.0

SWING_RATIO = {"shuffle": 2 / 3, "straight": 0.5}
