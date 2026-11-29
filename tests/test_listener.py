"""Milestone 1 (offline): soft reads under 0.3, hard over 0.7, density jumps on fast runs."""

import numpy as np

from jam.config import BLOCK_SIZE, SAMPLE_RATE, ListenerProfile
from jam.listener import Calibration, Listener

SR, BS = SAMPLE_RATE, BLOCK_SIZE
TEMPO = 100
BEAT = 60 / TEMPO


def plucks(seconds, amp, notes_per_beat, seed=0):
    """A plucked-string-ish test signal."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    out = np.zeros(n)
    step = BEAT / notes_per_beat
    t = 0.0
    while t < seconds:
        i = int(t * SR)
        length = min(n - i, int(0.8 * SR))
        tt = np.arange(length) / SR
        f = 196 * 2 ** (rng.integers(0, 15) / 12)
        tone = np.sin(2 * np.pi * f * tt) + 0.4 * np.sin(4 * np.pi * f * tt)
        out[i:i + length] += amp * np.exp(-tt * 5) * tone
        t += step
    return out + rng.normal(0, 3e-4, n)


def feed(listener, signal, t0=0.0):
    snaps = []
    for k in range(len(signal) // BS):
        snaps.append(listener.process(signal[k * BS:(k + 1) * BS], t0 + k * BS / SR))
    return snaps


def db_of(signal):
    return [20 * np.log10(np.sqrt(np.mean(signal[k * BS:(k + 1) * BS] ** 2)) + 1e-10)
            for k in range(len(signal) // BS)]


def calibrated_listener(auto_range=False):
    """Calibration-only by default, so these tests check the calibration mapping."""
    prof = ListenerProfile(auto_range=auto_range)
    quiet = np.random.default_rng(1).normal(0, 3e-4, 3 * SR)
    soft, hard = plucks(15, 0.02, 1), plucks(15, 0.25, 2)
    cal = Calibration.from_samples(db_of(quiet), db_of(soft), db_of(hard), prof)
    return Listener(prof, cal, TEMPO)


def test_soft_under_03_hard_over_07():
    lis = calibrated_listener()
    soft = feed(lis, plucks(8, 0.02, 1, seed=3))
    soft_energy = np.mean([s.energy for s in soft[len(soft) // 2:]])
    lis2 = calibrated_listener()
    hard = feed(lis2, plucks(8, 0.25, 2, seed=4))
    hard_energy = np.mean([s.energy for s in hard[len(hard) // 2:]])
    assert soft_energy < 0.3, soft_energy
    assert hard_energy > 0.7, hard_energy


def test_density_jumps_on_fast_runs():
    lis = calibrated_listener()
    slow = feed(lis, plucks(6, 0.1, 1, seed=5))
    slow_d = np.mean([s.density for s in slow[-200:]])
    lis2 = calibrated_listener()
    fast = feed(lis2, plucks(6, 0.1, 4, seed=6))
    fast_d = np.mean([s.density for s in fast[-200:]])
    assert 0.6 < slow_d < 1.6, slow_d
    assert fast_d > 2.8, fast_d
    assert fast_d > 2.5 * slow_d


def test_resting_after_a_beat_of_silence():
    lis = calibrated_listener()
    feed(lis, plucks(3, 0.1, 2))
    assert not lis.snapshot.resting
    silence = np.random.default_rng(2).normal(0, 3e-4, int(2.5 * SR))
    snaps = feed(lis, silence, t0=3.0)
    assert snaps[-1].resting
    # Energy releases slowly: one silence doesn't drop it straight to zero.
    assert snaps[int(0.3 * SR / BS)].energy > 0.2


def test_energy_attack_is_fast_release_is_slow():
    lis = calibrated_listener()
    loud = plucks(1.0, 0.25, 4)
    snaps = feed(lis, loud)
    assert snaps[int(0.3 * SR / BS)].energy > 0.6


def test_noisy_room_does_not_gate_out_soft_playing():
    prof = ListenerProfile()
    quiet = [-26.0] * 50                      # someone talking during "stay quiet"
    cal = Calibration.from_samples(quiet, [-45.0] * 100, [-37.0] * 100, prof)
    assert cal["noise_db"] + prof.gate_above_noise_db < cal["soft_db"]
    assert Calibration.room_too_loud(quiet, cal)


def test_calibration_enforces_minimum_span():
    prof = ListenerProfile()
    cal = Calibration.from_samples([-70] * 50, [-30] * 100, [-29] * 100, prof)
    assert cal["hard_db"] - cal["soft_db"] >= prof.min_span_db


def test_auto_range_rescues_a_wrong_calibration():
    """Calibrated 10 dB louder than you now play: auto-range still finds soft and hard."""
    prof = ListenerProfile()
    wrong = {"noise_db": -70.0, "soft_db": -18.0, "hard_db": -10.0}   # way too loud
    lis = Listener(prof, wrong, TEMPO)
    # Warm up with mixed playing (4 bars soft, 4 bars loud, twice).
    t0 = 0.0
    for i in range(4):
        amp = 0.02 if i % 2 == 0 else 0.15
        feed(lis, plucks(9.6, amp, 2, seed=10 + i), t0)
        t0 += 9.6
    assert lis.range_source.startswith("auto")
    soft = feed(lis, plucks(6, 0.02, 2, seed=20), t0)
    soft_e = np.mean([s.energy for s in soft[len(soft) // 2:]])
    loud = feed(lis, plucks(6, 0.15, 2, seed=21), t0 + 6)
    loud_e = np.mean([s.energy for s in loud[len(loud) // 2:]])
    assert soft_e < 0.35, soft_e
    assert loud_e > 0.6, loud_e


def test_auto_range_off_keeps_calibration():
    prof = ListenerProfile(auto_range=False)
    lis = Listener(prof, {"noise_db": -70.0, "soft_db": -18.0, "hard_db": -10.0}, TEMPO)
    feed(lis, plucks(10, 0.05, 2))
    assert lis.range_source == "calibration" and lis.soft_db == -18.0
