package lk.ac.mrt.cs4473.contextsense

/**
 * Remembers every window's prediction in a session so the result can be judged over the
 * whole session instead of only the last window.
 *
 * Why: in Recognise mode the phone sits in a pocket or bag, and to press Stop the user must
 * take it out and hold it still - which the rules (correctly) see as DESK or HAND. Without a
 * tally the screen would freeze on that last, unrepresentative window. When the user stops a
 * session by hand, the last [tailWindows] windows (~4 s) are therefore ignored in the summary.
 * The raw per-window predictions in windows.csv are never changed.
 */
class PredictionTally {
    private val preds = ArrayList<PhoneContext>()

    val size: Int get() = preds.size

    fun add(p: PhoneContext) { preds.add(p) }

    /**
     * @param trimTail  number of final windows to ignore (always keeps at least one window)
     * @param trueLabel the experimenter's label, or UNKNOWN when none was given
     */
    fun summarise(trimTail: Int, trueLabel: PhoneContext = PhoneContext.UNKNOWN): PredictionSummary {
        val trimmed = if (preds.size > trimTail) trimTail.coerceAtLeast(0) else (preds.size - 1).coerceAtLeast(0)
        val used = preds.subList(0, preds.size - trimmed)
        val counts = PhoneContext.LABELLED.associateWith { c -> used.count { it == c } }
        val unknown = used.count { it == PhoneContext.UNKNOWN }
        // Majority over valid windows; ties go to the context seen most recently.
        val best = counts.values.maxOrNull() ?: 0
        val verdict = if (best == 0) null
                      else used.last { it != PhoneContext.UNKNOWN && counts[it] == best }
        val evaluated = if (trueLabel == PhoneContext.UNKNOWN) 0 else used.size - unknown
        val correct = if (trueLabel == PhoneContext.UNKNOWN) 0 else counts[trueLabel] ?: 0
        return PredictionSummary(verdict, counts, unknown, used.size, trimmed, correct, evaluated)
    }
}

data class PredictionSummary(
    /** Most frequent valid prediction, or null if there were no valid windows. */
    val verdict: PhoneContext?,
    /** Windows per context (DESK, HAND, POCKET, BAG) after trimming. */
    val counts: Map<PhoneContext, Int>,
    /** Invalid windows (too few samples) after trimming. */
    val unknown: Int,
    /** Windows included in the summary. */
    val windowsUsed: Int,
    /** Final windows left out because the user took the phone out to stop. */
    val trimmed: Int,
    val correct: Int,
    val evaluated: Int
) {
    val verdictCount: Int get() = verdict?.let { counts[it] } ?: 0
}
