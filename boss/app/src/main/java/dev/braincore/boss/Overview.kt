package dev.braincore.boss

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant

internal fun millis(iso: String): Long = runCatching { Instant.parse(iso).toEpochMilli() }.getOrDefault(0)
internal fun JSONArray.objects(): List<JSONObject> = (0 until length()).mapNotNull { optJSONObject(it) }

internal data class UsageWindow(val name: String, val used: Double?, val minutes: Int?, val resetsAt: String)
internal data class ProviderUsage(
    val key: String, val name: String, val observedAt: String = "", val source: String = "",
    val auth: String = "unknown", val error: String = "", val windows: List<UsageWindow> = emptyList(),
    val credits: String = "",
    val quotaReached: Boolean = false,
) {
    fun fresh(now: Long) = error.isBlank() && auth == "authenticated" && millis(observedAt) > 0 &&
        now - millis(observedAt) in 0..1_800_000 && windows.isNotEmpty() &&
        windows.all { it.used != null && (it.resetsAt.isBlank() || millis(it.resetsAt) > now) }
}

internal val usageProviders = listOf("antigravity" to "Antigravity", "claude-code" to "Claude Code", "codex" to "Codex")

internal fun readUsage(text: String): List<ProviderUsage> {
    if (text.isBlank()) return usageProviders.map { ProviderUsage(it.first, it.second) }
    val root = JSONObject(text)
    require(root.optInt("schema_version") == 1) { "Unsupported usage data version" }
    val byKey = root.optJSONArray("providers")?.objects().orEmpty().associateBy { it.optString("key") }
    return usageProviders.map { (key, name) ->
        val o = byKey[key] ?: return@map ProviderUsage(key, name)
        ProviderUsage(key, name, o.optString("observed_at"), o.optString("source"), o.optString("auth_state", "unknown"),
            o.optString("error"), o.optJSONArray("windows")?.objects().orEmpty().map { w ->
                val used = if (w.isNull("used_percent")) null else w.optDouble("used_percent").takeIf { it.isFinite() && it in 0.0..100.0 }
                UsageWindow(w.optString("name"), used, w.optInt("window_minutes").takeIf { it > 0 }, w.optString("resets_at"))
            }, if (o.isNull("credits")) "" else o.optString("credits"), o.optBoolean("quota_reached"))
    }
}
