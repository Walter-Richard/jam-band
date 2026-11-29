"""Owns the band state. Runs once per beat.

Only the conductor decides how hard the band plays; parts read its state.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from jam.config import LEVEL_FALL_MARGIN, LEVEL_THRESHOLDS


class EnergySource(Protocol):
    @property
    def snapshot(self): ...
    def energy_stats(self, t0: float, t1: float) -> tuple[float, float, float]: ...
    def activity(self, t0: float, t1: float) -> tuple[float, int]: ...


# How the keys should comp, decided from what you did over the last bar.
COMP_FILL = "fill"          # you left space: answer it
COMP_LAY_BACK = "lay_back"  # you're busy: hold quiet pads under you
COMP_SUPPORT = "support"    # in between: comp along, harder when you dig in


@dataclass(frozen=True)
class Position:
    bar: int            # band bar since the count-in (0-based)
    bar_in_form: int
    chorus: int
    beat: int           # 0-based beat in bar
    beats_per_bar: int
    form_len: int

    @property
    def is_bar_line(self) -> bool:
        return self.beat == 0

    @property
    def is_last_beat(self) -> bool:
        return self.beat == self.beats_per_bar - 1

    @property
    def is_phrase_end_bar(self) -> bool:
        return self.bar_in_form % 4 == 3 or self.bar_in_form == self.form_len - 1

    @property
    def is_last_bar_of_form(self) -> bool:
        return self.bar_in_form == self.form_len - 1


@dataclass(frozen=True)
class BandState:
    level: int = 1            # effective intensity 0..4 the parts should play
    base_level: int = 1       # level from the player's energy alone
    pending_level: int = 1    # what base_level becomes at the next bar line
    energy: float = 0.0
    density: float = 0.0
    density_norm: float = 0.0
    resting: bool = False
    building: bool = False
    layout: bool = False
    push_bars: int = 0
    ending: str = "none"      # none | requested | playing
    fill: bool = False        # drums: fill on this beat
    crash: bool = False       # drums: crash on this beat
    comp_amount: float = 0.5  # keys: 0 = lay back, 1 = comp a lot
    comp_mode: str = COMP_SUPPORT
    comp_reason: str = ""
    bar_notes_per_beat: float = 0.0   # your notes per beat over the last bar
    bar_playing: float = 0.0          # fraction of the last bar you were playing
    level_changed: bool = False

    def energy_in_level(self) -> float:
        """Where the energy sits within the current level band, 0..1."""
        th = (0.0,) + LEVEL_THRESHOLDS + (1.0,)
        lo, hi = th[self.level], th[self.level + 1]
        return min(1.0, max(0.0, (self.energy - lo) / max(1e-6, hi - lo)))


def level_for(energy: float, margin: float = 0.0) -> int:
    return sum(1 for th in LEVEL_THRESHOLDS if energy >= th - margin)


class Conductor:
    def __init__(self, source: EnergySource, tempo: float, beats_per_bar: int = 4,
                 start_level: int = 1, busy_notes_per_beat: float = 2.0):
        self.src = source
        self.busy = busy_notes_per_beat
        self.beat_s = 60.0 / tempo
        self.bpb = beats_per_bar
        self.bar_s = self.beat_s * beats_per_bar
        self.state = BandState(level=start_level, base_level=start_level, pending_level=start_level)
        self._last_change_t: float | None = None
        self._prev_fill = False
        self._toggle_layout = False
        self._push_requested = False
        self._ending_requested = False

    # -- keyboard overrides (called from the UI thread) ---------------------

    def toggle_layout(self) -> None:
        self._toggle_layout = True

    def push(self) -> None:
        self._push_requested = True

    def request_ending(self) -> None:
        self._ending_requested = True

    @property
    def push_pending(self) -> bool:
        return self._push_requested

    @property
    def ending_requested(self) -> bool:
        return self._ending_requested

    # -- the per-beat decision -----------------------------------------------

    def on_beat(self, pos: Position, now: float) -> BandState:
        s = self.state
        snap = self.src.snapshot
        if self._last_change_t is None:
            self._last_change_t = now

        # Hysteresis. Rising: energy above the next threshold for a full beat.
        # Falling: energy below the threshold (minus a margin) for two bars.
        e_min_beat, _, _ = self.src.energy_stats(now - self.beat_s, now)
        _, _, e_max_2bars = self.src.energy_stats(now - 2 * self.bar_s, now)
        up = level_for(e_min_beat)
        down = level_for(e_max_2bars, LEVEL_FALL_MARGIN)
        base = s.base_level
        if up > base:
            pending = up
        elif down < base and now - self._last_change_t >= 2 * self.bar_s:
            pending = down
        else:
            pending = base

        # Building: energy rose across the last two bars.
        _, m_last, _ = self.src.energy_stats(now - self.bar_s, now)
        _, m_prev, _ = self.src.energy_stats(now - 2 * self.bar_s, now - self.bar_s)
        building = m_last > m_prev + 0.06 and m_last > 0.2

        # Lay out takes effect on the next beat.
        layout = s.layout
        if self._toggle_layout:
            layout = not layout
            self._toggle_layout = False

        push_bars = s.push_bars
        ending = s.ending
        level_changed = False
        if self._ending_requested and ending == "none":
            ending = "requested"
        if pos.is_bar_line:
            # Level and push changes land on bar lines.
            if pending != base:
                level_changed = True
                base = pending
                self._last_change_t = now
            if push_bars > 0:
                push_bars -= 1
            if self._push_requested:
                push_bars = 4
                self._push_requested = False
            if ending == "requested" and pos.bar_in_form == 0 and pos.bar > 0:
                ending = "playing"

        level = 0 if layout else min(4, base + (1 if push_bars > 0 else 0))

        # Drum fills at the end of 4-bar phrases.
        rising_next = pending > base or self._push_requested
        fill = (
            not layout
            and pos.is_last_beat
            and pos.is_phrase_end_bar
            and (building or rising_next
                 or (pos.is_last_bar_of_form and (level >= 2 or ending == "requested")))
        )
        crash = pos.is_bar_line and not layout and (
            self._prev_fill or (level_changed and base >= 3) or ending == "playing"
        )
        self._prev_fill = fill

        # Comping: what did you do over the last bar?
        playing_frac, notes = self.src.activity(now - self.bar_s, now)
        npb = notes / self.bpb
        if snap.resting or playing_frac < 0.35:
            mode, comp = COMP_FILL, 0.75 + 0.25 * snap.energy
            reason = "you're leaving space, so the keys fill it"
        elif npb >= self.busy or snap.density_norm >= 0.6:
            mode, comp = COMP_LAY_BACK, 0.1
            reason = "you're busy, so the keys hold quiet pads under you"
        else:
            mode, comp = COMP_SUPPORT, 0.3 + 0.5 * snap.energy
            reason = ("you're digging in, so the keys comp harder" if snap.energy > 0.6
                      else "comping along with you")
        comp = min(1.0, max(0.0, comp))

        self.state = BandState(
            level=level, base_level=base, pending_level=pending, energy=snap.energy,
            density=snap.density, density_norm=snap.density_norm, resting=snap.resting,
            building=building, layout=layout, push_bars=push_bars, ending=ending,
            fill=fill, crash=crash, comp_amount=comp, comp_mode=mode, comp_reason=reason,
            bar_notes_per_beat=npb, bar_playing=playing_frac, level_changed=level_changed,
        )
        return self.state

    def with_state(self, **kw) -> BandState:
        self.state = replace(self.state, **kw)
        return self.state
