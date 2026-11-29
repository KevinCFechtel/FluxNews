package de.circledev.fluxnews.nativeapp

import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AndroidMediaPlaybackRateTest {
    @Test
    fun preservesSelectableRatesAndFractionalIncrements() {
        listOf(0.75f, 1f, 1.25f, 1.5f, 2f, 2.5f, 3f, 0.85f, 1.15f).forEach { rate ->
            assertEquals(rate, AndroidMediaPlaybackRatePolicy.normalized(rate)!!, 0.000001f)
        }
    }

    @Test
    fun retainsBoundsAndRejectsNonFiniteRates() {
        assertEquals(0.5f, AndroidMediaPlaybackRatePolicy.normalized(0.44f)!!, 0f)
        assertEquals(3f, AndroidMediaPlaybackRatePolicy.normalized(3.7f)!!, 0f)
        listOf(Float.NaN, Float.POSITIVE_INFINITY, Float.NEGATIVE_INFINITY).forEach {
            assertNull(AndroidMediaPlaybackRatePolicy.normalized(it))
        }
    }

    @Test
    fun localizedLabelsKeepBothFractionalDigitsAndSpaceBeforeMultiplier() {
        listOf(
            Triple(0.75f, "0,75\u00A0×", "0.75\u00A0×"),
            Triple(1.25f, "1,25\u00A0×", "1.25\u00A0×"),
            Triple(1f, "1\u00A0×", "1\u00A0×"),
            Triple(1.5f, "1,5\u00A0×", "1.5\u00A0×"),
        ).forEach { (rate, german, english) ->
            assertEquals(german, androidPlaybackRateLabel(rate, Locale.GERMANY))
            assertEquals(english, androidPlaybackRateLabel(rate, Locale.US))
        }
    }
}
