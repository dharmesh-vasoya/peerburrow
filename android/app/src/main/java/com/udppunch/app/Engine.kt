package com.udppunch.app

import android.app.Application
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

data class Entry(val time: String, val text: String)
data class Message(val mine: Boolean, val text: String, val time: String)
/** time: when it was last changed, in seconds, or 0. */
data class RemoteFile(val name: String, val size: Long, val kind: String, val time: Long)
data class Download(val status: String, val percent: Int, val note: String)
data class Offer(val port: Int, val name: String, val url: String)
data class Wake(val passwordSet: Boolean, val folder: String, val devices: List<String>, val remembered: List<String> = emptyList())

data class State(
    val phase: String = "starting",
    val reason: String = "",
    val device: String = "",
    val folder: String = "",
    val sharedCount: Int = 0,
    val code: String = "",
    val safety: String = "",
    val peer: String = "",
    val symmetric: Boolean = false,
    val wakeSent: Boolean = false,
    val savedKeyUsed: Boolean = false,
    val version: String = "",
    val theirVersion: String = "",
    val otherVersion: Boolean = false,
    val messages: List<Message> = emptyList(),
    val downloads: Map<String, Download> = emptyMap(),
    val log: List<Entry> = emptyList(),
    val files: List<RemoteFile> = emptyList(),
    val offers: List<Offer> = emptyList(),
    val devices: List<String> = emptyList(),
    val wake: Wake = Wake(false, "", emptyList()),
) {
    val resting get() = phase == "idle" || phase == "ended" || phase == "starting"
    val live get() = phase == "connected" || phase == "reconnecting"
    /** A reason to keep running in the background. */
    val working get() = !resting || (wake.passwordSet && wake.devices.isNotEmpty())
}

class PunchApp : Application() {
    override fun onCreate() {
        super.onCreate()
        Storage.context = this
        Engine.start(this)
    }
}

/** The one running engine. Screens and the service watch [state] and call [run]. */
object Engine {
    val state = MutableStateFlow(State())
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var phone: PyObject
    private var version = -1

    fun start(context: Context) {
        val app = context.applicationContext
        scope.launch {
            if (!Python.isStarted()) Python.start(AndroidPlatform(app))
            phone = Python.getInstance().getModule("phone").callAttr("Phone", app.filesDir.path)
            while (true) {
                refresh()
                if (state.value.working) LinkService.start(app)
                delay(300)
            }
        }
    }

    /** Runs what a button does. Returns the problem in plain words, or nothing. */
    suspend fun run(name: String, vararg arguments: Any): String = withContext(Dispatchers.IO) {
        if (!::phone.isInitialized) return@withContext "Still starting, try again."
        val problem = phone.callAttr("do", name, *arguments).toString()
        refresh()
        problem
    }

    /** Waits for a small picture of a file of the other device. Null if there is none. */
    suspend fun preview(name: String, big: Boolean): Bitmap? = withContext(Dispatchers.IO) {
        while (true) {
            val data = phone.callAttr("preview", name, big)?.toJava(ByteArray::class.java)
            if (data != null) return@withContext decode(data)
            delay(150) // asking again also says that it is still on the screen
        }
        @Suppress("UNREACHABLE_CODE") null
    }

    /** The address of a video for the player, and a problem in plain words. One of them is empty. */
    suspend fun play(name: String): Pair<String, String> = withContext(Dispatchers.IO) {
        val answer = phone.callAttr("play", name).toString()
        answer.substringBefore('\n') to answer.substringAfter('\n', "")
    }

    /** Only a JPEG of a size that we would have made ourselves. */
    private fun decode(data: ByteArray): Bitmap? {
        if (data.isEmpty()) return null
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(data, 0, data.size, options)
        if (options.outMimeType != "image/jpeg" || options.outWidth !in 1..1600 || options.outHeight !in 1..1600) return null
        return BitmapFactory.decodeByteArray(data, 0, data.size)
    }

    private fun read(name: String) = phone.callAttr("read", name).toString()

    @Synchronized
    private fun refresh() {
        val json = JSONObject(read("state_json"))
        val wake = JSONObject(read("wake_settings_json"))
        val now = json.getInt("remote_version")
        val live = json.getString("phase").let { it == "connected" || it == "reconnecting" }
        val files = when {
            !live -> emptyList()
            now == version -> state.value.files
            else -> JSONArray(read("remote_files_json")).objects().map { RemoteFile(it.getString("name"), it.getLong("size"), it.getString("kind"), it.getLong("time")) }
        }
        version = if (live) now else -1
        state.value = State(
            phase = json.getString("phase"), reason = json.getString("reason"), device = json.getString("device"),
            folder = json.getString("folder"), sharedCount = json.getInt("shared_count"),
            code = json.getString("code"), safety = json.getString("safety"), peer = json.getString("peer"),
            symmetric = json.getBoolean("symmetric"), wakeSent = json.getBoolean("wake_sent"),
            savedKeyUsed = json.getBoolean("saved_key_used"),
            version = json.getString("version"), theirVersion = json.getString("their_version"),
            otherVersion = json.getBoolean("other_version"),
            messages = json.getJSONArray("messages").objects()
                .map { Message(it.getBoolean("mine"), it.getString("text"), it.getString("time")) },
            downloads = json.getJSONArray("downloads").objects().associate {
                it.getString("name") to Download(it.getString("status"), it.getInt("percent"), it.getString("note"))
            },
            log = json.getJSONArray("log").objects().map { Entry(it.getString("time"), it.getString("text")) },
            files = files,
            offers = json.getJSONArray("offers").objects()
                .map { Offer(it.getInt("port"), it.getString("name"), it.getString("url")) },
            devices = JSONArray(read("devices_json")).strings(),
            wake = Wake(wake.getBoolean("password_set"), wake.getString("folder"), wake.getJSONArray("devices").strings(), wake.getJSONArray("remembered").strings()),
        )
    }

    private fun JSONArray.objects() = List(length()) { getJSONObject(it) }
    private fun JSONArray.strings() = List(length()) { getString(it) }
}
