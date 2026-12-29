package com.udppunch.app

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.PowerManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** Keeps the link, or the waiting for a wake call, alive while the screen is off. */
class LinkService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var power: PowerManager.WakeLock
    private lateinit var wifi: WifiManager.WifiLock
    private var shown = ""

    override fun onBind(intent: Intent?) = null

    @SuppressLint("WakelockTimeout") // let go in onDestroy, as soon as there is no link and no waiting
    override fun onCreate() {
        super.onCreate()
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("link", "Connection", NotificationManager.IMPORTANCE_LOW))
        val first = notification("Running")
        if (Build.VERSION.SDK_INT >= 34) startForeground(1, first, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        else startForeground(1, first)
        power = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "punch:link")
        power.acquire()
        @Suppress("DEPRECATION")
        wifi = applicationContext.getSystemService(WifiManager::class.java)
            .createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "punch:link")
        wifi.acquire()
        running = true
        scope.launch {
            Engine.state.collect { state ->
                if (state.phase != "starting" && !state.working) stopSelf()
                val text = when {
                    state.live -> "${state.device}: " + if (state.phase == "connected") "connected" else "link lost, trying again"
                    !state.resting -> "Connecting to ${state.device}"
                    else -> "Can be woken by ${state.wake.devices.joinToString()}"
                }
                if (text != shown) {
                    shown = text
                    getSystemService(NotificationManager::class.java).notify(1, notification(text))
                }
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int) = START_STICKY

    override fun onDestroy() {
        running = false
        scope.cancel()
        power.release()
        wifi.release()
        super.onDestroy()
    }

    private fun notification(text: String): Notification =
        Notification.Builder(this, "link").setSmallIcon(R.drawable.ic_link).setContentTitle("PeerBurrow")
            .setContentText(text).setOngoing(true).setOnlyAlertOnce(true)
            .setContentIntent(PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
            .build()

    companion object {
        @Volatile private var running = false

        fun start(context: Context) {
            if (running) return
            try {
                context.startForegroundService(Intent(context, LinkService::class.java))
            } catch (_: IllegalStateException) {
                // Android forbids starting it from the background; the open screen will do it.
            }
        }
    }
}
