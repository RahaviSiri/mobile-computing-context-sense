# ContextSense — CS4473 Group Research Project (Option C)

**Recognising phone context from raw sensors with simple threshold rules, and the effect of the sampling rate.**
Group 1 — Sirithar R (220614H), Sivakaran P (220618A)

> Research question: How accurately can simple threshold rules on raw accelerometer, light and
> proximity data recognise four phone contexts (desk, walking with the phone in hand, in a trouser
> pocket, in a bag), and how does the sampling rate (5, 25, 50 Hz) affect the accuracy?
> Twist: the phone switches itself to silent after it has been on the desk for 3 consecutive 2 s windows.

## Folder layout

```
ContextSense/
├── android-app/        Android Studio project (Kotlin) — the measurement instrument
│   └── app/src/main/java/lk/ac/mrt/cs4473/contextsense/
│       ├── MainActivity.kt            UI: settings, start/stop, live display, export
│       ├── SensorRecordingService.kt  foreground service: sensors → windows → rules → CSV
│       ├── SampleDecimator.kt         enforces exactly 5/25/50 Hz
│       ├── WindowBuffer.kt            2 s non-overlapping windows
│       ├── FeatureExtractor.kt        std|a|, light, proximity, tilt, crossing rate
│       ├── ContextRecogniser.kt       hand-written decision rules (4 thresholds)
│       ├── SilentModeController.kt    twist: auto-silent on desk
│       ├── SessionLogger.kt           samples.csv / windows.csv / events.csv / meta.json
│       ├── Support.kt                 thresholds storage, status object, device/sensor info
│       └── Model.kt                   data classes and enums
├── analysis/           Python: re-computes features, tunes thresholds, evaluates, makes figures
│   ├── ctxlib.py, analyze.py, requirements.txt
│   └── tests/  test_ctxlib.py (unit tests), make_synthetic_data.py (pipeline test ONLY)
├── data/raw/           ← put the exported session folders here (raw data, never edited)
├── results/            ← tables written by analyze.py
├── report/             main.tex (two-column report) + generated/ (figures & numbers from analyze.py)
├── docs/               Execution guide and code explanation (PDF + Markdown)
├── tools/make_package.py   builds the submission ZIP
└── AI_USAGE_LOG.md     source attribution and AI-usage log (required)
```

## Quick start (full details in `docs/EXECUTION_GUIDE.md`)

```bash
# 1. Phone app (Android Studio: File > Open > android-app, then Run ▶) or:
cd android-app
./gradlew test            # JVM unit tests of the core logic   (Windows: gradlew.bat test)
./gradlew installDebug    # build + install on the USB-connected phone

# 2. Collect data on the phone (Record mode), then copy it to the PC
adb pull /sdcard/Android/data/lk.ac.mrt.cs4473.contextsense/files/sessions ../data/raw/

# 3. Analysis
cd ..
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r analysis/requirements.txt
python analysis/tests/test_ctxlib.py
python analysis/analyze.py --data data/raw --out results

# 4. Report (or upload report/ to Overleaf)
cd report && pdflatex main && pdflatex main

# 5. Data package
cd .. && python tools/make_package.py
```

## Data and honesty

All numbers in the report are produced by `analysis/analyze.py` from the raw files in `data/raw/`.
`analysis/tests/make_synthetic_data.py` creates **fake** data only to check that the scripts run;
`analyze.py` refuses such data unless `--allow-synthetic` is given and then watermarks every figure.
Synthetic data must never be used in the report.

Requirements: Android Studio (2024.2 or newer, with Android SDK 35), a phone with Android 8.0+,
Python 3.10+, and a LaTeX distribution or Overleaf.
