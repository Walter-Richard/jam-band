from helpers import make_band, run_offline


def step(at_s, lo, hi):
    return lambda t: hi if t >= at_s else lo


def test_level_rises_with_energy_and_changes_only_on_bar_lines():
    band, src, _ = make_band(step(20, 0.05, 0.9))
    _, log, _ = run_offline(band, src, 60)
    changes = [(pos, st) for _, pos, st in log if pos and st.level_changed]
    assert changes, "level never changed"
    assert all(pos.beat == 0 for pos, _ in changes)
    levels = [st.level for _, pos, st in log if pos]
    assert levels[0] <= 1 and max(levels) == 4


def test_level_reacts_within_a_bar_or_two():
    tempo = 96
    bar_s = 4 * 60 / tempo
    band, src, _ = make_band(step(30, 0.05, 0.9), tempo=tempo)
    _, log, _ = run_offline(band, src, 60)
    first_high = next(k for k, pos, st in log if pos and st.level >= 3)
    t_first = first_high * 60 / tempo
    # Energy steps up at t=30 (plus 1 count-in bar offset is already in t).
    assert t_first - 30 <= 2 * bar_s


def test_falling_needs_two_bars():
    tempo = 120
    bar_s = 2.0
    band, src, _ = make_band(step(30, 0.9, 0.05), tempo=tempo)
    _, log, _ = run_offline(band, src, 60)
    drop = next(k for k, pos, st in log if pos and k * 0.5 > 30 and st.level < 4)
    assert drop * 0.5 - 30 >= 2 * bar_s - 0.5


def test_one_loud_note_does_not_spike_the_band():
    spike = lambda t: 0.9 if 20 <= t < 20.2 else 0.1
    band, src, _ = make_band(spike)
    _, log, _ = run_offline(band, src, 40)
    assert max(st.level for _, pos, st in log if pos) <= 1


def test_layout_push_and_ending():
    events = {}

    def on_beat(k, t, band):
        c = band.conductor
        if k == 20:
            c.toggle_layout()
        if k == 40:
            c.toggle_layout()
        if k == 60:
            c.push()
        if k == 100:
            c.request_ending()

    band, src, _ = make_band(lambda t: 0.4)
    _, log, rec = run_offline(band, src, 200, on_beat=on_beat)
    by_k = {k: st for k, pos, st in log}
    assert by_k[20].layout and by_k[20].level == 0          # next beat
    assert not by_k[40].layout
    base = by_k[59].level
    pushed = [k for k, pos, st in log if st.push_bars > 0]
    assert pushed and log[pushed[0]][1].beat == 0            # push lands on a bar line
    assert by_k[pushed[0]].level == min(4, base + 1)
    assert len(pushed) == 16                                 # 4 bars
    assert band.finished
    end_pos = log[-1][1]
    assert end_pos.bar_in_form == 0                          # finished the chorus first
    assert not rec.sounding
