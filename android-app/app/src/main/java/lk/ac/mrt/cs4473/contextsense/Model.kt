package lk.ac.mrt.cs4473.contextsense

/**
 * Plain data types shared by the service, the recogniser and the UI.
 * This file has NO Android imports so it can be unit-tested on the JVM.
 */

/** The four phone contexts studied in the project (+ UNKNOWN for unlabelled live use). */
enum class PhoneContext(val label: String) {
    DESK("desk"),
    HAND("hand"),
    POCKET("pocket"),
    BAG("bag"),
    UNKNOWN("unknown");

    companion object {
        /** The labels that can be selected as ground truth. */
        val LABELLED = listOf(DESK, HAND, POCKET, BAG)

        fun fromLabel(s: String): PhoneContext =
            entries.firstOrNull { it.label.equals(s.trim(), ignoreCase = true) } ?: UNKNOWN
    }
}

/** Record = collect labelled raw data. Recognise = run the rules live (and still log). */
enum class Mode { RECORD, RECOGNISE }

/**
 * One row of the resampled sensor stream. Light and proximity are "on-change" sensors,
 * so their latest value is held (sample-and-hold) and attached to every accelerometer sample.
 *
 * @param tNs          SensorEvent.timestamp of the accelerometer event (ns since boot)
 * @param lightEvents  cumulative count of light events received so far; the difference
 *                     between two samples tells whether the light value was fresh or stale
 */
data class Sample(
    val tNs: Long,
    val ax: Float,
    val ay: Float,
    val az: Float,
    val lightLx: Float,
    val lightEvents: Long,
    val proxCm: Float,
    val proxNear: Boolean
)

/** A completed, non-overlapping time window of samples. */
data class Window(
    val index: Int,
    val tStartNs: Long,
    val tEndNs: Long,
    val samples: List<Sample>
)

/** Features computed from one window; these are what the rules look at. */
data class WindowFeatures(
    val n: Int,
    val magMean: Double,      // mean |a| (m/s^2) - about 9.81 when still
    val magStd: Double,       // std of |a| (m/s^2) - movement intensity
    val magRange: Double,     // max |a| - min |a|
    val tiltY: Double,        // gravity direction: +1 = phone upright (top up)
    val tiltZ: Double,        // gravity direction: +1 = flat face-up, -1 = face-down
    val lightMean: Double,    // lux (NaN if the phone has no light sensor)
    val lightMax: Double,
    val lightEvents: Long,    // number of light events inside the window (0 = stale value)
    val proxNearFrac: Double, // fraction of samples where the proximity sensor said "near"
    val mcrHz: Double,        // mean-crossing rate of |a| (crossings per second) ~ step cadence
    val valid: Boolean        // false if the window has too few samples
)

/** Rule thresholds. Default values are only starting guesses; tune them from Record-mode data. */
data class Thresholds(
    val stillStd: Double = 0.25,      // magStd below this -> phone is still (DESK, or BAG if dark)
    val handLux: Double = 20.0,       // light at/above this (and not covered) -> HAND
    val proxNearFrac: Double = 0.5,   // proxNearFrac at/above this -> sensor is covered
    val pocketBagStd: Double = 2.5,   // when covered & moving: magStd at/above -> POCKET, else BAG
    val darkLux: Double = 5.0         // still & light below this (or covered) -> BAG, not DESK
)
