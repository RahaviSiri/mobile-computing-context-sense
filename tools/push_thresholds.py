#!/usr/bin/env python3
"""
push_thresholds.py - sends the thresholds tuned by analysis/analyze.py to the phone over USB,
so they never have to be typed in by hand.

Usage (from the project root, phone connected by USB with USB debugging on):
    python tools/push_thresholds.py                       # sends results/thresholds_tuned.json
    python tools/push_thresholds.py path/to/thresholds.json

What happens
    1. The file is checked on the PC (valid JSON, sensible numbers).
    2. adb copies it into the app's own folder on the phone as thresholds_tuned.json.
    3. The app is brought to the front; when it opens it imports the file, shows the values,
       and renames it to thresholds_imported_<time>.json so it is applied only once.
       The set for the sampling rate selected in the app is used ("50Hz", ...), else "all_rates".
       If a session is running, the import waits until the app is next opened while idle.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys

PKG = "lk.ac.mrt.cs4473.contextsense"
NAME = "thresholds_tuned.json"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = ["stillStd", "handLux", "proxNearFrac", "pocketBagStd", "darkLux"]


def find_adb(explicit: str | None) -> str:
    cands = [explicit] if explicit else []
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(env):
            cands.append(os.path.join(os.environ[env], "platform-tools", "adb"))
    lp = os.path.join(ROOT, "android-app", "local.properties")
    if os.path.isfile(lp):
        for line in open(lp, encoding="utf-8"):
            if line.startswith("sdk.dir="):
                sdk = line.split("=", 1)[1].strip().replace("\\:", ":").replace("\\\\", "\\")
                cands.append(os.path.join(sdk, "platform-tools", "adb"))
    if os.environ.get("LOCALAPPDATA"):
        cands.append(os.path.join(os.environ["LOCALAPPDATA"], "Android", "Sdk", "platform-tools", "adb"))
    for c in cands:
        for p in (c, c + ".exe"):
            if p and os.path.isfile(p):
                return p
    found = shutil.which("adb")
    if found:
        return found
    sys.exit("adb not found. Install 'Android SDK Platform-Tools' or pass --adb <path to adb>.")


def adb(adb_path: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run([adb_path, *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip())
    return r


def check_file(path: str) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        sys.exit(f"{path} not found. Run first:  python analysis/analyze.py --data data --out results")
    except json.JSONDecodeError as e:
        sys.exit(f"{path} is not valid JSON: {e}")
    sets = {k: v for k, v in data.items() if isinstance(v, dict)} or {"file": data}
    for name, s in sets.items():
        for k in KEYS:
            if k in s and (not isinstance(s[k], (int, float)) or not math.isfinite(s[k]) or s[k] < 0):
                sys.exit(f"{path}: {name}.{k} = {s[k]!r} is not a valid value")
        print(f"  {name:>9}: " + ", ".join(f"{k}={s[k]:.4g}" for k in KEYS if k in s))
    return data


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", default=os.path.join(ROOT, "results", NAME))
    ap.add_argument("--adb", help="path to adb (found automatically if omitted)")
    a = ap.parse_args()

    print(f"Checking {a.file}")
    check_file(a.file)

    adb_path = find_adb(a.adb)
    lines = adb(adb_path, "devices").stdout.splitlines()[1:]
    devices = [l.split()[0] for l in lines if l.strip().endswith("device")]
    if not devices:
        unauth = any(l.strip().endswith("unauthorized") for l in lines)
        sys.exit("Phone found but not authorised: unlock it and accept 'Allow USB debugging'." if unauth
                 else "No phone found. Connect it by USB and turn on USB debugging (Developer options).")
    if len(devices) > 1:
        sys.exit(f"More than one device connected ({', '.join(devices)}). Unplug the others.")

    if adb(adb_path, "shell", "pm", "path", PKG, check=False).returncode != 0:
        sys.exit(f"The ContextSense app ({PKG}) is not installed on the phone.")

    # 1st choice: the app's external files folder (where the sessions are saved too).
    target = f"/sdcard/Android/data/{PKG}/files/{NAME}"
    try:
        adb(adb_path, "push", a.file, target)
        print(f"Copied to {target}")
    except RuntimeError as e:
        # Some Android versions block adb from Android/data; a debug build allows run-as instead.
        print(f"Direct copy refused ({e}); trying the app's private folder via run-as …")
        tmp = f"/data/local/tmp/{NAME}"
        adb(adb_path, "push", a.file, tmp)
        adb(adb_path, "shell", "chmod", "644", tmp)
        r = adb(adb_path, "shell", "run-as", PKG, "sh", "-c", f"mkdir -p files && cp {tmp} files/{NAME}",
                check=False)
        adb(adb_path, "shell", "rm", "-f", tmp, check=False)
        if r.returncode != 0:
            sys.exit("Could not copy the file onto the phone: " + (r.stderr or r.stdout).strip() +
                     "\nUse the app's Thresholds > Import button instead.")
        print("Copied to the app's private files folder")

    # Bring the app to the front (via the home screen, so its onResume runs and imports).
    adb(adb_path, "shell", "input", "keyevent", "KEYCODE_HOME", check=False)
    adb(adb_path, "shell", "am", "start", "-n", f"{PKG}/.MainActivity", check=False)
    print("Done. The app shows 'Thresholds imported from PC' when it has applied them.\n"
          "(If a session is running, they are applied the next time the app is opened while idle.)")


if __name__ == "__main__":
    main()
