#!/usr/bin/env python3
"""
make_synthetic_data.py - creates FAKE session folders ONLY to test that the analysis
pipeline runs end-to-end before real data exists.

  !!! These numbers are invented. They must NEVER be used in the report. !!!
  Every meta.json is marked "synthetic": true and analyze.py refuses to run on them
  unless --allow-synthetic is given, in which case every figure is watermarked.

Usage:  python analysis/tests/make_synthetic_data.py --out analysis/tests/synthetic_sessions
"""
import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ctxlib as cx  # noqa: E402

G = 9.81
PROFILE = {  # amplitude of walking oscillation (m/s^2), light (lx), P(prox near), gravity dir
    "desk":   dict(amp=0.0, light=300.0, near=0.0, g=(0, 0, 1)),
    "hand":   dict(amp=1.6, light=180.0, near=0.02, g=(0, 0.6, 0.8)),
    "pocket": dict(amp=3.4, light=1.5, near=0.95, g=(0, 0.95, 0.3)),
    "bag":    dict(amp=1.9, light=4.0, near=0.8, g=(0.3, 0.3, 0.9)),
}


def make_session(root, label, hz, run, duration_s, rng, mode="record", silent=False):
    p = PROFILE[label]
    deliver_hz = hz * rng.choice([1.0, 1.0, 2.0])          # phones often deliver faster
    n = int(duration_s * deliver_hz)
    t = (np.arange(n) / deliver_hz * 1e9 + rng.normal(0, 0.8e6, n)).astype(np.int64) + 10_000_000_000
    t.sort()
    ts = (t - t[0]) / 1e9
    step_hz = rng.uniform(1.7, 2.1)
    g = np.array(p["g"], float); g = g / np.linalg.norm(g) * G
    osc = p["amp"] * (np.sin(2 * np.pi * step_hz * ts) + 0.4 * np.sin(4 * np.pi * step_hz * ts + 1))
    noise = 0.02 if label == "desk" else 0.35
    acc = np.outer(np.ones(n), g) + np.outer(osc, g / G) + rng.normal(0, noise, (n, 3))
    light = np.maximum(0, p["light"] * (1 + 0.15 * rng.standard_normal(n)))
    near = rng.random(n) < p["near"]
    # light is on-change: hold value between events (~5 events/s)
    ev_every = max(1, int(deliver_hz / 5))
    light_held = light.copy()
    for i in range(n):
        if i % ev_every:
            light_held[i] = light_held[i - 1]
    light_events = np.arange(n) // ev_every + 1
    df = pd.DataFrame(dict(t_ns=t, ax=acc[:, 0].astype(np.float32), ay=acc[:, 1].astype(np.float32),
                           az=acc[:, 2].astype(np.float32), light_lx=light_held.astype(np.float32),
                           light_events=light_events, prox_cm=np.where(near, 0.0, 5.0).astype(np.float32),
                           prox_near=near.astype(int)))
    keep = cx.decimate(df["t_ns"].to_numpy(), hz)
    kept = df[keep].reset_index(drop=True)
    sid = f"SYNTH_{mode}_{label}_{hz}Hz_r{run}"
    d = os.path.join(root, sid)
    os.makedirs(d, exist_ok=True)
    kept.to_csv(os.path.join(d, "samples.csv"), index=False)
    thr = cx.Thresholds()
    f = cx.window_features(kept, hz)
    f["true_label"] = label
    f["pred_label"] = cx.classify(f, thr)
    f.to_csv(os.path.join(d, "windows.csv"), index=False)
    ev = [dict(t_ns=int(kept.t_ns.iloc[0]), wall_ms=0, event="start", detail="synthetic")]
    if silent:
        streak = 0
        for _, r in f.iterrows():
            streak = streak + 1 if r.pred_label == "desk" else 0
            if streak == 3:
                ev.append(dict(t_ns=int(r.t_end_ns), wall_ms=0, event="silent_set", detail=f"window={r.window_idx}"))
                break
    pd.DataFrame(ev).to_csv(os.path.join(d, "events.csv"), index=False)
    span = (kept.t_ns.iloc[-1] - kept.t_ns.iloc[0]) / 1e9
    meta = dict(session_id=sid, synthetic=True, mode=mode, true_label=label, target_hz=hz, window_s=2.0,
                run=run, notes="SYNTHETIC", sample_span_s=span, events_delivered=n, samples_kept=len(kept),
                achieved_hz=(len(kept) - 1) / span, delivered_hz=n / span, light_events=int(light_events[-1]),
                thresholds=vars(thr), silent_twist_enabled=silent, silent_required_windows=3,
                battery=dict(charge_counter_start_uAh=3_000_000,
                             charge_counter_end_uAh=int(3_000_000 - span * (20 + hz * 0.3)), charging=False),
                device=dict(manufacturer="SYNTHETIC", model="none", android_release="-", sdk_int=0))
    with open(os.path.join(d, "meta.json"), "w") as fh:
        json.dump(meta, fh, indent=2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "synthetic_sessions"))
    ap.add_argument("--duration", type=int, default=60)
    a = ap.parse_args()
    rng = np.random.default_rng(1)
    for hz in (5, 25, 50):
        for run in (1, 2, 3):
            for lab in cx.LABELS:
                make_session(a.out, lab, hz, run, a.duration, rng)
    for lab in ("desk", "hand"):
        make_session(a.out, lab, 50, 1, 30, rng, mode="recognise", silent=True)
    print("Synthetic sessions written to", a.out, "(TEST ONLY - not real data)")


if __name__ == "__main__":
    main()
