package dev.braincore.boss

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

// The Activity tab: agent runs (develop, PM, release, deep test, ...) as an agent run recorder publishes
// them: one JSON per run plus a newest-first runs/index.json on the `runs` branch of the repo each run belongs to.
// Format: Brain Core's boss/README.md, "Run records".

internal const val RUNS_BRANCH = "runs"

internal data class RunCheck(val name: String, val result: String, val note: String = "")
internal data class RunLink(val label: String, val url: String)

internal data class RunEntry(
    val repo: String, val id: String, val kind: String, val status: String, val started: String,
    val ended: String = "", val deadline: String = "", val summary: String = "",
    val ref: String = "", val sha: String = "", val env: String = "", val engine: String = "",
    val checks: List<RunCheck> = emptyList(), val links: List<RunLink> = emptyList(), val issues: List<String> = emptyList(),
    /** What the run was about (a task run: its task's title), its task (`81`, `app#81`), the task's status after it. */
    val title: String = "", val task: String = "", val taskStatus: String = "",
    /** What the agent did, in markdown; only in the full record. */
    val report: String = "",
) {
    /** The job kind without a task number: `dev-169` -> `dev`. */
    fun group(): String = kind.replace(Regex("-\\d+$"), "")

    /** The task's number: from `task`, else from a kind like `dev-169`. */
    fun taskNumber(): Int? = (Regex("(\\d+)$").find(task)?.groupValues?.get(1) ?: Regex("-(\\d+)$").find(kind)?.groupValues?.get(1))
        ?.toIntOrNull()

    /** A run still `running` ten minutes after its deadline died without reporting back. */
    fun shownStatus(now: Long): String =
        if (status == "running" && millis(deadline) > 0 && now > millis(deadline) + 600_000) "lost" else status

    /** The tag it tested, else the short commit, plus where. */
    fun target(): String = listOf(ref.ifBlank { sha.take(7) }, env).filter { it.isNotBlank() }.joinToString(" · ")

    fun json(): JSONObject = JSONObject().put("repo", repo).put("id", id).put("kind", kind).put("status", status)
        .put("started", started).put("ended", ended).put("deadline", deadline).put("summary", summary)
        .put("engine", engine).put("target", JSONObject().put("ref", ref).put("sha", sha).put("env", env))
        .put("title", title).put("task", task).put("task_status", taskStatus)
}

internal fun readRun(o: JSONObject, repo: String): RunEntry {
    val t = o.optJSONObject("target") ?: JSONObject()
    return RunEntry(
        repo, o.optString("id"), o.optString("kind"), o.optString("status"), o.optString("started"),
        o.optString("ended"), o.optString("deadline"), o.optString("summary"),
        t.optString("ref"), t.optString("sha"), t.optString("env"), o.optString("engine"),
        o.optJSONArray("checks")?.objects().orEmpty().map { RunCheck(it.optString("name"), it.optString("result"), it.optString("note")) },
        o.optJSONArray("links")?.objects().orEmpty().map { RunLink(it.optString("label"), it.optString("url")) }
            .filter { it.url.startsWith("https://") },
        o.optJSONArray("issues")?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty(),
        o.optString("title"), o.optString("task"), o.optString("task_status"), o.optString("report"),
    )
}

/** runs/index.json of one repo. */
internal fun readRunIndex(text: String, repo: String): List<RunEntry> {
    val root = JSONObject(text)
    require(root.optInt("v") == 1) { "Unsupported runs data version" }
    return root.optJSONArray("runs")?.objects().orEmpty().map { readRun(it, repo) }.filter { it.id.isNotBlank() }
}

internal fun mergeRuns(byRepo: Map<String, List<RunEntry>>): List<RunEntry> =
    byRepo.values.flatten().sortedByDescending { millis(it.started) }

internal fun runStatusLabel(status: String): String = when (status) {
    "passed" -> "Passed"; "failed" -> "Failed"; "blocked" -> "Blocked"; "skipped" -> "Nothing to do"
    "done" -> "Finished"; "error" -> "Error"; "timeout" -> "Timed out"; "stopped" -> "Stopped"
    "running" -> "Running"; "lost" -> "Lost"; else -> status.replaceFirstChar { it.uppercase() }
}

internal fun runIsBad(status: String) = status in setOf("failed", "error", "timeout", "lost")

internal fun runGroupLabel(group: String): String = when (group) {
    "dev" -> "Dev"; "pm" -> "PM"; "release" -> "Release"; "deep-test" -> "Deep test"; "grading" -> "Grading"
    else -> group.replace('-', ' ').replaceFirstChar { it.uppercase() }
}

internal fun taskStatusLabel(status: String): String = when (status) {
    "done" -> "task done"; "dropped" -> "task dropped"; "input-needed" -> "waits on you"; "on-hold" -> "task on hold"
    "backlog" -> "back to backlog"; "ready" -> "task still open"; else -> ""
}

/** The periods the Runs tab sums up, in days. */
internal val RUN_PERIODS = listOf(1, 3, 7)

internal fun periodLabel(days: Int) = if (days == 1) "24 h" else "$days days"

internal data class RunsSummary(
    val total: Int, val groups: List<Pair<String, Int>>, val bad: Int, val running: Int, val agentMinutes: Long,
    val tasks: Int, val tasksDone: Int, val waitOnYou: Int,
)

/** Runs that started in the last [days] days, newest first. */
internal fun runsSince(runs: List<RunEntry>, days: Int, now: Long): List<RunEntry> =
    runs.filter { millis(it.started) >= now - days * 86_400_000L }

/** What the agents did in a period: runs per kind, time spent, tasks worked on and finished. */
internal fun summarizeRuns(runs: List<RunEntry>, now: Long): RunsSummary {
    val statuses = runs.map { it.shownStatus(now) }
    val minutes = runs.sumOf { r ->
        val start = millis(r.started)
        val end = millis(r.ended).takeIf { it > 0 } ?: if (r.shownStatus(now) == "running") now else start
        if (start > 0) ((end - start) / 60_000).coerceAtLeast(0) else 0L
    }
    val byTask = runs.filter { it.taskNumber() != null }.groupBy { it.repo + "#" + it.taskNumber() }
    return RunsSummary(
        total = runs.size,
        groups = runs.groupingBy { it.group() }.eachCount().toList().sortedWith(compareByDescending<Pair<String, Int>> { it.second }.thenBy { it.first }),
        bad = statuses.count { runIsBad(it) }, running = statuses.count { it == "running" }, agentMinutes = minutes,
        tasks = byTask.size,
        tasksDone = byTask.values.count { list -> list.maxBy { millis(it.started) }.taskStatus == "done" },
        waitOnYou = byTask.values.count { list -> list.maxBy { millis(it.started) }.taskStatus == "input-needed" },
    )
}

internal fun hoursMinutes(minutes: Long) = if (minutes >= 60) "${minutes / 60}h ${minutes % 60}m" else "${minutes}m"

/** A task's short reference in a run row: `#169`, or `app#169` outside the run's own repo. */
internal fun runTaskRef(run: RunEntry): String {
    val n = run.taskNumber() ?: return ""
    val name = run.task.substringBefore('#', "")
    return if (name.isNotBlank() && name != run.repo.substringAfter('/')) "$name#$n" else "#$n"
}

private fun checkMark(result: String) = when (result) { "pass" -> "✓"; "fail" -> "✗"; "blocked" -> "!"; else -> "–" }

internal fun runDuration(run: RunEntry, now: Long): String {
    val start = millis(run.started).takeIf { it > 0 } ?: return ""
    val end = millis(run.ended).takeIf { it > 0 }
    val text = hoursMinutes((((end ?: now) - start) / 60_000).coerceAtLeast(0))
    return when {
        end != null -> "Took $text"
        run.shownStatus(now) == "running" -> "Running for $text"
        else -> "No report for $text"
    }
}

private fun runAgo(iso: String, now: Long): String = millis(iso).takeIf { it > 0 }?.let {
    android.text.format.DateUtils.getRelativeTimeSpanString(it, now, android.text.format.DateUtils.MINUTE_IN_MILLIS).toString()
} ?: "Unknown time"

@Composable
internal fun ActivityScreen(onSettings: () -> Unit) {
    val ctx = LocalContext.current
    val uri = LocalUriHandler.current
    val scope = rememberCoroutineScope()
    var runs by remember { mutableStateOf(Store.runs(ctx)) }
    var details by remember { mutableStateOf(mapOf<String, RunEntry>()) }
    var expanded by remember { mutableStateOf(setOf<String>()) }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    var days by remember { mutableStateOf(Store.runsDays(ctx)) }
    // Task titles for runs recorded before records carried them: from the tasks Boss already has.
    val home = Store.repo(ctx)
    val titles = remember(runs) { Store.search(ctx).associate { (it.repo.ifBlank { home } + "#" + it.number) to it.title } }
    LaunchedEffect(Unit) { while (true) { delay(60_000); now = System.currentTimeMillis() } }
    fun refresh() = scope.launch {
        if (loading) return@launch
        loading = true; error = ""
        try {
            val (fresh, warning) = Store.syncRuns(ctx)
            runs = fresh; error = warning; details = emptyMap(); now = System.currentTimeMillis()
        } catch (e: CancellationException) { throw e
        } catch (e: Exception) { error = Store.describe(e)
        } finally { loading = false }
    }
    fun toggle(run: RunEntry) {
        val key = run.repo + ":" + run.id
        if (key in expanded) { expanded = expanded - key; return }
        expanded = expanded + key
        if (key !in details) scope.launch {
            try { details = details + (key to Store.runDetail(ctx, run)) }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { error = "${run.id}: ${Store.describe(e)}" }
        }
    }
    LaunchedEffect(Unit) { refresh() }
    ActivityContent(runs, details.filterKeys { it in expanded }, expanded, now, loading, error, { refresh() }, onSettings,
        onToggle = { toggle(it) }, onOpen = { uri.openUri(it) }, homeRepo = home,
        days = days, onDays = { days = it; Store.setRunsDays(ctx, it) },
        taskTitle = { run -> run.taskNumber()?.let { titles[run.repo + "#" + it] }.orEmpty() })
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun ActivityContent(
    runs: List<RunEntry>, details: Map<String, RunEntry>, expanded: Set<String>, now: Long, loading: Boolean, error: String,
    onRefresh: () -> Unit, onSettings: () -> Unit, onToggle: (RunEntry) -> Unit, onOpen: (String) -> Unit, homeRepo: String = "",
    days: Int = 1, onDays: (Int) -> Unit = {}, taskTitle: (RunEntry) -> String = { "" },
) {
    val shown = runsSince(runs, days, now)
    Scaffold(topBar = { OverviewBar("Activity", loading, onRefresh, onSettings, AiReference.screen("Activity", homeRepo)) }) { pad ->
        LazyColumn(Modifier.fillMaxSize().padding(pad), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            item {
                Text("What your agents did", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
                Text("Every agent run, newest first. Tap one for its report.",
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    RUN_PERIODS.forEach { d -> FilterChip(selected = d == days, onClick = { onDays(d) }, label = { Text(periodLabel(d)) }) }
                }
            }
            if (error.isNotBlank()) item { ErrorBanner(error) }
            if (shown.isNotEmpty()) item { RunsSummaryPanel(summarizeRuns(shown, now), days) }
            if (runs.isEmpty() && !loading) item { Panel { Text("No runs recorded yet. Agents list a run by writing it to the runs branch of its repo (boss/README.md, \"Run records\").", Modifier.padding(20.dp)) } }
            else if (shown.isEmpty() && !loading) item { Panel { Text("No runs in the last ${periodLabel(days)}.", Modifier.padding(20.dp)) } }
            items(shown, key = { it.repo + ":" + it.id }) { run ->
                val key = run.repo + ":" + run.id
                val status = run.shownStatus(now)
                val color: Color = when {
                    runIsBad(status) -> MaterialTheme.colorScheme.error
                    status == "passed" -> MaterialTheme.colorScheme.primary
                    status == "running" -> MaterialTheme.colorScheme.tertiary
                    else -> MaterialTheme.colorScheme.onSurfaceVariant
                }
                val title = run.title.ifBlank { taskTitle(run) }
                Panel(onClick = { onToggle(run) }) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(listOf(run.repo.substringAfter('/'), runGroupLabel(run.group()) + runTaskRef(run).let { if (it.isBlank()) "" else " $it" },
                            runAgo(run.started, now)).joinToString(" · "),
                            style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                        if (title.isNotBlank()) Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                        Text(listOf(runStatusLabel(status), run.target(), taskStatusLabel(run.taskStatus)).filter { it.isNotBlank() }.joinToString(" · "),
                            style = if (title.isBlank()) MaterialTheme.typography.titleMedium else MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.Bold, color = color)
                        if (run.summary.isNotBlank()) Text(run.summary, style = MaterialTheme.typography.bodyMedium)
                        Text(listOf(runDuration(run, now), run.engine).filter { it.isNotBlank() }.joinToString(" · "),
                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (key in expanded) {
                            val d = details[key]
                            if (d == null) Text("Loading the report…", style = MaterialTheme.typography.bodySmall)
                            else {
                                HorizontalDivider()
                                if (d.report.isNotBlank()) Markdown(d.report)
                                else if (d.checks.isEmpty()) Text("No report from this run.", style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                                d.checks.forEach { c ->
                                    Text("${checkMark(c.result)} ${c.name}" + (if (c.note.isNotBlank()) " — ${c.note}" else ""),
                                        style = MaterialTheme.typography.bodyMedium,
                                        color = if (c.result == "fail") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                                }
                                if (d.issues.isNotEmpty()) Text("Issues: ${d.issues.joinToString(", ")}", style = MaterialTheme.typography.bodySmall)
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                    d.links.take(6).forEach { l -> TextButton(onClick = { onOpen(l.url) }) { Text(l.label) } }
                                    TextButton(onClick = { onOpen("https://github.com/${run.repo}/blob/$RUNS_BRANCH/runs/${run.id}.json") }) { Text("Record") }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun RunsSummaryPanel(s: RunsSummary, days: Int) {
    Panel {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text("Last ${periodLabel(days)}", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
            Text("${s.total} ${if (s.total == 1) "run" else "runs"} · ${hoursMinutes(s.agentMinutes)} of agent time",
                style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
            Text(s.groups.joinToString(" · ") { (g, n) -> "${runGroupLabel(g)} $n" }, style = MaterialTheme.typography.bodyMedium)
            if (s.tasks > 0) Text(listOf("${s.tasks} ${if (s.tasks == 1) "task" else "tasks"} worked on", "${s.tasksDone} done",
                if (s.waitOnYou > 0) "${s.waitOnYou} wait on you" else "").filter { it.isNotBlank() }.joinToString(" · "),
                style = MaterialTheme.typography.bodyMedium)
            val trouble = listOf(if (s.bad > 0) "${s.bad} failed or lost" else "", if (s.running > 0) "${s.running} running now" else "")
                .filter { it.isNotBlank() }
            if (trouble.isNotEmpty()) Text(trouble.joinToString(" · "), style = MaterialTheme.typography.bodyMedium,
                color = if (s.bad > 0) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.tertiary)
        }
    }
}

internal fun runsJson(runs: List<RunEntry>): String = JSONArray(runs.map { it.json() }).toString()
internal fun runsFromJson(text: String): List<RunEntry> =
    JSONArray(text).objects().map { readRun(it, it.optString("repo")) }
