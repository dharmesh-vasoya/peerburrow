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
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.media3.common.AudioAttributes
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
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

private fun downloadText(download: Download?, none: String) = when (download?.status) {
    "running" -> "${download.percent}%"
    "waiting" -> "Waiting"
    "saved" -> "Saved"
    "paused" -> "Paused"
    "failed" -> "Not saved"
    else -> none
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
                state.phase == "starting" || !state.resting -> Busy(state, act)
                page == "pair" -> Pair(folder, folderCard) { name -> notify(); act("begin", arrayOf(name, folder)) { page = "home" } }
                page == "wake" -> WakePage(state, folder, folderCard, act) { notify() }
                else -> Home(state, folderCard, act, { page = it; problem = "" }) { name ->
                    notify(); act("connect", arrayOf(name, folder)) {}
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
                if (state.resting) "PeerBurrow" else state.device, style = MaterialTheme.typography.headlineSmall,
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
    go: (String) -> Unit, connect: (String) -> Unit,
) {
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
                    Button({ connect(name) }) { Text("Connect") }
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
        Text(
            "Version ${state.version}", Modifier.padding(start = 16.dp, bottom = 12.dp),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Panel { Title("Activity"); state.log.takeLast(40).reversed().forEach { LogLine(it) } }
    }
    if (managing.isNotEmpty()) {
        AlertDialog(
            { managing = "" }, title = { Text(managing) },
            text = {
                Column {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("May wake this phone when you are away", Modifier.weight(1f))
                        Switch(managing in state.wake.devices, { on -> act("allow_wake", arrayOf(managing, on)) {}; if (!state.wake.passwordSet) managing = "" })
                    }
                    if (managing in state.wake.remembered) OutlinedButton(
                        { act("forget_wake_password", arrayOf(managing)) {} }, Modifier.padding(top = 12.dp),
                    ) { Text("Delete the saved wake password") }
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
private fun Busy(state: State, act: (String, Array<Any>, () -> Unit) -> Unit) = Panel {
    Title(
        when (state.phase) {
            "calling" -> "Calling ${state.device}"
            "connecting" -> "Opening the connection"
            "starting" -> "Starting"
            else -> "Looking up our address"
        },
        when {
            state.phase != "calling" -> ""
            state.savedKeyUsed -> "Waking it with the saved password. If nothing happens, the password may have changed or remote wake is off there."
            state.wakeSent -> "Waking it. If nothing happens, the password may be wrong or remote wake is off there."
            else -> "Press Connect there too. No code is needed."
        },
    )
    LinearProgressIndicator(Modifier.fillMaxWidth().padding(vertical = 16.dp))
    if (state.phase == "calling" && !state.wakeSent) {
        var asking by rememberSaveable { mutableStateOf(false) }
        OutlinedButton({ asking = true }) { Text("Nobody there? Wake it") }
        if (asking) {
            var password by remember { mutableStateOf("") }
            var keep by remember { mutableStateOf(false) }
            AlertDialog(
                { asking = false }, title = { Text("Wake ${state.device}") },
                text = {
                    Column {
                        Text("Type the wake password that was set on ${state.device}.")
                        Secret(password, "Wake password") { password = it }
                        Row(Modifier.fillMaxWidth().clickable { keep = !keep }.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(keep, { keep = it })
                            Text("Remember it on this phone, encrypted")
                        }
                    }
                },
                confirmButton = {
                    Button({ act("wake_now", arrayOf(password, keep)) {}; asking = false }, enabled = password.isNotEmpty()) { Text("Wake it") }
                },
                dismissButton = { TextButton({ asking = false }) { Text("Cancel") } },
            )
        }
    }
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
    val photos = remember(state.files) { state.files.filter { it.kind.isNotEmpty() } }
    val tabs = if (photos.isEmpty()) listOf("Files", "Chat", "Web", "Log") else listOf("Media", "Files", "Chat", "Web", "Log")
    var picked by rememberSaveable { mutableStateOf("") }
    // Until somebody picks a tab: a folder that is mostly photos opens as a gallery.
    val tab = if (picked in tabs) picked else if (photos.isNotEmpty() && 2 * photos.size >= state.files.size) "Media" else "Files"
    val context = LocalContext.current
    Text(
        "Path: ${state.peer}\n" + if (state.folder.isEmpty()) "We share nothing" else "Shared by us, read only: ${state.folder} (${state.sharedCount} files)",
        Modifier.padding(bottom = 8.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    if (state.otherVersion) Text(
        "${state.device} has version ${state.theirVersion}, this is ${state.version}. Update the older one.",
        Modifier.padding(bottom = 8.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error,
    )
    TabRow(tabs.indexOf(tab), containerColor = Color.Transparent) {
        for (name in tabs) Tab(tab == name, { picked = name }, text = { Text(name, maxLines = 1, softWrap = false) })
    }
    when (tab) {
        "Media" -> Gallery(photos, state, act)
        "Files" -> {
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
                            downloadText(download, "Download"),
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
        "Chat" -> {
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
        "Web" -> LazyColumn(Modifier.weight(1f).padding(top = 12.dp)) {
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

/** A picture of the other device's file, or its name while there is none. */
@Composable
private fun Preview(file: RemoteFile, big: Boolean, modifier: Modifier, scale: ContentScale) {
    var picture by remember(file, big) { mutableStateOf<ImageBitmap?>(null) }
    var none by remember(file, big) { mutableStateOf(false) }
    LaunchedEffect(file, big) {
        picture = Engine.preview(file.name, big)?.asImageBitmap()
        none = picture == null
    }
    Box(modifier, Alignment.Center) {
        val ready = picture
        if (ready != null) Image(ready, file.name, Modifier.fillMaxSize(), contentScale = scale)
        else if (none) Text(
            if (big && file.kind == "video") "" else if (big) "No preview. You can still download the file." else file.name.substringAfterLast('/'),
            Modifier.padding(8.dp), style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis,
        ) else if (big) CircularProgressIndicator()
        if (file.kind == "video") Text(
            "\u25B6 Video", Modifier.align(Alignment.BottomStart).padding(6.dp)
                .background(Color(0x99000000), RoundedCornerShape(6.dp)).padding(horizontal = 6.dp, vertical = 2.dp),
            color = Color.White, style = MaterialTheme.typography.labelSmall,
        )
    }
}

@Composable
private fun ColumnScope.Gallery(photos: List<RemoteFile>, state: State, act: (String, Array<Any>, () -> Unit) -> Unit) {
    var open by rememberSaveable { mutableStateOf("") }
    LazyVerticalGrid(
        GridCells.Adaptive(108.dp), Modifier.weight(1f).padding(top = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        items(photos, { it.name }) { file ->
            Preview(
                file, false, Modifier.aspectRatio(1f).clip(RoundedCornerShape(8.dp))
                    .background(MaterialTheme.colorScheme.surfaceContainerHighest).clickable { open = file.name },
                ContentScale.Crop,
            )
        }
    }
    val start = photos.indexOfFirst { it.name == open }
    if (start < 0) return
    Dialog({ open = "" }, DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxSize(), color = Color.Black, contentColor = Color.White) {
            val scope = rememberCoroutineScope()
            var playing by remember { mutableStateOf("") }
            var address by remember { mutableStateOf("") }
            var trouble by remember { mutableStateOf("") }
            val pager = rememberPagerState(start) { photos.size }
            Column(Modifier.fillMaxSize()) {
                HorizontalPager(pager, Modifier.weight(1f), key = { photos[it].name }) { page ->
                    val shown = photos[page]
                    if (shown.kind == "video" && playing == shown.name && page == pager.currentPage && address.isNotEmpty()) {
                        VideoPlayer(address, Modifier.fillMaxSize())
                    } else Box(Modifier.fillMaxSize(), Alignment.Center) {
                        Preview(shown, true, Modifier.fillMaxSize(), ContentScale.Fit)
                        if (shown.kind == "video") Button({
                            scope.launch {
                                val (found, why) = Engine.play(shown.name)
                                address = found; trouble = why; playing = shown.name
                            }
                        }) { Text("\u25B6  Play") }
                    }
                }
                LaunchedEffect(pager.currentPage) { playing = ""; trouble = "" }
                if (trouble.isNotEmpty()) Text(trouble, Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
                val file = photos.getOrNull(pager.currentPage) ?: return@Column
                Text(
                    "${pager.currentPage + 1} of ${photos.size}   ${file.name.substringAfterLast('/')}   ${sizeText(file.size)}",
                    Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                Row(Modifier.padding(16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button({ act("get", arrayOf(file.name)) {} }) { Text(downloadText(state.downloads[file.name], "Download original")) }
                    TextButton({ open = "" }) { Text("Close", color = Color.White) }
                }
            }
        }
    }
}

/** Plays while the video arrives. The address leads to our own engine on this phone. */
@androidx.annotation.OptIn(UnstableApi::class)
@Composable
private fun VideoPlayer(address: String, modifier: Modifier) {
    val context = LocalContext.current
    var failed by remember(address) { mutableStateOf(false) }
    val player = remember(address) {
        // Patient: the link may need a minute to come back after a drop.
        val source = DefaultHttpDataSource.Factory().setReadTimeoutMs(90_000)
        ExoPlayer.Builder(context).setMediaSourceFactory(DefaultMediaSourceFactory(source))
            .setAudioAttributes(AudioAttributes.DEFAULT, true).setHandleAudioBecomingNoisy(true).build().apply {
                addListener(object : Player.Listener {
                    override fun onPlayerError(error: PlaybackException) { failed = true }
                })
                setMediaItem(MediaItem.fromUri(address))
                prepare()
                playWhenReady = true
            }
    }
    DisposableEffect(player) { onDispose { player.release() } }
    LifecycleStartEffect(player) { onStopOrDispose { player.pause() } }
    Box(modifier, Alignment.Center) {
        AndroidView({ PlayerView(it).apply { this.player = player; keepScreenOn = true } }, Modifier.fillMaxSize())
        if (failed) Text("This phone cannot play this video. You can still download it.", Modifier.background(Color.Black).padding(24.dp))
    }
}
