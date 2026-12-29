package com.udppunch.app

import android.app.Activity
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.offset
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.compose.LifecycleStartEffect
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
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.abs

/** The other device's photos and videos, to look through like the gallery of a phone. */

/** What is open, kept outside the page: the viewer lies over all of it. */
class Opened {
    var name by mutableStateOf("")
    var photos by mutableStateOf<List<RemoteFile>>(emptyList())
}

private fun count(n: Int, what: String) = if (n == 0) null else if (n == 1) "1 $what" else "$n ${what}s"

private val RemoteFile.album get() = name.substringBeforeLast('/', "")
private val RemoteFile.day: LocalDate? get() = if (time == 0L) null else Instant.ofEpochSecond(time).atZone(ZoneId.systemDefault()).toLocalDate()

private fun title(day: LocalDate?, wholeMonth: Boolean): String {
    val today = LocalDate.now()
    val pattern = when {
        day == null -> return "Without a date"
        wholeMonth -> "MMMM yyyy"
        day == today -> return "Today"
        day == today.minusDays(1) -> return "Yesterday"
        day.year == today.year -> "EEEE, d MMMM"
        else -> "d MMMM yyyy"
    }
    return day!!.format(DateTimeFormatter.ofPattern(pattern, Locale.ENGLISH))
}

/** As wide as the screen, although the page around it has a margin. */
private fun Modifier.wide(margin: Dp) = layout { measurable, constraints ->
    val more = (margin * 2).roundToPx()
    val placeable = measurable.measure(constraints.offset(horizontal = more))
    layout(placeable.width - more, placeable.height) { placeable.place(-more / 2, 0) }
}

/** Two fingers change the size of the squares; one finger still scrolls. */
private fun Modifier.pinch(step: (Int) -> Unit) = pointerInput(Unit) {
    awaitEachGesture {
        awaitFirstDown(false, PointerEventPass.Initial)
        var zoom = 1f
        do {
            val event = awaitPointerEvent(PointerEventPass.Initial)
            if (event.changes.count { it.pressed } > 1) {
                zoom *= event.calculateZoom()
                event.changes.forEach { it.consume() }
                if (zoom > 1.3f) { step(-1); zoom = 1f } else if (zoom < 0.77f) { step(1); zoom = 1f }
            }
        } while (event.changes.any { it.pressed })
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun ColumnScope.Gallery(all: List<RemoteFile>, opened: Opened) {
    var pick by rememberSaveable { mutableStateOf("All") }
    var columns by rememberSaveable { mutableIntStateOf(3) }
    val sorted = remember(all) { all.sortedByDescending { it.time } }
    // What to show: a name on the screen, and what belongs to it.
    val picks = remember(sorted) {
        buildMap<String, (RemoteFile) -> Boolean> {
            put("All") { true }
            if (sorted.any { it.kind == "photo" } && sorted.any { it.kind == "video" }) {
                put("Photos") { it.kind == "photo" }
                put("Videos") { it.kind == "video" }
            }
            val albums = sorted.map { it.album }.distinct()
            if (albums.size > 1) for (album in albums) if (album.isNotEmpty()) {
                val short = album.substringAfterLast('/')
                val clear = short !in this && albums.count { it.substringAfterLast('/') == short } == 1
                put(if (clear) short else "$album/") { it.album == album }
            }
        }
    }
    val photos = remember(sorted, pick) { sorted.filter(picks[pick] ?: { true }) }
    val byMonth = columns > 4
    val days = remember(photos, byMonth) { photos.groupBy { title(it.day, byMonth) } }

    if (picks.size > 1) LazyRow(Modifier.wide(16.dp), contentPadding = PaddingValues(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        items(picks.keys.toList()) { name ->
            FilterChip(name == pick || name == "All" && pick !in picks, { pick = name }, { Text(name, maxLines = 1) })
        }
    }
    LazyVerticalGrid(
        GridCells.Fixed(columns), Modifier.weight(1f).wide(16.dp).pinch { columns = (columns + it).coerceIn(2, 7) },
        horizontalArrangement = Arrangement.spacedBy(2.dp), verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        for ((day, files) in days) {
            item("day $day", { GridItemSpan(maxLineSpan) }, "day") {
                Text(day, Modifier.padding(start = 16.dp, top = 18.dp, bottom = 8.dp), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            }
            items(files.size, { files[it].name }, contentType = { "file" }) {
                val file = files[it]
                Preview(
                    file, false, Modifier.animateItem().aspectRatio(1f).background(MaterialTheme.colorScheme.surfaceContainerHighest)
                        .clickable { opened.name = file.name },
                    ContentScale.Crop, columns < 5,
                )
            }
        }
        item("count", { GridItemSpan(maxLineSpan) }, "count") {
            val videos = photos.count { it.kind == "video" }
            Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) {
                Text(
                    listOfNotNull(count(photos.size - videos, "photo"), count(videos, "video")).joinToString(", "),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
    SideEffect { opened.photos = photos }
}

@Composable
fun Viewer(opened: Opened, state: State, act: (String, Array<Any>, () -> Unit) -> Unit) {
    val photos = opened.photos
    val start = photos.indexOfFirst { it.name == opened.name }
    val close = { opened.name = "" }
    if (start < 0) return
    // A longer or shorter list begins anew at the same photo.
    key(photos) {
        BackHandler(onBack = close)
        var controls by remember { mutableStateOf(true) }
        FullScreen(controls)
        val scope = rememberCoroutineScope()
        var playing by remember { mutableStateOf("") }
        var address by remember { mutableStateOf("") }
        var trouble by remember { mutableStateOf("") }
        val pager = rememberPagerState(start) { photos.size }
        val file = photos.getOrNull(pager.currentPage)
        LaunchedEffect(pager.currentPage) { playing = ""; trouble = ""; photos.getOrNull(pager.currentPage)?.let { opened.name = it.name } }
        Box(Modifier.fillMaxSize().background(Color.Black)) {
            CompositionLocalProvider(LocalContentColor provides Color.White) {
                HorizontalPager(pager, Modifier.fillMaxSize(), key = { photos[it].name }, pageSpacing = 12.dp) { page ->
                    val shown = photos[page]
                    if (shown.kind == "video" && playing == shown.name && page == pager.currentPage && address.isNotEmpty()) {
                        VideoPlayer(address, Modifier.fillMaxSize().safeDrawingPadding().padding(top = 56.dp))
                    } else Zoom({ controls = !controls }, close) {
                        Preview(shown, true, Modifier.fillMaxSize(), ContentScale.Fit)
                        if (shown.kind == "video") Button({
                            scope.launch {
                                val (found, why) = Engine.play(shown.name)
                                address = found; trouble = why; playing = shown.name
                            }
                        }) { Text("\u25B6  Play") }
                    }
                }
                if (file == null) return@CompositionLocalProvider
                val busy = playing.isNotEmpty() && address.isNotEmpty()
                if (controls || busy) Row(
                    Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color(0xB0000000), Color.Transparent)))
                        .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal)).padding(horizontal = 8.dp, vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    TextButton(close) { Text("Close", color = Color.White) }
                    Column(Modifier.weight(1f).padding(horizontal = 8.dp)) {
                        Text(title(file.day, false), fontWeight = FontWeight.SemiBold)
                        Text(
                            "${pager.currentPage + 1} of ${photos.size}   ${file.name.substringAfterLast('/')}   ${sizeText(file.size)}",
                            style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                if (controls && !busy) Column(
                    Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xD0000000))))
                        .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)).padding(top = 24.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    if (trouble.isNotEmpty()) Text(trouble, Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
                    val strip = rememberLazyListState(maxOf(0, start - 3))
                    LaunchedEffect(pager.currentPage) { strip.animateScrollToItem(maxOf(0, pager.currentPage - 3)) }
                    LazyRow(state = strip, horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                        itemsIndexed(photos, { _, it -> it.name }) { i, it ->
                            Preview(
                                it, false, Modifier.size(width = 40.dp, height = 52.dp).background(Color(0xFF303030))
                                    .border(2.dp, if (i == pager.currentPage) Color.White else Color.Transparent)
                                    .clickable { scope.launch { pager.scrollToPage(i) } },
                                ContentScale.Crop, false,
                            )
                        }
                    }
                    Button({ act("get", arrayOf(file.name)) {} }, Modifier.padding(12.dp)) {
                        Text(downloadText(state.downloads[file.name], "Download original"))
                    }
                }
            }
        }
    }
}

/** The bars of the phone go together with our own controls. */
@Composable
private fun FullScreen(controls: Boolean) {
    val window = (LocalContext.current as? Activity)?.window ?: return
    val bars = remember(window) { WindowCompat.getInsetsController(window, window.decorView) }
    DisposableEffect(bars) {
        val light = bars.isAppearanceLightStatusBars to bars.isAppearanceLightNavigationBars
        bars.isAppearanceLightStatusBars = false
        bars.isAppearanceLightNavigationBars = false
        bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        onDispose {
            bars.isAppearanceLightStatusBars = light.first
            bars.isAppearanceLightNavigationBars = light.second
            bars.show(WindowInsetsCompat.Type.systemBars())
        }
    }
    LaunchedEffect(controls) {
        if (controls) bars.show(WindowInsetsCompat.Type.systemBars()) else bars.hide(WindowInsetsCompat.Type.systemBars())
    }
}

/** Two fingers or a double tap make it larger, a finger moves it then. Pulled down, it closes. */
@Composable
private fun Zoom(tap: () -> Unit, close: () -> Unit, content: @Composable BoxScope.() -> Unit) {
    var scale by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    var pulled by remember { mutableFloatStateOf(0f) }
    val tapped by rememberUpdatedState(tap)
    val closed by rememberUpdatedState(close)
    Box(
        Modifier.fillMaxSize().clipToBounds()
            .pointerInput(Unit) {
                fun inside(wanted: Offset): Offset {
                    val x = size.width * (scale - 1) / 2
                    val y = size.height * (scale - 1) / 2
                    return Offset(wanted.x.coerceIn(-x, x), wanted.y.coerceIn(-y, y))
                }
                awaitEachGesture {
                    awaitFirstDown(requireUnconsumed = false)
                    var mode = ' ' // not known yet, 'z'oom or move, 'p'ull down, 'n'ot for us but for the pages
                    var way = Offset.Zero
                    do {
                        val event = awaitPointerEvent()
                        val pan = event.calculatePan()
                        way += pan
                        if (event.changes.count { it.pressed } > 1) mode = 'z'
                        else if (mode == ' ' && way.getDistance() > viewConfiguration.touchSlop) {
                            val edge = inside(offset + Offset(way.x, 0f)).x == offset.x
                            mode = when {
                                scale > 1.01f -> if (edge && abs(way.x) > abs(way.y)) 'n' else 'z'
                                way.y > 1.5f * abs(way.x) -> 'p'
                                else -> 'n'
                            }
                        }
                        if (mode == 'z') {
                            val before = scale
                            scale = (scale * event.calculateZoom()).coerceIn(1f, 6f)
                            val middle = event.calculateCentroid(useCurrent = false)
                            val focus = if (middle == Offset.Unspecified) Offset.Zero else middle - Offset(size.width / 2f, size.height / 2f)
                            offset = inside((offset - focus) * (scale / before) + focus + pan)
                        }
                        if (mode == 'p') pulled = maxOf(0f, pulled + pan.y)
                        if (mode == 'z' || mode == 'p') event.changes.forEach { it.consume() }
                    } while (event.changes.any { it.pressed })
                    if (pulled > size.height * 0.12f) closed() else pulled = 0f
                }
            }
            .pointerInput(Unit) {
                detectTapGestures(
                    onDoubleTap = { at ->
                        if (scale > 1.01f) { scale = 1f; offset = Offset.Zero } else {
                            scale = 2.5f
                            val x = size.width * 0.75f
                            val y = size.height * 0.75f
                            offset = Offset(((size.width / 2f - at.x) * 1.5f).coerceIn(-x, x), ((size.height / 2f - at.y) * 1.5f).coerceIn(-y, y))
                        }
                    },
                    onTap = { tapped() },
                )
            },
    ) {
        Box(
            Modifier.fillMaxSize().graphicsLayer {
                scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y + pulled
            },
            Alignment.Center, content = content,
        )
    }
}

/** A picture of the other device's file, or its name while there is none. */
@Composable
private fun Preview(file: RemoteFile, big: Boolean, modifier: Modifier, scale: ContentScale, words: Boolean = true) {
    var picture by remember(file, big) { mutableStateOf<ImageBitmap?>(null) }
    var none by remember(file, big) { mutableStateOf(false) }
    LaunchedEffect(file, big) {
        picture = Engine.preview(file.name, big)?.asImageBitmap()
        none = picture == null
    }
    Box(modifier, Alignment.Center) {
        val ready = picture
        if (ready != null) Image(ready, file.name, Modifier.fillMaxSize(), contentScale = scale)
        else if (none && words) Text(
            if (big && file.kind == "video") "" else if (big) "No preview. You can still download the file." else file.name.substringAfterLast('/'),
            Modifier.padding(8.dp), style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis,
        ) else if (big) CircularProgressIndicator()
        if (file.kind == "video" && !big) Text(
            "\u25B6", Modifier.align(Alignment.BottomStart).padding(4.dp)
                .background(Color(0x99000000), RoundedCornerShape(6.dp)).padding(horizontal = 6.dp, vertical = 1.dp),
            color = Color.White, style = MaterialTheme.typography.labelSmall,
        )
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
