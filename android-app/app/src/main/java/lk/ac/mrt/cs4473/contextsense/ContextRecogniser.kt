package lk.ac.mrt.cs4473.contextsense

/**
 * The hand-written, rule-based recogniser (a small decision tree with 4 thresholds).
 *
 *            magStd < stillStd ?
 *              yes -> DESK                    (phone not moving)
 *              no  -> covered = proxNearFrac >= proxNearFrac threshold
 *                     !covered AND lightMean >= handLux ?
 *                        yes -> HAND          (moving, exposed to light, nothing in front)
 *                        no  -> magStd >= pocketBagStd ?
 *                                 yes -> POCKET  (tight against the thigh: strong motion)
 *                                 no  -> BAG     (damped by the bag: weaker motion)
 *
 * No machine-learning library and no Activity Recognition API is used (assignment rule).
 * Mirrored in analysis/ctxlib.py -> classify().
 */
class ContextRecogniser(var thresholds: Thresholds = Thresholds()) {

    fun classify(f: WindowFeatures): PhoneContext {
        if (!f.valid) return PhoneContext.UNKNOWN
        val t = thresholds
        if (f.magStd < t.stillStd) return PhoneContext.DESK

        // If the phone has no light sensor lightMean is NaN; NaN >= x is false, so such a
        // phone can never output HAND - this is reported rather than hidden.
        val covered = f.proxNearFrac >= t.proxNearFrac
        if (!covered && f.lightMean >= t.handLux) return PhoneContext.HAND

        return if (f.magStd >= t.pocketBagStd) PhoneContext.POCKET else PhoneContext.BAG
    }
}
