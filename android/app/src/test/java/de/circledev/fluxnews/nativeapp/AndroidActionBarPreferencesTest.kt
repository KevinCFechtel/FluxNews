package de.circledev.fluxnews.nativeapp

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AndroidActionBarPreferencesTest {
    @Test
    fun longPressWorkflowCoversBothMarkAllReadActions() {
        assertEquals(
            AndroidMarkReadWorkflow.ReadAndNext,
            AndroidArticleListActionPolicy.longPressWorkflow(AndroidActionBarAction.MarkAllRead, hasNextScope = true),
        )
        assertEquals(
            AndroidMarkReadWorkflow.Read,
            AndroidArticleListActionPolicy.longPressWorkflow(AndroidActionBarAction.MarkAllRead, hasNextScope = false),
        )
        assertEquals(
            AndroidMarkReadWorkflow.ReadAndNext,
            AndroidArticleListActionPolicy.longPressWorkflow(AndroidActionBarAction.MarkAllReadAndNext, hasNextScope = true),
        )
        assertNull(
            AndroidArticleListActionPolicy.longPressWorkflow(AndroidActionBarAction.MarkAllReadAndNext, hasNextScope = false),
        )
        assertNull(
            AndroidArticleListActionPolicy.longPressWorkflow(AndroidActionBarAction.Search, hasNextScope = true),
        )
    }

    @Test
    fun starredScopeHidesReadFilterButKeepsSortControls() {
        assertFalse(
            AndroidArticleListActionPolicy.isAvailable(
                action = AndroidActionBarAction.ToggleReadFilter,
                scope = AndroidNewsScope.Starred,
                hasNextScope = false,
            ),
        )
        assertTrue(
            AndroidArticleListActionPolicy.isAvailable(
                action = AndroidActionBarAction.ToggleSortOrder,
                scope = AndroidNewsScope.Starred,
                hasNextScope = false,
            ),
        )
        assertTrue(
            AndroidArticleListActionPolicy.isAvailable(
                action = AndroidActionBarAction.FilterAndSort,
                scope = AndroidNewsScope.Starred,
                hasNextScope = false,
            ),
        )
    }
}
