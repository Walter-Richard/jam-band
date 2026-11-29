"""Milestones 2-5 checked offline against virtual time."""

import math
import statistics

from jam.band import swing
from jam.clock import Scheduler
from jam.config import CH_BASS, CH_DRUMS, CH_KEYS
from jam.output import RecordingOutput
from jam.parts.keys import best_voicing, placements
from jam.chart import load_chart, parse_key

from helpers import make_band, run_offline


def wave(t):
    """Energy that rises and falls over ~40 s."""
    return 0.5 - 0.45 * math.cos(2 * math.pi * t / 40)


def test_five_minute_jam_no_stuck_notes_and_clean_ending():
    def on_beat(k, t, band):
        if t > 300 and not band.conductor.ending_requested:
            band.conductor.request_ending()

    band, src, _ = make_band(wave, density_fn=lambda t: 0.5 + 0.5 * math.sin(t / 7),
                             resting_fn=lambda t: (t % 30) > 26)
    notes, log, rec = run_offline(band, src, 400, on_beat=on_beat)
    assert band.finished
    assert log[-1][2].ending == "playing"
    assert not rec.sounding, f"stuck notes: {rec.sounding}"
    assert len(notes) > 2000
    # The ending is the last thing that sounds.
    last_bar_notes = [n for n in notes if n.t >= notes[-1].t - 0.01]
    assert {n.ch for n in last_bar_notes} == {CH_DRUMS, CH_BASS, CH_KEYS}


def test_ranges():
    band, src, _ = make_band(wave, key="E")
    notes, _, _ = run_offline(band, src, 120, stop_after_ending=False)
    bass = [n.pitch for n in notes if n.ch == CH_BASS]
    keys = [n.pitch for n in notes if n.ch == CH_KEYS]
    assert bass and min(bass) >= 28 and max(bass) <= 55
    assert keys and min(keys) >= 52 and max(keys) <= 72


def test_bass_two_feel_then_walking():
    for key in ("A", "E"):
        band, src, _ = make_band(lambda t: 0.05 if t < 40 else 0.65, key=key)
        notes, _, _ = run_offline(band, src, 90, stop_after_ending=False)
        beat_s = band.beat_s
        bar_s = 4 * beat_s
        early = [n for n in notes if n.ch == CH_BASS and 5 < n.t < 35]
        late = [n for n in notes if n.ch == CH_BASS and 60 < n.t < 90]
        assert len(early) / (30 / bar_s) < 2.6     # ~2 notes per bar
        assert len(late) / (30 / bar_s) > 3.7      # ~4 notes per bar


def test_bass_lands_on_chord_roots_on_bar_lines():
    band, src, _ = make_band(lambda t: 0.7, key="A", seed=3)
    chart = band.chart
    notes, log, _ = run_offline(band, src, 60, stop_after_ending=False)
    beat_s = band.beat_s
    for n in notes:
        if n.ch != CH_BASS:
            continue
        k = round(n.t / beat_s)
        if abs(n.t - k * beat_s) > 0.02:
            continue  # pickups
        kb = k - 4
        if kb < 0 or kb % 4:
            continue
        bar = chart.bars[(kb // 4) % len(chart)]
        assert n.pitch % 12 == bar.chord_at(0).root


def keys_hits_per_bar(density, resting=False, energy=0.5, seconds=240):
    band, src, _ = make_band(lambda t: energy, density_fn=lambda t: density,
                             resting_fn=lambda t: resting, seed=11)
    run_offline(band, src, seconds, stop_after_ending=False)
    keys = next(p for p in band.parts if p.role == "keys")
    return statistics.mean(keys.hit_log[2:])


def test_busy_soloing_gets_fewer_comping_hits_than_sparse():
    sparse = keys_hits_per_bar(density=0.1)
    busy = keys_hits_per_bar(density=0.9)
    assert busy <= 1.05, busy            # one held pad (or a single hit) under you
    assert sparse >= 1.4, sparse
    assert busy < sparse * 0.75, (busy, sparse)


def test_comp_mode_follows_the_player():
    from jam.conductor import COMP_FILL, COMP_LAY_BACK, COMP_SUPPORT

    def mode_at(density, resting=False):
        band, src, _ = make_band(lambda t: 0.5, density_fn=lambda t: density,
                                 resting_fn=lambda t: resting)
        _, log, _ = run_offline(band, src, 20, stop_after_ending=False)
        return log[-1][2].comp_mode

    assert mode_at(0.9) == COMP_LAY_BACK
    assert mode_at(0.2) == COMP_SUPPORT
    assert mode_at(0.0, resting=True) == COMP_FILL


def test_organ_holds_chords_instead_of_stabbing():
    band, src, _ = make_band(lambda t: 0.5, density_fn=lambda t: 0.2, seed=4)
    keys = next(p for p in band.parts if p.role == "keys")
    keys.set_sound("organ")
    notes, _, _ = run_offline(band, src, 60, stop_after_ending=False)
    durs = [n.dur_s / band.beat_s for n in notes if n.ch == CH_KEYS]
    assert durs and min(durs) >= 1.4, min(durs)


def test_comper_fills_when_player_rests():
    playing = keys_hits_per_bar(density=0.3)
    resting = keys_hits_per_bar(density=0.0, resting=True, energy=0.3)
    assert resting > playing, (resting, playing)


def test_voice_leading_moves_little():
    chart = load_chart("blues12", parse_key("A"))
    prev = None
    moves = []
    for bar in chart.bars * 2:
        v = best_voicing(bar.chord_at(0), 3, prev)
        if prev:
            moves.append(sum(min(abs(a - b) for b in prev) for a in v))
        prev = v
    assert statistics.mean(moves) <= 4


def test_voicings_are_rootless_shells_in_range():
    chart = load_chart("blues12", parse_key("A"))
    a7 = chart.bars[0].chord_at(0)
    for v in placements([(a7.root + i) % 12 for i in (4, 10, 14)]):
        assert all(52 <= p <= 72 for p in v)
    v = best_voicing(a7, 3, None)
    pcs = {p % 12 for p in v}
    assert (a7.root + 4) % 12 in pcs and (a7.root + 10) % 12 in pcs  # 3rd and b7


def test_swing():
    r = 2 / 3
    assert swing(0, r) == 0
    assert abs(swing(0.5, r) - r) < 1e-9
    assert abs(swing(1.5, r) - (1 + r)) < 1e-9
    assert swing(0.5, 0.5) == 0.5


def test_humanize_is_bounded():
    band, src, _ = make_band(lambda t: 0.5, seed=5)
    notes, _, _ = run_offline(band, src, 30, stop_after_ending=False)
    drums = [n for n in notes if n.ch == CH_DRUMS]
    offsets = []
    for n in drums:
        k = n.t / band.beat_s
        frac = (k - math.floor(k))
        grid = min([0, 2 / 3, 1, 1 / 3, 1 / 6, 0.5, 5 / 6], key=lambda g: abs(frac - g))
        offsets.append(abs(frac - grid) * band.beat_s)
    assert max(offsets) <= 0.0085


def test_drum_fill_at_phrase_end_when_building():
    band, src, _ = make_band(lambda t: min(0.9, 0.05 + t / 60))
    _, log, _ = run_offline(band, src, 60, stop_after_ending=False)
    fills = [(pos, st) for _, pos, st in log if pos and st.fill]
    assert fills
    assert all(pos.is_last_beat and pos.is_phrase_end_bar for pos, _ in fills)
    crashes = [k for k, pos, st in log if pos and st.crash]
    fill_ks = [k for k, pos, st in log if pos and st.fill]
    assert all(k + 1 in crashes for k in fill_ks if k + 1 < len(log))


def test_scheduler_tokens_prevent_clipped_notes():
    rec = RecordingOutput()
    now = [0.0]
    s = Scheduler(rec, clock=lambda: now[0])
    s.note(0.0, 0, 40, 100, 1.0)   # long note
    s.note(0.5, 0, 40, 100, 1.0)   # same pitch re-struck before the first ends
    s.fire_due(0.0)
    s.fire_due(1.0)                # first note's off is stale and must be ignored
    assert (0, 40) in rec.sounding
    s.fire_due(2.0)
    assert not rec.sounding


def test_drift_free_timing():
    """Beat times are computed from t0, never accumulated."""
    band, src, _ = make_band(lambda t: 0.5, tempo=100, seed=2)
    band.humanize = False
    notes, _, _ = run_offline(band, src, 300, stop_after_ending=False)
    kicks = sorted(n.t for n in notes if n.ch == CH_DRUMS and n.pitch == 36)
    beat_s = 0.6
    for t in kicks[-20:]:
        k = t / beat_s
        assert abs(k * 2 - round(k * 2)) < 1e-6 or abs((k % 1) - 2 / 3) < 1e-6
