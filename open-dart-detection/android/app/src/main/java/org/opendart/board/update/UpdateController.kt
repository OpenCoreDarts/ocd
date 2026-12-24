package org.opendart.board.update

import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import java.io.File
import java.util.concurrent.Executor

/** Result of an explicit user check, shown in About. */
enum class CheckNote { CHECKING, UP_TO_DATE, AVAILABLE, OFFLINE }

sealed interface UpdateState {
    data object None : UpdateState
    data class Available(val m: UpdateManifest) : UpdateState
    data class Downloading(val m: UpdateManifest, val done: Long, val total: Long) : UpdateState
    data class Ready(val m: UpdateManifest, val file: File) : UpdateState
    data class Failed(val m: UpdateManifest, val reason: String) : UpdateState
}

/** Platform boundary so [UpdateController] is pure and unit-testable. */
interface UpdatePlatform {
    val installedCode: Long
    val updateDir: File
    fun now(): Long
    fun sameSigner(apk: File): Boolean
    fun canInstall(): Boolean
    fun askInstallPermission()
    fun install(apk: File)
}

/**
 * In-app updater state machine for OCD Board.
 *
 * Checks at most once every [CHECK_EVERY_MS] unless forced. Silent when offline or disabled
 * (source / DIY builds have a blank `UPDATE_BASE_URL`). Never downloads before the install
 * permission is granted (Android restarts the app when that toggle flips).
 */
class UpdateController(
    private val platform: UpdatePlatform,
    private val downloader: UpdateDownloader,
    private val io: Executor,
    private val postMain: (() -> Unit) -> Unit,
) {
    var state: UpdateState = UpdateState.None
        private set
    var note: CheckNote? = null
        private set
    var onChange: (() -> Unit)? = null

    val enabled: Boolean get() = downloader.enabled

    private var lastCheck = 0L

    fun checkNow() = check(force = true, report = true)

    fun check(force: Boolean = false, report: Boolean = false) {
        if (!enabled) return
        val now = platform.now()
        if (!force && lastCheck != 0L && now - lastCheck < CHECK_EVERY_MS) return
        if (state is UpdateState.Downloading || state is UpdateState.Ready) {
            if (report) set(note = CheckNote.AVAILABLE)
            return
        }
        lastCheck = now
        if (report) set(note = CheckNote.CHECKING)
        io.execute {
            val m = downloader.fetchManifest()
            postMain {
                if (m == null) {
                    if (report) set(note = CheckNote.OFFLINE)
                    return@postMain
                }
                if (UpdateManifests.isNewer(m, platform.installedCode)) {
                    val nextState = if (state is UpdateState.Downloading) state else UpdateState.Available(m)
                    set(state = nextState, note = if (report) CheckNote.AVAILABLE else note)
                } else {
                    set(state = UpdateState.None, note = if (report) CheckNote.UP_TO_DATE else note)
                }
            }
        }
    }

    /** Ask for unknown-sources permission first if missing; otherwise download, verify and install. */
    fun start() {
        val m = when (val s = state) {
            is UpdateState.Available -> s.m
            is UpdateState.Failed -> s.m
            is UpdateState.Ready -> {
                install()
                return
            }
            else -> return
        }
        if (!platform.canInstall()) {
            platform.askInstallPermission()
            return
        }
        set(state = UpdateState.Downloading(m, 0, m.size))
        io.execute {
            try {
                var lastPct = -1
                val file = downloader.download(m, platform.updateDir) { got, total ->
                    val pct = if (total > 0) ((got * 100) / total).toInt().coerceIn(0, 100) else 0
                    if (pct != lastPct) {
                        lastPct = pct
                        postMain { set(state = UpdateState.Downloading(m, got, total)) }
                    }
                }
                if (!platform.sameSigner(file)) {
                    file.delete()
                    postMain {
                        set(
                            state = UpdateState.Failed(
                                m,
                                "this file is not signed by OCD Board — it was not installed",
                            ),
                        )
                    }
                    return@execute
                }
                postMain {
                    set(state = UpdateState.Ready(m, file))
                    install()
                }
            } catch (e: UpdateError) {
                postMain { set(state = UpdateState.Failed(m, e.message ?: "the download failed")) }
            }
        }
    }

    fun install() {
        val s = state as? UpdateState.Ready ?: return
        if (!platform.canInstall()) {
            platform.askInstallPermission()
            return
        }
        platform.install(s.file)
    }

    private fun set(state: UpdateState = this.state, note: CheckNote? = this.note) {
        this.state = state
        this.note = note
        onChange?.invoke()
    }

    companion object {
        const val CHECK_EVERY_MS = 6 * 60 * 60 * 1000L
    }
}

/** Real Android implementation using the existing `${applicationId}.files` FileProvider. */
class AndroidUpdatePlatform(private val ctx: Context) : UpdatePlatform {
    private val pm: PackageManager get() = ctx.packageManager

    override val installedCode: Long
        get() = pm.getPackageInfo(ctx.packageName, 0).let {
            if (Build.VERSION.SDK_INT >= 28) {
                it.longVersionCode
            } else {
                @Suppress("DEPRECATION")
                it.versionCode.toLong()
            }
        }

    override val updateDir: File get() = File(ctx.cacheDir, "updates")

    override fun now(): Long = System.currentTimeMillis()

    override fun sameSigner(apk: File): Boolean {
        val installed = certs(pm.getPackageInfo(ctx.packageName, flags()))
        val archive = pm.getPackageArchiveInfo(apk.path, flags())?.let(::certs) ?: emptyList()
        val archivePkg = pm.getPackageArchiveInfo(apk.path, 0)?.packageName
        return archivePkg == ctx.packageName &&
            Signers.same(Signers.fingerprints(installed), Signers.fingerprints(archive))
    }

    override fun canInstall(): Boolean = pm.canRequestPackageInstalls()

    override fun askInstallPermission() {
        ctx.startActivity(
            Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.packageName))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    override fun install(apk: File) {
        val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", apk)
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    @Suppress("DEPRECATION")
    private fun flags(): Int = if (Build.VERSION.SDK_INT >= 28) {
        PackageManager.GET_SIGNING_CERTIFICATES
    } else {
        PackageManager.GET_SIGNATURES
    }

    @Suppress("DEPRECATION")
    private fun certs(info: PackageInfo): List<ByteArray> = if (Build.VERSION.SDK_INT >= 28) {
        info.signingInfo?.apkContentsSigners?.map { it.toByteArray() } ?: emptyList()
    } else {
        info.signatures?.map { it.toByteArray() } ?: emptyList()
    }
}
