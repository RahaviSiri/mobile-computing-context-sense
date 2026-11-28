#!/usr/bin/env python3
"""
make_package.py - builds the "data package" ZIP required by the assignment:
raw data, analysis scripts + results, prototype source code, README, AI-usage log
and the report PDF.

Usage (from the project root):   python tools/make_package.py
Creates:  dist/CS4473_Group1_OptionC_data_package.zip
"""
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "dist")
OUT = os.path.join(OUT_DIR, "CS4473_Group1_OptionC_data_package.zip")

INCLUDE = ["README.md", "AI_USAGE_LOG.md", "android-app", "analysis", "data", "results", "report", "docs", "tools"]
SKIP_DIRS = {".gradle", "build", ".idea", "__pycache__", ".venv", "dist", "synthetic_sessions", ".pytest_cache"}
SKIP_EXT = {".aux", ".log", ".out", ".pyc", ".synctex.gz", ".apk"}


def main():
    raw = os.path.join(ROOT, "data", "raw")
    n_sessions = sum(1 for _r, _d, f in os.walk(raw) if "meta.json" in f)
    if n_sessions == 0:
        print("WARNING: data/raw contains no sessions - the package must include your raw data.")
    if not os.path.exists(os.path.join(ROOT, "results", "summary.md")):
        print("WARNING: results/summary.md missing - run analysis/analyze.py first.")
    os.makedirs(OUT_DIR, exist_ok=True)
    count = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for item in INCLUDE:
            p = os.path.join(ROOT, item)
            if os.path.isfile(p):
                z.write(p, item); count += 1
                continue
            for dirpath, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for f in files:
                    if any(f.endswith(e) for e in SKIP_EXT):
                        continue
                    full = os.path.join(dirpath, f)
                    z.write(full, os.path.relpath(full, ROOT)); count += 1
    print(f"Wrote {OUT} ({count} files, {n_sessions} sessions)")


if __name__ == "__main__":
    sys.exit(main())
