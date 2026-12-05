"""
ctxlib.py - shared library for the offline analysis of ContextSense data.

The functions here mirror the Kotlin code on the phone:
    decimate()          <-> SampleDecimator.kt
    assign_windows()    <-> WindowBuffer.kt
    window_features()   <-> FeatureExtractor.kt
    classify()          <-> ContextRecogniser.kt
so that offline numbers are exactly what the phone would compute.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict

import numpy as np
import pandas as pd

LABELS = ["desk", "hand", "pocket", "bag"]
WINDOW_S = 2.0


# ----------------------------------------------------------------------------------------
# Thresholds and rules
# ----------------------------------------------------------------------------------------
@dataclass
class Thresholds:
    stillStd: float = 0.25
    handLux: float = 20.0
    proxNearFrac: float = 0.5
    pocketBagStd: float = 2.5
    darkLux: float = 10.0

    @staticmethod
    def from_dict(d: dict | None) -> "Thresholds":
        t = Thresholds()
        if d:
            for k in asdict(t):
                if k in d and d[k] is not None:
                    setattr(t, k, float(d[k]))
        return t


def classify(f: pd.DataFrame, t: Thresholds) -> np.ndarray:
    """Vectorised version of ContextRecogniser.classify(). Returns an array of labels."""
    std = f["mag_std"].to_numpy(float)
    light = f["light_mean"].to_numpy(float)
    near = f["prox_near_frac"].to_numpy(float)
    valid = f["valid"].to_numpy(bool)

    with np.errstate(invalid="ignore"):
        still = std < t.stillStd
        covered = near >= t.proxNearFrac
        dark = covered | (light < t.darkLux)              # NaN light -> False (as in Kotlin)
        hand = (~covered) & (light >= t.handLux)          # NaN light -> False (as in Kotlin)
        pocket = std >= t.pocketBagStd

    # still & dark -> bag (e.g. a bag put down); still & exposed -> desk
    out = np.where(still, np.where(dark, "bag", "desk"),
                   np.where(hand, "hand", np.where(pocket, "pocket", "bag")))
    out = np.where(valid, out, "unknown")
    return out.astype(object)


# ----------------------------------------------------------------------------------------
# Signal processing (mirrors the phone)
# ----------------------------------------------------------------------------------------
def decimate(t_ns: np.ndarray, target_hz: int) -> np.ndarray:
    """Boolean mask of samples kept by SampleDecimator for a given target rate."""
    period = 1_000_000_000 // target_hz
    tol = period // 4
    keep = np.zeros(len(t_ns), dtype=bool)
    next_due = None
    for i, t in enumerate(t_ns):
        t = int(t)
        if next_due is None:
            next_due = t + period
            keep[i] = True
        elif t >= next_due - tol:
            next_due += period
            if t - next_due > period:
                next_due = t + period
            keep[i] = True
    return keep


def assign_windows(t_ns: np.ndarray, window_s: float = WINDOW_S):
    """Window index for every sample + (start,end) of each COMPLETED window,
    following WindowBuffer.kt. Samples of the final incomplete window get index -1."""
    win_ns = int(window_s * 1e9)
    idx = np.full(len(t_ns), -1, dtype=int)
    bounds = []
    start = None
    cur = 0
    members = []
    for i, t in enumerate(t_ns):
        t = int(t)
        if start is None:
            start = t
        if t - start >= win_ns:
            for j in members:
                idx[j] = cur
            bounds.append((start, start + win_ns))
            cur += 1
            members = []
            start += win_ns
            if t - start >= win_ns:
                start = t
        members.append(i)
    return idx, bounds


def _features_for(block: pd.DataFrame, expected: int, window_s: float) -> dict:
    n = len(block)
    valid = n >= max(2, expected // 2)
    if n == 0:
        return dict(n=0, valid=False)
    ax = block["ax"].to_numpy(np.float64)
    ay = block["ay"].to_numpy(np.float64)
    az = block["az"].to_numpy(np.float64)
    mag = np.sqrt(ax * ax + ay * ay + az * az)
    mag_mean = mag.mean()
    mag_std = mag.std(ddof=0)                          # population std, as on the phone
    gx, gy, gz = ax.mean(), ay.mean(), az.mean()
    g = np.sqrt(gx * gx + gy * gy + gz * gz)
    light = block["light_lx"].to_numpy(np.float64)
    le = block["light_events"].to_numpy(np.int64)
    near = block["prox_near"].to_numpy(int)
    d = mag - mag_mean
    s = d >= 0
    # measures how frequently the acceleration magnitude crosses its mean value
    crossings = int(np.count_nonzero(s[1:] != s[:-1]))
    return dict(
        n=n,
        mag_mean=mag_mean,
        mag_std=mag_std,
        mag_range=mag.max() - mag.min(),
        tilt_y=gy / g if g > 0 else 0.0,
        tilt_z=gz / g if g > 0 else 0.0,
        # average brightness during the window, measured in lux.
        light_mean=light.mean(),
        # Kotlin ignores NaN when taking the max (NaN > x is false) -> use nanmax here.
        light_max=float(np.nanmax(light)) if np.isfinite(light).any() else float("nan"),
        light_events=int(le[-1] - le[0]),
        # proportion of proximity readings where an object is detected nearby.
        prox_near_frac=near.mean(),
        mcr_hz=crossings / window_s,
        valid=bool(valid),
    )


def window_features(samples: pd.DataFrame, target_hz: int, window_s: float = WINDOW_S) -> pd.DataFrame:
    """Recomputes the per-window features from samples.csv exactly as the phone does."""
    t = samples["t_ns"].to_numpy(np.int64)
    idx, bounds = assign_windows(t, window_s)
    expected = int(target_hz * window_s)
    rows = []
    df = samples.assign(_w=idx)
    groups = {k: g for k, g in df[df["_w"] >= 0].groupby("_w")}
    for w, (a, b) in enumerate(bounds):
        g = groups.get(w, samples.iloc[0:0])
        r = _features_for(g, expected, window_s)
        r.update(window_idx=w, t_start_ns=a, t_end_ns=b)
        rows.append(r)
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------------------------
@dataclass
class Session:
    path: str
    meta: dict
    samples: pd.DataFrame
    device_windows: pd.DataFrame
    events: pd.DataFrame
    features: pd.DataFrame = field(default_factory=pd.DataFrame)

    @property
    def sid(self):
        return self.meta.get("session_id", os.path.basename(self.path))

    @property
    def label(self):
        return self.meta.get("true_label", "unknown")

    @property
    def hz(self):
        return int(self.meta.get("target_hz", 0))

    @property
    def run(self):
        return int(self.meta.get("run", 1))

    @property
    def mode(self):
        return self.meta.get("mode", "record")


def read_samples(path: str) -> pd.DataFrame:
    """Reads samples.csv. Accelerometer/light values are parsed as float32 first, so they
    are bit-identical to the Float values the phone used, then widened to float64."""
    df = pd.read_csv(path, dtype={"ax": np.float32, "ay": np.float32, "az": np.float32,
                                  "light_lx": np.float32, "prox_cm": np.float32})
    for c in ["ax", "ay", "az", "light_lx", "prox_cm"]:
        df[c] = df[c].astype(np.float64)
    df["prox_near"] = df["prox_near"].astype(int)
    df["light_events"] = df["light_events"].astype(np.int64)
    return df


def load_sessions(root: str) -> list[Session]:
    out = []
    for dirpath, _dirs, files in os.walk(root):
        if "meta.json" in files and "samples.csv" in files:
            with open(os.path.join(dirpath, "meta.json"), encoding="utf-8") as fh:
                meta = json.load(fh)
            samples = read_samples(os.path.join(dirpath, "samples.csv"))
            wpath = os.path.join(dirpath, "windows.csv")
            epath = os.path.join(dirpath, "events.csv")
            dw = pd.read_csv(wpath) if os.path.exists(wpath) else pd.DataFrame()
            ev = pd.read_csv(epath) if os.path.exists(epath) else pd.DataFrame()
            out.append(Session(dirpath, meta, samples, dw, ev))
    out.sort(key=lambda s: s.sid)
    return out


# ----------------------------------------------------------------------------------------
# Metrics
# ----------------------------------------------------------------------------------------
def confusion(true, pred, labels=LABELS) -> pd.DataFrame:
    """Rows = true label, columns = predicted label (+ 'unknown' if any)."""
    cols = list(labels) + (["unknown"] if "unknown" in set(pred) else [])
    m = pd.DataFrame(0, index=list(labels), columns=cols)
    for t, p in zip(true, pred):
        if t in m.index:
            m.loc[t, p] += 1
    return m


def accuracy(true, pred) -> float:
    true = np.asarray(true, dtype=object)
    pred = np.asarray(pred, dtype=object)
    return float((true == pred).mean()) if len(true) else float("nan")


# ----------------------------------------------------------------------------------------
# Threshold tuning (greedy, follows the structure of the decision tree)
# ----------------------------------------------------------------------------------------
def _candidates(values: np.ndarray, max_n: int = 200) -> np.ndarray:
    """Candidate thresholds: midpoints between neighbouring observed values, plus one value
    just below the minimum and one just above the maximum (so a split that puts all
    windows on one side is also possible)."""
    v = np.unique(values[np.isfinite(values)])
    if len(v) == 0:
        return np.array([0.0])
    eps = 1e-6 * max(1.0, float(np.abs(v).max()))
    mids = (v[:-1] + v[1:]) / 2.0
    if len(mids) > max_n:
        mids = np.quantile(mids, np.linspace(0, 1, max_n))
    return np.concatenate([[v[0] - eps], mids, [v[-1] + eps]])


def _best_split(x: np.ndarray, is_pos: np.ndarray, pos_below: bool) -> float:
    """Threshold on x that best separates is_pos (highest accuracy). pos_below=True means
    the positive class is predicted when x < threshold. If several thresholds tie, the
    median one is taken (the middle of the gap between classes = most robust)."""
    cands = _candidates(x)
    accs = []
    for c in cands:
        with np.errstate(invalid="ignore"):
            pred = (x < c) if pos_below else (x >= c)
        accs.append(np.mean(pred == is_pos))
    accs = np.asarray(accs)
    best = cands[np.isclose(accs, accs.max())]
    return float(best[len(best) // 2])


def tune_thresholds(f: pd.DataFrame, base: Thresholds | None = None) -> Thresholds:
    """Learns the three thresholds from labelled windows, one tree level at a time:
    1) stillStd   : desk vs everything else, on mag_std, among windows that are NOT dark
                    (still & dark windows become bag whatever stillStd is)
    2) handLux    : hand vs pocket/bag among moving & uncovered windows, on light_mean
    3) pocketBagStd: pocket vs bag among the remaining windows, on mag_std
    proxNearFrac and darkLux are kept at their (fixed) values."""
    t = Thresholds(**asdict(base)) if base else Thresholds()
    f = f[f["valid"]].copy()
    y = f["true_label"].to_numpy(object)

    covered = f["prox_near_frac"].to_numpy(float) >= t.proxNearFrac
    with np.errstate(invalid="ignore"):
        dark = covered | (f["light_mean"].to_numpy(float) < t.darkLux)
    exposed = ~dark if (~dark).any() else np.ones(len(f), bool)
    t.stillStd = _best_split(f["mag_std"].to_numpy(float)[exposed], y[exposed] == "desk", pos_below=True)

    moving = f["mag_std"].to_numpy(float) >= t.stillStd
    sub = moving & ~covered & (y != "desk")
    if sub.any() and np.isfinite(f["light_mean"].to_numpy(float)[sub]).any():
        t.handLux = _best_split(f["light_mean"].to_numpy(float)[sub], y[sub] == "hand", pos_below=False)

    light = f["light_mean"].to_numpy(float)
    with np.errstate(invalid="ignore"):
        hand_pred = ~covered & (light >= t.handLux)
    sub2 = moving & ~hand_pred & np.isin(y, ["pocket", "bag"])
    if sub2.any():
        t.pocketBagStd = _best_split(f["mag_std"].to_numpy(float)[sub2], y[sub2] == "pocket", pos_below=False)
    return t
