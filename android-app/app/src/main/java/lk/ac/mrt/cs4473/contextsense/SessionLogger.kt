package lk.ac.mrt.cs4473.contextsense

import org.json.JSONObject
import java.io.BufferedWriter
import java.io.File
import java.io.FileWriter
import java.util.Locale

/**
 * Writes everything a session produces into its own folder:
 *
 *   <app external files>/sessions/<sessionId>/
 *       samples.csv   resampled raw stream (one row per kept accelerometer sample)
 *       windows.csv   one row per 2 s window: features + true label + predicted label
 *       events.csv    start/stop, sensor accuracy changes, silent-mode actions
 *       meta.json     phone model, Android version, sensor details, settings, counts
 *
 * Files are written with large buffers (writes happen on the sensor thread, and a
 * 50 Hz stream is only ~100 small rows per 2 s, so buffered I/O is cheap).
 * No personal identifiers are stored - only our own phone's sensor values.
 */
class SessionLogger(val dir: File) {

    private val samples: BufferedWriter
    private val windows: BufferedWriter
    private val events: BufferedWriter

    init {
        dir.mkdirs()
        samples = BufferedWriter(FileWriter(File(dir, "samples.csv")), 1 shl 16)
        windows = BufferedWriter(FileWriter(File(dir, "windows.csv")), 1 shl 14)
        events = BufferedWriter(FileWriter(File(dir, "events.csv")), 1 shl 12)
        samples.write("t_ns,ax,ay,az,light_lx,light_events,prox_cm,prox_near\n")
        windows.write(
            "window_idx,t_start_ns,t_end_ns,n,mag_mean,mag_std,mag_range,tilt_y,tilt_z," +
                "light_mean,light_max,light_events,prox_near_frac,mcr_hz,valid,true_label,pred_label\n"
        )
        events.write("t_ns,wall_ms,event,detail\n")
    }

    /** Float.toString() gives the shortest text that round-trips the exact float32 value,
     *  so the Python analysis can rebuild bit-identical inputs. */
    fun writeSample(s: Sample) {
        samples.write(
            "${s.tNs},${s.ax},${s.ay},${s.az},${s.lightLx},${s.lightEvents},${s.proxCm},${if (s.proxNear) 1 else 0}\n"
        )
    }

    fun writeWindow(w: Window, f: WindowFeatures, trueLabel: PhoneContext, pred: PhoneContext) {
        fun d(x: Double) = if (x.isNaN()) "" else String.format(Locale.US, "%.6f", x)
        windows.write(
            "${w.index},${w.tStartNs},${w.tEndNs},${f.n},${d(f.magMean)},${d(f.magStd)},${d(f.magRange)}," +
                "${d(f.tiltY)},${d(f.tiltZ)},${d(f.lightMean)},${d(f.lightMax)},${f.lightEvents}," +
                "${d(f.proxNearFrac)},${d(f.mcrHz)},${if (f.valid) 1 else 0},${trueLabel.label},${pred.label}\n"
        )
    }

    fun writeEvent(tNs: Long, event: String, detail: String = "") {
        // Commas inside the detail would break the CSV, so replace them.
        events.write("$tNs,${System.currentTimeMillis()},$event,${detail.replace(',', ';')}\n")
    }

    fun writeMeta(meta: JSONObject) {
        File(dir, "meta.json").writeText(meta.toString(2))
    }

    fun flush() {
        samples.flush(); windows.flush(); events.flush()
    }

    fun close() {
        runCatching { samples.close() }
        runCatching { windows.close() }
        runCatching { events.close() }
    }
}
