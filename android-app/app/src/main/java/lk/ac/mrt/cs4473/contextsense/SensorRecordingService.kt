package lk.ac.mrt.cs4473.contextsense

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.lifecycle.MutableLiveData
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * The measurement instrument.
 *
 * Runs as a FOREGROUND SERVICE so that accelerometer, light and proximity events keep
 * arriving while the screen is off (phone in a pocket or bag). Sensor callbacks are
 * delivered on a dedicated HandlerThread, so the UI thread is never blocked and every
 * piece of state below is touched by one thread only (no locks needed).
 *
 * Pipeline per accelerometer event:
 *   SampleDecimator -> Sample (+ held light/proximity) -> samples.csv
 *   -> WindowBuffer (2 s) -> FeatureExtractor -> ContextRecogniser -> windows.csv
 *   -> (Recognise mode) SilentModeController
 */
class SensorRecordingService : Service(), SensorEventListener {

    companion object {
        const val ACTION_START = "lk.ac.mrt.cs4473.contextsense.START"
        const val ACTION_STOP = "lk.ac.mrt.cs4473.contextsense.STOP"

        const val EXTRA_MODE = "mode"
        const val EXTRA_LABEL = "label"
        const val EXTRA_HZ = "hz"
        const val EXTRA_DURATION_S = "duration_s"
        const val EXTRA_COUNTDOWN_S = "countdown_s"
        const val EXTRA_RUN = "run"
        const val EXTRA_NOTES = "notes"
        const val EXTRA_SILENT = "silent"
        const val EXTRA_SILENT_WINDOWS = "silent_windows"
        const val EXTRA_RESTORE = "restore"

        /** Non-DESK windows needed before the ringer is restored (~4 s, avoids flapping). */
        const val RESTORE_WINDOWS = 2

        /** Final windows (~4 s) ignored in the session summary when the user presses Stop,
         *  because they cover taking the phone out of the pocket/bag. */
        const val STOP_TRIM_WINDOWS = 2

        const val WINDOW_SECONDS = 2.0
        private const val NOTIF_CHANNEL = "recording"
        private const val NOTIF_ID = 42

        /** Observed by MainActivity. postValue() is thread-safe. */
        val status = MutableLiveData(SessionStatus())

        fun sessionsRoot(ctx: Context): File = File(ctx.getExternalFilesDir(null), "sessions")
    }

    // ---- configuration of the current session ----
    private var mode = Mode.RECORD
    private var trueLabel = PhoneContext.UNKNOWN
    private var targetHz = 50
    private var durationS = 120
    private var countdownS = 5
    private var runNumber = 1
    private var notes = ""
    private var silentEnabled = false
    private var silentWindows = 3
    private var restoreEnabled = true

    // ---- runtime objects ----
    private lateinit var sensorManager: SensorManager
    private var accel: Sensor? = null
    private var light: Sensor? = null
    private var prox: Sensor? = null

    private var sensorThread: HandlerThread? = null
    private var sensorHandler: Handler? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private var wakeLock: PowerManager.WakeLock? = null

    private var logger: SessionLogger? = null
    private var decimator: SampleDecimator? = null
    private var windowBuffer: WindowBuffer? = null
    private val recogniser = ContextRecogniser()
    private var tally = PredictionTally()
    private var silent: SilentModeController? = null

    // Latest values of the on-change sensors (sample-and-hold).
    private var lastLight = Float.NaN
    private var lightEventCount = 0L
    private var lastProxCm = Float.NaN
    private var lastProxNear = false

    private var sessionId = ""
    private var startWallMs = 0L
    private var startElapsedNs = 0L
    private var firstSampleNs = -1L
    private var lastSampleNs = -1L
    private var windowsDone = 0
    private var liveCorrect = 0
    private var liveEvaluated = 0
    private var lastStatusPostNs = 0L
    private var chargeStartUAh = Int.MIN_VALUE
    private var batteryStartPct = -1
    private var accuracyChanges = 0
    // Written on the main thread, read on the sensor thread -> @Volatile for visibility.
    @Volatile private var running = false
    @Volatile private var countingDown = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        sensorManager = getSystemService(SENSOR_SERVICE) as SensorManager
        accel = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        light = sensorManager.getDefaultSensor(Sensor.TYPE_LIGHT)
        prox = sensorManager.getDefaultSensor(Sensor.TYPE_PROXIMITY)
        createChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> if (!running && !countingDown) handleStart(intent)
            ACTION_STOP -> stopSession("stopped_by_user")
        }
        // Do not restart automatically after the process is killed: a restarted session
        // would have no label/config and would corrupt the experiment.
        return START_NOT_STICKY
    }

    // ------------------------------------------------------------------------------------
    // Session life-cycle
    // ------------------------------------------------------------------------------------

    private fun handleStart(i: Intent) {
        mode = if (i.getStringExtra(EXTRA_MODE) == Mode.RECOGNISE.name) Mode.RECOGNISE else Mode.RECORD
        trueLabel = PhoneContext.fromLabel(i.getStringExtra(EXTRA_LABEL) ?: "unknown")
        targetHz = i.getIntExtra(EXTRA_HZ, 50)
        durationS = i.getIntExtra(EXTRA_DURATION_S, 120)
        countdownS = i.getIntExtra(EXTRA_COUNTDOWN_S, 5)
        runNumber = i.getIntExtra(EXTRA_RUN, 1)
        notes = i.getStringExtra(EXTRA_NOTES) ?: ""
        silentEnabled = i.getBooleanExtra(EXTRA_SILENT, false)
        silentWindows = i.getIntExtra(EXTRA_SILENT_WINDOWS, 3)
        restoreEnabled = i.getBooleanExtra(EXTRA_RESTORE, true)

        // Must call startForeground() within a few seconds of startForegroundService().
        val type = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0
        ServiceCompat.startForeground(this, NOTIF_ID, buildNotification("Get ready…"), type)

        // Partial wake lock: CPU stays on with the screen off so callbacks are processed.
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ContextSense:recording").apply {
            // Timeout as a safety net in case the session is never stopped.
            val maxS = if (durationS > 0) countdownS + durationS + 60 else 4 * 3600
            acquire(maxS * 1000L)
        }

        if (accel == null) {
            status.postValue(SessionStatus(message = "No accelerometer on this phone - cannot record."))
            stopEverything()
            return
        }

        countingDown = true
        runCountdown(countdownS)
    }

    /** Gives the experimenter time to put the phone in place before data is recorded. */
    private fun runCountdown(left: Int) {
        if (!countingDown) return
        if (left <= 0) {
            countingDown = false
            cue()                                   // beep + short vibration = "go"
            // Wait 0.6 s so the cue vibration itself is not recorded.
            mainHandler.postDelayed({ beginRecording() }, 600)
            return
        }
        status.postValue(
            SessionStatus(
                state = SessionStatus.State.COUNTDOWN, mode = mode, trueLabel = trueLabel,
                targetHz = targetHz, countdownLeft = left, plannedS = durationS,
                message = if (trueLabel == PhoneContext.UNKNOWN) "Get ready"
                          else "Place the phone: ${trueLabel.label}"
            )
        )
        mainHandler.postDelayed({ runCountdown(left - 1) }, 1000)
    }

    private fun beginRecording() {
        val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
        sessionId = "${stamp}_${mode.name.lowercase()}_${trueLabel.label}_${targetHz}Hz_r$runNumber"
        val dir = File(sessionsRoot(this), sessionId)

        logger = SessionLogger(dir)
        decimator = SampleDecimator(targetHz)
        windowBuffer = WindowBuffer((WINDOW_SECONDS * 1e9).toLong())
        recogniser.thresholds = ThresholdStore.load(this)
        silent = if (mode == Mode.RECOGNISE && silentEnabled)
            SilentModeController(this, silentWindows, restoreEnabled, RESTORE_WINDOWS) { e, d -> logEvent(e, d) }
        else null

        lastLight = Float.NaN; lightEventCount = 0
        lastProxCm = Float.NaN; lastProxNear = false
        firstSampleNs = -1L; lastSampleNs = -1L
        windowsDone = 0; liveCorrect = 0; liveEvaluated = 0; accuracyChanges = 0
        tally = PredictionTally()
        lastFeatures = null; lastPred = null
        startWallMs = System.currentTimeMillis()
        startElapsedNs = SystemClock.elapsedRealtimeNanos()

        val bm = getSystemService(BATTERY_SERVICE) as BatteryManager
        chargeStartUAh = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER)
        batteryStartPct = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)

        val t = HandlerThread("sensor-thread").apply { start() }
        sensorThread = t
        val h = Handler(t.looper)
        sensorHandler = h

        // samplingPeriodUs is a hint: 1e6 / Hz. maxReportLatencyUs = 0 -> no batching,
        // events are delivered as they happen (needed for a live display).
        val periodUs = 1_000_000 / targetHz
        sensorManager.registerListener(this, accel, periodUs, 0, h)
        // Light & proximity are on-change sensors; the rate argument barely matters.
        light?.let { sensorManager.registerListener(this, it, SensorManager.SENSOR_DELAY_NORMAL, 0, h) }
        prox?.let { sensorManager.registerListener(this, it, SensorManager.SENSOR_DELAY_NORMAL, 0, h) }

        running = true
        h.post { logEvent("start", "mode=${mode.name};label=${trueLabel.label};hz=$targetHz;periodUs=$periodUs") }
        updateNotification("Recording ${trueLabel.label} @ $targetHz Hz")

        if (durationS > 0) {
            mainHandler.postDelayed({ stopSession("duration_reached") }, durationS * 1000L)
        }
    }

    private fun stopSession(reason: String) {
        // Cancel any pending countdown step, delayed start or automatic stop.
        mainHandler.removeCallbacksAndMessages(null)
        if (countingDown || (!running && logger == null)) {   // nothing recorded yet
            countingDown = false
            stopEverything()
            status.postValue(SessionStatus(message = "Cancelled before recording started."))
            return
        }
        if (!running) { stopEverything(); return }
        running = false
        sensorManager.unregisterListener(this)

        val h = sensorHandler
        // Finish on the sensor thread so we don't race with a callback still in the queue.
        h?.post {
            silent?.onSessionEnd()        // never leave the phone silenced by us
            logEvent("stop", reason)
            // A timed stop happens with the phone still in place, so nothing is trimmed.
            val trim = if (reason == "stopped_by_user") STOP_TRIM_WINDOWS else 0
            val result = tally.summarise(trim, trueLabel)
            writeMeta(reason, result)
            logger?.flush()
            logger?.close()
            val how = when (reason) {
                "duration_reached" -> "Auto-stopped after $durationS s"
                "stopped_by_user" -> "Stopped"
                else -> "Ended ($reason)"
            }
            val summary = "$how · saved $sessionId ($windowsDone windows)"
            status.postValue(
                SessionStatus(
                    state = SessionStatus.State.IDLE,
                    sessionId = sessionId,
                    mode = mode,
                    trueLabel = trueLabel,
                    targetHz = targetHz,
                    plannedS = durationS,
                    windows = windowsDone,
                    lastFeatures = lastFeatures,
                    lastPrediction = lastPred,
                    liveCorrect = liveCorrect,
                    liveEvaluated = liveEvaluated,
                    summary = result,
                    message = summary
                )
            )
            mainHandler.post {
                cue()
                stopEverything()
            }
        } ?: stopEverything()
    }

    private fun stopEverything() {
        sensorThread?.quitSafely()
        sensorThread = null
        sensorHandler = null
        wakeLock?.let { if (it.isHeld) it.release() }
        wakeLock = null
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        if (running) {
            running = false
            sensorManager.unregisterListener(this)
            runCatching { silent?.onSessionEnd() }   // don't leave the phone silenced
            logger?.flush(); logger?.close()
        }
        super.onDestroy()
    }

    // ------------------------------------------------------------------------------------
    // Sensor callbacks (run on sensor-thread)
    // ------------------------------------------------------------------------------------

    override fun onSensorChanged(e: SensorEvent) {
        if (!running) return
        when (e.sensor.type) {
            Sensor.TYPE_LIGHT -> {
                lastLight = e.values[0]
                lightEventCount++
            }
            Sensor.TYPE_PROXIMITY -> {
                lastProxCm = e.values[0]
                // Most phones report only two values: 0 (near) and maximumRange (far).
                lastProxNear = e.values[0] < e.sensor.maximumRange
            }
            Sensor.TYPE_ACCELEROMETER -> onAccel(e)
        }
    }

    private fun onAccel(e: SensorEvent) {
        val dec = decimator ?: return
        if (!dec.accept(e.timestamp)) return          // enforce the target rate

        val s = Sample(
            tNs = e.timestamp, ax = e.values[0], ay = e.values[1], az = e.values[2],
            lightLx = lastLight, lightEvents = lightEventCount,
            proxCm = lastProxCm, proxNear = lastProxNear
        )
        if (firstSampleNs < 0) firstSampleNs = s.tNs
        lastSampleNs = s.tNs
        logger?.writeSample(s)

        val w = windowBuffer?.add(s)
        if (w != null) onWindow(w)

        // Refresh the raw-value display about 4 times a second.
        if (s.tNs - lastStatusPostNs > 250_000_000L) {
            lastStatusPostNs = s.tNs
            postStatus(s)
        }
    }

    private fun onWindow(w: Window) {
        val expected = (targetHz * WINDOW_SECONDS).toInt()
        val f = FeatureExtractor.extract(w, expected, WINDOW_SECONDS)
        val pred = recogniser.classify(f)
        logger?.writeWindow(w, f, trueLabel, pred)
        tally.add(pred)
        windowsDone++
        if (trueLabel != PhoneContext.UNKNOWN && f.valid) {
            liveEvaluated++
            if (pred == trueLabel) liveCorrect++
        }
        silent?.onPrediction(pred, w.index)
        lastFeatures = f
        lastPred = pred
        if (windowsDone % 15 == 0) logger?.flush()   // limit data loss if the app is killed
    }

    private var lastFeatures: WindowFeatures? = null
    private var lastPred: PhoneContext? = null

    override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) {
        if (!running) return
        accuracyChanges++
        logEvent("accuracy", "sensor=${sensor.stringType};accuracy=$accuracy")
    }

    // ------------------------------------------------------------------------------------
    // Helpers
    // ------------------------------------------------------------------------------------

    private fun logEvent(event: String, detail: String) {
        logger?.writeEvent(SystemClock.elapsedRealtimeNanos(), event, detail)
    }

    private fun postStatus(s: Sample) {
        val dec = decimator ?: return
        val spanS = (lastSampleNs - firstSampleNs) / 1e9
        val achieved = if (spanS > 0) (dec.kept - 1) / spanS else 0.0
        val delivered = if (spanS > 0) dec.delivered / spanS else 0.0
        status.postValue(
            SessionStatus(
                state = SessionStatus.State.RECORDING, sessionId = sessionId, mode = mode,
                trueLabel = trueLabel, targetHz = targetHz,
                elapsedS = (SystemClock.elapsedRealtimeNanos() - startElapsedNs) / 1e9,
                plannedS = durationS, windows = windowsDone,
                achievedHz = achieved, deliveredHz = delivered,
                lastFeatures = lastFeatures, lastPrediction = lastPred,
                liveCorrect = liveCorrect, liveEvaluated = liveEvaluated,
                lastAx = s.ax, lastAy = s.ay, lastAz = s.az,
                lastLight = lastLight, lastProx = lastProxCm
            )
        )
    }

    private fun writeMeta(stopReason: String, result: PredictionSummary) {
        val dec = decimator
        val bm = getSystemService(BATTERY_SERVICE) as BatteryManager
        val spanS = if (lastSampleNs > firstSampleNs) (lastSampleNs - firstSampleNs) / 1e9 else 0.0
        val meta = JSONObject()
            .put("session_id", sessionId)
            .put("synthetic", false)
            .put("mode", mode.name.lowercase())
            .put("true_label", trueLabel.label)
            .put("target_hz", targetHz)
            .put("window_s", WINDOW_SECONDS)
            .put("planned_duration_s", durationS)
            .put("countdown_s", countdownS)
            .put("run", runNumber)
            .put("notes", notes)
            .put("start_wall_ms", startWallMs)
            .put("start_iso", SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssZ", Locale.US).format(Date(startWallMs)))
            .put("stop_reason", stopReason)
            .put("sample_span_s", spanS)
            .put("events_delivered", dec?.delivered ?: 0)
            .put("samples_kept", dec?.kept ?: 0)
            .put("achieved_hz", if (spanS > 0 && dec != null) (dec.kept - 1) / spanS else 0.0)
            .put("delivered_hz", if (spanS > 0 && dec != null) dec.delivered / spanS else 0.0)
            .put("windows", windowsDone)
            .put("live_correct", liveCorrect)
            .put("live_evaluated", liveEvaluated)
            .put("light_events", lightEventCount)
            .put("accuracy_changes", accuracyChanges)
            .put("silent_twist_enabled", silentEnabled && mode == Mode.RECOGNISE)
            .put("silent_required_windows", silentWindows)
            .put("silent_restore_enabled", restoreEnabled)
            .put("silent_restore_windows", RESTORE_WINDOWS)
            .put("evaluation_label_set", trueLabel != PhoneContext.UNKNOWN)
            // Whole-session result; live_correct/live_evaluated above stay untrimmed.
            .put("prediction_summary", JSONObject()
                .put("verdict", result.verdict?.label ?: "none")
                .put("counts", JSONObject().apply { result.counts.forEach { (c, n) -> put(c.label, n) } })
                .put("unknown", result.unknown)
                .put("windows_used", result.windowsUsed)
                .put("trimmed_tail_windows", result.trimmed)
                .put("correct", result.correct)
                .put("evaluated", result.evaluated))
            .put("thresholds", ThresholdStore.toJson(recogniser.thresholds))
            .put("battery", JSONObject()
                .put("charge_counter_start_uAh", chargeStartUAh)
                .put("charge_counter_end_uAh", bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER))
                .put("level_start_pct", batteryStartPct)
                .put("level_end_pct", bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY))
                .put("charging", bm.isCharging))
            .put("device", DeviceInfo.deviceJson())
            .put("sensors", DeviceInfo.allSensorsJson(sensorManager))
        logger?.writeMeta(meta)
    }

    /** Short beep + vibration so the experimenter knows when recording starts/ends
     *  without looking at the screen (the phone may already be in a pocket). */
    private fun cue() {
        runCatching {
            val tg = ToneGenerator(AudioManager.STREAM_NOTIFICATION, 80)
            tg.startTone(ToneGenerator.TONE_PROP_BEEP, 200)
            mainHandler.postDelayed({ tg.release() }, 400)
        }
        runCatching {
            val v = getSystemService(Vibrator::class.java)
            v?.vibrate(VibrationEffect.createOneShot(200, VibrationEffect.DEFAULT_AMPLITUDE))
        }
    }

    private fun createChannel() {
        val ch = NotificationChannel(NOTIF_CHANNEL, getString(R.string.notif_channel), NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(ch)
    }

    private fun buildNotification(text: String): Notification {
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stop = PendingIntent.getService(
            this, 1, Intent(this, SensorRecordingService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, NOTIF_CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle("ContextSense")
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(open)
            .addAction(0, "Stop", stop)
            .build()
    }

    private fun updateNotification(text: String) {
        getSystemService(NotificationManager::class.java).notify(NOTIF_ID, buildNotification(text))
    }
}
