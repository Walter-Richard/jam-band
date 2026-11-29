"""The app is the clock. A priority queue of timestamped events and a sender
thread that fires each one at its time.

Parts write events about one beat-lookahead ahead (~120 ms); the sender sleeps
until each timestamp, so Python jitter of a few ms never accumulates into drift.
"""

from __future__ import annotations

import heapq
import itertools
import threading
import time
from dataclasses import dataclass, field

from jam.output import Output


@dataclass(order=True)
class _Event:
    t: float
    order: int
    kind: str = field(compare=False)          # "on" | "off" | "cc"
    ch: int = field(compare=False)
    a: int = field(compare=False)             # pitch or cc number
    b: int = field(compare=False, default=0)  # velocity or cc value
    token: int = field(compare=False, default=0)


class Scheduler:
    """Thread-safe timestamped note scheduler.

    Note-offs carry the token of the note-on they belong to, so an old note-off
    never cuts a newer note on the same pitch (no clipped or stuck notes).
    """

    def __init__(self, output: Output, clock=time.perf_counter):
        self.out = output
        self.clock = clock
        self._heap: list[_Event] = []
        self._seq = itertools.count()
        self._tokens = itertools.count(1)
        self._cv = threading.Condition()
        self._active: dict[tuple[int, int], int] = {}
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="sender")
        self.late_ms_max = 0.0

    # -- producer side ----------------------------------------------------

    def note(self, t: float, ch: int, pitch: int, vel: int, dur_s: float) -> None:
        token = next(self._tokens)
        vel = max(1, min(127, int(vel)))
        pitch = max(0, min(127, int(pitch)))
        with self._cv:
            heapq.heappush(self._heap, _Event(t, next(self._seq), "on", ch, pitch, vel, token))
            heapq.heappush(self._heap, _Event(t + max(0.02, dur_s), next(self._seq), "off", ch, pitch, 0, token))
            self._cv.notify()

    def cc(self, t: float, ch: int, num: int, val: int) -> None:
        with self._cv:
            heapq.heappush(self._heap, _Event(t, next(self._seq), "cc", ch, num, val))
            self._cv.notify()

    def pending(self) -> int:
        with self._cv:
            return len(self._heap)

    def last_event_time(self) -> float:
        with self._cv:
            return max((e.t for e in self._heap), default=0.0)

    # -- sender side ------------------------------------------------------

    def fire_due(self, now: float) -> float | None:
        """Fire every event due by `now`. Returns time of the next event, if any."""
        due = []
        with self._cv:
            while self._heap and self._heap[0].t <= now:
                due.append(heapq.heappop(self._heap))
            nxt = self._heap[0].t if self._heap else None
        actual = self.clock()
        for ev in due:
            self.late_ms_max = max(self.late_ms_max, (actual - ev.t) * 1000)
            self._dispatch(ev)
        return nxt

    def _dispatch(self, ev: _Event) -> None:
        key = (ev.ch, ev.a)
        if ev.kind == "on":
            if key in self._active:
                self.out.note_off(ev.ch, ev.a)
            self._active[key] = ev.token
            self.out.note_on(ev.ch, ev.a, ev.b)
        elif ev.kind == "off":
            if self._active.get(key) == ev.token:
                del self._active[key]
                self.out.note_off(ev.ch, ev.a)
        else:
            self.out.cc(ev.ch, ev.a, ev.b)

    def active_notes(self) -> int:
        return len(self._active)

    # OS sleeps overshoot by ~2 ms on macOS, so events due within this window
    # are released now. No busy-spinning: a preempted spin loop caused 40+ ms spikes.
    EARLY_S = 0.002

    def _run(self) -> None:
        while True:
            self.fire_due(self.clock() + self.EARLY_S)
            with self._cv:
                if self._stop:
                    return
                if not self._heap:
                    self._cv.wait(timeout=0.05)
                    continue
                delay = self._heap[0].t - self.clock() - self.EARLY_S
                if delay > 0:
                    # Wakes early if a sooner event is pushed (notify).
                    self._cv.wait(timeout=delay)

    def start(self) -> None:
        self._thread.start()

    def flush(self) -> None:
        """Drop everything pending and silence all sounding notes."""
        with self._cv:
            self._heap.clear()
        for (ch, pitch) in list(self._active):
            self.out.note_off(ch, pitch)
        self._active.clear()
        self.out.all_notes_off()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()
        if self._thread.is_alive():
            self._thread.join(timeout=1)
        self.flush()
