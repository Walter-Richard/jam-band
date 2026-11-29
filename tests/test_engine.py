"""Engine features: headphone check, recording a clip, playing a clip back in."""

import json
import time
import wave

import numpy as np

from jam.engine import Engine, Settings, is_speaker
from jam.listener import Listener
from jam.config import ListenerProfile, SAMPLE_RATE as SR, BLOCK_SIZE as BS


def test_speaker_detection():
    assert is_speaker("MacBook Air Speakers")
    assert not is_speaker("AirPods Pro")
    assert not is_speaker("External Headphones")
    assert not is_speaker(None)


def test_record_a_clip_then_play_it_back(tmp_path):
    e = Engine(Settings(tempo=120), sim=True, no_audio=True, calibration_path=tmp_path / "c.json")
    e.recordings_dir = tmp_path / "rec"
    e.open()
    try:
        e.record(seconds=2.0)
        deadline = time.time() + 6
        while e.recording and time.time() < deadline:
            time.sleep(0.05)
        wavs = list((tmp_path / "rec").glob("clip-*.wav"))
        assert len(wavs) == 1, e.message
        with wave.open(str(wavs[0])) as w:
            assert w.getframerate() == SR and w.getsampwidth() == 2
            assert 1.8 < w.getnframes() / SR < 2.4
        info = json.loads(wavs[0].with_suffix(".json").read_text())
        assert info["settings"]["tempo"] == 120 and "onsets_detected_live" in info
        assert "Saved recordings/" in e.message
    finally:
        e.close()

    # The clip can stand in for the mic.
    e2 = Engine(Settings(tempo=120), no_audio=True, play_file=str(wavs[0]),
                calibration_path=tmp_path / "c.json")
    e2.open()
    try:
        deadline = time.time() + 5
        while e2.listener.snapshot.rms_db <= -90 and time.time() < deadline:
            time.sleep(0.05)
        assert e2.listener.snapshot.rms_db > -90
        assert e2.status()["input"].startswith("file:")
    finally:
        e2.close()


def test_soft_long_notes_are_not_mistaken_for_resting():
    """Soft playing that sits below the 'soft' calibration level is still playing."""
    cal = {"noise_db": -60.0, "soft_db": -30.0, "hard_db": -20.0}
    lis = Listener(ListenerProfile(), cal, 100)
    rng = np.random.default_rng(0)
    n = int(6 * SR)
    t = np.arange(n) / SR
    x = np.zeros(n)
    for start in np.arange(0, 6, 1.2):           # a long soft note every 2 beats
        i = int(start * SR)
        tt = t[: n - i]
        # starts at the calibrated soft level (-30 dB RMS) and rings down ~12 dB
        x[i:] += 0.045 * np.exp(-tt * 1.2) * np.sin(2 * np.pi * 196 * tt)
    x += rng.normal(0, 1e-4, n)
    rest = []
    for k in range(n // BS):
        s = lis.process(x[k * BS:(k + 1) * BS].astype(np.float32), k * BS / SR)
        if k * BS / SR > 1:
            rest.append(s.resting)
    assert sum(rest) / len(rest) < 0.05
    frac, notes = lis.activity(1.0, 6.0)
    assert frac > 0.9 and notes >= 3
