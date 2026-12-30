package de.circledev.fluxnews.nativeapp

import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import de.circle_dev.flux_news.FluxNewsWidgetProvider

internal object AndroidWidgetUpdates {
    fun refreshAll(context: Context, diagnostics: AndroidAppDiagnostics? = null) {
        val appContext = context.applicationContext
        val manager = AppWidgetManager.getInstance(appContext)
        val provider = ComponentName(appContext, FluxNewsWidgetProvider::class.java)
        manager.getAppWidgetIds(provider).forEach { widgetId ->
            try {
                FluxNewsWidgetProvider.updateWidget(appContext, manager, widgetId)
            } catch (error: Throwable) {
                diagnostics?.record(
                    AndroidAppLogLevel.Warning,
                    "widget",
                    "widget update failed id=" + widgetId +
                        " type=" + error.javaClass.simpleName +
                        " message=" + error.message.orEmpty(),
                )
            }
        }
    }
}
