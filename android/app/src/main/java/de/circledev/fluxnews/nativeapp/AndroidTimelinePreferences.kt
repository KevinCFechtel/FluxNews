package de.circledev.fluxnews.nativeapp

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged

internal data class AndroidTimelinePreferenceState(
    val readFilter: AndroidArticleReadFilter = AndroidArticleReadFilter.Unread,
    val sort: AndroidArticleSortOrder = AndroidArticleSortOrder.OldestFirst,
)

/**
 * Resolves the persisted Article List controls into a fresh session's selection.
 *
 * A retained in-session selection always wins. Otherwise the persisted controls replace the
 * default Unread/Oldest starting values only while the user has not already changed filter or
 * sort during this session, so an early user toggle is never clobbered by the async preference
 * load. Scope is deliberately not part of this resolution; it follows the startup-scope
 * preference and remains session-transient.
 */
internal object AndroidTimelineListControlPolicy {
    fun resolveInitialControls(
        selection: AndroidArticleTimelineSelection,
        persisted: AndroidTimelinePreferenceState,
        hasRetainedSessionSelection: Boolean,
    ): AndroidArticleTimelineSelection {
        if (hasRetainedSessionSelection) return selection
        if (
            selection.readFilter != AndroidArticleReadFilter.Unread ||
            selection.sort != AndroidArticleSortOrder.OldestFirst
        ) {
            return selection
        }
        return selection.copy(readFilter = persisted.readFilter, sort = persisted.sort)
    }
}

/**
 * Platform-local persisted Article List read filter and sort order. This duplicates no Core
 * domain state; it only remembers the native presentation controls across app restarts.
 */
internal class AndroidTimelinePreferences(
    private val store: AndroidPreferenceStore,
) {
    private val readFilterKey = AndroidPreferenceKey.string("timeline-read-filter")
    private val sortOrderKey = AndroidPreferenceKey.string("timeline-sort-order")

    val state: Flow<AndroidTimelinePreferenceState> = combine(
        store.observe(readFilterKey, AndroidArticleReadFilter.Unread.storedValue),
        store.observe(sortOrderKey, AndroidArticleSortOrder.OldestFirst.storedValue),
    ) { readFilter, sort ->
        AndroidTimelinePreferenceState(
            readFilter = AndroidArticleReadFilter.fromStoredValue(readFilter),
            sort = AndroidArticleSortOrder.fromStoredValue(sort),
        )
    }.distinctUntilChanged()

    suspend fun setReadFilter(value: AndroidArticleReadFilter) {
        store.write(readFilterKey, value.storedValue)
    }

    suspend fun setSortOrder(value: AndroidArticleSortOrder) {
        store.write(sortOrderKey, value.storedValue)
    }
}
