package lk.ac.mrt.cs4473.contextsense

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorManager
import android.os.Build
import org.json.JSONArray
import org.json.JSONObject

/** Persists the rule thresholds in SharedPreferences so tuned values survive restarts. */
object ThresholdStore {
    private const val PREFS = "thresholds"

    fun load(ctx: Context): Thresholds {
        val p = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val d = Thresholds()
        return Thresholds(
            stillStd = p.getFloat("stillStd", d.stillStd.toFloat()).toDouble(),
            handLux = p.getFloat("handLux", d.handLux.toFloat()).toDouble(),
            proxNearFrac = p.getFloat("proxNearFrac", d.proxNearFrac.toFloat()).toDouble(),
            pocketBagStd = p.getFloat("pocketBagStd", d.pocketBagStd.toFloat()).toDouble(),
            darkLux = p.getFloat("darkLux", d.darkLux.toFloat()).toDouble()
        )
    }

    fun save(ctx: Context, t: Thresholds) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putFloat("stillStd", t.stillStd.toFloat())
            .putFloat("handLux", t.handLux.toFloat())
            .putFloat("proxNearFrac", t.proxNearFrac.toFloat())
            .putFloat("pocketBagStd", t.pocketBagStd.toFloat())
            .putFloat("darkLux", t.darkLux.toFloat())
            .apply()
    }

    /** File name that tools/push_thresholds.py copies onto the phone over USB (adb). */
    const val INBOX_NAME = "thresholds_tuned.json"

    /**
     * Parses analysis/analyze.py's thresholds_tuned.json. It holds one set per sampling rate
     * ("50Hz", "25Hz", …) plus "all_rates"; the set for [hz] is used, falling back to
     * "all_rates". A plain {"stillStd": …} object is accepted too. Missing keys keep their
     * [current] value; impossible values throw. Returns (section used, thresholds).
     */
    fun parseTuned(text: String, hz: Int, current: Thresholds): Pair<String, Thresholds> {
        val root = JSONObject(text.trimStart('﻿'))
        val (key, o) = when {
            root.has("${hz}Hz") -> "${hz}Hz" to root.getJSONObject("${hz}Hz")
            root.has("all_rates") -> "all_rates" to root.getJSONObject("all_rates")
            root.has("stillStd") -> "file" to root
            else -> error("no \"${hz}Hz\" or \"all_rates\" section - is this thresholds_tuned.json?")
        }
        fun v(name: String, old: Double): Double {
            val x = o.optDouble(name, old)
            require(x.isFinite() && x >= 0) { "$name = $x is not a valid value" }
            return x
        }
        val t = Thresholds(
            stillStd = v("stillStd", current.stillStd),
            handLux = v("handLux", current.handLux),
            proxNearFrac = v("proxNearFrac", current.proxNearFrac),
            pocketBagStd = v("pocketBagStd", current.pocketBagStd),
            darkLux = v("darkLux", current.darkLux)
        )
        require(t.proxNearFrac <= 1.0) { "proxNearFrac must be between 0 and 1" }
        return key to t
    }

    /**
     * Imports a thresholds file pushed from the PC, if there is one. It is looked for in the
     * app's external files folder (adb push) and internal files folder (adb run-as fallback).
     * After reading, the file is renamed to thresholds_imported_<time>.json (or *_rejected_*)
     * so it is applied only once. Returns null when there is no file.
     */
    fun importInbox(ctx: Context, hz: Int): Result<Pair<String, Thresholds>>? {
        val f = listOfNotNull(ctx.getExternalFilesDir(null), ctx.filesDir)
            .map { java.io.File(it, INBOX_NAME) }
            .firstOrNull { it.isFile } ?: return null
        val result = runCatching { parseTuned(f.readText(), hz, load(ctx)) }
        result.onSuccess { (_, t) -> save(ctx, t) }
        val tag = if (result.isSuccess) "imported" else "rejected"
        f.renameTo(java.io.File(f.parentFile, "thresholds_${tag}_${System.currentTimeMillis()}.json"))
        return result
    }

    fun toJson(t: Thresholds) = JSONObject()
        .put("stillStd", t.stillStd)
        .put("handLux", t.handLux)
        .put("proxNearFrac", t.proxNearFrac)
        .put("pocketBagStd", t.pocketBagStd)
        .put("darkLux", t.darkLux)
}

/** Everything the UI needs to display; published by the service through LiveData. */
data class SessionStatus(
    val state: State = State.IDLE,
    val sessionId: String = "",
    val mode: Mode = Mode.RECORD,
    val trueLabel: PhoneContext = PhoneContext.UNKNOWN,
    val targetHz: Int = 0,
    val countdownLeft: Int = 0,
    val elapsedS: Double = 0.0,
    val plannedS: Int = 0,
    val windows: Int = 0,
    val achievedHz: Double = 0.0,
    val deliveredHz: Double = 0.0,
    val lastFeatures: WindowFeatures? = null,
    val lastPrediction: PhoneContext? = null,
    val liveCorrect: Int = 0,
    val liveEvaluated: Int = 0,
    val lastAx: Float = 0f, val lastAy: Float = 0f, val lastAz: Float = 0f,
    val lastLight: Float = Float.NaN,
    val lastProx: Float = Float.NaN,
    /** Whole-session result, set only when a session has finished. */
    val summary: PredictionSummary? = null,
    val message: String = ""
) {
    enum class State { IDLE, COUNTDOWN, RECORDING }
}

/** Collects device and sensor details for meta.json and the "Sensor info" dialog. */
object DeviceInfo {

    fun deviceJson(): JSONObject = JSONObject()
        .put("manufacturer", Build.MANUFACTURER)
        .put("model", Build.MODEL)
        .put("device", Build.DEVICE)
        .put("android_release", Build.VERSION.RELEASE)
        .put("sdk_int", Build.VERSION.SDK_INT)
        .put("app_version", BuildConfig.VERSION_NAME)

    fun sensorJson(s: Sensor?): JSONObject {
        if (s == null) return JSONObject().put("available", false)
        return JSONObject()
            .put("available", true)
            .put("name", s.name)
            .put("vendor", s.vendor)
            .put("type", s.stringType)
            .put("min_delay_us", s.minDelay)           // 0 = on-change sensor
            .put("max_delay_us", s.maxDelay)
            .put("max_range", s.maximumRange.toDouble())
            .put("resolution", s.resolution.toDouble())
            .put("power_mA", s.power.toDouble())
            .put("reporting_mode", reportingMode(s.reportingMode))
            .put("fifo_max_events", s.fifoMaxEventCount)
            .put("wake_up", s.isWakeUpSensor)
    }

    fun allSensorsJson(sm: SensorManager): JSONObject = JSONObject()
        .put("accelerometer", sensorJson(sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)))
        .put("light", sensorJson(sm.getDefaultSensor(Sensor.TYPE_LIGHT)))
        .put("proximity", sensorJson(sm.getDefaultSensor(Sensor.TYPE_PROXIMITY)))
        .put("all_sensor_names", JSONArray(sm.getSensorList(Sensor.TYPE_ALL).map { it.name }))

    private fun reportingMode(m: Int) = when (m) {
        Sensor.REPORTING_MODE_CONTINUOUS -> "continuous"
        Sensor.REPORTING_MODE_ON_CHANGE -> "on_change"
        Sensor.REPORTING_MODE_ONE_SHOT -> "one_shot"
        Sensor.REPORTING_MODE_SPECIAL_TRIGGER -> "special_trigger"
        else -> m.toString()
    }
}
