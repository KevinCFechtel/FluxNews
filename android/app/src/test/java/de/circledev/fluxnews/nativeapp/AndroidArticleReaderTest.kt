package de.circledev.fluxnews.nativeapp

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import uniffi.flux_uniffi.ArticleSummary
import uniffi.flux_uniffi.ReaderBlock
import uniffi.flux_uniffi.ReaderDefinitionListDefinition
import uniffi.flux_uniffi.ReaderDefinitionListItem
import uniffi.flux_uniffi.ReaderDocument
import uniffi.flux_uniffi.ReaderInline
import uniffi.flux_uniffi.ReaderListItem

class AndroidArticleReaderTest {
    @Test
    fun normalOpenPolicyKeepsReaderIndependentFromFeedMinifluxPreference() {
        assertEquals(
            AndroidNormalOpenDestination.Reader,
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.Reader,
                true,
                "https://example.test/original",
                "https://example.test/miniflux",
            ),
        )
        assertEquals(
            AndroidNormalOpenDestination.Web("https://example.test/miniflux"),
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.OriginalLink,
                true,
                "https://example.test/original",
                "https://example.test/miniflux",
            ),
        )
        assertEquals(
            AndroidNormalOpenDestination.Web("https://example.test/original"),
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.OriginalLink,
                false,
                "https://example.test/original",
                "https://example.test/miniflux",
            ),
        )
    }

    @Test
    fun splitOpenPolicyRoutesOnlyPreviewTextToReader() {
        assertEquals(
            AndroidNormalOpenDestination.Reader,
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.PreviewReader,
                openInMiniflux = false,
                originalUrl = "https://example.test/original",
                minifluxUrl = "https://example.test/miniflux",
                tapTarget = AndroidArticleOpenTapTarget.PreviewText,
            ),
        )
        assertEquals(
            AndroidNormalOpenDestination.Reader,
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.PreviewReader,
                openInMiniflux = true,
                originalUrl = "https://example.test/original",
                minifluxUrl = "https://example.test/miniflux",
                tapTarget = AndroidArticleOpenTapTarget.PreviewText,
            ),
        )
    }

    @Test
    fun splitOpenPolicyRoutesEveryOtherTargetLikeOriginalLink() {
        assertEquals(
            AndroidNormalOpenDestination.Web("https://example.test/original"),
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.PreviewReader,
                openInMiniflux = false,
                originalUrl = "https://example.test/original",
                minifluxUrl = "https://example.test/miniflux",
                tapTarget = AndroidArticleOpenTapTarget.Other,
            ),
        )
        assertEquals(
            AndroidNormalOpenDestination.Web("https://example.test/miniflux"),
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.PreviewReader,
                openInMiniflux = true,
                originalUrl = "https://example.test/original",
                minifluxUrl = "https://example.test/miniflux",
                tapTarget = AndroidArticleOpenTapTarget.Other,
            ),
        )
        // Default tap target stays the non-preview behavior for tap sources
        // without row geometry (for example widget taps).
        assertEquals(
            AndroidNormalOpenDestination.Web("https://example.test/original"),
            AndroidArticleOpenPolicy.destination(
                AndroidArticleOpenPreference.PreviewReader,
                openInMiniflux = false,
                originalUrl = "https://example.test/original",
                minifluxUrl = "https://example.test/miniflux",
            ),
        )
    }

    @Test
    fun opensReaderDirectlyOnlyForReaderPreferenceOrSplitPreviewTap() {
        assertEquals(
            true,
            AndroidArticleOpenPolicy.opensReaderDirectly(
                AndroidArticleOpenPreference.Reader,
                AndroidArticleOpenTapTarget.Other,
            ),
        )
        assertEquals(
            true,
            AndroidArticleOpenPolicy.opensReaderDirectly(
                AndroidArticleOpenPreference.PreviewReader,
                AndroidArticleOpenTapTarget.PreviewText,
            ),
        )
        assertEquals(
            false,
            AndroidArticleOpenPolicy.opensReaderDirectly(
                AndroidArticleOpenPreference.PreviewReader,
                AndroidArticleOpenTapTarget.Other,
            ),
        )
        assertEquals(
            false,
            AndroidArticleOpenPolicy.opensReaderDirectly(
                AndroidArticleOpenPreference.OriginalLink,
                AndroidArticleOpenTapTarget.PreviewText,
            ),
        )
    }

    @Test
    fun tapPolicyContainsPointMatchesRectContainsSemantics() {
        // Left/top inclusive, right/bottom exclusive.
        assertEquals(true, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 210f, 160f, 10f, 100f))
        assertEquals(true, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 210f, 160f, 50f, 120f))
        assertEquals(false, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 210f, 160f, 210f, 120f))
        assertEquals(false, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 210f, 160f, 50f, 160f))
        assertEquals(false, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 210f, 160f, 9f, 120f))
        assertEquals(false, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 210f, 160f, 50f, 99f))
        // Zero-size rects (empty preview) never contain a tap position.
        assertEquals(false, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 10f, 100f, 10f, 100f))
        // A point between two preview rects belongs to neither.
        assertEquals(false, AndroidArticleOpenTapPolicy.containsPoint(10f, 100f, 210f, 160f, 50f, 165f))
        assertEquals(false, AndroidArticleOpenTapPolicy.containsPoint(10f, 170f, 310f, 200f, 50f, 165f))
    }

    @Test
    fun staleReaderCompletionCannotReplaceNewerArticle() = runBlocking {
        val firstRelease = CompletableDeferred<Unit>()
        val first = ReaderDocument(emptyList(), false, false)
        val second = ReaderDocument(emptyList(), true, false)
        val store = AndroidReaderStore(
            timelineLoader = { _, articleId ->
                if (articleId == 1L) {
                    firstRelease.await()
                    first
                } else {
                    second
                }
            },
            searchLoader = { _, _ -> second },
            activeSessionGeneration = { 7L },
            testOnly = Unit,
        )

        val firstJob = store.open(article(1), AndroidReaderSource.Timeline)!!
        val secondJob = store.open(article(2), AndroidReaderSource.Timeline)!!

        secondJob.join()
        firstRelease.complete(Unit)
        firstJob.join()

        assertEquals(2L, store.state.value.article?.id)
        assertEquals(second, store.state.value.document)
        assertNull(store.state.value.errorMessage)
    }

    @Test
    fun readerPlainTextIncludesNestedTaskAndDefinitionContent() {
        val taskText = ReaderBlock.Paragraph(
            inlines = listOf(
                ReaderInline.Text(text = "Task "),
                ReaderInline.Strikethrough(
                    inlines = listOf(
                        ReaderInline.Bold(
                            inlines = listOf(
                                ReaderInline.Link(
                                    url = "https://example.test",
                                    inlines = listOf(ReaderInline.Text(text = "label")),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        )
        val blocks = listOf(
            ReaderBlock.ListBlock(
                ordered = false,
                items = listOf(
                    ReaderListItem(
                        blocks = listOf(taskText),
                        taskListChecked = true,
                    ),
                    ReaderListItem(
                        blocks = listOf(
                            ReaderBlock.Paragraph(
                                inlines = listOf(ReaderInline.Text(text = "next")),
                            ),
                        ),
                        taskListChecked = false,
                    ),
                ),
            ),
            ReaderBlock.DefinitionList(
                items = listOf(
                    ReaderDefinitionListItem(
                        term = listOf(
                            ReaderBlock.Paragraph(
                                inlines = listOf(ReaderInline.Text(text = "Term")),
                            ),
                        ),
                        definitions = listOf(
                            ReaderDefinitionListDefinition(
                                blocks = listOf(
                                    ReaderBlock.Paragraph(
                                        inlines = listOf(ReaderInline.Text(text = "First")),
                                    ),
                                ),
                            ),
                            ReaderDefinitionListDefinition(
                                blocks = listOf(
                                    ReaderBlock.Paragraph(
                                        inlines = listOf(ReaderInline.Text(text = "Second")),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        )

        assertEquals("Task label next Term First Second", readerBlocksPlainText(blocks))
    }

    private fun article(id: Long) = ArticleSummary(
        id = id,
        feedId = 10L,
        categoryId = 20L,
        feedTitle = "Feed",
        title = "Article",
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
