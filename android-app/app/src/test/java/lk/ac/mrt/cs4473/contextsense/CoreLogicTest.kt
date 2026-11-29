package lk.ac.mrt.cs4473.contextsense

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * JVM unit tests for the pure-Kotlin core (no phone needed):  ./gradlew test
 * The feature reference vector is identical to analysis/tests/test_ctxlib.py, which
 * checks that the phone and the Python analysis compute the same numbers.
 */
class CoreLogicTest {

    private fun sample(t: Long, x: Float, y: Float, z: Float, light: Float = 50f, ev: Long = 0, near: Boolean = false) =
        Sample(t, x, y, z, light, ev, if (near) 0f else 5f, near)

    @Test
    fun decimatorKeepsTargetRateFromFasterStream() {
        val d = SampleDecimator(50)
        var kept = 0
        for (i in 0 until 1000) if (d.accept(i * 10_000_000L)) kept++   // 100 Hz for 10 s
        assertTrue(kotlin.math.abs(kept - 500) <= 1)
        assertEquals(1000L, d.delivered)
    }

    @Test
    fun windowBufferEmitsTwoSecondWindows() {
        val wb = WindowBuffer(2_000_000_000L)
        val done = mutableListOf<Window>()
        for (i in 0..500) wb.add(sample(i * 20_000_000L, 0f, 0f, 9.81f))?.let { done.add(it) }
        assertEquals(5, done.size)
        assertEquals(100, done[0].samples.size)
        assertNull(wb.add(sample(10_020_000_000L, 0f, 0f, 9.81f)))
    }

    @Test
    fun featureVectorMatchesPythonReference() {
        val s = listOf(
            sample(0, 0f, 0f, 9f, ev = 0), sample(1, 0f, 0f, 11f, ev = 1),
            sample(2, 0f, 0f, 9f, ev = 2), sample(3, 0f, 0f, 11f, ev = 3)
        )
        val f = FeatureExtractor.extract(Window(0, 0, 2_000_000_000L, s), expectedSamples = 4, windowSeconds = 2.0)
        assertEquals(4, f.n)
        assertEquals(10.0, f.magMean, 1e-12)
        assertEquals(1.0, f.magStd, 1e-12)
        assertEquals(2.0, f.magRange, 1e-12)
        assertEquals(1.0, f.tiltZ, 1e-12)
        assertEquals(1.5, f.mcrHz, 1e-12)
        assertEquals(0.0, f.proxNearFrac, 1e-12)
        assertEquals(3L, f.lightEvents)
        assertTrue(f.valid)
    }

    @Test
    fun rulesFollowTheDecisionTree() {
        val r = ContextRecogniser(Thresholds(0.25, 20.0, 0.5, 2.5))
        fun f(std: Double, lux: Double, near: Double) =
            WindowFeatures(100, 9.8, std, 1.0, 0.0, 1.0, lux, lux, 1, near, 2.0, true)
        assertEquals(PhoneContext.DESK, r.classify(f(0.1, 300.0, 0.0)))
        assertEquals(PhoneContext.HAND, r.classify(f(1.5, 200.0, 0.0)))
        assertEquals(PhoneContext.POCKET, r.classify(f(3.0, 2.0, 1.0)))
        assertEquals(PhoneContext.BAG, r.classify(f(1.5, 3.0, 1.0)))
        assertEquals(PhoneContext.BAG, r.classify(f(1.5, Double.NaN, 0.0)))
    }

    @Test
    fun stillPhoneInADarkOrCoveredPlaceIsBagNotDesk() {
        val r = ContextRecogniser(Thresholds(0.25, 20.0, 0.5, 2.5, darkLux = 5.0))
        fun f(std: Double, lux: Double, near: Double) =
            WindowFeatures(100, 9.8, std, 1.0, 0.0, 1.0, lux, lux, 1, near, 2.0, true)
        assertEquals(PhoneContext.BAG, r.classify(f(0.05, 1.0, 1.0)))          // bag put down
        assertEquals(PhoneContext.BAG, r.classify(f(0.05, 2.0, 0.0)))          // dark, sensor not covered
        assertEquals(PhoneContext.BAG, r.classify(f(0.05, 100.0, 1.0)))        // covered
        assertEquals(PhoneContext.DESK, r.classify(f(0.05, 100.0, 0.0)))       // on a lit desk
        assertEquals(PhoneContext.DESK, r.classify(f(0.05, Double.NaN, 0.0)))  // no light sensor
    }

    @Test
    fun tallyIgnoresWindowsWhenPhoneTakenOutToStop() {
        val t = PredictionTally()
        repeat(10) { t.add(PhoneContext.POCKET) }
        t.add(PhoneContext.HAND); t.add(PhoneContext.DESK)    // taking it out to press Stop
        val r = t.summarise(trimTail = 2, trueLabel = PhoneContext.POCKET)
        assertEquals(PhoneContext.POCKET, r.verdict)
        assertEquals(10, r.windowsUsed)
        assertEquals(2, r.trimmed)
        assertEquals(10, r.correct)
        assertEquals(10, r.evaluated)
        assertEquals(0, r.counts[PhoneContext.DESK])
    }

    @Test
    fun tallyCountsUnknownSeparatelyAndKeepsOneWindow() {
        val t = PredictionTally()
        t.add(PhoneContext.UNKNOWN)
        assertNull(t.summarise(2).verdict)
        assertEquals(1, t.summarise(2).windowsUsed)            // never trims everything
        t.add(PhoneContext.BAG); t.add(PhoneContext.BAG); t.add(PhoneContext.DESK)
        val r = t.summarise(0)
        assertEquals(PhoneContext.BAG, r.verdict)
        assertEquals(1, r.unknown)
        assertEquals(0, r.evaluated)                           // no true label given
    }
}
