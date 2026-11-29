"""Test helpers: a fake energy source and an offline band driver."""

from __future__ import annotations

from jam.band import Band, build_parts
from jam.chart import load_chart, parse_key
from jam.clock import Scheduler
from jam.conductor import Conductor
from jam.listener import Snapshot
from jam.output import RecordingOutput


class FakeSource:
    """Stands in for the Listener: energy as a function of time."""

    def __init__(self, energy_fn, density_fn=lambda t: 0.0, resting_fn=lambda t: False):
        self.energy_fn = energy_fn
        self.density_fn = density_fn
        self.resting_fn = resting_fn
        self.now = 0.0

    @property
    def snapshot(self) -> Snapshot:
        t = self.now
        d = self.density_fn(t)
        return Snapshot(t=t, energy=self.energy_fn(t), density=d * 4, density_norm=d,
                        resting=self.resting_fn(t))

    def energy_stats(self, t0, t1):
        vals = [self.energy_fn(t0 + i * (t1 - t0) / 20) for i in range(21)]
        return min(vals), sum(vals) / len(vals), max(vals)

    def activity(self, t0, t1, beat_s=0.625):
        """Playing unless resting; notes from density (density_norm 1 = 4 notes/beat)."""
        ts = [t0 + i * (t1 - t0) / 20 for i in range(21)]
        playing = sum(0 if self.resting_fn(t) else 1 for t in ts) / len(ts)
        notes = int(round(self.density_fn(t1) * 4 * (t1 - t0) / beat_s))
        return playing, notes


def make_band(energy_fn, density_fn=lambda t: 0.0, resting_fn=lambda t: False,
              key="A", form="blues12", tempo=96, seed=1, roles=("drums", "bass", "keys")):
    chart = load_chart(form, parse_key(key))
    src = FakeSource(energy_fn, density_fn, resting_fn)
    cond = Conductor(src, tempo, chart.beats_per_bar)
    band = Band(chart, cond, build_parts(roles), tempo, seed=seed)
    return band, src, cond


def run_offline(band: Band, src: FakeSource, seconds: float, on_beat=None,
                stop_after_ending=True):
    """Run the band against virtual time. Returns (notes, per-beat log, recorder)."""
    rec = RecordingOutput()
    sched = Scheduler(rec, clock=lambda: 0.0)
    notes, log = [], []
    beat_s = band.beat_s
    k = 0
    while not band.finished:
        t_beat = k * beat_s
        if t_beat > seconds and not (stop_after_ending and band.conductor.ending_requested):
            break
        if t_beat > seconds + 300:
            raise AssertionError("band never finished")
        src.now = t_beat - 0.12
        if on_beat:
            on_beat(k, t_beat, band)
        evs = band.beat_events(k, t_beat, src.now)
        for ev in evs:
            sched.note(ev.t, ev.ch, ev.pitch, ev.vel, ev.dur_s)
        notes += evs
        log.append((k, band.pos, band.state))
        sched.fire_due(t_beat)
        k += 1
    sched.fire_due(1e9)
    return notes, log, rec
