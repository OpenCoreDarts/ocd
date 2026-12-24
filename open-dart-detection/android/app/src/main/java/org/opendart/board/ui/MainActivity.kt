package org.opendart.board.ui

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputFilter
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.webkit.ValueCallback
import android.webkit.WebView
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.core.view.updatePadding
import androidx.webkit.WebViewCompat
import com.google.android.material.bottomsheet.BottomSheetDialog
import java.net.Inet4Address
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import org.opendart.board.BuildConfig
import org.opendart.board.R
import org.opendart.board.net.CamerasPost
import org.opendart.board.net.FoundPi
import org.opendart.board.net.PiApi
import org.opendart.board.net.PiClient
import org.opendart.board.net.PowerPost
import org.opendart.board.net.PowerWords
import org.opendart.board.net.ProbeResult
import org.opendart.board.net.Subnet
import org.opendart.board.net.ipToInt
import org.opendart.board.net.scan
import org.opendart.board.scan.ScanActivity
import org.opendart.board.state.BackAction
import org.opendart.board.state.CardStep
import org.opendart.board.state.Landing
import org.opendart.board.state.ModeSwitch
import org.opendart.board.state.PrefsRememberedStore
import org.opendart.board.state.RememberedPi
import org.opendart.board.state.RememberedStore
import org.opendart.board.state.SwitchState
import org.opendart.board.state.acceptTypedAddress
import org.opendart.board.state.back
import org.opendart.board.state.decideLaunch
import org.opendart.board.state.watchCard
import org.opendart.board.update.AndroidUpdatePlatform
import org.opendart.board.update.CheckNote
import org.opendart.board.update.UpdateController
import org.opendart.board.update.UpdateDownloader
import org.opendart.board.update.UpdateState
import org.opendart.board.web.BoardWebView
import org.opendart.board.web.IntentPolicy
import org.opendart.board.web.ScanBridge
import org.opendart.board.web.ScanRequests
import org.opendart.board.web.cameraChooser
import org.opendart.board.web.deliverCameraResult
import org.opendart.board.web.isBoardPage
import org.opendart.board.web.purgeCameraPhotos

data class NetworkFacts(val onWifi: Boolean, val subnet: Subnet?)

class MainActivity : AppCompatActivity() {
    enum class Tab { TRAINER, MODE }

    lateinit var webTrainer: WebView
    private lateinit var modeCard: View
    private lateinit var scanView: View
    private lateinit var unreachableView: View
    private lateinit var aboutView: View
    private lateinit var floorBanner: View
    private lateinit var updateBanner: View
    private lateinit var updateBannerMessage: TextView
    private lateinit var updateBannerAction: Button
    private lateinit var updateBannerDismiss: Button
    private lateinit var aboutUpdateStatus: TextView
    private lateinit var aboutUpdateAction: Button
    private lateinit var modeTitle: TextView
    private lateinit var modeDetail: TextView
    private lateinit var scanMessage: TextView
    private lateinit var scanRowsView: LinearLayout
    private lateinit var scanAddress: EditText
    private lateinit var scanErrorView: TextView
    private lateinit var unreachableMessage: TextView
    private lateinit var handle: View
    private lateinit var root: FrameLayout

    private lateinit var api: PiApi
    private lateinit var store: RememberedStore
    private lateinit var io: ExecutorService
    private lateinit var updater: UpdateController
    private var dismissedUpdateCode: Long = 0L

    var currentTab: Tab = Tab.MODE
        private set
    var trainerUrl: String? = null
        private set
    var trainerLoadCount: Int = 0
        private set
    var cardText: String = ""
        private set
    var scanRows: List<String> = emptyList()
        private set
    var scanError: String = ""
        private set

    private var host: String? = null
    private var pageTitle: String? = null
    private var trainerLoading = false
    private var trainerPageFinished = false
    private var trainerNotAnswering = false
    private var lastMode: ProbeResult.Mode? = null
    private var lastFound: List<FoundPi> = emptyList()
    private var scanCidr: String? = null
    private var modeSwitch: ModeSwitch? = null

    /** The card is up INSTEAD of the trainer page, not because someone asked for it (CardWatch). */
    private var cardStandsIn = true
    private var boardAnswers = true
    private var powerNote: String? = null
    private var powerNoteAt = 0L
    var powerDialog: AlertDialog? = null
        private set
    var powerPinMessage: String? = null
        private set
    var powerPinField: EditText? = null
        private set
    private var sheetDialog: BottomSheetDialog? = null
    private var trainerDocumentStart = false

    private val cameraLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        deliverCameraResult(result.resultCode, result.data)
    }

    /** The board page's live QR scans: one in flight. */
    private val scans = ScanRequests()
    private val scanLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        scans.finish(
            when (result.resultCode) {
                Activity.RESULT_OK -> result.data?.getStringExtra(ScanActivity.EXTRA_TEXT)
                    ?.let { ScanBridge.Outcome.Text(it) } ?: ScanBridge.Outcome.Error
                ScanActivity.RESULT_DENIED -> ScanBridge.Outcome.Denied
                ScanActivity.RESULT_ERROR -> ScanBridge.Outcome.Error
                else -> ScanBridge.Outcome.Cancel
            },
        )
    }

    private val handler = Handler(Looper.getMainLooper())
    private val modePoll: Runnable = Runnable {
        tickModePoll()
        if (currentTab == Tab.TRAINER && trainerPageFinished) {
            handler.postDelayed(modePoll, 10_000)
        }
    }

    /** While a switch is Waiting, re-poll /api/mode until Ready or Failed (ModeSwitch's 90 s grace). */
    private val switchPoll: Runnable = Runnable { tickSwitchPoll() }

    /** While the card is on screen, keep reading the board: the card is its state, not a snapshot. */
    private val cardPoll: Runnable = Runnable { tickCardPoll() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        purgeCameraPhotos(this)
        api = apiFactory()
        store = storeFactory(this)
        io = ioFactory()
        updater = updaterFactory(this, io, ::main)
        updater.onChange = { paintUpdateUi() }
        setContentView(R.layout.activity_main)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            hide(WindowInsetsCompat.Type.systemBars())
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
        // Edge-to-edge means Android no longer shrinks the window for the keyboard: the app has
        // to. Without this the keyboard lay over the page's bottom edge, where the feedback
        // screen's Send and Cancel are. The root is padded by exactly the
        // keyboard's height, so the WebView ends where the keyboard begins; 0 when it closes.
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.root)) { v, insets ->
            v.updatePadding(bottom = insets.getInsets(WindowInsetsCompat.Type.ime()).bottom)
            insets
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        bindViews()
        wireChrome()
        maybeShowFloor()
        paintUpdateUi()
        onBackPressedDispatcher.addCallback(
            this,
            object : OnBackPressedCallback(true) {
                override fun handleOnBackPressed() = onBack()
            },
        )
        start()
        updater.check()
    }

    override fun onResume() {
        super.onResume()
        if (::updater.isInitialized) updater.check()
    }

    // Leaving the app: no photo taken for a code scan stays on the tablet (none is pending then —
    // the system camera itself also puts us in the background, so a pending capture is kept).
    override fun onStop() {
        super.onStop()
        purgeCameraPhotos(this)
    }

    override fun onDestroy() {
        handler.removeCallbacksAndMessages(null)
        if (::io.isInitialized) io.shutdown()
        super.onDestroy()
    }

    fun showTab(tab: Tab) {
        currentTab = tab
        webTrainer.visibility = if (tab == Tab.TRAINER) View.VISIBLE else View.GONE
        modeCard.visibility = if (tab == Tab.MODE) View.VISIBLE else View.GONE
        scanView.visibility = View.GONE
        unreachableView.visibility = View.GONE
        if (tab != Tab.TRAINER) handler.removeCallbacks(modePoll)
        handler.removeCallbacks(cardPoll)
        if (tab == Tab.MODE) handler.postDelayed(cardPoll, CARD_POLL_MS)
    }

    /** Menu → Board mode: the user wants the card, so a healthy trainer must not take it away. */
    fun showBoardMode() {
        cardStandsIn = false
        showTab(Tab.MODE)
        if (host != null) showModeCard()
    }

    /**
     * One look at the board for the card on screen. Before 0.1.7 the card was painted once and
     * only read the board again after a press, so "trainer — detector starting or not
     * responding" stayed up long after the trainer was back, and a mode
     * changed from another device never showed. Skipped while a press is being worked on: that
     * poll owns the card then.
     */
    fun tickCardPoll() {
        if (currentTab != Tab.MODE) return
        val h = host
        val sw = modeSwitch?.state
        if (h == null || sw is SwitchState.Posting || sw is SwitchState.Waiting || sw is SwitchState.NeedsPin) {
            handler.postDelayed(cardPoll, CARD_POLL_MS)
            return
        }
        io.execute {
            val answer = api.mode(h)
            val up = (answer as? ProbeResult.Mode)?.mode == "trainer" && api.status(h) is ProbeResult.Trainer
            main {
                if (currentTab != Tab.MODE || host != h) return@main
                val now = modeSwitch?.state
                if (now is SwitchState.Posting || now is SwitchState.Waiting || now is SwitchState.NeedsPin) {
                    handler.postDelayed(cardPoll, CARD_POLL_MS)
                    return@main
                }
                when (val step = watchCard(answer, up, cardStandsIn)) {
                    CardStep.OpenTrainer -> {
                        lastMode = answer as ProbeResult.Mode
                        trainerNotAnswering = false
                        boardAnswers = true
                        loadTrainer(h, force = true)
                        showTab(Tab.TRAINER)
                    }
                    is CardStep.Show -> {
                        boardAnswers = step.answering
                        if (step.mode != null) {
                            lastMode = step.mode
                            trainerNotAnswering = step.mode.mode == "trainer" &&
                                !step.mode.starting &&
                                step.mode.reason == null &&
                                !up
                        }
                        paintCard(lastMode)
                        handler.postDelayed(cardPoll, CARD_POLL_MS)
                    }
                }
            }
        }
    }

    /** Clears the remembered board and opens the scan. About → Forget calls this. */
    fun forgetBoard() {
        store.clear()
        host = null
        pageTitle = null
        modeSwitch = null
        cardStandsIn = true
        boardAnswers = true
        trainerUrl = null
        trainerLoading = false
        trainerPageFinished = false
        trainerNotAnswering = false
        rescan()
    }

    fun submitTypedAddress(text: String) {
        val accepted = acceptTypedAddress(text)
        if (accepted == null) {
            scanError = ADDRESS_ERROR
            scanErrorView.text = scanError
            return
        }
        scanError = ""
        scanErrorView.text = ""
        store.save(RememberedPi(accepted, clock(), false, false, null))
        start()
    }

    fun pickScanRow(index: Int) {
        val found = lastFound.getOrNull(index) ?: return
        remember(found)
        start()
    }

    fun tickModePoll() {
        if (currentTab != Tab.TRAINER || !trainerPageFinished) return
        val h = host ?: return
        io.execute {
            val result = api.mode(h)
            main {
                if (currentTab != Tab.TRAINER || !trainerPageFinished) return@main
                if (result is ProbeResult.Mode && result.mode != "trainer") {
                    trainerNotAnswering = true
                    lastMode = result
                    cardStandsIn = true
                    paintCard(result)
                    showTab(Tab.MODE)
                }
            }
        }
    }

    fun tickSwitchPoll() {
        val sw = modeSwitch ?: return
        io.execute {
            val state = sw.poll()
            main { applySwitch(state) }
        }
    }

    fun sheetItems(): List<String> {
        val items = mutableListOf("Trainer", "Board mode")
        items += listOf("Rescan", "About", "Exit")
        return items
    }

    fun onTrainerMainFrameError(url: String, code: Int) {
        if (!(trainerLoading && !trainerPageFinished)) return
        // A different board URL is a stale error. A non-board URL is the page we refused to keep.
        if (url.isNotEmpty() && trainerUrl != null && url != trainerUrl && isBoardPage(url)) return
        trainerLoading = false
        trainerNotAnswering = true
        cardStandsIn = true
        paintCard(lastMode)
        showTab(Tab.MODE)
    }

    fun onTrainerPageFinished(url: String) {
        if (trainerUrl != null && url != trainerUrl) return
        trainerLoading = false
        trainerPageFinished = true
        BoardWebView.recapShimOnPageFinished(webTrainer, url, trainerDocumentStart)
        if (currentTab == Tab.TRAINER) scheduleModePoll()
    }

    fun showAbout() {
        val remembered = store.load()?.host
        findViewById<TextView>(R.id.about_version).text = "OCD Board ${BuildConfig.VERSION_NAME}"
        findViewById<TextView>(R.id.about_host).text =
            if (remembered != null) "Board $remembered" else "No board remembered"
        findViewById<TextView>(R.id.about_link).text = APK_URL
        paintUpdateUi()
        findViewById<View>(R.id.about_licences_scroll).visibility = View.GONE
        aboutView.visibility = View.VISIBLE
    }

    fun showLicences() {
        val notice = assets.open("NOTICE").bufferedReader().use { it.readText() }
        val mit = assets.open("LICENSE-MIT").bufferedReader().use { it.readText() }
        val apache = assets.open("LICENSE-APACHE").bufferedReader().use { it.readText() }
        findViewById<TextView>(R.id.about_licences_text).text = notice + "\n\n" + mit + "\n\n" + apache
        findViewById<View>(R.id.about_licences_scroll).visibility = View.VISIBLE
    }

    private fun bindViews() {
        root = findViewById(R.id.root)
        webTrainer = findViewById(R.id.web_trainer)
        modeCard = findViewById(R.id.view_mode_card)
        scanView = findViewById(R.id.view_scan)
        unreachableView = findViewById(R.id.view_unreachable)
        modeTitle = findViewById(R.id.mode_title)
        modeDetail = findViewById(R.id.mode_detail)
        scanMessage = findViewById(R.id.scan_message)
        scanRowsView = findViewById(R.id.scan_rows)
        scanAddress = findViewById(R.id.scan_address)
        scanErrorView = findViewById(R.id.scan_error)
        unreachableMessage = findViewById(R.id.unreachable_message)
        aboutView = findViewById(R.id.view_about)
        floorBanner = findViewById(R.id.floor_banner)
        updateBanner = findViewById(R.id.update_banner)
        updateBannerMessage = findViewById(R.id.update_banner_message)
        updateBannerAction = findViewById(R.id.update_banner_action)
        updateBannerDismiss = findViewById(R.id.update_banner_dismiss)
        aboutUpdateStatus = findViewById(R.id.about_update_status)
        aboutUpdateAction = findViewById(R.id.about_update_action)
        handle = findViewById(R.id.handle)
        BoardWebView.configure(
            webTrainer,
            ::onTrainerMainFrameError,
            ::onTrainerRenderGone,
            ::onFileChooser,
            ::onIntentUrl,
            ::onTrainerPageFinished,
        )
    }

    private fun wireChrome() {
        findViewById<View>(R.id.btn_trainer).setOnClickListener { pressTarget("trainer") }
        findViewById<View>(R.id.btn_autodarts).setOnClickListener { pressTarget("autodarts") }
        findViewById<View>(R.id.btn_off).setOnClickListener { pressTarget("off") }
        findViewById<View>(R.id.btn_restart).setOnClickListener { askPower("restart") }
        findViewById<View>(R.id.btn_shutdown).setOnClickListener { askPower("shutdown") }
        findViewById<View>(R.id.btn_cameras).setOnClickListener { toggleCameras() }
        findViewById<View>(R.id.scan_enter).setOnClickListener {
            submitTypedAddress(scanAddress.text?.toString().orEmpty())
        }
        findViewById<View>(R.id.unreachable_rescan).setOnClickListener { rescan() }
        findViewById<View>(R.id.unreachable_enter).setOnClickListener { showScanForEntry() }
        // Always visible: it used to fade out after 4 s while staying tappable.
        handle.setOnClickListener { showSheet() }
        findViewById<View>(R.id.about_version).setOnClickListener {
            if (updater.enabled) updater.checkNow()
        }
        aboutUpdateAction.setOnClickListener { onUpdateActionClick() }
        updateBannerAction.setOnClickListener { onUpdateActionClick() }
        updateBannerDismiss.setOnClickListener {
            val code = when (val s = updater.state) {
                is UpdateState.Available -> s.m.versionCode
                is UpdateState.Ready -> s.m.versionCode
                is UpdateState.Failed -> s.m.versionCode
                else -> 0L
            }
            if (code > 0L) dismissedUpdateCode = code
            paintUpdateUi()
        }
        findViewById<View>(R.id.about_licences).setOnClickListener { showLicences() }
        findViewById<View>(R.id.about_forget).setOnClickListener {
            aboutView.visibility = View.GONE
            forgetBoard()
        }
        findViewById<View>(R.id.about_close).setOnClickListener {
            aboutView.visibility = View.GONE
        }
    }

    private fun start() {
        io.execute {
            val facts = networkFactory(this@MainActivity)
            if (!facts.onWifi) {
                main { showNotOnWifi() }
                return@execute
            }
            val remembered = store.load()
            if (remembered == null) {
                main { beginScan(facts.subnet) }
                return@execute
            }
            val h = remembered.host
            val mode = api.mode(h)
            val trainerUp = api.status(h) is ProbeResult.Trainer
            val page = api.page(h) as? ProbeResult.Page
            val landing = decideLaunch(remembered, true, mode, trainerUp)
            main {
                host = h
                pageTitle = page?.title
                applyLanding(h, landing, mode as? ProbeResult.Mode)
            }
        }
    }

    private fun applyLanding(h: String, landing: Landing, mode: ProbeResult.Mode?) {
        when (landing) {
            Landing.TrainerPage -> {
                lastMode = mode
                trainerNotAnswering = false
                loadTrainer(h, force = false)
                showTab(Tab.TRAINER)
            }
            is Landing.ModeCard -> {
                lastMode = landing.mode
                trainerNotAnswering = false
                cardStandsIn = true
                boardAnswers = true
                showModeCard()
            }
            is Landing.Unreachable -> showUnreachable(landing.host)
            Landing.NeedScan -> beginScan(networkFactory(this).subnet)
            Landing.NotOnWifi -> showNotOnWifi()
        }
    }

    private fun showModeCard() {
        showTab(Tab.MODE)
        paintCard(lastMode)
    }

    /**
     * Shut the Pi down or restart it. Always asks first: a shut-down board
     * only comes back by cutting and restoring its power, and a game in progress is gone.
     */
    private fun askPower(action: String) {
        if (host == null) return
        val shutdown = action == "shutdown"
        powerDialog = AlertDialog.Builder(this)
            .setTitle(if (shutdown) "Shut down the board?" else "Restart the board?")
            .setMessage(
                if (shutdown) {
                    "The Pi switches off. To start it again you have to cut its power and " +
                        "plug it back in. A game in progress is lost."
                } else {
                    "The Pi restarts and is back in about a minute. A game in progress is lost."
                },
            )
            .setPositiveButton(if (shutdown) "Shut down" else "Restart") { _, _ -> confirmPower(action) }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun pinWords(action: String): String = if (action == "shutdown") PowerWords.TURN_OFF else PowerWords.RESTART

    /** A PIN board: a numeric field, 4 to 6 digits, then the same power action again with the PIN. */
    private fun askPowerPin(action: String, message: String) {
        if (host == null) return
        val shutdown = action == "shutdown"
        val field = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
            filters = arrayOf(InputFilter.LengthFilter(6))
            hint = "PIN"
            setBackgroundResource(R.drawable.bg_field)
            setPadding(24, 16, 24, 16)
        }
        powerPinMessage = message
        powerPinField = field
        val shown = AlertDialog.Builder(this)
            .setTitle(if (shutdown) "Shut down the board?" else "Restart the board?")
            .setMessage(message)
            .setView(field)
            .setPositiveButton(if (shutdown) "Shut down" else "Restart") { _, _ ->
                confirmPower(action, field.text?.toString())
            }
            .setNegativeButton("Cancel", null)
            .show()
        val previous = powerDialog
        powerDialog = shown
        if (previous != null && previous !== shown) previous.dismiss()
    }

    /** A PIN board: a numeric field, 4 to 6 digits, then the same mode switch again with the PIN. */
    private fun askModePin(target: String, message: String) {
        if (host == null) return
        val field = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
            filters = arrayOf(InputFilter.LengthFilter(6))
            hint = "PIN"
            setBackgroundResource(R.drawable.bg_field)
            setPadding(24, 16, 24, 16)
        }
        powerPinMessage = message
        powerPinField = field
        val shown = AlertDialog.Builder(this)
            .setTitle("Switch modes?")
            .setMessage(message)
            .setView(field)
            .setPositiveButton("Switch") { _, _ ->
                confirmMode(target, field.text?.toString())
            }
            .setNegativeButton("Cancel", null)
            .show()
        val previous = powerDialog
        powerDialog = shown
        if (previous != null && previous !== shown) previous.dismiss()
    }

    /** The one POST of a PIN-protected mode switch. A PIN, when the board asked for one, goes with it. */
    fun confirmMode(target: String, pin: String? = null) {
        if (host == null) return
        if (pin != null) {
            val offered = pin.trim()
            if (!offered.matches(Regex("^[0-9]{4,6}$"))) {
                askModePin(target, PowerWords.FORM)
                return
            }
            pressMode(target, offered)
            return
        }
        pressMode(target, null)
    }

    /** The one POST of a confirmed power button. A PIN, when the board asked for one, goes with it. */
    fun confirmPower(action: String, pin: String? = null) {
        val h = host ?: return
        if (pin != null) {
            val offered = pin.trim()
            if (!offered.matches(Regex("^[0-9]{4,6}$"))) {
                askPowerPin(action, PowerWords.FORM)
                return
            }
            postPower(h, action, offered)
            return
        }
        postPower(h, action, null)
    }

    private fun postPower(host: String, action: String, pin: String?) {
        io.execute {
            val result = api.postPower(host, action, pin = pin)
            main {
                when (result) {
                    is PowerPost.NeedsAdmin -> askPowerPin(action, pinWords(action))
                    is PowerPost.WrongPin -> askPowerPin(action, PowerWords.WRONG)
                    is PowerPost.Wait -> {
                        val previous = powerDialog
                        powerDialog = null
                        previous?.dismiss()
                        showPowerNote(action, result.detail, accepted = false)
                    }
                    PowerPost.Accepted -> showPowerNote(
                        action,
                        if (action == "shutdown") {
                            "Shutting down — wait about 20 seconds before cutting the power"
                        } else {
                            "Restarting — the board is back in about a minute"
                        },
                        accepted = true,
                    )
                    PowerPost.Busy -> showPowerNote(
                        action,
                        "The board is switching modes — try again in a moment",
                        accepted = false,
                    )
                    PowerPost.Unsupported -> showPowerNote(
                        action,
                        "This board cannot do that yet — update its software first",
                        accepted = false,
                    )
                    is PowerPost.Failed -> showPowerNote(
                        action,
                        "The board did not take that: " + result.detail,
                        accepted = false,
                    )
                }
            }
        }
    }

    private fun showPowerNote(action: String, text: String, accepted: Boolean) {
        powerNote = text
        powerNoteAt = clock()
        // a board that is going down is not one whose trainer page should pop up again
        if (accepted) cardStandsIn = action == "restart"
        paintCard(lastMode)
        showTab(Tab.MODE)
    }

    /** The cameras button (camera standby): off, or on again. No confirm — it never costs a game:
     *  the trainer refuses "off" while one is on, and "on" only opens the cameras. */
    fun toggleCameras() {
        val h = host ?: return
        val want = ModeCard.camerasTarget(lastMode)
        io.execute {
            val result = api.postCameras(h, want)
            main {
                powerNote = when (result) {
                    CamerasPost.Ok -> if (want == "asleep") "Cameras off" else "Cameras starting…"
                    is CamerasPost.Refused -> "Not now: " + result.detail
                    CamerasPost.Unsupported -> "This board cannot do that yet — update its software first"
                    is CamerasPost.Failed -> "The board did not take that: " + result.detail
                }
                powerNoteAt = clock()
                paintCard(lastMode)
            }
        }
    }

    private fun paintCard(mode: ProbeResult.Mode?, failed: String? = null) {
        if (powerNote != null && clock() - powerNoteAt > POWER_NOTE_MS) powerNote = null
        @Suppress("NAME_SHADOWING")
        val failed = failed ?: powerNote
        val (title, detail) = ModeCard.lines(mode, trainerNotAnswering, failed, boardAnswers)
        modeTitle.text = title
        modeDetail.text = detail
        cardText = ModeCard.text(mode, trainerNotAnswering, failed, boardAnswers)
        findViewById<Button>(R.id.btn_trainer).text = ModeCard.button("trainer", mode)
        findViewById<Button>(R.id.btn_autodarts).text = ModeCard.button("autodarts", mode)
        findViewById<Button>(R.id.btn_off).text = ModeCard.button("off", mode)
        val cams = findViewById<Button>(R.id.btn_cameras)
        val camsLabel = ModeCard.camerasButton(mode)
        cams.visibility = if (camsLabel != null && boardAnswers) View.VISIBLE else View.GONE
        cams.text = camsLabel ?: ""
        cams.isEnabled = mode?.cameras != "waking"
    }

    private fun loadTrainer(h: String, force: Boolean) {
        val url = "http://$h:8788/"
        if (!force && trainerUrl == url && (trainerPageFinished || trainerLoading)) return
        host = h
        trainerUrl = url
        trainerLoading = true
        trainerPageFinished = false
        trainerLoadCount += 1
        trainerDocumentStart = BoardWebView.installRecapShim(webTrainer, url)
        ScanBridge.install(webTrainer, url, ::onScanRequest)
        webTrainer.loadUrl(url)
    }

    private fun pressTarget(target: String) {
        pressMode(target, null)
    }

    private fun pressMode(target: String, pin: String?) {
        val h = host ?: return
        if (modeSwitch == null) modeSwitch = ModeSwitch(api, h, clock)
        // Trainer: the card now waits for it. Autodarts / Off: the user chose a mode to stay in.
        cardStandsIn = target == "trainer"
        showTab(Tab.MODE)
        io.execute {
            val state = modeSwitch!!.press(target, pin)
            main { applySwitch(state) }
        }
    }

    private fun applySwitch(state: SwitchState) {
        handler.removeCallbacks(switchPoll)
        if (state is SwitchState.Waiting) handler.postDelayed(switchPoll, SWITCH_POLL_MS)
        when (state) {
            is SwitchState.Ready -> {
                if (state.target == "trainer") {
                    trainerNotAnswering = false
                    lastMode = ProbeResult.Mode("trainer", true, false, null)
                    val h = host ?: return
                    loadTrainer(h, force = true)
                    showTab(Tab.TRAINER)
                } else {
                    lastMode = ProbeResult.Mode(state.target, true, false, null)
                    trainerNotAnswering = false
                    paintCard(lastMode)
                    showTab(Tab.MODE)
                }
            }
            is SwitchState.Failed -> {
                paintCard(lastMode, state.reason)
                showTab(Tab.MODE)
            }
            is SwitchState.Waiting -> {
                val reason = state.reason
                paintCard(lastMode?.copy(reason = reason ?: lastMode?.reason) ?: lastMode, null)
                if (reason != null && modeDetail.text.isNullOrBlank()) modeDetail.text = reason
                showTab(Tab.MODE)
            }
            is SwitchState.NeedsPin -> {
                paintCard(lastMode)
                showTab(Tab.MODE)
                askModePin(state.target, state.message)
            }
            else -> paintCard(lastMode)
        }
    }

    private fun beginScan(subnet: Subnet?) {
        if (subnet == null) {
            showScanForEntry()
            scanMessage.text = NOT_ON_WIFI
            return
        }
        scanCidr = subnet.cidr
        showScanProgress(subnet.cidr)
        io.execute {
            val found = scan(subnet, api, executor = io)
            main { presentScan(subnet.cidr, found) }
        }
    }

    private fun rescan() {
        io.execute {
            val facts = networkFactory(this@MainActivity)
            if (!facts.onWifi) {
                main { showNotOnWifi() }
                return@execute
            }
            main { beginScan(facts.subnet) }
        }
    }

    private fun showScanProgress(cidr: String) {
        showScanChrome()
        scanMessage.text = "Scanning $cidr…"
        scanRows = emptyList()
        lastFound = emptyList()
        scanRowsView.removeAllViews()
    }

    private fun presentScan(cidr: String, found: List<FoundPi>) {
        val ordered = found.sortedBy { ipToInt(it.host) }
        lastFound = ordered
        scanCidr = cidr
        if (ordered.size == 1) {
            pickScanRow(0)
            return
        }
        scanRows = ordered.map { rowLabel(it) }
        showScanChrome()
        scanRowsView.removeAllViews()
        scanMessage.text = if (ordered.isEmpty()) {
            "No board found on $cidr — is the Pi on this Wi-Fi? Enter address"
        } else {
            "Scanning $cidr…"
        }
        ordered.forEachIndexed { index, pi ->
            val row = TextView(this)
            row.text = rowLabel(pi)
            row.setTextColor(0xFFF2F2F2.toInt())
            row.textSize = 18f
            row.setPadding(0, 16, 0, 16)
            row.setOnClickListener { pickScanRow(index) }
            scanRowsView.addView(row)
        }
    }

    private fun rowLabel(pi: FoundPi): String = if (pi.trainer != null) "${pi.host} · trainer ${pi.trainer.version}" else pi.host

    private fun remember(found: FoundPi) {
        host = found.host
        pageTitle = found.page?.title
        store.save(
            RememberedPi(
                host = found.host,
                savedAt = clock(),
                hasSwitch = found.mode != null,
                hasTrainer = found.trainer != null,
                pageTitle = found.page?.title,
            ),
        )
    }

    private fun showUnreachable(addr: String) {
        host = addr
        currentTab = Tab.MODE
        webTrainer.visibility = View.GONE
        modeCard.visibility = View.GONE
        scanView.visibility = View.GONE
        unreachableView.visibility = View.VISIBLE
        unreachableMessage.text = "Board not reachable at $addr — Rescan · Enter address"
    }

    private fun showNotOnWifi() {
        showScanChrome()
        scanMessage.text = NOT_ON_WIFI
        scanRows = emptyList()
        scanRowsView.removeAllViews()
    }

    private fun showScanForEntry() {
        showScanChrome()
        if (scanMessage.text.isNullOrBlank()) {
            scanMessage.text = scanCidr?.let { "No board found on $it — is the Pi on this Wi-Fi? Enter address" }
                ?: "Enter the board's address on this Wi-Fi"
        }
    }

    private fun showScanChrome() {
        webTrainer.visibility = View.GONE
        modeCard.visibility = View.GONE
        unreachableView.visibility = View.GONE
        scanView.visibility = View.VISIBLE
    }

    private fun showSheet() {
        val items = mutableListOf<Pair<String, () -> Unit>>()
        items += "Trainer" to { showTrainerFromSheet() }
        items += "Board mode" to { showBoardMode() }
        items += "Rescan" to { rescan() }
        items += "About" to { showAbout() }
        items += "Exit" to { finish() }
        val sheet = Sheet(this, items)
        sheetDialog = sheet.dialog
        sheet.show()
    }

    private fun showTrainerFromSheet() {
        val h = host ?: return
        if (trainerUrl != "http://$h:8788/" || (!trainerPageFinished && !trainerLoading)) {
            loadTrainer(h, force = false)
        }
        showTab(Tab.TRAINER)
    }

    private fun onBack() {
        if (::aboutView.isInitialized && aboutView.visibility == View.VISIBLE) {
            aboutView.visibility = View.GONE
            return
        }
        val sheetOpen = sheetDialog?.isShowing == true
        val web = when (currentTab) {
            Tab.TRAINER -> webTrainer
            Tab.MODE -> null
        }
        when (back(sheetOpen, web?.canGoBack() == true)) {
            BackAction.CLOSE_SHEET -> sheetDialog?.dismiss()
            BackAction.WEB_BACK -> web?.goBack()
            BackAction.OPEN_SHEET -> showSheet()
        }
    }

    private fun onFileChooser(cb: ValueCallback<Array<Uri>>): Boolean {
        cameraChooser(this, cameraLauncher, cb)
        return true
    }

    /** The board's page asked for a live scan: the scanner opens; its answer goes back to the page. */
    private fun onScanRequest(id: String, reply: (String) -> Unit) {
        scans.start(id, reply)
        try {
            scanLauncher.launch(Intent(this, ScanActivity::class.java))
        } catch (_: Exception) {
            scans.finish(ScanBridge.Outcome.Error)
        }
    }

    private fun onIntentUrl(url: String): Boolean {
        val intent = IntentPolicy.safeIntent(url) ?: return false
        return try {
            startActivity(intent)
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun onTrainerRenderGone(dead: WebView) {
        val url = trainerUrl
        val h = host
        dead.id = View.NO_ID
        val fresh = BoardWebView.create(
            this,
            ::onTrainerMainFrameError,
            ::onTrainerRenderGone,
            ::onFileChooser,
            ::onIntentUrl,
            ::onTrainerPageFinished,
        )
        fresh.id = R.id.web_trainer
        root.addView(
            fresh,
            0,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT,
            ),
        )
        webTrainer = fresh
        if (h != null && url != null) loadTrainer(h, force = true)
        fresh.visibility = if (currentTab == Tab.TRAINER) View.VISIBLE else View.GONE
    }

    private fun maybeShowFloor() {
        val prefs = getSharedPreferences(NOTICES, MODE_PRIVATE)
        if (prefs.getBoolean(FLOOR_SHOWN, false)) return
        val installed = try {
            WebViewCompat.getCurrentWebViewPackage(this)
        } catch (_: Throwable) {
            null
        }
        val message = WebViewFloor.check(installed?.packageName, installed?.versionName) ?: return
        findViewById<TextView>(R.id.floor_message).text = message
        floorBanner.visibility = View.VISIBLE
        findViewById<View>(R.id.floor_dismiss).setOnClickListener {
            prefs.edit().putBoolean(FLOOR_SHOWN, true).commit()
            floorBanner.visibility = View.GONE
        }
    }

    private fun onUpdateActionClick() {
        when (updater.state) {
            is UpdateState.Available, is UpdateState.Failed -> updater.start()
            is UpdateState.Ready -> updater.install()
            is UpdateState.Downloading -> Unit
            UpdateState.None -> updater.checkNow()
        }
    }

    private fun paintUpdateUi() {
        if (!::updater.isInitialized || !updater.enabled) {
            updateBanner.visibility = View.GONE
            aboutUpdateStatus.visibility = View.GONE
            aboutUpdateAction.visibility = View.GONE
            return
        }
        val state = updater.state
        val note = updater.note
        aboutUpdateStatus.visibility = View.VISIBLE
        aboutUpdateAction.visibility = View.VISIBLE
        when (state) {
            UpdateState.None -> {
                updateBanner.visibility = View.GONE
                aboutUpdateStatus.text = when (note) {
                    CheckNote.CHECKING -> "Checking for updates…"
                    CheckNote.UP_TO_DATE -> "Up to date"
                    CheckNote.OFFLINE -> "Could not check for updates"
                    CheckNote.AVAILABLE -> "Update available"
                    null -> "Updates from ${BuildConfig.UPDATE_BASE_URL}"
                }
                aboutUpdateAction.text = "Check for updates"
                aboutUpdateAction.isEnabled = note != CheckNote.CHECKING
            }
            is UpdateState.Available -> {
                val label = "OCD Board ${state.m.versionName} available"
                aboutUpdateStatus.text = label
                aboutUpdateAction.text = "Update to ${state.m.versionName}"
                aboutUpdateAction.isEnabled = true
                if (dismissedUpdateCode == state.m.versionCode) {
                    updateBanner.visibility = View.GONE
                } else {
                    updateBannerMessage.text = label
                    updateBannerAction.text = "Update"
                    updateBannerAction.isEnabled = true
                    updateBannerDismiss.visibility = View.VISIBLE
                    updateBanner.visibility = View.VISIBLE
                }
            }
            is UpdateState.Downloading -> {
                val pct = if (state.total > 0) ((state.done * 100) / state.total).toInt().coerceIn(0, 100) else 0
                val label = "Downloading OCD Board ${state.m.versionName} — $pct %"
                aboutUpdateStatus.text = label
                aboutUpdateAction.text = "Downloading ($pct %)"
                aboutUpdateAction.isEnabled = false
                updateBannerMessage.text = label
                updateBannerAction.text = "$pct %"
                updateBannerAction.isEnabled = false
                updateBannerDismiss.visibility = View.GONE
                updateBanner.visibility = View.VISIBLE
            }
            is UpdateState.Ready -> {
                val label = "OCD Board ${state.m.versionName} is ready to install"
                aboutUpdateStatus.text = label
                aboutUpdateAction.text = "Install ${state.m.versionName}"
                aboutUpdateAction.isEnabled = true
                if (dismissedUpdateCode == state.m.versionCode) {
                    updateBanner.visibility = View.GONE
                } else {
                    updateBannerMessage.text = label
                    updateBannerAction.text = "Install"
                    updateBannerAction.isEnabled = true
                    updateBannerDismiss.visibility = View.VISIBLE
                    updateBanner.visibility = View.VISIBLE
                }
            }
            is UpdateState.Failed -> {
                val label = "Update failed: ${state.reason}"
                aboutUpdateStatus.text = label
                aboutUpdateAction.text = "Try again"
                aboutUpdateAction.isEnabled = true
                if (dismissedUpdateCode == state.m.versionCode) {
                    updateBanner.visibility = View.GONE
                } else {
                    updateBannerMessage.text = label
                    updateBannerAction.text = "Retry"
                    updateBannerAction.isEnabled = true
                    updateBannerDismiss.visibility = View.VISIBLE
                    updateBanner.visibility = View.VISIBLE
                }
            }
        }
    }

    private fun scheduleModePoll() {
        handler.removeCallbacks(modePoll)
        handler.postDelayed(modePoll, 10_000)
    }

    private fun main(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) block() else runOnUiThread(block)
    }

    companion object {
        const val SWITCH_POLL_MS = 1_500L
        const val CARD_POLL_MS = 3_000L
        const val POWER_NOTE_MS = 180_000L
        var apiFactory: () -> PiApi = { PiClient() }
        var storeFactory: (Context) -> RememberedStore = { PrefsRememberedStore(it) }
        var networkFactory: (Context) -> NetworkFacts = { readNetwork(it) }
        var ioFactory: () -> ExecutorService = { Executors.newCachedThreadPool() }
        var updaterFactory: (Context, ExecutorService, (() -> Unit) -> Unit) -> UpdateController = { ctx, exec, main ->
            UpdateController(
                AndroidUpdatePlatform(ctx),
                UpdateDownloader(BuildConfig.UPDATE_BASE_URL),
                exec,
                main,
            )
        }
        var clock: () -> Long = { System.currentTimeMillis() }

        fun resetFactories() {
            apiFactory = { PiClient() }
            storeFactory = { PrefsRememberedStore(it) }
            networkFactory = { readNetwork(it) }
            ioFactory = { Executors.newCachedThreadPool() }
            updaterFactory = { ctx, exec, main ->
                UpdateController(
                    AndroidUpdatePlatform(ctx),
                    UpdateDownloader(BuildConfig.UPDATE_BASE_URL),
                    exec,
                    main,
                )
            }
            clock = { System.currentTimeMillis() }
        }

        private const val NOT_ON_WIFI = "Connect the tablet to the board's Wi-Fi first"
        private const val ADDRESS_ERROR = "Enter the board's address on this Wi-Fi, e.g. 192.168.0.10"
        private const val APK_URL = "https://ocdarts.com/ocd/ocd-board.apk"
        private const val NOTICES = "ocd_board_notices"
        private const val FLOOR_SHOWN = "webview_floor_shown"
    }
}

internal fun readNetwork(ctx: Context): NetworkFacts {
    return try {
        val cm = ctx.getSystemService(ConnectivityManager::class.java) ?: return NetworkFacts(false, null)
        val network = cm.activeNetwork ?: return NetworkFacts(false, null)
        val caps = cm.getNetworkCapabilities(network) ?: return NetworkFacts(false, null)
        if (!caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return NetworkFacts(false, null)
        val link = cm.getLinkProperties(network) ?: return NetworkFacts(true, null)
        val ipv4 = link.linkAddresses.firstOrNull { it.address is Inet4Address } ?: return NetworkFacts(true, null)
        val ip = ipv4.address.hostAddress ?: return NetworkFacts(true, null)
        val prefix = ipv4.prefixLength
        val narrowed = if (prefix < 22) 22 else prefix
        NetworkFacts(true, Subnet(ip, narrowed))
    } catch (_: Exception) {
        NetworkFacts(false, null)
    }
}
