#!/usr/bin/env python3
"""
analyze.py - turns the raw session folders exported from the phone into every table,
figure and number used in the report.

Usage (from the project root):
    python analysis/analyze.py --data data/raw --out results

Outputs
    results/summary.md                     human-readable summary of everything below
    results/*.csv                          tables (dataset, accuracy per run, confusion matrices ...)
    results/thresholds_tuned.json          thresholds to type into the app (Thresholds button)
    report/generated/*.pdf|png             figures used by report/main.tex
    report/generated/results.tex           LaTeX macros + tables used by report/main.tex

Evaluation protocol (main result)
    For each sampling rate separately, leave-one-run-out cross-validation:
    thresholds are tuned on all runs except run r and tested on run r. Accuracy is
    reported as mean +/- std over the held-out runs; the confusion matrix sums all
    held-out predictions. This avoids testing on the data used to choose thresholds.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict

import matplotlib

matplotlib.use("Agg")
matplotlib.rcParams["pdf.fonttype"] = 42   # embed TrueType, not Type 3 fonts
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctxlib as cx  # noqa: E402

COLORS = {"desk": "#6C757D", "hand": "#E09F3E", "pocket": "#3A86FF", "bag": "#8338EC"}
SYNTH = False  # set from data; adds a watermark to every figure


# ----------------------------------------------------------------------------------------
def watermark(fig):
    if SYNTH:
        fig.text(0.5, 0.5, "SYNTHETIC TEST DATA\nNOT REAL RESULTS", ha="center", va="center",
                 fontsize=22, color="red", alpha=0.35, rotation=25, weight="bold")


def save(fig, gen_dir, name):
    watermark(fig)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(gen_dir, f"{name}.{ext}"), dpi=200)
    plt.close(fig)


def fmt(x, nd=1):
    return "--" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{nd}f}"


# ----------------------------------------------------------------------------------------
# Your application records sensor readings continuously. Your project groups these readings into two-second windows.
# For every window, the program calculates features such as:
# - mag_std: Standard deviation of accelerometer magnitude.
# - light_mean: Average light intensity.
# - Other features defined in ctxlib.py.
# We divide sensor readings into two-second windows because individual sensor readings cannot reliably describe phone movement.
# By grouping readings together, we can calculate features such as average light intensity and acceleration variation.
# These features help our rule-based system recognise the phone's context more reliably.
def build_feature_table(sessions, drop_first: int) -> pd.DataFrame:
    """Recomputes features for every session and stacks them into one table."""
    frames = []
    for s in sessions:
        f = cx.window_features(s.samples, s.hz)
        f["session"] = s.sid
        f["true_label"] = s.label
        f["hz"] = s.hz
        f["run"] = s.run
        f["mode"] = s.mode
        f["dropped"] = f["window_idx"] < drop_first     # transition rule (see README)
        s.features = f
        frames.append(f)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

# This checks whether the predictions made by the Android application agree with predictions made by the Python implementation.
def device_consistency(sessions, drop_first) -> pd.DataFrame:
    """Checks that the Python re-implementation gives the same prediction as the phone."""
    rows = []
    for s in sessions:
        if s.device_windows.empty:
            continue
        t = cx.Thresholds.from_dict(s.meta.get("thresholds"))
        py = s.features.copy()
        py["pred_py"] = cx.classify(py, t)
        m = py.merge(s.device_windows[["window_idx", "pred_label", "n"]], on="window_idx",
                     how="inner", suffixes=("", "_dev"))
        if m.empty:
            continue
        rows.append(dict(session=s.sid, windows=len(m),
                         n_match=float((m["n"] == m["n_dev"]).mean()),
                         pred_match=float((m["pred_py"] == m["pred_label"]).mean())))
    return pd.DataFrame(rows)

def recognition_exports(sessions, out_dir: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Export live Recognise-mode predictions separately from labelled Record evaluation.

    Recognise sessions normally have true_label='unknown', so they must not be
    mixed into accuracy/confusion-matrix calculations. Their phone predictions
    are still useful as an inference log and session-level prediction summary.
    """
    prediction_rows = []
    summary_rows = []
    for s in sessions:
        if s.mode != "recognise":
            continue

        device = s.device_windows.copy() if not s.device_windows.empty else pd.DataFrame()
        features = s.features.copy() if not s.features.empty else pd.DataFrame()

        if not device.empty:
            # Keep the prediction produced by the Android app as the primary result.
            merged = device.merge(
                features[[c for c in ["window_idx", "mag_mean", "mag_std", "mag_range",
                                      "tilt_y", "tilt_z", "light_mean", "light_max",
                                      "prox_near_frac", "mcr_hz", "valid"] if c in features.columns]],
                on="window_idx", how="left", suffixes=("", "_python")
            )
            for _, row in merged.iterrows():
                prediction_rows.append({
                    "session": s.sid,
                    "mode": s.mode,
                    "sampling_rate_hz": s.hz,
                    "window_idx": row.get("window_idx"),
                    "t_start_ns": row.get("t_start_ns"),
                    "t_end_ns": row.get("t_end_ns"),
                    "true_label": s.label,
                    "phone_prediction": row.get("pred_label", ""),
                    "python_prediction": cx.classify(pd.DataFrame([{
                        "mag_std": row.get("mag_std", np.nan),
                        "light_mean": row.get("light_mean", np.nan),
                        "prox_near_frac": row.get("prox_near_frac", np.nan),
                        "valid": bool(row.get("valid", False)),
                    }]), cx.Thresholds.from_dict(s.meta.get("thresholds")))[0]
                    if pd.notna(row.get("mag_std")) else "unknown",
                    "mag_std": row.get("mag_std"),
                    "light_mean": row.get("light_mean"),
                    "prox_near_frac": row.get("prox_near_frac"),
                    "valid": row.get("valid"),
                })

        preds = device["pred_label"].astype(str) if not device.empty and "pred_label" in device else pd.Series(dtype=str)
        counts = preds.value_counts()
        final_prediction = str(preds.iloc[-1]) if len(preds) else "unknown"
        # The last window is often the phone being taken out to press Stop, so the most
        # frequent valid prediction is the better session-level answer.
        valid_counts = counts.drop("unknown", errors="ignore")
        majority = str(valid_counts.idxmax()) if len(valid_counts) else "unknown"
        summary_rows.append({
            "session": s.sid,
            "sampling_rate_hz": s.hz,
            "duration_s": s.meta.get("sample_span_s", 0),
            "windows_logged": len(device),
            "desk_predictions": int(counts.get("desk", 0)),
            "hand_predictions": int(counts.get("hand", 0)),
            "pocket_predictions": int(counts.get("pocket", 0)),
            "bag_predictions": int(counts.get("bag", 0)),
            "unknown_predictions": int(counts.get("unknown", 0)),
            "majority_prediction": majority,
            "final_prediction": final_prediction,
            "true_label": s.label,
        })

    predictions = pd.DataFrame(prediction_rows)
    summaries = pd.DataFrame(summary_rows)
    predictions.to_csv(os.path.join(out_dir, "recognition_predictions.csv"), index=False)
    summaries.to_csv(os.path.join(out_dir, "recognition_session_summary.csv"), index=False)
    return predictions, summaries

def loro_cv(F: pd.DataFrame, hz: int):
    """Leave-one-run-out CV at one sampling rate. Returns (per-run table, all predictions,
    thresholds per fold)."""
    d = F[(F["hz"] == hz) & F["valid"] & ~F["dropped"]]
    runs = sorted(d["run"].unique())
    per_run, preds, ths = [], [], []
    if len(runs) < 2:
        # Because LORO-CV needs one run for testing and at least one other run for tuning.
        # Not enough runs to hold one out: tune and test on the same data (flagged).
        t = cx.tune_thresholds(d)
        p = cx.classify(d, t)
        per_run.append(dict(hz=hz, test_run="all(no-CV)", windows=len(d), accuracy=cx.accuracy(d["true_label"], p)))
        preds.append(d.assign(pred=p))
        ths.append(dict(hz=hz, test_run="all", **asdict(t)))
        return pd.DataFrame(per_run), pd.concat(preds), pd.DataFrame(ths)
    for r in runs:
        train, test = d[d["run"] != r], d[d["run"] == r]
        t = cx.tune_thresholds(train)
        p = cx.classify(test, t)
        per_run.append(dict(hz=hz, test_run=int(r), windows=len(test), accuracy=cx.accuracy(test["true_label"], p)))
        preds.append(test.assign(pred=p))
        ths.append(dict(hz=hz, test_run=int(r), **asdict(t)))
    return pd.DataFrame(per_run), pd.concat(preds), pd.DataFrame(ths)
# LORO-CV means we use two recording runs to set the recognition thresholds and the remaining run to test accuracy.
# We repeat this for all three runs to check how well our system works on recordings it hasn't used before

def decimation_experiment(sessions, drop_first) -> pd.DataFrame:
    """Extra analysis: take the 50 Hz recordings and decimate them offline to 25 and 5 Hz.
    The same physical movements are then compared at every rate, which isolates the
    effect of the sampling rate from run-to-run differences."""
    src = [s for s in sessions if s.mode == "record" and s.hz == 50]
    if not src:
        return pd.DataFrame()
    rows = []
    for target in (50, 25, 5):
        frames = []
        for s in src:
            keep = cx.decimate(s.samples["t_ns"].to_numpy(np.int64), target)
            f = cx.window_features(s.samples[keep].reset_index(drop=True), target)
            f["true_label"], f["run"], f["hz"] = s.label, s.run, target
            f["dropped"] = f["window_idx"] < drop_first
            frames.append(f)
        F = pd.concat(frames, ignore_index=True)
        per_run, _, _ = loro_cv(F, target)
        rows.append(dict(rate_hz=target, accuracy_mean=per_run["accuracy"].mean(),
                         accuracy_std=per_run["accuracy"].std(ddof=1) if len(per_run) > 1 else float("nan"),
                         folds=len(per_run)))
    return pd.DataFrame(rows)


def live_accuracy(sessions, drop_first: int) -> pd.DataFrame:
    """Accuracy of the predictions the phone showed LIVE, for Recognise *Evaluation runs*
    (Recognise mode with a true label). Uses the phone's own pred_label from windows.csv.

    Windows left out, so the number matches what the app reports after a session:
      - the first `drop_first` windows (phone still being put in place),
      - invalid windows (too few samples),
      - the final windows the app trimmed because the user took the phone out to press
        Stop (meta.json -> prediction_summary.trimmed_tail_windows; 0 for older sessions).
    """
    rows = []
    for s in sessions:
        if s.mode != "recognise" or s.label == "unknown" or s.device_windows.empty:
            continue
        w = s.device_windows.sort_values("window_idx")
        trim = int((s.meta.get("prediction_summary") or {}).get("trimmed_tail_windows", 0) or 0)
        if trim > 0:
            w = w.iloc[:-trim] if len(w) > trim else w.iloc[:1]
        w = w[(w["window_idx"] >= drop_first) & (w["valid"].astype(int) == 1)]
        preds = w["pred_label"].astype(str)
        counts = preds.value_counts()
        correct = int((preds == s.label).sum())
        rows.append(dict(
            session=s.sid, true_label=s.label, hz=s.hz, run=s.run,
            windows=len(w), correct=correct,
            accuracy=correct / len(w) if len(w) else np.nan,
            majority_prediction=str(counts.idxmax()) if len(counts) else "unknown",
            **{f"{lab}_predictions": int(counts.get(lab, 0)) for lab in cx.LABELS},
            trimmed_tail_windows=trim))
    return pd.DataFrame(rows)


def twist_analysis(sessions) -> pd.DataFrame:
    """Auto-silent twist, from Recognise sessions with the twist switched on.

    trigger  = the app decided "on desk" and silenced (or tried to): silent_set,
               vibrate_set_no_dnd_access, silent_already, vibrate_already..., silent_failed
    restore  = the app gave back the previous ringer mode (restore_set) after the phone
               left the desk; restore_skipped_user_changed when the user had changed it.
    first_action_s   : seconds from the first sample to the first trigger (desk evaluation runs)
    restore_delay_s  : seconds from the start of the first non-DESK window of the streak that
                       caused the restore to the restore event (the algorithm's own delay)
    Only evaluation runs (true label entered) count for latency and false triggers."""
    trig_prefix = ("silent_set", "vibrate_set", "silent_already", "vibrate_already", "silent_failed")
    rows = []
    for s in sessions:
        if s.mode != "recognise" or not s.meta.get("silent_twist_enabled"):
            continue
        ev = s.events if not s.events.empty else pd.DataFrame(columns=["t_ns", "event", "detail"])
        name = ev["event"].astype(str)
        trig = ev[name.str.startswith(trig_prefix)]
        rest = ev[name == "restore_set"]
        t0 = int(s.samples["t_ns"].iloc[0]) if len(s.samples) else None
        first = (int(trig["t_ns"].iloc[0]) - t0) / 1e9 if (len(trig) and t0 is not None) else float("nan")

        delays = []
        dw = s.device_windows
        for _, r in rest.iterrows():
            if "picked_up" not in str(r.get("detail", "")) or dw.empty:
                continue
            before = dw[dw["t_end_ns"] <= int(r["t_ns"])].sort_values("window_idx")
            start = None
            for _, w in before[::-1].iterrows():          # walk back through the non-desk streak
                if w["pred_label"] in ("desk", "unknown"):
                    break
                start = int(w["t_start_ns"])
            if start is not None:
                delays.append((int(r["t_ns"]) - start) / 1e9)

        rows.append(dict(session=s.sid, true_label=s.label, hz=s.hz, run=s.run,
                         required_windows=s.meta.get("silent_required_windows"),
                         restore_enabled=s.meta.get("silent_restore_enabled", False),
                         triggers=len(trig), first_action_s=first,
                         action_type=(trig["event"].iloc[0] if len(trig) else "none"),
                         restores=len(rest),
                         restore_delay_s=float(np.mean(delays)) if delays else float("nan"),
                         restore_skipped=int((name == "restore_skipped_user_changed").sum())))
    return pd.DataFrame(rows)


def energy_table(sessions) -> pd.DataFrame:
    rows = []
    for s in sessions:
        b = s.meta.get("battery", {})
        a, z = b.get("charge_counter_start_uAh"), b.get("charge_counter_end_uAh")
        span = s.meta.get("sample_span_s", 0) or 0
        if a is None or z is None or a <= 0 or z <= 0 or span <= 0 or b.get("charging"):
            continue
        rows.append(dict(session=s.sid, hz=s.hz, label=s.label, duration_s=span,
                         drop_uAh=a - z, mAh_per_hour=(a - z) / 1000.0 / (span / 3600.0)))
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------------------
def plot_confusions(cms: dict, gen):
    rates = sorted(cms)
    fig, axes = plt.subplots(1, len(rates), figsize=(3.3 * len(rates), 3.2))
    axes = np.atleast_1d(axes)
    for ax, hz in zip(axes, rates):
        cm = cms[hz][cx.LABELS].loc[cx.LABELS]
        norm = cm.div(cm.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
        ax.imshow(norm.values, cmap="Blues", vmin=0, vmax=1)
        for i in range(len(cx.LABELS)):
            for j in range(len(cx.LABELS)):
                v = int(cm.values[i, j])
                ax.text(j, i, f"{v}\n{100 * norm.values[i, j]:.0f}%", ha="center", va="center", fontsize=7,
                        color="white" if norm.values[i, j] > 0.6 else "black")
        ax.set_xticks(range(4), cx.LABELS, fontsize=8)
        ax.set_yticks(range(4), cx.LABELS, fontsize=8)
        ax.set_xlabel("predicted", fontsize=8)
        ax.set_ylabel("true", fontsize=8)
        ax.set_title(f"{hz} Hz", fontsize=9)
    save(fig, gen, "confusion_matrices")


def plot_accuracy(per_run: pd.DataFrame, gen):
    fig, ax = plt.subplots(figsize=(3.4, 2.4))
    rates = sorted(per_run["hz"].unique())
    means = [per_run[per_run["hz"] == r]["accuracy"].mean() * 100 for r in rates]
    stds = [per_run[per_run["hz"] == r]["accuracy"].std(ddof=1) * 100 for r in rates]
    x = np.arange(len(rates))
    ax.bar(x, means, yerr=np.nan_to_num(stds), capsize=4, color="#9DB4CF", edgecolor="#1F4E79")
    for i, r in enumerate(rates):            # show every run as a dot
        ys = per_run[per_run["hz"] == r]["accuracy"].to_numpy() * 100
        ax.scatter(np.full(len(ys), i) + np.linspace(-0.12, 0.12, len(ys)), ys, s=12, color="#1F4E79", zorder=3)
    ax.set_xticks(x, [f"{r} Hz" for r in rates])
    ax.set_ylabel("accuracy (%)")
    ax.set_ylim(0, 105)
    ax.grid(axis="y", alpha=0.3)
    save(fig, gen, "accuracy_by_rate")


def plot_features(F: pd.DataFrame, gen):
    d = F[(F["mode"] == "record") & F["valid"] & ~F["dropped"]]
    rates = sorted(d["hz"].unique())
    fig, axes = plt.subplots(1, 2, figsize=(7, 2.6))
    for ax, col, title, logy in [(axes[0], "mag_std", "std of |a| (m/s²)", True),
                                 (axes[1], "light_mean", "mean light (lx)", True)]:
        data, pos, cols = [], [], []
        for i, lab in enumerate(cx.LABELS):
            for j, r in enumerate(rates):
                v = d[(d["true_label"] == lab) & (d["hz"] == r)][col].dropna().to_numpy()
                if logy:
                    v = np.clip(v, 1e-3, None)
                data.append(v if len(v) else np.array([np.nan]))
                pos.append(i * (len(rates) + 1) + j)
                cols.append(COLORS[lab])
        bp = ax.boxplot(data, positions=pos, widths=0.8, patch_artist=True, showfliers=False)
        for patch, c in zip(bp["boxes"], cols):
            patch.set_facecolor(c)
            patch.set_alpha(0.6)
        centers = [i * (len(rates) + 1) + (len(rates) - 1) / 2 for i in range(len(cx.LABELS))]
        ax.set_xticks(centers, cx.LABELS)
        if logy:
            ax.set_yscale("log")
        ax.set_title(f"{title}; boxes = {', '.join(str(r) for r in rates)} Hz", fontsize=8)
        ax.grid(axis="y", alpha=0.3)
    save(fig, gen, "features_by_context")


# ----------------------------------------------------------------------------------------
def latex_table(df: pd.DataFrame, colfmt: str) -> str:
    lines = [f"\\begin{{tabular}}{{{colfmt}}}", "\\hline",
             " & ".join(str(c) for c in df.columns) + " \\\\", "\\hline"]
    for _, r in df.iterrows():
        lines.append(" & ".join(str(v) for v in r.values) + " \\\\")
    lines += ["\\hline", "\\end{tabular}"]
    return "\n".join(lines)


def main():
    global SYNTH
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default="data/raw", help="folder containing the session folders")
    ap.add_argument("--out", default="results", help="output folder for tables")
    ap.add_argument("--gen", default="report/generated", help="output folder for LaTeX figures/macros")
    ap.add_argument("--drop-first", type=int, default=1,
                    help="windows to discard at the start of each session (transition rule)")
    ap.add_argument("--allow-synthetic", action="store_true",
                    help="only for testing the pipeline with analysis/tests/make_synthetic_data.py")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.gen, exist_ok=True)

    sessions = cx.load_sessions(a.data)
    if not sessions:
        sys.exit(f"No sessions found under {a.data}. Copy the exported 'sessions' folders there first.")
    SYNTH = any(s.meta.get("synthetic") for s in sessions)
    if SYNTH and not a.allow_synthetic:
        sys.exit("Synthetic test data found. Real results must come from real phones. "
                 "Use --allow-synthetic only to test the pipeline.")

    print(f"Loaded {len(sessions)} sessions from {a.data}")
    F = build_feature_table(sessions, a.drop_first)
    F.to_csv(os.path.join(a.out, "all_windows_features.csv"), index=False)
    rec = F[F["mode"] == "record"]

    # ---- 1. dataset description ---------------------------------------------------------
    srows = []
    for s in sessions:
        srows.append(dict(session=s.sid, mode=s.mode, label=s.label, hz=s.hz, run=s.run,
                          windows_total=len(s.features),
                          windows_used=int((s.features["valid"] & (s.features["window_idx"] >= a.drop_first)).sum()),
                          achieved_hz=s.meta.get("achieved_hz"), delivered_hz=s.meta.get("delivered_hz"),
                          light_events=s.meta.get("light_events"), notes=s.meta.get("notes", "")))
    S = pd.DataFrame(srows)
    S.to_csv(os.path.join(a.out, "sessions.csv"), index=False)
    recognition_predictions, recognition_summary = recognition_exports(sessions, a.out)
    LIVE = live_accuracy(sessions, a.drop_first)
    LIVE.to_csv(os.path.join(a.out, "live_accuracy.csv"), index=False)
    if not LIVE.empty:
        live_cols = ["session", "true_label", "windows", "correct", "accuracy", "majority_prediction"]
        print("\nLive accuracy of Recognise evaluation runs (results/live_accuracy.csv):")
        print(LIVE[live_cols].round(3).to_string(index=False))
        tot = LIVE["windows"].sum()
        if tot:
            print(f"Overall: {LIVE['correct'].sum()}/{tot} = {100 * LIVE['correct'].sum() / tot:.1f}%")
    used = rec[rec["valid"] & ~rec["dropped"]]

    # Accuracy, confusion matrices and threshold tuning need labelled Record sessions.
    # With only Recognise sessions, report their predictions and stop cleanly.
    if used.empty:
        print("\nNo labelled Record-mode windows found, so accuracy / confusion matrices / "
              "tuned thresholds cannot be computed.")
        if not recognition_summary.empty:
            print("\nRecognise sessions (predictions per session):")
            cols = ["session", "windows_logged", "desk_predictions", "hand_predictions",
                    "pocket_predictions", "bag_predictions", "majority_prediction"]
            print(recognition_summary[cols].to_string(index=False))
        print(f"\nWrote {a.out}/sessions.csv, {a.out}/recognition_predictions.csv, "
              f"{a.out}/recognition_session_summary.csv and {a.out}/live_accuracy.csv")
        print("For the full analysis, add Record-mode sessions (desk, hand, pocket, bag) to "
              f"{a.data}/ and run again.")
        return
    counts = used.pivot_table(index="true_label", columns="hz", values="window_idx", aggfunc="count",
                              fill_value=0).reindex(cx.LABELS).fillna(0).astype(int)
    counts.to_csv(os.path.join(a.out, "windows_per_context_rate.csv"))
    runs_per = rec.groupby(["true_label", "hz"])["run"].nunique().unstack(fill_value=0)
    rate_q = S[S["mode"] == "record"].groupby("hz")[["achieved_hz", "delivered_hz"]].mean()

    # ---- 2. consistency phone vs python ------------------------------------------------
    C = device_consistency(sessions, a.drop_first)
    C.to_csv(os.path.join(a.out, "consistency_phone_vs_python.csv"), index=False)

    # ---- 3. main evaluation: LORO-CV per rate -----------------------------------------
    rates = sorted(rec["hz"].unique())
    all_runs, cms, cls_rows, th_rows = [], {}, [], []
    for hz in rates:
        per_run, P, T = loro_cv(rec, hz)
        all_runs.append(per_run)
        th_rows.append(T)
        cm = cx.confusion(P["true_label"], P["pred"])
        cms[hz] = cm
        cm.to_csv(os.path.join(a.out, f"confusion_{hz}Hz.csv"))
        for lab in cx.LABELS:
            tot = cm.loc[lab].sum()
            prec_den = cm[lab].sum() if lab in cm.columns else 0
            cls_rows.append(dict(hz=hz, label=lab,
                                 recall=cm.loc[lab, lab] / tot if tot else np.nan,
                                 precision=cm.loc[lab, lab] / prec_den if prec_den else np.nan))
    R = pd.concat(all_runs, ignore_index=True)
    R.to_csv(os.path.join(a.out, "accuracy_per_run.csv"), index=False)
    pd.concat(th_rows).to_csv(os.path.join(a.out, "thresholds_per_fold.csv"), index=False)
    CL = pd.DataFrame(cls_rows)
    CL.to_csv(os.path.join(a.out, "per_class_recall_precision.csv"), index=False)
    acc = R.groupby("hz")["accuracy"].agg(["mean", "std", "count"])
    acc.to_csv(os.path.join(a.out, "accuracy_by_rate.csv"))

    # ---- 4. fixed (on-phone) thresholds -----------------------------------------------
    dev_rows = []
    for hz in rates:
        d = used[used["hz"] == hz]
        accs = []
        for (sid,), g in d.groupby(["session"]):
            meta = next(s.meta for s in sessions if s.sid == sid)
            accs.append((g["true_label"].to_numpy(object) == cx.classify(g, cx.Thresholds.from_dict(meta.get("thresholds")))).sum())
        dev_rows.append(dict(hz=hz, accuracy=sum(accs) / len(d) if len(d) else np.nan))
    DEV = pd.DataFrame(dev_rows)
    DEV.to_csv(os.path.join(a.out, "accuracy_with_phone_thresholds.csv"), index=False)

    # ---- 5. final thresholds to put in the app ----------------------------------------
    final = {}
    for hz in rates:
        final[f"{hz}Hz"] = asdict(cx.tune_thresholds(used[used["hz"] == hz]))
    final["all_rates"] = asdict(cx.tune_thresholds(used))
    with open(os.path.join(a.out, "thresholds_tuned.json"), "w") as fh:
        json.dump(final, fh, indent=2)

    # ---- 6. extra analyses ---------------------------------------------------------------
    D = decimation_experiment(sessions, a.drop_first)
    D.to_csv(os.path.join(a.out, "decimation_experiment.csv"), index=False)
    TW = twist_analysis(sessions)
    TW.to_csv(os.path.join(a.out, "twist_silent_mode.csv"), index=False)
    E = energy_table(sessions)
    E.to_csv(os.path.join(a.out, "energy_charge_counter.csv"), index=False)
    if not E.empty:
        E.groupby("hz")["mAh_per_hour"].agg(["mean", "std", "count"]).to_csv(os.path.join(a.out, "energy_by_rate.csv"))

    # ---- 7. figures -----------------------------------------------------------------------
    plot_confusions(cms, a.gen)
    plot_accuracy(R, a.gen)
    plot_features(F, a.gen)

    # ---- 8. LaTeX output ------------------------------------------------------------------
    def mac(name, val):
        return f"\\renewcommand{{\\{name}}}{{{val}}}\n"

    words = {5: "Five", 25: "TwentyFive", 50: "Fifty"}
    tex = "% AUTO-GENERATED by analysis/analyze.py - do not edit by hand\n"
    tex += mac("ResultsSynthetic", "1" if SYNTH else "0")
    def tex_escape(x):
        return str(x).replace("\\", "/").replace("_", "\\_").replace("&", "\\&").replace("%", "\\%").replace("#", "\\#")

    dev = sessions[0].meta.get("device", {})
    sens = sessions[0].meta.get("sensors", {})
    tex += mac("DeviceModel", tex_escape(f"{dev.get('manufacturer', '?')} {dev.get('model', '?')}"))
    tex += mac("AndroidVersion", tex_escape(f"{dev.get('android_release', '?')} (API {dev.get('sdk_int', '?')})"))
    for key, name in [("accelerometer", "AccelName"), ("light", "LightName"), ("proximity", "ProxName")]:
        info = sens.get(key, {})
        tex += mac(name, tex_escape(info.get("name", "not available")) if info.get("available", key in sens) else "not available")
    tex += mac("ProxMaxRange", fmt(sens.get("proximity", {}).get("max_range", float("nan"))))
    tex += mac("NumSessions", len(S[S['mode'] == 'record']))
    tex += mac("NumWindows", len(used))
    tex += mac("MinWindowsPerCell", int(counts.values.min()) if counts.size else 0)
    for hz in rates:
        w = words.get(hz, f"R{hz}")
        tex += mac(f"Acc{w}", fmt(acc.loc[hz, "mean"] * 100))
        tex += mac(f"AccStd{w}", fmt(acc.loc[hz, "std"] * 100))
        tex += mac(f"Achieved{w}", fmt(rate_q.loc[hz, "achieved_hz"]) if hz in rate_q.index else "--")
        tex += mac(f"Delivered{w}", fmt(rate_q.loc[hz, "delivered_hz"]) if hz in rate_q.index else "--")
        dv = DEV[DEV["hz"] == hz]["accuracy"]
        tex += mac(f"AccPhone{w}", fmt(dv.iloc[0] * 100) if len(dv) else "--")
    if not C.empty:
        tex += mac("PhonePythonAgreement", fmt(100 * (C["pred_match"] * C["windows"]).sum() / C["windows"].sum()))
    if not TW.empty:
        dk = TW[TW["true_label"] == "desk"]
        nd = TW[TW["true_label"].isin(["hand", "pocket", "bag"])]   # evaluation runs only
        tex += mac("TwistLatency", fmt(dk["first_action_s"].mean()) if len(dk) else "--")
        tex += mac("TwistFalseTriggers", int((nd["triggers"] > 0).sum()) if len(nd) else 0)
        tex += mac("TwistNonDeskSessions", len(nd))
        tex += mac("TwistRestoreDelay", fmt(TW["restore_delay_s"].mean()) if TW["restore_delay_s"].notna().any() else "--")
        tex += mac("TwistRestores", int(TW["restores"].sum()))

    # dataset table
    tab = counts.copy()
    tab.columns = [f"{c} Hz" for c in tab.columns]
    tab.insert(0, "Context", tab.index)
    tex += "\\renewcommand{\\TableDataset}{" + latex_table(tab, "l" + "r" * (tab.shape[1] - 1)) + "}\n"
    # accuracy table
    rows = []
    for hz in rates:
        r = dict(Rate=f"{hz} Hz", Kept=fmt(rate_q.loc[hz, 'achieved_hz']) if hz in rate_q.index else "--",
                 Acc=f"{fmt(acc.loc[hz, 'mean'] * 100)} $\\pm$ {fmt(acc.loc[hz, 'std'] * 100)}")
        for lab in cx.LABELS:
            v = CL[(CL["hz"] == hz) & (CL["label"] == lab)]["recall"]
            r[lab.capitalize()] = fmt(v.iloc[0] * 100, 0) if len(v) else "--"
        rows.append(r)
    AT = pd.DataFrame(rows).rename(columns={"Kept": "Hz kept", "Acc": "Acc. (\\%)"})
    tex += "\\renewcommand{\\TableAccuracy}{" + latex_table(AT, "lrr" + "r" * 4) + "}\n"
    # decimation table
    if not D.empty:
        DT = pd.DataFrame({"Rate": [f"{r} Hz" for r in D["rate_hz"]],
                           "Acc. (\\%)": [f"{fmt(m * 100)} $\\pm$ {fmt(s * 100)}" for m, s in
                                          zip(D["accuracy_mean"], D["accuracy_std"])]})
        tex += "\\renewcommand{\\TableDecimation}{" + latex_table(DT, "lr") + "}\n"
    else:
        tex += "\\renewcommand{\\TableDecimation}{(no 50 Hz record sessions)}\n"
    with open(os.path.join(a.gen, "results.tex"), "w") as fh:
        fh.write(tex)

    # ---- 9. markdown summary ------------------------------------------------------------
    md = ["# ContextSense results summary", ""]
    if SYNTH:
        md += ["**WARNING: SYNTHETIC TEST DATA - NOT REAL RESULTS**", ""]
    md += [f"Sessions: {len(S)} (record: {len(S[S['mode'] == 'record'])}, "
           f"recognise: {len(S[S['mode'] == 'recognise'])}); windows used: {len(used)}; "
           f"dropped first {a.drop_first} window(s) per session.", "",
           "## Windows per context and rate", "", counts.to_markdown(), "",
           "## Runs per context and rate", "", runs_per.to_markdown(), "",
           "## Achieved vs delivered sampling rate (Hz)", "", rate_q.round(2).to_markdown(), "",
           "## Accuracy (leave-one-run-out, mean/std over held-out runs)", "",
           (acc.assign(mean=lambda x: x["mean"] * 100, std=lambda x: x["std"] * 100).round(1)).to_markdown(), "",
           "## Accuracy with the thresholds that were on the phone", "", DEV.round(3).to_markdown(index=False), ""]
    for hz in rates:
        md += [f"## Confusion matrix {hz} Hz (rows = true)", "", cms[hz].to_markdown(), ""]
    md += ["## Per-class recall / precision", "", CL.round(3).to_markdown(index=False), "",
           "## Tuned thresholds (enter in the app)", "", "```json", json.dumps(final, indent=2), "```", ""]
    if not LIVE.empty:
        tot = int(LIVE["windows"].sum())
        overall = f"{100 * LIVE['correct'].sum() / tot:.1f}% ({int(LIVE['correct'].sum())}/{tot})" if tot else "n/a"
        md += ["## Live accuracy (Recognise evaluation runs, phone predictions)", "",
               f"Overall: {overall}", "", LIVE.round(3).to_markdown(index=False), ""]
    if not C.empty:
        md += ["## Phone vs Python consistency", "", C.round(4).to_markdown(index=False), ""]
    if not D.empty:
        md += ["## Offline decimation of 50 Hz recordings", "", D.round(3).to_markdown(index=False), ""]
    if not TW.empty:
        md += ["## Twist: auto-silent", "", TW.to_markdown(index=False), ""]
    if not E.empty:
        md += ["## Battery charge counter (coarse)", "", E.round(2).to_markdown(index=False), ""]
    with open(os.path.join(a.out, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))
    print("\n".join(md[:40]))
    print(f"\nWrote tables to {a.out}/ and figures + results.tex to {a.gen}/")


if __name__ == "__main__":
    main()

# plot_confusions() – shows which contexts your application recognises correctly or incorrectly.
# plot_accuracy() – compares recognition accuracy at different sampling rates.
# plot_features() – shows how sensor features differ between the four contexts.