package lk.ac.mrt.cs4473.contextsense

/**
 * The hand-written, rule-based recogniser (a small decision tree with 5 thresholds).
 *
 *            covered = proxNearFrac >= proxNearFrac threshold
 *            dark    = covered OR lightMean < darkLux
 *
 *            magStd < stillStd ?
 *              yes -> dark ?
 *                       yes -> BAG            (still, but enclosed: e.g. a bag put down)
 *                       no  -> DESK           (still and exposed to light)
 *              no  -> !covered AND lightMean >= handLux ?
 *                        yes -> HAND          (moving, exposed to light, nothing in front)
 *                        no  -> magStd >= pocketBagStd ?
 *                                 yes -> POCKET  (tight against the thigh: strong motion)
 *                                 no  -> BAG     (damped by the bag: weaker motion)
 *
 * Known trade-off of the "still + dark = BAG" rule: a phone lying FACE-DOWN on a desk, or on
 * a desk in a dark room, also looks dark/covered and is reported as BAG. Without it, every
 * stationary bag was reported as DESK (and could trigger the auto-silent twist).
 *
 * No machine-learning library and no Activity Recognition API is used (assignment rule).
 * Mirrored in analysis/ctxlib.py -> classify().
 */
class ContextRecogniser(var thresholds: Thresholds = Thresholds()) {

    fun classify(f: WindowFeatures): PhoneContext {
        if (!f.valid) return PhoneContext.UNKNOWN
        val t = thresholds
        val covered = f.proxNearFrac >= t.proxNearFrac

        if (f.magStd < t.stillStd) {
            // NaN light (no light sensor) < x is false, so such a phone relies on proximity only.
            val dark = covered || f.lightMean < t.darkLux
            return if (dark) PhoneContext.BAG else PhoneContext.DESK
        }

        // If the phone has no light sensor lightMean is NaN; NaN >= x is false, so such a
        // phone can never output HAND - this is reported rather than hidden.
        if (!covered && f.lightMean >= t.handLux) return PhoneContext.HAND

        return if (f.magStd >= t.pocketBagStd) PhoneContext.POCKET else PhoneContext.BAG
    }
}
