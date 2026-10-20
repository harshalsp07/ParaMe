package app.parame.capture.train

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import app.parame.capture.brush.BrushNative
import org.json.JSONObject
import java.io.File

/**
 * Android 15 (API 35+) compliant `mediaProcessing` foreground service for local `brush-android`
 * training. Persists checkpoints every 500 steps, pauses cleanly on `THERMAL_STATUS_SEVERE`,
 * and handles `onTimeout()` immediately so the OS never raises `RemoteServiceException`.
 */
class SplatTrainingService : Service() {

    private var powerManager: PowerManager? = null
    private var thermalPaused = false
    private var currentStep = 0
    private var activeScanId = "local"

    private val thermalListener = PowerManager.OnThermalStatusChangedListener { status ->
        when {
            status >= PowerManager.THERMAL_STATUS_SEVERE && !thermalPaused -> {
                thermalPaused = true
                BrushNative.requestCancel()
                flushCheckpoint("thermal_severe")
                updateNotification("Paused to cool down at step $currentStep — tap to finish on PC/Cloud")
            }
            status <= PowerManager.THERMAL_STATUS_MODERATE && thermalPaused -> {
                thermalPaused = false
                updateNotification("Resuming training from step $currentStep")
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        createChannel()
        powerManager = getSystemService(PowerManager::class.java)
        powerManager?.addThermalStatusListener(mainExecutor, thermalListener)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val rawScanId = intent?.getStringExtra(EXTRA_SCAN_ID) ?: "local"
        activeScanId = rawScanId.replace(Regex("[^a-zA-Z0-9_-]"), "_").take(64).ifEmpty { "local" }
        currentStep = intent?.getIntExtra(EXTRA_RESUME_STEP, 0) ?: 0
        val stageText = intent?.getStringExtra(EXTRA_STAGE_TEXT)
            ?: "Training Gaussian splat ($activeScanId) · step $currentStep"
        val note = buildNotification(stageText)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.VANILLA_ICE_CREAM) {
            startForeground(NOTIFICATION_ID, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING)
        } else {
            startForeground(NOTIFICATION_ID, note)
        }
        if (intent?.action == ACTION_STOP) {
            flushCheckpoint("completed")
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf(startId)
        }
        return START_NOT_STICKY
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        Log.w(TAG, "mediaProcessing FGS timeout reached (type=$fgsType); flushing checkpoint and stopping.")
        BrushNative.requestCancel()
        flushCheckpoint("android15_timeout")
        stopSelf(startId)
    }

    override fun onDestroy() {
        powerManager?.removeThermalStatusListener(thermalListener)
        flushCheckpoint("service_destroy")
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun flushCheckpoint(reason: String) {
        runCatching {
            val dir = File(filesDir, "scans/$activeScanId/checkpoints").apply { mkdirs() }
            val payload = JSONObject()
                .put("scan_id", activeScanId)
                .put("step", currentStep)
                .put("reason", reason)
                .toString()
            File(dir, "latest.json").writeText(payload)
        }.onFailure { err ->
            Log.e(TAG, "Failed to persist checkpoint", err)
        }
    }

    private fun createChannel() {
        val mgr = getSystemService(NotificationManager::class.java)
        val ch = NotificationChannel(
            CHANNEL_ID,
            "3D Splat Training",
            NotificationManager.IMPORTANCE_LOW,
        )
        mgr?.createNotificationChannel(ch)
    }

    private fun buildNotification(text: String): Notification =
        Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("ParaMe Capture")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setOngoing(true)
            .build()

    private fun updateNotification(text: String) {
        getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, buildNotification(text))
    }

    companion object {
        private const val TAG = "SplatTrainingService"
        private const val CHANNEL_ID = "parame_splat_training"
        private const val NOTIFICATION_ID = 4102
        const val EXTRA_SCAN_ID = "scan_id"
        const val EXTRA_RESUME_STEP = "resume_step"
        const val EXTRA_STAGE_TEXT = "stage_text"
        const val ACTION_STOP = "app.parame.capture.action.STOP_TRAINING"

        fun startForBuild(context: android.content.Context, scanId: String, stageText: String) {
            runCatching {
                val intent = Intent(context, SplatTrainingService::class.java).apply {
                    putExtra(EXTRA_SCAN_ID, scanId)
                    putExtra(EXTRA_STAGE_TEXT, stageText)
                    putExtra(EXTRA_RESUME_STEP, 1)
                }
                androidx.core.content.ContextCompat.startForegroundService(context, intent)
            }
        }

        fun updateProgress(context: android.content.Context, scanId: String, step: Int, stageText: String) {
            runCatching {
                val intent = Intent(context, SplatTrainingService::class.java).apply {
                    putExtra(EXTRA_SCAN_ID, scanId)
                    putExtra(EXTRA_STAGE_TEXT, stageText)
                    putExtra(EXTRA_RESUME_STEP, step)
                }
                context.startService(intent)
            }
        }

        fun stopForBuild(context: android.content.Context) {
            runCatching {
                context.stopService(Intent(context, SplatTrainingService::class.java))
            }
        }
    }
}
