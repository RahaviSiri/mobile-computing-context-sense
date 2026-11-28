package lk.ac.mrt.cs4473.contextsense

/**
 * Enforces the target sampling rate in software.
 *
 * Why: the samplingPeriodUs passed to SensorManager.registerListener() is only a HINT.
 * Many phones deliver events faster than requested (for example 100 Hz when 25 Hz is
 * asked for). For a fair comparison between 5, 25 and 50 Hz we therefore keep only the
 * events that fall on a fixed time grid with spacing 1/targetHz.
 *
 * A tolerance of a quarter period is used so that normal timestamp jitter does not
 * make us skip a sample (which would halve the effective rate).
 */
class SampleDecimator(val targetHz: Int) {

    init {
        require(targetHz > 0) { "targetHz must be positive" }
    }

    val periodNs: Long = 1_000_000_000L / targetHz
    private val toleranceNs: Long = periodNs / 4
    private var nextDueNs: Long = Long.MIN_VALUE

    /** Number of events offered by the OS. */
    var delivered: Long = 0
        private set

    /** Number of events kept after decimation. */
    var kept: Long = 0
        private set

    /** Returns true if the event with timestamp [tNs] should be kept. */
    fun accept(tNs: Long): Boolean {
        delivered++
        if (nextDueNs == Long.MIN_VALUE) {          // first event starts the grid
            nextDueNs = tNs + periodNs
            kept++
            return true
        }
        if (tNs >= nextDueNs - toleranceNs) {
            nextDueNs += periodNs
            // After a long gap (e.g. the OS paused delivery) restart the grid instead of
            // accepting a burst of "late" samples.
            if (tNs - nextDueNs > periodNs) nextDueNs = tNs + periodNs
            kept++
            return true
        }
        return false
    }
}
