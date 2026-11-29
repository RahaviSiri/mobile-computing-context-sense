"""Unit tests for ctxlib.py. Run:  python -m pytest analysis/tests -q
The same input vectors and expected values are used in the Kotlin unit test
(android-app/app/src/test/.../CoreLogicTest.kt) so both implementations are checked
against identical numbers."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ctxlib as cx  # noqa: E402


def _samples(acc, light=100.0, near=0, start=0, hz=50):
    n = len(acc)
    return pd.DataFrame(dict(
        t_ns=start + np.arange(n, dtype=np.int64) * (1_000_000_000 // hz),
        ax=[a[0] for a in acc], ay=[a[1] for a in acc], az=[a[2] for a in acc],
        light_lx=[light] * n, light_events=np.arange(n), prox_cm=[0.0 if near else 5.0] * n,
        prox_near=[near] * n)).astype({"ax": float, "ay": float, "az": float, "light_lx": float})

# Imagine your phone produces 100 sensor readings per second, but your experiment needs to test 50 Hz, 25 Hz and 5 Hz.
# Decimation means reducing the number of readings to the required sampling rate.
def test_decimator_keeps_target_rate_from_faster_stream():
    t = (np.arange(1000) * 10_000_000).astype(np.int64)   # 100 Hz for 10 s
    # +-1: the quarter-period tolerance lets the 2nd sample arrive slightly early
    assert abs(cx.decimate(t, 50).sum() - 500) <= 1
    assert abs(cx.decimate(t, 25).sum() - 250) <= 1
    assert abs(cx.decimate(t, 5).sum() - 50) <= 1

# This test checks whether your decimation function can handle small timing variations without losing too many readings.
# Ideally, at 50 Hz, the phone should produce one sensor reading every 20 milliseconds.
# However, in real phones, the timing may not be perfectly consistent.
def test_decimator_tolerates_jitter():
    rng = np.random.default_rng(0)
    t = (np.arange(500) * 20_000_000 + rng.integers(-2_000_000, 2_000_000, 500)).astype(np.int64)
    assert cx.decimate(np.sort(t), 50).sum() >= 495


def test_windows_are_two_seconds():
    t = (np.arange(0, 501) * 20_000_000).astype(np.int64)   # 0..10 s at 50 Hz
    idx, bounds = cx.assign_windows(t)
    assert len(bounds) == 5
    assert (idx[:100] == 0).all() and (idx[100:200] == 1).all()
    assert idx[-1] == -1                                     # last sample opens window 5

# This test checks whether your program correctly calculates features from raw sensor readings.
def test_feature_vector_matches_kotlin_reference():
    # Reference vector shared with CoreLogicTest.kt
    acc = [(0.0, 0.0, 9.0), (0.0, 0.0, 11.0), (0.0, 0.0, 9.0), (0.0, 0.0, 11.0)]
    s = _samples(acc, light=50.0, near=0)
    # Feature extraction(Calculating meaningful information from that data) : Calculate average, standard deviation, light level, etc.
    f = cx._features_for(s, expected=4, window_s=2.0)
    assert f["n"] == 4
    assert abs(f["mag_mean"] - 10.0) < 1e-12
    assert abs(f["mag_std"] - 1.0) < 1e-12
    assert abs(f["mag_range"] - 2.0) < 1e-12
    assert abs(f["tilt_z"] - 1.0) < 1e-12
    assert abs(f["mcr_hz"] - 1.5) < 1e-12                    # 3 crossings / 2 s
    assert f["prox_near_frac"] == 0.0
    assert f["light_events"] == 3

# This test checks whether your predefined rules recognise the four contexts.
def test_rules():
    t = cx.Thresholds(stillStd=0.25, handLux=20, proxNearFrac=0.5, pocketBagStd=2.5)
    f = pd.DataFrame(dict(
        mag_std=[0.1, 1.5, 3.0, 1.5, 1.5],
        light_mean=[300, 200, 2, 3, float("nan")],
        prox_near_frac=[0, 0, 1, 1, 0],
        valid=[True] * 5))
    assert list(cx.classify(f, t)) == ["desk", "hand", "pocket", "bag", "bag"]

# A still phone in a dark or covered place (a bag put down) must be bag, not desk.
def test_still_and_dark_is_bag():
    t = cx.Thresholds(stillStd=0.25, handLux=20, proxNearFrac=0.5, pocketBagStd=2.5, darkLux=5)
    f = pd.DataFrame(dict(
        mag_std=[0.05, 0.05, 0.05, 0.05, 0.05],
        light_mean=[1, 2, 100, 100, float("nan")],
        prox_near_frac=[1, 0, 1, 0, 0],
        valid=[True] * 5))
    assert list(cx.classify(f, t)) == ["bag", "bag", "bag", "desk", "desk"]

# This test checks whether your threshold-tuning function can find suitable thresholds from labelled data.
def test_tuning_recovers_separable_thresholds():
    rng = np.random.default_rng(3)
    rows = []
    for lab, std, lux, near in [("desk", 0.05, 300, 0), ("hand", 1.5, 200, 0),
                                ("pocket", 3.5, 2, 1), ("bag", 1.6, 4, 1),
                                ("bag", 0.05, 1, 1)]:                     # bag put down
        for _ in range(60):
            rows.append(dict(true_label=lab, mag_std=std * rng.uniform(0.8, 1.2),
                             light_mean=lux * rng.uniform(0.8, 1.2), prox_near_frac=near, valid=True))
    f = pd.DataFrame(rows)
    t = cx.tune_thresholds(f)
    assert cx.accuracy(f["true_label"], cx.classify(f, t)) == 1.0


if __name__ == "__main__":
    # Allows running without pytest:  python analysis/tests/test_ctxlib.py
    import inspect
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as e:
                failed += 1
                print("FAIL", name, e)
    sys.exit(1 if failed else 0)

# Unit test for :
# Reduce sensor readings to the required sampling rate.
# Divide sensor readings into two-second windows.
# Calculate features from accelerometer, light and proximity readings.
# Recognise the four phone contexts using predefined rules.
# Find suitable thresholds for context recognition.