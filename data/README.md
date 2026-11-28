# data/


Each session folder (`<date>_<time>_<mode>_<label>_<rate>Hz_r<run>/`) contains:

| file | one row per | columns |
|---|---|---|
| `samples.csv` | kept accelerometer sample | `t_ns` (sensor timestamp, ns since boot), `ax, ay, az` (m/s², incl. gravity), `light_lx` (held), `light_events` (cumulative count), `prox_cm` (held), `prox_near` (0/1) |
| `windows.csv` | 2 s window computed on the phone | features, `valid`, `true_label`, `pred_label` |
| `events.csv` | event | `start`, `stop`, `accuracy` changes, silent-mode actions |
| `meta.json` | session | phone model, Android version, sensor specs, rate requested/delivered/kept, thresholds, battery charge counter |
