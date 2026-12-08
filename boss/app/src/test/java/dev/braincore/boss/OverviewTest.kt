package dev.braincore.boss

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class OverviewTest {
    private val now = Instant.parse("2026-11-14T18:00:00Z").toEpochMilli()
    @Test fun registrationListsOnlyTaskRepos() {
        val yaml = """repos:
  home: {remote: 'https://github.com/r/home.git', tasks: true}
  site: {remote: 'git@github.com:r/site.git'}
  other: {remote: 'https://gitlab.com/r/other'}
"""
        assertEquals(mapOf("home" to "r/home"), taskReposOf(yaml))
    }

    @Test fun missingAndInvalidQuotasStayUnknownAndErrorsDoNotLookFresh() {
        val providers = readUsage("""{"schema_version":1,"providers":[{"key":"codex","auth_state":"authenticated","observed_at":"2026-11-14T17:50:00Z","windows":[{"name":"5h","used_percent":18,"resets_at":"2026-11-14T20:00:00Z"},{"name":"invalid","used_percent":101}]}]}""")
        assertEquals(3, providers.size)
        assertFalse(providers.first().fresh(now))
        val codex = providers.last()
        assertNull(codex.windows.last().used)
        assertFalse(codex.fresh(now))
        val complete = codex.copy(windows = codex.windows.take(1))
        assertTrue(complete.fresh(now))
        assertFalse(complete.copy(error = "Refresh failed").fresh(now))
        assertFalse(complete.fresh(now + 1_800_001))
        assertFalse(complete.fresh(now + 3 * 3_600_000))
        assertFalse(complete.fresh(now - 3_600_000))
    }

    @Test fun providerReportedLimitIsKeptSeparatelyFromWindowPercentages() {
        val codex = readUsage("""{"schema_version":1,"providers":[{"key":"codex","quota_reached":true}]}""").last()
        assertTrue(codex.quotaReached)
        assertTrue(codex.windows.isEmpty())
    }
}
