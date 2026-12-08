package dev.braincore.boss

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = android.app.Application::class)
class RunsTest {
    private val now = java.time.Instant.parse("2026-11-22T12:00:00Z").toEpochMilli()

    private val index = """
        {"v": 1, "updated": "2026-11-22T11:00:00Z", "runs": [
          {"id": "deep-test-20261122-095202-cd3b", "kind": "deep-test", "status": "failed", "started": "2026-11-22T09:52:02Z",
           "ended": "2026-11-22T11:01:00Z", "summary": "4 scenarios: 3 pass, 1 fail", "engine": "antigravity",
           "target": {"sha": "12ab713aaaabbbbccccddddeeeeffff000011112", "env": "staging"}},
          {"id": "release-20261122-024000-aa01", "kind": "release", "status": "running", "started": "2026-11-22T02:40:00Z",
           "deadline": "2026-11-22T06:10:00Z"},
          {"kind": "broken entry without id"}
        ]}
    """.trimIndent()

    @Test fun readsTheIndexAndSkipsEntriesWithoutId() {
        val runs = readRunIndex(index, "alex/studio")
        assertEquals(listOf("deep-test-20261122-095202-cd3b", "release-20261122-024000-aa01"), runs.map { it.id })
        assertEquals("12ab713 · staging", runs[0].target())
        assertEquals("Took 1h 8m", runDuration(runs[0], now))
    }

    @Test fun aRunningRecordPastItsDeadlineIsLost() {
        val running = readRunIndex(index, "r/x")[1]
        assertEquals("lost", running.shownStatus(now))
        assertEquals("running", running.shownStatus(java.time.Instant.parse("2026-11-22T06:00:00Z").toEpochMilli()))
        assertTrue(runIsBad("lost"))
    }

    @Test fun mergesReposNewestFirstAndSurvivesTheCache() {
        val a = readRunIndex(index, "alex/studio")
        val b = listOf(RunEntry("alex/brain", "probe-20261122-110000-0001", "probe", "passed", "2026-11-22T11:00:00Z"))
        val merged = mergeRuns(mapOf("alex/studio" to a, "alex/brain" to b))
        assertEquals(listOf("probe", "deep-test", "release"), merged.map { it.kind })
        assertEquals(merged, runsFromJson(runsJson(merged)))
    }

    @Test fun titleTaskAndReport() {
        val run = readRun(org.json.JSONObject("""{"id": "dev-169-20261122-080233-18d7", "kind": "dev-169", "status": "done",
            "started": "2026-11-22T08:00:00Z", "title": "List the app in MCP directories", "task": "studio#169",
            "task_status": "input-needed", "report": "- drafted the listings"}"""), "alex/studio")
        assertEquals("dev", run.group())
        assertEquals(169, run.taskNumber())
        assertEquals("#169", runTaskRef(run))
        assertEquals("app#7", runTaskRef(run.copy(task = "app#7")))
        assertEquals("- drafted the listings", run.report)
        val cached = runsFromJson(runsJson(listOf(run))).single()
        assertEquals(listOf("List the app in MCP directories", "studio#169", "input-needed"), listOf(cached.title, cached.task, cached.taskStatus))
        assertEquals(42, RunEntry("r/x", "dev-42-x", "dev-42", "done", "").taskNumber())
        assertEquals(null, RunEntry("r/x", "pm-1", "pm", "done", "").taskNumber())
        assertEquals("Deep test", runGroupLabel(RunEntry("r/x", "x", "deep-test", "done", "").group()))
    }

    @Test fun summarizesAPeriod() {
        fun run(id: String, kind: String, status: String, started: String, ended: String = "", taskStatus: String = "") =
            RunEntry("r/x", id, kind, status, started, ended, taskStatus = taskStatus)
        val runs = listOf(
            run("a", "dev-7", "done", "2026-11-22T10:00:00Z", "2026-11-22T10:30:00Z", "done"),
            run("b", "dev-7", "done", "2026-11-22T08:00:00Z", "2026-11-22T08:20:00Z", "ready"),
            run("c", "dev-8", "error", "2026-11-22T07:00:00Z", "2026-11-22T07:10:00Z", "input-needed"),
            run("d", "pm", "running", "2026-11-22T11:00:00Z").copy(deadline = "2026-11-22T13:00:00Z"),
            run("e", "release", "passed", "2026-11-19T02:00:00Z", "2026-11-19T03:00:00Z"),
        )
        val day = runsSince(runs, 1, now)
        assertEquals(listOf("a", "b", "c", "d"), day.map { it.id })
        val s = summarizeRuns(day, now)
        assertEquals(4, s.total)
        assertEquals(listOf("dev" to 3, "pm" to 1), s.groups)
        assertEquals(30 + 20 + 10 + 60L, s.agentMinutes)
        assertEquals(Triple(2, 1, 1), Triple(s.tasks, s.tasksDone, s.waitOnYou))
        assertEquals(1 to 1, s.bad to s.running)
        assertEquals(5, runsSince(runs, 7, now).size)
        assertEquals("2h 0m", hoursMinutes(120))
    }

    @Test fun detailKeepsOnlyHttpsLinks() {
        val run = readRun(org.json.JSONObject("""{"id": "x", "status": "failed", "checks": [{"name": "voiceover", "result": "fail", "note": "drift 300 ms"}],
            "links": [{"label": "Log", "url": "https://github.com/x"}, {"label": "bad", "url": "javascript:alert(1)"}], "issues": ["studio#90"]}"""), "r/x")
        assertEquals(listOf("Log"), run.links.map { it.label })
        assertEquals("drift 300 ms", run.checks.single().note)
        assertEquals(listOf("studio#90"), run.issues)
    }
}
