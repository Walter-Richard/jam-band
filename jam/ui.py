"""Terminal UI: live meters with rich, and a non-blocking key reader."""

from __future__ import annotations

import os
import select
import sys
from dataclasses import dataclass, field

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


class KeyReader:
    """Single keypresses without Enter. No-op when stdin isn't a terminal."""

    def __init__(self):
        self.enabled = sys.stdin.isatty()
        self._old = None

    def __enter__(self):
        if self.enabled:
            import termios
            import tty

            self._fd = sys.stdin.fileno()
            self._old = termios.tcgetattr(self._fd)
            tty.setcbreak(self._fd)
        return self

    def __exit__(self, *exc):
        if self._old is not None:
            import termios

            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old)

    def read(self) -> list[str]:
        keys = []
        if not self.enabled:
            return keys
        while select.select([sys.stdin], [], [], 0)[0]:
            ch = os.read(self._fd, 1).decode(errors="ignore")
            if not ch:
                break
            keys.append(ch)
        return keys


def meter(value: float, width: int = 28, style: str = "green") -> Text:
    value = max(0.0, min(1.0, value))
    filled = int(round(value * width))
    t = Text()
    t.append("█" * filled, style=style)
    t.append("░" * (width - filled), style="grey30")
    return t


LEVEL_STYLE = ["blue", "cyan", "green", "yellow", "red"]


@dataclass
class View:
    """Everything the screen shows, filled in by the app each frame."""

    title: str = ""
    mode: str = "ready"           # ready | calibrating | countin | playing | ending | done | listen
    message: str = ""
    warning: str = ""
    snapshot: object = None
    chart_labels: list[str] = field(default_factory=list)
    bar_in_form: int | None = None
    chorus: int = 0
    beat: int = 0
    beats_per_bar: int = 4
    state: object = None
    push_pending: bool = False
    ending_requested: bool = False
    calib_phase: str = ""
    calib_left: float = 0.0
    calib_values: dict | None = None
    show_band: bool = True


def _chart_grid(view: View) -> Table:
    grid = Table.grid(padding=(0, 1))
    for _ in range(4):
        grid.add_column(min_width=10)
    row = []
    for i, label in enumerate(view.chart_labels):
        style = "bold black on yellow" if i == view.bar_in_form else "white"
        row.append(Text(f" {label:<8}", style=style))
        if len(row) == 4:
            grid.add_row(*row)
            row = []
    if row:
        grid.add_row(*row)
    return grid


def render(view: View) -> Panel:
    snap, st = view.snapshot, view.state
    parts = []

    if view.mode == "calibrating":
        t = Text()
        t.append(f"Calibrating: {view.calib_phase}\n", style="bold magenta")
        t.append(f"{view.calib_left:4.1f} s left\n\n")
        if snap is not None:
            t.append("Mic level ")
            t.append_text(meter((snap.rms_db + 80) / 80, style="magenta"))
            t.append(f"  {snap.rms_db:6.1f} dB\n")
        parts.append(t)
    else:
        if view.show_band and view.chart_labels:
            parts.append(_chart_grid(view))
            pos = Text()
            if view.mode in ("playing", "ending") and view.bar_in_form is not None:
                beats = "".join("●" if i == view.beat else "○" for i in range(view.beats_per_bar))
                pos.append(f"Chorus {view.chorus + 1}   Bar {view.bar_in_form + 1}/{len(view.chart_labels)}   {beats}\n")
            elif view.mode == "countin":
                pos.append("Count in...\n", style="bold")
            parts.append(pos)

        if snap is not None:
            m = Table.grid(padding=(0, 1))
            m.add_column(width=10)
            m.add_column()
            m.add_column()
            m.add_row("Energy", meter(snap.energy, style="green"), f"{snap.energy:4.2f}")
            m.add_row("Density", meter(snap.density_norm, style="cyan"), f"{snap.density:3.1f} notes/beat")
            m.add_row("Loudness", meter(snap.loudness, style="grey70"), f"{snap.rms_db:6.1f} dB")
            m.add_row("Resting", Text("yes" if snap.resting else "no",
                                      style="yellow" if snap.resting else "grey50"), "")
            parts.append(m)

        if view.show_band and st is not None and view.mode in ("playing", "ending", "countin"):
            b = Text("\nBand     ")
            for i in range(5):
                b.append("▮ " if i <= st.level else "▯ ", style=LEVEL_STYLE[st.level] if i <= st.level else "grey30")
            b.append(f" level {st.level}/4")
            if st.pending_level != st.base_level:
                b.append(f"  → {st.pending_level} next bar", style="italic")
            if st.building:
                b.append("  building ↑", style="bold yellow")
            b.append(f"\nComping  {st.comp_amount:4.2f}\n")
            flags = []
            if st.layout:
                flags.append(("[ LAY OUT ]", "bold blue"))
            if st.push_bars or view.push_pending:
                flags.append((f"[ PUSH {st.push_bars or 4} bars ]", "bold red"))
            if view.ending_requested or st.ending != "none":
                flags.append(("[ ENDING after this chorus ]", "bold magenta"))
            for text, style in flags:
                b.append(text + "  ", style=style)
            parts.append(b)

    if view.message:
        parts.append(Text("\n" + view.message, style="bold"))
    if view.warning:
        parts.append(Text("\n" + view.warning, style="bold red"))
    if view.mode == "listen":
        keys = "c calibrate · q quit"
    elif view.mode in ("ready", "done"):
        keys = "space start · c calibrate · q quit"
    elif view.mode == "calibrating":
        keys = "q quit"
    else:
        keys = "l lay out · p push · e ending · q quit"
    parts.append(Text("\n" + keys, style="grey62"))
    return Panel(Group(*parts), title=view.title, border_style="grey50")
