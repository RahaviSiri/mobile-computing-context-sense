package lk.ac.mrt.cs4473.contextsense

import kotlin.math.abs
import kotlin.math.sqrt

/**
 * Turns one window of raw samples into a small set of features.
 *
 * The SAME computation is re-implemented in analysis/ctxlib.py (function
 * window_features) so that offline results match what the phone shows live.
 * If you change anything here, change it there too.
 */
object FeatureExtractor {

    /**
     * @param expectedSamples samples a full window should contain at the target rate
     *                        (rate * window length). Windows with fewer than half of this
     *                        are marked invalid (e.g. the OS paused delivery).
     * @param windowSeconds   window length, used to turn crossing counts into Hz.
     */
    fun extract(w: Window, expectedSamples: Int, windowSeconds: Double): WindowFeatures {
        val s = w.samples
        val n = s.size
        val valid = n >= maxOf(2, expectedSamples / 2)
        if (n == 0) {
            return WindowFeatures(0, Double.NaN, Double.NaN, Double.NaN, Double.NaN, Double.NaN,
                Double.NaN, Double.NaN, 0, Double.NaN, Double.NaN, false)
        }

        // 1) Acceleration magnitude |a| = sqrt(ax^2 + ay^2 + az^2). Using the magnitude makes
        //    the movement features independent of how the phone is oriented.
        val mag = DoubleArray(n)
        var sumX = 0.0; var sumY = 0.0; var sumZ = 0.0
        for (i in 0 until n) {
            val x = s[i].ax.toDouble(); val y = s[i].ay.toDouble(); val z = s[i].az.toDouble()
            mag[i] = sqrt(x * x + y * y + z * z)
            sumX += x; sumY += y; sumZ += z
        }
        val magMean = mag.sum() / n

        // 2) Population standard deviation (divide by n) = how much the phone is moving.
        var sq = 0.0
        for (m in mag) sq += (m - magMean) * (m - magMean)
        val magStd = sqrt(sq / n)
        val magRange = (mag.maxOrNull() ?: 0.0) - (mag.minOrNull() ?: 0.0)

        // 3) Orientation: the mean acceleration vector approximates gravity.
        //    Normalising it gives the direction cosines of gravity in phone axes.
        val gx = sumX / n; val gy = sumY / n; val gz = sumZ / n
        val gNorm = sqrt(gx * gx + gy * gy + gz * gz)
        val tiltY = if (gNorm > 0) gy / gNorm else 0.0
        val tiltZ = if (gNorm > 0) gz / gNorm else 0.0

        // 4) Light: mean / max lux, and how many fresh light events arrived in the window.
        var lightSum = 0.0
        var lightMax = Double.NEGATIVE_INFINITY
        for (x in s) {
            val l = x.lightLx.toDouble()
            lightSum += l
            if (l > lightMax) lightMax = l
        }
        val lightMean = lightSum / n          // NaN if any sample had no light value yet
        if (lightMax == Double.NEGATIVE_INFINITY) lightMax = Double.NaN
        val lightEvents = s.last().lightEvents - s.first().lightEvents

        // 5) Proximity: fraction of samples reporting "near" (covered).
        val proxNearFrac = s.count { it.proxNear }.toDouble() / n

        // 6) Mean-crossing rate: how often |a| crosses its own mean, per second.
        //    Walking produces a regular oscillation (about 2 steps/s). At 5 Hz the
        //    oscillation is badly under-sampled - this is one way the rate matters.
        var crossings = 0
        for (i in 1 until n) {
            val a = mag[i - 1] - magMean
            val b = mag[i] - magMean
            if ((a < 0 && b >= 0) || (a >= 0 && b < 0)) crossings++
        }
        val mcrHz = crossings / windowSeconds

        return WindowFeatures(
            n = n,
            magMean = magMean,
            magStd = magStd,
            magRange = magRange,
            tiltY = tiltY,
            tiltZ = tiltZ,
            lightMean = lightMean,
            lightMax = lightMax,
            lightEvents = lightEvents,
            proxNearFrac = proxNearFrac,
            mcrHz = mcrHz,
            valid = valid
        )
    }

    /** Helper used by tests: absolute difference check. */
    internal fun close(a: Double, b: Double, eps: Double = 1e-9) = abs(a - b) <= eps
}
