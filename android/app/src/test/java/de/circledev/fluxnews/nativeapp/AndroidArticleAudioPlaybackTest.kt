package de.circledev.fluxnews.nativeapp

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.flux_uniffi.ArticlePage
import uniffi.flux_uniffi.ArticleSummary
import uniffi.flux_uniffi.Enclosure
import uniffi.flux_uniffi.MediaKind
import uniffi.flux_uniffi.SearchArticlesResult

class AndroidArticleAudioPlaybackTest {
    @Test
    fun timelineAndSearchAddBeforePlayingAndKeepTheArticleSnapshot() = runBlocking {
        for (search in listOf(false, true)) {
            val calls = mutableListOf<String>()
            val store = loadedStore(
                search,
                add = { generation, id, enabled ->
                    assertEquals(9L, generation)
                    assertEquals(1L, id)
                    assertTrue(enabled)
                    calls += "add"
                },
                play = { generation, id ->
                    assertEquals(9L, generation)
                    assertEquals(11L, id)
                    calls += "play"
                },
                reconcile = { calls += "transfers" },
            )

            withTimeout(2_000) { store.play(11L)!!.join() }

            assertEquals(listOf("add", "play", "transfers"), calls)
            assertTrue(store.mediaState()!!.isInListeningList)
            assertEquals(listOf(article), store.articles())
        }
    }

    @Test
    fun playbackDoesNotWaitForTransferReconciliation() = runBlocking {
        for (search in listOf(false, true)) {
            val playing = CompletableDeferred<Unit>()
            val releaseTransfers = CompletableDeferred<Unit>()
            val store = loadedStore(
                search,
                play = { _, _ -> playing.complete(Unit); Unit },
                reconcile = { releaseTransfers.await() },
            )
            val action = store.play(10L)!!
            try {
                withTimeout(2_000) { playing.await() }
                assertTrue(store.mediaState()!!.isInListeningList)
            } finally {
                releaseTransfers.complete(Unit)
            }
            withTimeout(2_000) { action.join() }
        }
    }

    @Test
    fun failedAddDoesNotStartPlaybackOrTransfers() = runBlocking {
        for (search in listOf(false, true)) {
            var played = false
            var reconciled = false
            val store = loadedStore(
                search,
                add = { _, _, _ -> error("add failed") },
                play = { _, _ -> played = true },
                reconcile = { reconciled = true },
            )
            withTimeout(2_000) { store.play(10L)!!.join() }
            assertFalse(played)
            assertFalse(reconciled)
            assertFalse(store.mediaState()!!.isInListeningList)
        }
    }

    @Test
    fun failedPlaybackKeepsMembershipAndSchedulesPolicyTransfers() = runBlocking {
        for (search in listOf(false, true)) {
            var reconciled = false
            val store = loadedStore(
                search,
                play = { _, _ -> error("offline without a local file") },
                reconcile = { reconciled = true },
            )
            withTimeout(2_000) { store.play(10L)!!.join() }
            assertTrue(store.mediaState()!!.isInListeningList)
            assertTrue(reconciled)
            assertEquals(listOf(article), store.articles())
        }
    }

    @Test
    fun accountChangeDuringAddSuppressesPlaybackAndStalePresentation() = runBlocking {
        for (search in listOf(false, true)) {
            var generation = 9L
            var played = false
            val store = loadedStore(
                search,
                generation = { generation },
                add = { _, _, _ -> generation = 10L },
                play = { _, _ -> played = true },
            )
            withTimeout(2_000) { store.play(10L)!!.join() }
            assertFalse(played)
            assertFalse(store.mediaState()!!.isInListeningList)
        }
    }

    @Test
    fun existingMembershipStillUsesRegularAddAndOnlyTheChosenAudioPlays() = runBlocking {
        for (search in listOf(false, true)) {
            var adds = 0
            val played = mutableListOf<Long>()
            val store = loadedStore(
                search,
                alreadyAdded = true,
                add = { _, _, enabled -> assertTrue(enabled); adds++ },
                play = { _, id -> played += id },
            )
            assertNull(store.play(999L))
            withTimeout(2_000) { store.play(11L)!!.join() }
            assertEquals(1, adds)
            assertEquals(listOf(11L), played)
            assertTrue(store.mediaState()!!.isInListeningList)
        }
    }

    private data class Harness(
        val play: (Long) -> Job?,
        val mediaState: () -> AndroidArticleMediaActionState?,
        val articles: () -> List<ArticleSummary>,
    )

    private suspend fun loadedStore(
        search: Boolean,
        alreadyAdded: Boolean = false,
        generation: () -> Long? = { 9L },
        add: suspend (Long, Long, Boolean) -> Unit = { _, _, _ -> },
        play: suspend (Long, Long) -> Unit = { _, _ -> },
        reconcile: suspend (Long) -> Unit = { _ -> },
    ): Harness {
        val media = AndroidArticleMediaActionState(
            hasAudio = true,
            isInListeningList = alreadyAdded,
            audioEnclosures = listOf(10L, 11L).map { id ->
                Enclosure(
                    id = id,
                    articleId = 1L,
                    url = "https://example.test/$id.mp3",
                    mimeType = "audio/mpeg",
                    sizeBytes = null,
                    remoteMediaProgressionSeconds = 0uL,
                    mediaKind = MediaKind.AUDIO,
                )
            },
        )
        return if (search) {
            val store = AndroidSearchStore(
                searchLoader = { _, _ -> SearchArticlesResult(1, listOf(article)) },
                mediaActionStatesLoader = { _, _ -> mapOf(1L to media) },
                listeningListWriter = add,
                playbackStarter = play,
                transferReconciler = reconcile,
                activeSessionGeneration = generation,
                testOnly = Unit,
            )
            store.activateSession(generation())
            store.setQuery("episode")
            store.submit()!!.join()
            withTimeout(2_000) { store.state.first { it.mediaActionStates.containsKey(1L) } }
            Harness(
                play = { store.requestPlayAudio(1L, it) },
                mediaState = { store.state.value.mediaActionStates[1L] },
                articles = { store.state.value.results },
            )
        } else {
            val store = AndroidArticleTimelineStore(
                pageLoader = { _, _ ->
                    ArticlePage(articles = listOf(article), total = 1uL, nextCursor = null)
                },
                mediaActionStatesLoader = { mapOf(1L to media) },
                listeningListWriter = add,
                playbackStarter = play,
                transferReconciler = reconcile,
                activeSessionGeneration = generation,
                testOnly = Unit,
            )
            store.reset(AndroidArticleTimelineSelection(AndroidNewsScope.All))
            withTimeout(2_000) { store.state.first { it.mediaActionStates.containsKey(1L) } }
            Harness(
                play = { store.requestPlayAudio(1L, it) },
                mediaState = { store.state.value.mediaActionStates[1L] },
                articles = { store.state.value.articles },
            )
        }
    }

    private val article = ArticleSummary(
        id = 1L,
        feedId = 10L,
        categoryId = 20L,
        feedTitle = "Feed",
        title = "Episode",
        url = "https://example.test/article",
        commentsUrl = "",
        publishedAt = "2026-10-03T00:00:00Z",
        isRead = false,
        isStarred = false,
        readingTimeMinutes = 3u,
        preview = "Preview",
        imageUrl = null,
    )
}
