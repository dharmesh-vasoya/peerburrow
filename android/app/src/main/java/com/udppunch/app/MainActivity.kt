package com.udppunch.app

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch

private val Light = lightColorScheme(
    primary = Color(0xFF0B6E69), onPrimary = Color.White, primaryContainer = Color(0xFFD5EBE9),
    onPrimaryContainer = Color(0xFF06312F), secondaryContainer = Color(0xFFE0EFEE), background = Color(0xFFF7F9FA),
    surface = Color(0xFFF7F9FA), onSurface = Color(0xFF16232E), onSurfaceVariant = Color(0xFF51616E),
    surfaceContainer = Color.White, surfaceContainerHighest = Color(0xFFECF0F2),
)
private val Dark = darkColorScheme(
    primary = Color(0xFF7FD3CC), onPrimary = Color(0xFF003735), primaryContainer = Color(0xFF0E4A47),
    onPrimaryContainer = Color(0xFFD5EBE9), secondaryContainer = Color(0xFF1D3B3A), background = Color(0xFF0F171D),
    surface = Color(0xFF0F171D), onSurface = Color(0xFFE3EAEE), onSurfaceVariant = Color(0xFFA3B2BD),
    surfaceContainer = Color(0xFF18232B), surfaceContainerHighest = Color(0xFF22303A),
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            MaterialTheme(if (isSystemInDarkTheme()) Dark else Light) { Surface(Modifier.fillMaxSize()) { Punch() } }
        }
    }
}

private fun sizeText(size: Long): String {
    var value = size.toDouble()
    if (value < 1000) return "$size bytes"
    for (unit in listOf("KB", "MB")) {
        value /= 1000
        if (value < 1000) return "%.1f %s".format(value, unit)
    }
    return "%.1f GB".format(value / 1000)
}

@Composable
fun Punch() {
    val state by Engine.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    var problem by remember { mutableStateOf("") }
    var page by rememberSaveable { mutableStateOf("home") }
    val store = remember { context.getSharedPreferences("app", Context.MODE_PRIVATE) }
    var folder by remember { mutableStateOf(store.getString("folder", "")!!) }

    val act: (String, Array<Any>, () -> Unit) -> Unit = { name, arguments, done ->
        scope.launch {
            problem = Engine.run(name, *arguments)
            if (problem.isEmpty()) {
                if (name != "say") focus.clearFocus() // closes the keyboard, it would hide the result
                done()
            }
        }
    }
    val askNotify = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {}
    val notify = { if (Build.VERSION.SDK_INT >= 33) askNotify.launch(Manifest.permission.POST_NOTIFICATIONS) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri: Uri? ->
        if (uri != null) {
            context.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            folder = uri.toString()
            store.edit().putString("folder", folder).apply()
        }
    }
    val folderCard: @Composable () -> Unit = {
        FolderCard(folder, { pick.launch(null) }) { folder = ""; store.edit().remove("folder").apply() }
    }
    BackHandler(state.resting && page != "home") { page = "home"; problem = "" }

    Scaffold(
        contentWindowInsets = WindowInsets.safeDrawing,
        topBar = {
            Header(state, page, { page = "home"; problem = "" }) { act("disconnect", emptyArray()) { page = "home" } }
        },
    ) { inner ->
        Column(Modifier.padding(inner).fillMaxSize().padding(horizontal = 16.dp)) {
            if (problem.isNotEmpty()) {
                Surface(
                    color = MaterialTheme.colorScheme.errorContainer, shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.fillMaxWidth().padding(bottom = 12.dp).clickable { problem = "" },
                ) { Text(problem, Modifier.padding(14.dp), color = MaterialTheme.colorScheme.onErrorContainer) }
            }
            when {
                state.live -> Live(state, act)
                state.phase == "code" -> Code(state, act)
                state.phase == "confirm" -> Confirm(state, act)
                state.phase == "starting" || !state.resting -> Busy(state)
                page == "pair" -> Pair(folder, folderCard) { name -> notify(); act("begin", arrayOf(name, folder)) { page = "home" } }
                page == "wake" -> WakePage(state, folder, folderCard, act) { notify() }
                else -> Home(state, folderCard, act, { page = it; problem = "" }) { name, password ->
                    notify(); act("connect", arrayOf(name, folder, password)) {}
                }
            }
        }
    }
}

@Composable
private fun Header(state: State, page: String, home: () -> Unit, disconnect: () -> Unit) {
    val (text, colour) = when (state.phase) {
        "connected" -> "Connected, encrypted" to Color(0xFF1D8A4E)
        "reconnecting" -> "Link lost, trying again" to Color(0xFFB26A00)
        "idle", "ended", "starting" -> "Not connected" to MaterialTheme.colorScheme.onSurfaceVariant
        else -> "Connecting" to Color(0xFFB26A00)
    }
    Row(
        Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
            .padding(16.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(
                if (state.resting) "UDP Punch" else state.device, style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(9.dp).background(colour, CircleShape))
                Text(text, Modifier.padding(start = 8.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (!state.resting) OutlinedButton(disconnect) { Text("Disconnect") }
        else if (page != "home") TextButton(home) { Text("Back") }
    }
}

@Composable
private fun Panel(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = RoundedCornerShape(16.dp),
        modifier = modifier.fillMaxWidth().padding(bottom = 12.dp),
    ) { Column(Modifier.padding(16.dp), content = content) }
}

@Composable
private fun Title(text: String, detail: String = "") {
    Text(text, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
    if (detail.isNotEmpty()) {
        Text(detail, Modifier.padding(top = 4.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun FolderCard(folder: String, choose: () -> Unit, clear: () -> Unit) = Panel {
    val label = if (folder.isEmpty()) "" else Storage.label(folder)
    Title("Folder to share, read only", label.ifEmpty { "Nothing is shared" })
    Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(choose) { Text("Choose folder") }
        if (folder.isNotEmpty()) TextButton(clear) { Text("Share nothing") }
    }
}

@Composable
private fun Home(
    state: State, folderCard: @Composable () -> Unit, act: (String, Array<Any>, () -> Unit) -> Unit,
    go: (String) -> Unit, connect: (String, String) -> Unit,
) {
    var asking by rememberSaveable { mutableStateOf("") }
    var managing by rememberSaveable { mutableStateOf("") }
    Column(Modifier.verticalScroll(rememberScrollState())) {
        if (state.reason.isNotEmpty()) {
            Text(
                state.reason.replaceFirstChar { it.uppercase() }, Modifier.padding(bottom = 12.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Panel {
            Title("Devices", if (state.devices.isEmpty()) "Pair your computer or another phone to begin." else "")
            for (name in state.devices) {
                Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f).clickable { managing = name }.padding(vertical = 6.dp)) {
                        Text(name, fontWeight = FontWeight.Medium)
                        Text(
                            if (name in state.wake.devices) "May wake this phone" else "Tap for settings",
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Button({ asking = name }) { Text("Connect") }
                }
            }
            OutlinedButton({ go("pair") }, Modifier.padding(top = 12.dp)) { Text("Pair a new device") }
        }
        folderCard()
        Panel {
            Title(
                "Remote wake",
                if (state.wake.passwordSet && state.wake.devices.isNotEmpty()) "On for ${state.wake.devices.joinToString()}"
                else "Off. No device can connect while you are away.",
            )
            OutlinedButton({ go("wake") }, Modifier.padding(top = 8.dp)) { Text("Set up") }
        }
        Panel { Title("Activity"); state.log.takeLast(40).reversed().forEach { LogLine(it) } }
    }
    if (asking.isNotEmpty()) {
        var password by remember { mutableStateOf("") }
        AlertDialog(
            { asking = "" }, title = { Text("Connect to $asking") },
            text = {
                Column {
                    Text("Press Connect on $asking too. If nobody is there, type the wake password that was set on it.")
                    Secret(password, "Wake password, optional") { password = it }
                }
            },
            confirmButton = { Button({ connect(asking, password); asking = "" }) { Text("Connect") } },
            dismissButton = { TextButton({ asking = "" }) { Text("Cancel") } },
        )
    }
    if (managing.isNotEmpty()) {
        AlertDialog(
            { managing = "" }, title = { Text(managing) },
            text = {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("May wake this phone when you are away", Modifier.weight(1f))
                    Switch(managing in state.wake.devices, { on -> act("allow_wake", arrayOf(managing, on)) {}; if (!state.wake.passwordSet) managing = "" })
                }
            },
            confirmButton = { TextButton({ managing = "" }) { Text("Done") } },
            dismissButton = {
                TextButton({ act("forget", arrayOf(managing)) {}; managing = "" }) {
                    Text("Forget device", color = MaterialTheme.colorScheme.error)
                }
            },
        )
    }
}

@Composable
private fun LogLine(entry: Entry) = Row(Modifier.padding(top = 6.dp)) {
    val style = MaterialTheme.typography.bodySmall
    Text(entry.time, style = style, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Text(entry.text, Modifier.padding(start = 10.dp), style = style)
}

@Composable
private fun Secret(value: String, label: String, change: (String) -> Unit) = OutlinedTextField(
    value, change, Modifier.fillMaxWidth().padding(top = 12.dp), label = { Text(label) }, singleLine = true,
    visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
)

@Composable
private fun Pair(folder: String, folderCard: @Composable () -> Unit, start: (String) -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    Column(Modifier.verticalScroll(rememberScrollState())) {
        Panel {
            Title("Pair a new device", "Needed once per device. Open this app on both. Each shows a code for the other, and a number to compare.")
            OutlinedTextField(
                name, { name = it }, Modifier.fillMaxWidth().padding(top = 12.dp), singleLine = true,
                label = { Text("Name for the other device") }, placeholder = { Text("windows") },
            )
        }
        folderCard()
        Button({ start(name) }, Modifier.fillMaxWidth()) { Text("Start pairing") }
    }
}

@Composable
private fun WakePage(
    state: State, folder: String, folderCard: @Composable () -> Unit,
    act: (String, Array<Any>, () -> Unit) -> Unit, notify: () -> Unit,
) {
    var password by remember { mutableStateOf("") }
    val context = LocalContext.current
    Column(Modifier.verticalScroll(rememberScrollState())) {
        Panel {
            Title(
                "Remote wake",
                "Lets chosen devices connect to this phone while you are away. They must be paired, allowed one by one, " +
                    "and know this password. The app stays running with a notification.",
            )
            Secret(password, "New wake password, at least 8 characters") { password = it }
        }
        folderCard()
        Button(
            { act("set_wake_password", arrayOf(password, folder)) { password = ""; notify() } }, Modifier.fillMaxWidth(),
            enabled = password.isNotEmpty(),
        ) { Text(if (state.wake.passwordSet) "Change password and folder" else "Set password") }
        if (state.wake.passwordSet) {
            OutlinedButton({ act("set_wake_password", arrayOf("")) {} }, Modifier.fillMaxWidth().padding(bottom = 12.dp)) { Text("Turn off for all devices") }
            Panel {
                Title("Who may wake this phone", if (state.devices.isEmpty()) "Pair a device first." else "")
                for (name in state.devices) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(name, Modifier.weight(1f))
                        Switch(name in state.wake.devices, { act("allow_wake", arrayOf(name, it)) {} })
                    }
                }
            }
            Panel {
                Title("Deep sleep", "Android pauses apps when the phone lies still for long. To be woken then too, set this app to \"not optimised\".")
                OutlinedButton({ context.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }, Modifier.padding(top = 8.dp)) { Text("Open battery settings") }
            }
        }
    }
}

@Composable
private fun Busy(state: State) = Panel {
    Title(
        when (state.phase) {
            "calling" -> "Calling ${state.device}"
            "connecting" -> "Opening the connection"
            "starting" -> "Starting"
            else -> "Looking up our address"
        },
        if (state.phase == "calling") "Press Connect there too. If you typed its wake password, just wait." else "",
    )
    LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 16.dp))
    state.log.takeLast(8).reversed().forEach { LogLine(it) }
}

@Composable
private fun Code(state: State, act: (String, Array<Any>, () -> Unit) -> Unit) {
    val context = LocalContext.current
    var theirs by rememberSaveable { mutableStateOf("") }
    Column(Modifier.verticalScroll(rememberScrollState())) {
        Panel {
            Title("1. Send your code to ${state.device}", "It is not secret and works only this once.")
            SelectionContainer { Text(state.code, Modifier.padding(vertical = 12.dp), fontFamily = FontFamily.Monospace) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button({
                    context.startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, state.code), null))
                }) { Text("Send") }
                OutlinedButton({
                    context.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("code", state.code))
                }) { Text("Copy") }
            }
        }
        Panel {
            Title("2. Enter the code of ${state.device}")
            OutlinedTextField(theirs, { theirs = it }, Modifier.fillMaxWidth().padding(vertical = 12.dp), label = { Text("Other code") }, maxLines = 4)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button({ act("submit_code", arrayOf(theirs)) {} }, enabled = theirs.isNotBlank()) { Text("Continue") }
                OutlinedButton({
                    context.getSystemService(ClipboardManager::class.java).primaryClip?.getItemAt(0)?.coerceToText(context)?.let { theirs = it.toString() }
                }) { Text("Paste") }
            }
        }
    }
}

@Composable
private fun Confirm(state: State, act: (String, Array<Any>, () -> Unit) -> Unit) = Panel {
    Title("Is this number the same on both screens?", "Compare every group. If they differ, somebody may have swapped a code on the way.")
    Surface(color = MaterialTheme.colorScheme.primaryContainer, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth().padding(vertical = 16.dp)) {
        Text(
            state.safety.split(" ").chunked(4).joinToString("\n") { it.joinToString(" ") }, Modifier.padding(16.dp),
            fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.titleLarge,
        )
    }
    Button({ act("confirm", arrayOf(true)) {} }, Modifier.fillMaxWidth()) { Text("Yes, they are the same") }
    OutlinedButton({ act("confirm", arrayOf(false)) {} }, Modifier.fillMaxWidth()) { Text("No, they differ") }
}

@Composable
private fun ColumnScope.Live(state: State, act: (String, Array<Any>, () -> Unit) -> Unit) {
    var tab by rememberSaveable { mutableIntStateOf(0) }
    val context = LocalContext.current
    Text(
        "Path: ${state.peer}\n" + if (state.folder.isEmpty()) "We share nothing" else "Shared by us, read only: ${state.folder} (${state.sharedCount} files)",
        Modifier.padding(bottom = 8.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    TabRow(tab, containerColor = Color.Transparent) {
        listOf("Files", "Chat", "Web", "Activity").forEachIndexed { i, text -> Tab(tab == i, { tab = i }, text = { Text(text) }) }
    }
    when (tab) {
        0 -> {
            LazyColumn(Modifier.weight(1f)) {
                if (state.files.isEmpty()) item { Text("No files here.", Modifier.padding(16.dp)) }
                items(state.files) { file ->
                    val download = state.downloads[file.name]
                    Row(
                        Modifier.fillMaxWidth().clickable { act("get", arrayOf(file.name)) {} }.padding(vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(file.name)
                            val detail = if (download?.status == "failed") download.note else sizeText(file.size)
                            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        Text(
                            when (download?.status) {
                                "running" -> "${download.percent}%"
                                "waiting" -> "Waiting"
                                "saved" -> "Saved"
                                "paused" -> "Paused"
                                "failed" -> "Not saved"
                                else -> "Download"
                            },
                            Modifier.padding(start = 12.dp), color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.Medium,
                        )
                    }
                    HorizontalDivider()
                }
            }
            Row(Modifier.padding(vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button({ act("get", arrayOf("*")) {} }, enabled = state.files.isNotEmpty()) { Text("Download all") }
                OutlinedButton({ act("refresh", emptyArray()) {} }) { Text("Refresh") }
            }
        }
        1 -> {
            val list = rememberLazyListState()
            LaunchedEffect(state.messages.size) { if (state.messages.isNotEmpty()) list.animateScrollToItem(state.messages.size - 1) }
            LazyColumn(Modifier.weight(1f).padding(top = 8.dp), list) {
                items(state.messages) { message ->
                    Box(Modifier.fillMaxWidth().padding(vertical = 4.dp), if (message.mine) Alignment.CenterEnd else Alignment.CenterStart) {
                        Surface(
                            color = if (message.mine) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceContainerHighest,
                            shape = RoundedCornerShape(16.dp), modifier = Modifier.widthIn(max = 300.dp),
                        ) {
                            Column(Modifier.padding(horizontal = 14.dp, vertical = 8.dp)) {
                                Text(message.text)
                                Text(message.time, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                }
            }
            var text by rememberSaveable { mutableStateOf("") }
            Row(Modifier.padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(text, { text = it }, Modifier.weight(1f), placeholder = { Text("Message") }, maxLines = 4)
                Button({ act("say", arrayOf(text)) { text = "" } }, Modifier.padding(start = 8.dp), enabled = text.isNotBlank()) { Text("Send") }
            }
        }
        2 -> LazyColumn(Modifier.weight(1f).padding(top = 12.dp)) {
            if (state.offers.isEmpty()) item {
                Text("No web servers. ${state.device} has to add one and allow this phone.", Modifier.padding(16.dp))
            }
            items(state.offers) { offer ->
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(offer.name, fontWeight = FontWeight.Medium)
                        Text(
                            offer.url.ifEmpty { "Port ${offer.port}" }, style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Button({
                        act("open_web", arrayOf(offer.port)) {
                            val url = Engine.state.value.offers.find { it.port == offer.port }?.url.orEmpty()
                            if (url.isNotEmpty()) try {
                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                            } catch (_: ActivityNotFoundException) {
                                // no browser; the address stays on the screen
                            }
                        }
                    }) { Text("Open") }
                }
                HorizontalDivider()
            }
        }
        else -> LazyColumn(Modifier.weight(1f)) { items(state.log.reversed()) { LogLine(it) } }
    }
}
