package lk.ac.mrt.cs4473.contextsense

/**
 * Groups the sample stream into consecutive, non-overlapping windows of fixed length
 * (2 s in this project), using the sensor timestamps rather than wall-clock time.
 *
 * A window [start, start + windowNs) is emitted when the first sample at or after its end
 * arrives. That sample then becomes the first sample of the next window.
 */
class WindowBuffer(private val windowNs: Long) {

    private val buf = ArrayList<Sample>()
    private var windowStartNs = -1L
    private var nextIndex = 0

    /** Adds a sample; returns the window that has just been completed, or null. */
    fun add(s: Sample): Window? {
        if (windowStartNs < 0) windowStartNs = s.tNs
        var completed: Window? = null
        if (s.tNs - windowStartNs >= windowNs) {
            completed = Window(nextIndex++, windowStartNs, windowStartNs + windowNs, ArrayList(buf))
            buf.clear()
            windowStartNs += windowNs
            // If there was a gap longer than a window, realign to the current sample.
            if (s.tNs - windowStartNs >= windowNs) windowStartNs = s.tNs
        }
        buf.add(s)
        return completed
    }

    /** Samples in the (incomplete) current window - discarded at the end of a session. */
    fun pendingCount(): Int = buf.size
}
