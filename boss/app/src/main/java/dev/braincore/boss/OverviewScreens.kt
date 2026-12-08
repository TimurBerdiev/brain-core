package dev.braincore.boss

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

private fun overviewAgo(iso: String, now: Long): String = millis(iso).takeIf { it > 0 }?.let {
    android.text.format.DateUtils.getRelativeTimeSpanString(it, now, android.text.format.DateUtils.MINUTE_IN_MILLIS).toString()
} ?: "Unknown time"

@Composable
internal fun OverviewNavigation(selected: String, onSelect: (String) -> Unit) {
    Surface(tonalElevation = 2.dp) {
        Row(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 12.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
            listOf("Tasks", "Activity", "Usage").forEach { tab ->
                TextButton(onClick = { onSelect(tab) }) {
                    Text(tab, fontWeight = if (selected == tab) FontWeight.Bold else FontWeight.Normal,
                        color = if (selected == tab) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun OverviewBar(title: String, loading: Boolean, onRefresh: () -> Unit, onSettings: () -> Unit, reference: AiReference) {
    TopAppBar(title = { Text(title, fontWeight = FontWeight.Bold) }, actions = {
        AskAiAction(reference)
        if (loading) CircularProgressIndicator(Modifier.padding(12.dp).size(22.dp), strokeWidth = 2.dp)
        else IconButton(onClick = onRefresh) { Icon(Icons.Default.Refresh, "Refresh $title") }
        IconButton(onClick = onSettings) { Icon(Icons.Default.Settings, "Settings") }
    })
}

@Composable
internal fun UsageScreen(onSettings: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var text by remember { mutableStateOf(Store.usage(ctx)) }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) { while (true) { delay(60_000); now = System.currentTimeMillis() } }
    fun refresh() = scope.launch {
        if (loading) return@launch
        loading = true; error = ""
        try { text = Store.syncUsage(ctx); now = System.currentTimeMillis() }
        catch (e: CancellationException) { throw e }
        catch (e: GitHubHttpException) { error = if (e.code == 404) "No usage measurements: the workspace has no usage.json on its agent-state branch, or this token cannot read it. Format: Brain Core, boss/README.md." else Store.describe(e) }
        catch (e: Exception) { error = Store.describe(e) }
        finally { loading = false }
    }
    LaunchedEffect(Unit) { refresh() }
    val providers = runCatching { readUsage(text) }.getOrElse { readUsage("") }
    UsageContent(providers, now, loading, error, { refresh() }, onSettings, homeRepo = Store.repo(ctx))
}

private fun resetLabel(iso: String): String = runCatching {
    DateTimeFormatter.ofPattern("EEE d MMM, HH:mm z").withZone(ZoneId.systemDefault()).format(Instant.parse(iso))
}.getOrDefault("Unknown")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun UsageContent(providers: List<ProviderUsage>, now: Long, loading: Boolean, error: String, onRefresh: () -> Unit, onSettings: () -> Unit, homeRepo: String = "") {
    Scaffold(topBar = { OverviewBar("Usage", loading, onRefresh, onSettings, AiReference.screen("Usage", homeRepo)) }) { pad ->
        LazyColumn(Modifier.fillMaxSize().padding(pad), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            item {
                Text("Agent subscriptions", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
                Text("Measurements refresh about every 15 minutes. Refresh checks for newer measurements.", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (error.isNotBlank()) item { ErrorBanner(error) }
            items(providers.sortedBy { if (it.fresh(now)) 0 else if (it.observedAt.isNotBlank()) 1 else 2 }, key = { it.key }) { provider ->
                Panel {
                    Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        val fresh = provider.fresh(now)
                        val reached = provider.quotaReached || provider.windows.any { (it.used ?: 0.0) >= 100 }
                        Text(provider.name, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                        val status = when {
                            provider.auth == "not_authenticated" -> "Sign-in required on the agent machine"
                            provider.error.isNotBlank() -> "Could not refresh"
                            provider.observedAt.isBlank() -> "Not measured yet"
                            !fresh -> "Out of date or incomplete"
                            reached -> "Quota reached"
                            else -> "Available"
                        }
                        Text(status, color = if (fresh && !reached) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error, style = MaterialTheme.typography.labelLarge)
                        if (provider.error.isNotBlank()) Text(provider.error, style = MaterialTheme.typography.bodySmall)
                        provider.windows.forEach { w ->
                            Text(w.name + (w.minutes?.let { " · ${when { it % 1440 == 0 -> "${it / 1440}d"; it % 60 == 0 -> "${it / 60}h"; else -> "${it}m" }} window" } ?: ""), style = MaterialTheme.typography.labelLarge)
                            Text(w.used?.let { "${(100 - it).toInt()}% remaining${if (!fresh) " at last measurement" else ""}" } ?: "Remaining quota unknown", style = MaterialTheme.typography.titleMedium)
                            w.used?.let { LinearProgressIndicator(progress = { ((100 - it) / 100).toFloat() }, modifier = Modifier.fillMaxWidth()) }
                            Text("Resets ${resetLabel(w.resetsAt)}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        if (provider.windows.isEmpty()) Text("Quota unknown", style = MaterialTheme.typography.bodyMedium)
                        if (provider.credits.isNotBlank()) Text("Extra credits: ${provider.credits}", style = MaterialTheme.typography.bodySmall)
                        Text(if (provider.observedAt.isBlank()) "No successful measurement" else "Measured ${overviewAgo(provider.observedAt, now)}", style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }
    }
}
