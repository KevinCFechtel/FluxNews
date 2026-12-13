package de.circledev.fluxnews.nativeapp

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AndroidMiniPlayerVisibilityTest {
    @Test
    fun keepsPausedPlaybackVisibleButHidesWhenStoppedOrAtNaturalEnd() {
        val paused = AndroidMediaPlaybackState(
            enclosureId = 7L,
            status = AndroidMediaPlaybackPresentationStatus.Paused,
        )
        assertTrue(paused.showsMiniPlayer)
        assertFalse(AndroidMediaPlaybackState().showsMiniPlayer)
        assertFalse(paused.copy(status = AndroidMediaPlaybackPresentationStatus.Stopped).showsMiniPlayer)

        // An end is visible to Media3 before Core acknowledges completion;
        // even a failed Core write can leave the presentation paused.
        val ended = paused.copy(hasReachedEnd = true)
        assertFalse(ended.showsMiniPlayer)
        assertFalse(ended.copy(status = AndroidMediaPlaybackPresentationStatus.Completed).showsMiniPlayer)
    }
}
