package org.opendart.board.ui

import android.content.pm.ActivityInfo
import android.os.Looper
import android.view.View
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.TextView
import java.util.concurrent.AbstractExecutorService
import java.util.concurrent.ExecutorService
import java.util.concurrent.TimeUnit
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.opendart.board.R
import org.opendart.board.net.ModePost
import org.opendart.board.net.PiApi
import org.opendart.board.net.PowerPost
import org.opendart.board.net.PowerWords
import org.opendart.board.net.ProbeResult
import org.opendart.board.net.Subnet
import org.opendart.board.record.RecordActivity
import org.opendart.board.state.MemoryRememberedStore
import org.opendart.board.state.RememberedPi
import org.opendart.board.ui.MainActivity.Tab
import org.opendart.board.update.UpdateController
import org.opendart.board.update.UpdateDownloader
import org.opendart.board.update.UpdateManifest
import org.opendart.board.update.UpdatePlatform
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28])
class MainActivityTest {
    private lateinit var store: MemoryRememberedStore
    private lateinit var api: ActivityApi

    @Before fun setUp() {
        store = MemoryRememberedStore()
        api = ActivityApi()
        MainActivity.apiFactory = { api }
        MainActivity.storeFactory = { store }
        MainActivity.networkFactory = { NetworkFacts(true, Subnet("192.168.1.1", 24)) }
        MainActivity.ioFactory = { directExecutor() }
        MainActivity.updaterFactory = { ctx, exec, main ->
            UpdateController(
                object : UpdatePlatform {
                    override val installedCode: Long = 16
                    override val updateDir = java.io.File(ctx.cacheDir, "updates")
                    override fun now(): Long = 1_700_000_000_000
                    override fun sameSigner(apk: java.io.File): Boolean = true
                    override fun canInstall(): Boolean = true
                    override fun askInstallPermission() = Unit
                    override fun install(apk: java.io.File) = Unit
                },
                UpdateDownloader(""),
                exec,
                main,
            )
        }
        MainActivity.clock = { 1_700_000_000_000 }
    }

    @After fun tearDown() {
        MainActivity.resetFactories()
    }

    // the keyboard covered the feedback screen's Send and Cancel. Edge-to-edge
    // stops Android from shrinking the window for it, so the app pads its root by the keyboard's
    // height (the WebView then ends where the keyboard begins) and drops the padding when it closes.
    @Config(sdk = [30])
    @Test
    fun the_keyboard_pushes_the_page_up_instead_of_covering_it() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, "Dart Room"))
        api.modeResult = trainerHealthy
        api.trainerUp = true
        val a = launch()
        val root = a.findViewById<View>(R.id.root)
        fun keyboard(px: Int) = androidx.core.view.WindowInsetsCompat.Builder()
            .setInsets(androidx.core.view.WindowInsetsCompat.Type.ime(), androidx.core.graphics.Insets.of(0, 0, 0, px))
            .build()
        androidx.core.view.ViewCompat.dispatchApplyWindowInsets(root, keyboard(612))
        assertEquals(612, root.paddingBottom)
        androidx.core.view.ViewCompat.dispatchApplyWindowInsets(root, keyboard(0))
        assertEquals(0, root.paddingBottom)
    }

    // the menu button is always visible. It used to fade to alpha 0 after 4 s
    // while staying tappable, and came back only on a touch in a 24 dp edge strip narrower than it.
    @Test fun the_menu_button_stays_visible_and_opens_the_menu() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, "Dart Room"))
        api.modeResult = trainerHealthy
        api.trainerUp = true
        val a = launch()
        org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(10))
        val handle = a.findViewById<android.view.View>(R.id.handle)
        assertEquals(android.view.View.VISIBLE, handle.visibility)
        assertEquals(1f, handle.alpha)
        assertTrue(handle.performClick())
    }

    @Test fun remembered_pi_in_trainer_mode_shows_the_trainer_page_and_posts_nothing() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, "Dart Room"))
        api.modeResult = trainerHealthy
        api.trainerUp = true
        val a = launch()
        assertEquals(Tab.TRAINER, a.currentTab)
        assertEquals("http://192.168.0.10:8788/", a.trainerUrl)
        assertEquals(0, api.posts)
        assertEquals(1, a.trainerLoadCount)
    }

    // The board's recorder runs in the app; any other https address still goes to a browser.
    @Test fun the_boards_recorder_opens_in_the_app_and_nothing_else_does() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, "Dart Room"))
        api.modeResult = trainerHealthy
        api.trainerUp = true
        val a = launch()
        val client = shadowOf(a.webTrainer).webViewClient
        val recorder = "https://192.168.0.10:8789/?k=abc#Ann"
        assertTrue(client.shouldOverrideUrlLoading(a.webTrainer, recorder))
        val opened = shadowOf(a).nextStartedActivity
        assertEquals(RecordActivity::class.java.name, opened.component?.className)
        assertEquals(recorder, opened.getStringExtra(RecordActivity.EXTRA_URL))
        assertTrue(client.shouldOverrideUrlLoading(a.webTrainer, "https://192.168.0.11:8789/?k=abc"))
        assertEquals(android.content.Intent.ACTION_VIEW, shadowOf(a).nextStartedActivity.action)
    }

    @Test fun remembered_pi_in_autodarts_shows_the_mode_card_with_a_trainer_button() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        val a = launch()
        assertEquals(Tab.MODE, a.currentTab)
        assertTrue(a.cardText.contains("Autodarts"))
        assertTrue(a.findViewById<Button>(R.id.btn_trainer).isEnabled)
        assertEquals(0, api.posts)
    }

    @Test fun pressing_trainer_posts_once_and_opens_the_trainer_page_when_ready() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        val a = launch()
        a.findViewById<Button>(R.id.btn_trainer).performClick()
        assertEquals(1, api.posts)
        assertEquals(0, a.trainerLoadCount)
        // Nothing calls tickSwitchPoll by hand: the activity must schedule it itself while Waiting
        // (0.1.0/0.1.1 never did, so the card hung forever after the POST answered "starting").
        api.modeResult = ProbeResult.Mode("trainer", false, true, "detector starting or not responding")
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.SWITCH_POLL_MS))
        assertEquals(Tab.MODE, a.currentTab)
        api.modeResult = ProbeResult.Mode("trainer", false, false, null)
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.SWITCH_POLL_MS))
        assertEquals(Tab.TRAINER, a.currentTab)
        assertEquals(1, a.trainerLoadCount)
        assertEquals(1, api.posts)
    }

    // a card stuck on "trainer — detector starting or
    // not responding" had read the board once and only looked again after a press.
    @Test fun the_card_opens_the_trainer_by_itself_once_a_restarting_trainer_answers() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        // the trainer was restarted by an update, not by a switch: the mode switch says trainer,
        // not starting, and nothing answers on the trainer's port yet
        api.modeResult = ProbeResult.Mode("trainer", false, false, "detector starting or not responding")
        api.trainerUp = false
        val a = launch()
        assertEquals(Tab.MODE, a.currentTab)
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.CARD_POLL_MS))
        assertEquals(Tab.MODE, a.currentTab)
        api.modeResult = trainerHealthy
        api.trainerUp = true
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.CARD_POLL_MS))
        assertEquals(Tab.TRAINER, a.currentTab)
        assertEquals(1, a.trainerLoadCount)
        assertEquals(0, api.posts)
    }

    @Test fun the_card_follows_a_mode_change_made_somewhere_else() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        val a = launch()
        assertTrue(a.cardText.contains("Autodarts"))
        assertEquals("Autodarts (current)", a.findViewById<Button>(R.id.btn_autodarts).text.toString())
        api.modeResult = ProbeResult.Mode("off", true, false, "board is off")
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.CARD_POLL_MS))
        assertTrue(a.cardText, a.cardText.contains("Off"))
        assertEquals("Off (current)", a.findViewById<Button>(R.id.btn_off).text.toString())
        assertEquals("Autodarts", a.findViewById<Button>(R.id.btn_autodarts).text.toString())
        api.modeResult = ProbeResult.None
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.CARD_POLL_MS))
        assertTrue(a.cardText, a.cardText.contains("not answering"))
        assertEquals(Tab.MODE, a.currentTab)
        assertEquals(0, api.posts)
    }

    @Test fun a_card_opened_from_the_menu_does_not_jump_back_to_a_healthy_trainer() {
        val a = launchTrainer()
        a.showBoardMode()
        assertEquals(Tab.MODE, a.currentTab)
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.CARD_POLL_MS * 3))
        assertEquals(Tab.MODE, a.currentTab)
        assertEquals("Trainer (current)", a.findViewById<Button>(R.id.btn_trainer).text.toString())
        assertEquals(0, api.posts)
    }

    @Test fun shutting_the_board_down_asks_first_and_posts_once_when_confirmed() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        val a = launch()
        a.findViewById<Button>(R.id.btn_shutdown).performClick()
        assertTrue(a.powerDialog!!.isShowing)
        assertEquals(emptyList<String>(), api.powerPosts) // nothing until the answer is yes
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_NEGATIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(emptyList<String>(), api.powerPosts)

        a.findViewById<Button>(R.id.btn_shutdown).performClick()
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf("shutdown"), api.powerPosts)
        assertTrue(a.cardText, a.cardText.contains("Shutting down"))
        assertEquals(0, api.posts) // never a mode switch

        // the board goes away: the card says so and keeps the note; it does not open anything
        api.modeResult = ProbeResult.None
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(MainActivity.CARD_POLL_MS))
        assertEquals(Tab.MODE, a.currentTab)
        assertTrue(a.cardText, a.cardText.contains("not answering") && a.cardText.contains("Shutting down"))
    }

    @Test fun restart_posts_restart_and_an_old_board_says_it_needs_an_update() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        val a = launch()
        a.findViewById<Button>(R.id.btn_restart).performClick()
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf("restart"), api.powerPosts)
        assertTrue(a.cardText, a.cardText.contains("Restarting"))

        api.powerResult = PowerPost.Unsupported
        a.confirmPower("shutdown")
        shadowOf(Looper.getMainLooper()).idle()
        assertTrue(a.cardText, a.cardText.contains("update its software"))
    }

    @Test
    fun `a pin board asks for the pin before it turns the board off`() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        api.powerResult = PowerPost.NeedsAdmin("An admin approves this: enter your PIN.")
        val a = launch()
        a.findViewById<Button>(R.id.btn_shutdown).performClick()
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.TURN_OFF, a.powerPinMessage)
        assertTrue(a.powerDialog!!.isShowing)
        assertEquals(listOf("shutdown"), api.powerPosts)
        assertEquals(listOf<String?>(null), api.powerPins)

        a.powerPinField!!.setText("2580")
        api.powerResult = PowerPost.WrongPin(PowerWords.WRONG)
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.WRONG, a.powerPinMessage)
        assertEquals(listOf<String?>(null, "2580"), api.powerPins)

        a.powerPinField!!.setText("12")
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.FORM, a.powerPinMessage)
        assertEquals(listOf<String?>(null, "2580"), api.powerPins)

        a.powerPinField!!.setText("2580")
        api.powerResult = PowerPost.Wait("Wrong PIN. Try again in 45 seconds.", 45)
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertTrue(a.cardText, a.cardText.contains("Wrong PIN. Try again in 45 seconds."))
        assertTrue(a.powerDialog?.isShowing != true)

        api.powerResult = PowerPost.NeedsAdmin("An admin approves this: enter your PIN.")
        a.findViewById<Button>(R.id.btn_restart).performClick()
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.RESTART, a.powerPinMessage)
    }

    @Test
    fun `a pin board asks for the pin before it switches modes`() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        api.postResult = ModePost.NeedsAdmin("An admin approves this: enter your PIN.")
        val a = launch()
        a.findViewById<Button>(R.id.btn_trainer).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.SWITCH, a.powerPinMessage)
        assertTrue(a.powerDialog!!.isShowing)
        assertEquals(1, api.posts)
        assertEquals(listOf<String?>(null), api.modePins)

        a.powerPinField!!.setText("2580")
        api.postResult = ModePost.WrongPin(PowerWords.WRONG)
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.WRONG, a.powerPinMessage)
        assertEquals(listOf<String?>(null, "2580"), api.modePins)

        a.powerPinField!!.setText("12")
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.FORM, a.powerPinMessage)
        assertEquals(listOf<String?>(null, "2580"), api.modePins)

        a.powerPinField!!.setText("2580")
        api.postResult = ModePost.Wait("Wrong PIN. Try again in 45 seconds.", 45)
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertTrue(a.cardText, a.cardText.contains("Wrong PIN. Try again in 45 seconds."))
        assertTrue(a.powerDialog?.isShowing != true)

        api.postResult = ModePost.NeedsAdmin("An admin approves this: enter your PIN.")
        a.findViewById<Button>(R.id.btn_off).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(PowerWords.SWITCH, a.powerPinMessage)
        a.powerPinField!!.setText("2580")
        api.postResult = ModePost.Ok(ProbeResult.Mode("off", true, false, "board is off"))
        a.powerDialog!!.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf<String?>(null, "2580", "2580", null, "2580"), api.modePins)
        assertEquals(Tab.MODE, a.currentTab)
        assertTrue(a.cardText, a.cardText.contains("Off"))
    }

    @Test fun unreachable_remembered_pi_names_the_address_and_offers_rescan_and_enter_address() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = ProbeResult.None
        val a = launch()
        assertEquals(
            "Board not reachable at 192.168.0.10 — Rescan · Enter address",
            a.findViewById<TextView>(R.id.unreachable_message).text.toString(),
        )
        assertEquals("192.168.0.10", store.load()?.host)
    }

    @Test fun a_scan_that_finds_nothing_says_so_with_the_cidr() {
        val a = launch()
        assertEquals(
            "No board found on 192.168.1.0/24 — is the Pi on this Wi-Fi? Enter address",
            a.findViewById<TextView>(R.id.scan_message).text.toString(),
        )
        assertTrue(a.scanRows.isEmpty())
    }

    @Test fun trainer_load_failure_shows_the_card_without_a_second_load() {
        val a = launchTrainer()
        a.onTrainerMainFrameError("http://192.168.0.10:8788/", WebViewClient.ERROR_CONNECT)
        assertEquals(Tab.MODE, a.currentTab)
        assertEquals(1, a.trainerLoadCount)
        assertTrue(a.cardText.contains("not answering"))
    }

    @Test fun a_non_board_page_before_the_board_starts_shows_the_card() {
        val a = launchTrainer()
        assertEquals(Tab.TRAINER, a.currentTab)
        val client = shadowOf(a.webTrainer).webViewClient
        client.onPageStarted(a.webTrainer, "https://example.com/", null)
        assertEquals(Tab.MODE, a.currentTab)
        assertTrue(a.cardText.contains("not answering"))
        assertEquals(1, a.trainerLoadCount)
    }

    @Test fun a_mode_poll_saying_autodarts_moves_to_the_card_without_reload() {
        for (mode in listOf("autodarts", "off", "switching")) {
            store.save(RememberedPi("192.168.0.10", 0, true, true, null))
            api.modeResult = trainerHealthy
            api.trainerUp = true
            val a = launch()
            a.onTrainerPageFinished("http://192.168.0.10:8788/")
            api.modeResult = ProbeResult.Mode(mode, healthy = mode != "switching", starting = false, reason = null)
            a.tickModePoll()
            assertEquals(Tab.MODE, a.currentTab)
            assertEquals(1, a.trainerLoadCount)
        }
    }

    @Test fun a_poll_timeout_during_a_blip_leaves_the_trainer_page_alone() {
        val a = launchTrainer()
        a.onTrainerPageFinished("http://192.168.0.10:8788/")
        api.modeResult = ProbeResult.None
        a.tickModePoll()
        assertEquals(Tab.TRAINER, a.currentTab)
        assertEquals(1, a.trainerLoadCount)
        api.modeResult = ProbeResult.Mode("trainer", false, true, "detector starting or not responding")
        a.tickModePoll()
        assertEquals(Tab.TRAINER, a.currentTab)
        assertEquals(1, a.trainerLoadCount)
    }

    @Test fun two_pis_found_show_a_list_named_by_ip_and_version_and_a_tap_remembers_one() {
        MainActivity.networkFactory = { NetworkFacts(true, Subnet("192.168.0.1", 24)) }
        api.byHost["192.168.0.10"] = HostAnswers(trainerUp = true, version = "0.9.156")
        api.byHost["192.168.0.11"] = HostAnswers(trainerUp = true, version = "0.9.156")
        val a = launch()
        assertEquals(
            listOf("192.168.0.10 · trainer 0.9.156", "192.168.0.11 · trainer 0.9.156"),
            a.scanRows,
        )
        a.pickScanRow(1)
        assertEquals("192.168.0.11", store.load()?.host)
    }

    @Test fun enter_address_rejects_public_and_saves_private() {
        val a = launch()
        a.submitTypedAddress("8.8.8.8")
        assertNull(store.load())
        assertTrue(a.scanError.contains("e.g. 192.168.0.10"))
        a.submitTypedAddress("192.168.0.10")
        assertEquals("192.168.0.10", store.load()?.host)
    }

    @Test fun the_menu_never_offers_the_pis_voice_page_even_when_8080_answers() {
        // Two-apps rule: OCD Board is the board; the Pi's voice page
        // (dart-room-ui on :8080) is dart-room's and leaves this app.
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = trainerHealthy
        api.trainerUp = true
        api.pageResult = ProbeResult.Page("Dart Room")
        val a = launch()
        assertEquals(listOf("Trainer", "Board mode", "Rescan", "About", "Exit"), a.sheetItems())
    }

    @Test fun activity_declares_config_changes_orientation_and_screen_size() {
        val a = launch()
        val info = a.packageManager.getActivityInfo(a.componentName, 0)
        assertTrue(info.configChanges and ActivityInfo.CONFIG_ORIENTATION != 0)
        assertTrue(info.configChanges and ActivityInfo.CONFIG_SCREEN_SIZE != 0)
    }

    @Test fun about_forget_clears_the_store_and_shows_the_scan_screen() {
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        api.modeResult = trainerHealthy
        api.trainerUp = true
        val a = launch()
        a.showAbout()
        a.showLicences()
        val licences = a.findViewById<TextView>(R.id.about_licences_text).text.toString()
        assertTrue(licences.contains("Apache License"))
        assertTrue(licences.contains("MIT License"))
        assertEquals(
            "https://ocdarts.com/ocd/ocd-board.apk",
            a.findViewById<TextView>(R.id.about_link).text.toString(),
        )
        assertTrue(a.findViewById<TextView>(R.id.about_host).text.toString().contains("192.168.0.10"))
        a.findViewById<Button>(R.id.about_forget).performClick()
        assertNull(store.load())
        assertEquals(View.VISIBLE, a.findViewById<View>(R.id.view_scan).visibility)
    }

    @Test fun not_on_wifi_shows_the_fixed_sentence_and_posts_nothing() {
        MainActivity.networkFactory = { NetworkFacts(false, null) }
        store.save(RememberedPi("192.168.0.10", 0, true, true, null))
        val a = launch()
        assertEquals(
            "Connect the tablet to the board's Wi-Fi first",
            a.findViewById<TextView>(R.id.scan_message).text.toString(),
        )
        assertEquals(0, api.posts)
    }

    @Test fun disabled_updater_keeps_banner_and_about_controls_hidden() {
        val a = launchTrainer()
        assertEquals(View.GONE, a.findViewById<View>(R.id.update_banner).visibility)
        a.showAbout()
        assertEquals(View.GONE, a.findViewById<View>(R.id.about_update_status).visibility)
        assertEquals(View.GONE, a.findViewById<View>(R.id.about_update_action).visibility)
    }

    @Test fun available_update_shows_banner_and_stays_installable_in_about_after_dismiss() {
        val newer = UpdateManifest(17, "0.1.16", 2048, "a".repeat(64), "/app/ocd-board.apk")
        var installed: java.io.File? = null
        MainActivity.updaterFactory = { ctx, exec, main ->
            val plat = object : UpdatePlatform {
                override val installedCode: Long = 16
                override val updateDir = java.io.File(ctx.cacheDir, "updates")
                override fun now(): Long = 1_700_000_000_000
                override fun sameSigner(apk: java.io.File): Boolean = true
                override fun canInstall(): Boolean = true
                override fun askInstallPermission() = Unit
                override fun install(apk: java.io.File) {
                    installed = apk
                }
            }
            val dl = object : UpdateDownloader("") {
                override val enabled: Boolean = true
                override fun fetchManifest(): UpdateManifest = newer
                override fun download(m: UpdateManifest, dir: java.io.File, progress: (Long, Long) -> Unit): java.io.File {
                    dir.mkdirs()
                    val f = java.io.File(dir, "ocd-board-${m.versionCode}.apk")
                    f.writeText("apk")
                    progress(m.size, m.size)
                    return f
                }
            }
            UpdateController(plat, dl, exec, main)
        }
        val a = launchTrainer()
        assertEquals(View.VISIBLE, a.findViewById<View>(R.id.update_banner).visibility)
        assertTrue(a.findViewById<TextView>(R.id.update_banner_message).text.toString().contains("0.1.16"))

        a.findViewById<Button>(R.id.update_banner_dismiss).performClick()
        assertEquals(View.GONE, a.findViewById<View>(R.id.update_banner).visibility)

        a.showAbout()
        val btn = a.findViewById<Button>(R.id.about_update_action)
        assertEquals(View.VISIBLE, btn.visibility)
        assertEquals("Update to 0.1.16", btn.text.toString())
        btn.performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertTrue(installed != null && installed!!.name == "ocd-board-17.apk")
    }

    private fun launchTrainer(): MainActivity {
        store.save(RememberedPi("192.168.0.10", 0, true, true, "Dart Room"))
        api.modeResult = trainerHealthy
        api.trainerUp = true
        return launch()
    }

    private fun launch(): MainActivity {
        val activity = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        shadowOf(Looper.getMainLooper()).idle()
        return activity
    }

    private companion object {
        val trainerHealthy = ProbeResult.Mode("trainer", healthy = true, starting = false, reason = null)
    }
}

data class HostAnswers(
    val mode: ProbeResult = ProbeResult.None,
    val trainerUp: Boolean = false,
    val version: String = "0.9.156",
    val page: ProbeResult = ProbeResult.None,
)

class ActivityApi : PiApi {
    var modeResult: ProbeResult = ProbeResult.None
    var trainerUp: Boolean = false
    var version: String = "0.9.156"
    var pageResult: ProbeResult = ProbeResult.None
    var posts: Int = 0
    var postResult: ModePost? = null
    val modePins = ArrayList<String?>()
    val byHost = HashMap<String, HostAnswers>()

    override fun mode(host: String, port: Int): ProbeResult = byHost[host]?.mode ?: modeResult

    override fun status(host: String, port: Int): ProbeResult {
        byHost[host]?.let { row ->
            return if (row.trainerUp) ProbeResult.Trainer(row.version) else ProbeResult.None
        }
        return if (trainerUp) ProbeResult.Trainer(version) else ProbeResult.None
    }

    override fun page(host: String, port: Int): ProbeResult = byHost[host]?.page ?: pageResult

    val powerPosts = ArrayList<String>()
    val powerPins = ArrayList<String?>()
    var powerResult: PowerPost = PowerPost.Accepted

    override fun postPower(host: String, action: String, port: Int, adminToken: String?, pin: String?): PowerPost {
        powerPosts += action
        powerPins += pin
        return powerResult
    }

    override fun postMode(host: String, target: String, port: Int, adminToken: String?, pin: String?): ModePost {
        posts += 1
        modePins += pin
        return postResult ?: ModePost.Ok(
            ProbeResult.Mode(target, healthy = false, starting = target == "trainer", reason = null),
        )
    }
}

private fun directExecutor(): ExecutorService = object : AbstractExecutorService() {
    override fun execute(command: Runnable) = command.run()
    override fun shutdown() = Unit
    override fun shutdownNow(): List<Runnable> = emptyList()
    override fun isShutdown(): Boolean = false
    override fun isTerminated(): Boolean = false
    override fun awaitTermination(timeout: Long, unit: TimeUnit): Boolean = true
}
