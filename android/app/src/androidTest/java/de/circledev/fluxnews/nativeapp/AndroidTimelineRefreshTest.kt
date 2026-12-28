package de.circledev.fluxnews.nativeapp

import android.os.SystemClock
import android.view.MotionEvent
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import uniffi.flux_uniffi.ArticlePage
import uniffi.flux_uniffi.ArticleSummary

/** Real touch input against the productive Timeline; no Compose test dependency or live account. */
@RunWith(AndroidJUnit4::class)
@OptIn(ExperimentalMaterial3Api::class)
class AndroidTimelineRefreshTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()

    @Test
    fun emptyShortAndLongListsRefreshWithoutScrolloverReads() {
        for (scrollover in listOf(false, true)) {
            for (count in listOf(0, 1, 2, 100)) {
                withTimeline(count, scrollover) { fixture ->
                    drag(0.25f, 0.85f)
                    awaitCondition { fixture.refreshes.get() == 1 }
                    drag(0.25f, 0.85f)
                    assertEquals("Repeated pulls must not start another refresh", 1, fixture.refreshes.get())
                    assertTrue("Pull and rebound must not mark articles read", fixture.reads.isEmpty())

                    // Adopt articles while the native refresh indicator is still running.
                    if (count == 0) {
                        fixture.articles.set(articles(2))
                        runBlocking { fixture.store.reset(fixture.selection) }
                    }
                    instrumentation.runOnMainSync { fixture.refreshing.value = false }
                    instrumentation.waitForIdleSync()
                }
            }
        }
    }

    @Test
    fun longListDoesNotRefreshAwayFromTheTop() {
        withTimeline(100, scrollover = false) { fixture ->
            drag(0.85f, 0.20f)
            drag(0.35f, 0.50f)
            assertEquals(0, fixture.refreshes.get())
            // Return to the top using only native list movement.
            repeat(3) { drag(0.20f, 0.85f) }
            awaitCondition { fixture.refreshes.get() == 1 }
        }
    }

    private class Fixture {
        val selection = AndroidArticleTimelineSelection(AndroidNewsScope.All)
        val articles = AtomicReference<List<ArticleSummary>>(emptyList())
        val refreshing = mutableStateOf(false)
        val refreshes = AtomicInteger()
        val reads = CopyOnWriteArrayList<Long>()
        val store = AndroidArticleTimelineStore(
            pageLoader = { _, _ ->
                val rows = articles.get()
                ArticlePage(articles = rows, total = rows.size.toULong(), nextCursor = null)
            },
            activeSessionGeneration = { 1L },
            scrolloverReadWriter = { _, ids -> reads.addAll(ids); Unit },
            testOnly = Unit,
        )
    }

    private fun withTimeline(count: Int, scrollover: Boolean, block: (Fixture) -> Unit) {
        val fixture = Fixture()
        fixture.articles.set(articles(count))
        val preferencesStore = AndroidPreferenceStore.create(
            instrumentation.targetContext,
            "refresh-test-${UUID.randomUUID()}.preferences_pb",
        )
        val preferences = AndroidArticlePreferences(preferencesStore)
        runBlocking {
            preferences.setPresentationMode(AndroidArticlePresentationMode.Compact)
            preferences.setMarkReadOnScrollover(scrollover)
            fixture.store.reset(fixture.selection)
        }
        try {
            ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                scenario.onActivity { activity ->
                    activity.setContent {
                        MaterialTheme {
                            CompositionLocalProvider(LocalAndroidArticlePreferences provides preferences) {
                                PullToRefreshBox(
                                    isRefreshing = fixture.refreshing.value,
                                    onRefresh = {
                                        if (!fixture.refreshing.value) {
                                            fixture.refreshes.incrementAndGet()
                                            fixture.refreshing.value = true
                                        }
                                    },
                                    modifier = Modifier.fillMaxSize(),
                                ) {
                                    AndroidArticleTimeline(
                                        store = fixture.store,
                                        selection = fixture.selection,
                                        sessionGeneration = 1L,
                                        accountKey = "refresh-fixture",
                                        onOpenArticle = { _, _ -> },
                                        onOpenReader = {},
                                        topContentPadding = 80.dp,
                                        bottomOverlayPadding = 100.dp,
                                    )
                                }
                            }
                        }
                    }
                }
                // Allow preference collection and the first lazy layout to commit.
                instrumentation.waitForIdleSync()
                instrumentation.waitForIdleSync()
                block(fixture)
            }
        } finally {
            preferencesStore.close()
        }
    }

    private fun drag(from: Float, to: Float) {
        val display = instrumentation.targetContext.resources.displayMetrics
        val x = display.widthPixels * 0.5f
        val start = SystemClock.uptimeMillis()
        fun send(action: Int, fraction: Float) {
            val event = MotionEvent.obtain(
                start, SystemClock.uptimeMillis(), action, x, display.heightPixels * fraction, 0,
            )
            instrumentation.sendPointerSync(event)
            event.recycle()
        }
        send(MotionEvent.ACTION_DOWN, from)
        for (step in 1..30) {
            SystemClock.sleep(16)
            send(MotionEvent.ACTION_MOVE, from + (to - from) * step / 30f)
        }
        // Avoid introducing a fling into the edge assertions.
        SystemClock.sleep(100)
        send(MotionEvent.ACTION_MOVE, to)
        send(MotionEvent.ACTION_UP, to)
        instrumentation.waitForIdleSync()
    }

    private fun awaitCondition(condition: () -> Boolean) {
        val deadline = SystemClock.uptimeMillis() + 5_000
        while (!condition() && SystemClock.uptimeMillis() < deadline) {
            SystemClock.sleep(16)
        }
        assertTrue("Native refresh did not start", condition())
        instrumentation.waitForIdleSync()
    }

    private fun articles(count: Int) = (1..count).map { id ->
        ArticleSummary(
            id = id.toLong(), feedId = 1, categoryId = 1, feedTitle = "Feed",
            title = "Article $id", url = "https://example.test/$id", commentsUrl = "",
            publishedAt = "2026-01-01T00:00:00Z", isRead = false, isStarred = false,
            readingTimeMinutes = 0u, preview = "Preview", imageUrl = null,
        )
    }
}
