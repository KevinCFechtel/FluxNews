package de.circledev.fluxnews.nativeapp

import org.junit.Assert.assertEquals
import org.junit.Test

class AndroidTimelinePreferencesTest {
    @Test
    fun storedValuesRoundTrip() {
        AndroidArticleReadFilter.entries.forEach { filter ->
            assertEquals(filter, AndroidArticleReadFilter.fromStoredValue(filter.storedValue))
        }
        AndroidArticleSortOrder.entries.forEach { sort ->
            assertEquals(sort, AndroidArticleSortOrder.fromStoredValue(sort.storedValue))
        }
    }

    @Test
    fun unknownStoredValuesFallBackToDefaults() {
        assertEquals(AndroidArticleReadFilter.Unread, AndroidArticleReadFilter.fromStoredValue("bogus"))
        assertEquals(AndroidArticleSortOrder.OldestFirst, AndroidArticleSortOrder.fromStoredValue("bogus"))
    }

    @Test
    fun retainedSessionSelectionWinsOverPersistedControls() {
        val retained = AndroidArticleTimelineSelection(
            scope = AndroidNewsScope.All,
            readFilter = AndroidArticleReadFilter.All,
            sort = AndroidArticleSortOrder.NewestFirst,
        )
        val resolved = AndroidTimelineListControlPolicy.resolveInitialControls(
            selection = retained,
            persisted = AndroidTimelinePreferenceState(
                readFilter = AndroidArticleReadFilter.Unread,
                sort = AndroidArticleSortOrder.OldestFirst,
            ),
            hasRetainedSessionSelection = true,
        )
        assertEquals(retained, resolved)
    }

    @Test
    fun freshSessionAppliesPersistedControlsToDefaultSelection() {
        val resolved = AndroidTimelineListControlPolicy.resolveInitialControls(
            selection = AndroidArticleTimelineSelection(scope = AndroidNewsScope.All),
            persisted = AndroidTimelinePreferenceState(
                readFilter = AndroidArticleReadFilter.All,
                sort = AndroidArticleSortOrder.NewestFirst,
            ),
            hasRetainedSessionSelection = false,
        )
        assertEquals(AndroidNewsScope.All, resolved.scope)
        assertEquals(AndroidArticleReadFilter.All, resolved.readFilter)
        assertEquals(AndroidArticleSortOrder.NewestFirst, resolved.sort)
    }

    @Test
    fun freshSessionKeepsEarlyUserToggleInsteadOfPersistedControls() {
        val toggled = AndroidArticleTimelineSelection(
            scope = AndroidNewsScope.All,
            readFilter = AndroidArticleReadFilter.Unread,
            sort = AndroidArticleSortOrder.NewestFirst,
        )
        val resolved = AndroidTimelineListControlPolicy.resolveInitialControls(
            selection = toggled,
            persisted = AndroidTimelinePreferenceState(
                readFilter = AndroidArticleReadFilter.All,
                sort = AndroidArticleSortOrder.OldestFirst,
            ),
            hasRetainedSessionSelection = false,
        )
        assertEquals(toggled, resolved)
    }

    @Test
    fun freshSessionKeepsScopeRegardlessOfPersistedControls() {
        val selection = AndroidArticleTimelineSelection(scope = AndroidNewsScope.Starred)
        val resolved = AndroidTimelineListControlPolicy.resolveInitialControls(
            selection = selection,
            persisted = AndroidTimelinePreferenceState(
                readFilter = AndroidArticleReadFilter.All,
                sort = AndroidArticleSortOrder.NewestFirst,
            ),
            hasRetainedSessionSelection = false,
        )
        assertEquals(AndroidNewsScope.Starred, resolved.scope)
    }
}
