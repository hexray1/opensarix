package ai.opensarix.companion

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognizerIntent
import android.text.InputType
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Sarix ka phone remote: approval card approve/reject, kill switch,
 * voice-text command, status. Phone khud koi action execute nahi karta —
 * faisla companion server (sarix/companion.py) par record hota hai aur
 * asli kaam computer par core policy dobara check karke karta hai.
 *
 * UI code se banti hai (koi layout XML / Compose nahi) taaki dependency
 * zero rahe. Approval polling se aata hai (har 5 second, app khula ho
 * tabhi) — push notification abhi nahi hai, yeh seema README me saaf hai.
 */
class MainActivity : Activity() {

    private lateinit var prefs: SharedPreferences
    private lateinit var tokenStore: SecureTokenStore
    private val executor = Executors.newSingleThreadExecutor()
    private val handler = Handler(Looper.getMainLooper())
    private val refreshing = AtomicBoolean(false)

    private lateinit var urlInput: EditText
    private lateinit var tokenInput: EditText
    private lateinit var statusText: TextView
    private lateinit var approvalsHeading: TextView
    private lateinit var approvalsBox: LinearLayout
    private lateinit var commandInput: EditText
    private lateinit var commandResult: TextView
    private lateinit var killButton: Button
    private lateinit var resetButton: Button

    /** Wahi card dobara banane se bachne ke liye (polling har 5 second). */
    private var lastApprovalSignature: String? = null
    private var lastPollError: String? = null

    private val pollRunnable = object : Runnable {
        override fun run() {
            refresh(manual = false)
            handler.postDelayed(this, POLL_INTERVAL_MS)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
        tokenStore = SecureTokenStore(this)
        setContentView(buildUi())
        urlInput.setText(prefs.getString(KEY_SERVER_URL, "") ?: "")
        updateTokenHint()
        savedInstanceState?.getString(STATE_COMMAND)?.let { commandInput.setText(it) }
    }

    override fun onResume() {
        super.onResume()
        handler.removeCallbacks(pollRunnable)
        handler.post(pollRunnable)
    }

    override fun onPause() {
        handler.removeCallbacks(pollRunnable)
        super.onPause()
    }

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString(STATE_COMMAND, commandInput.text.toString())
    }

    // ------------------------------------------------------------------ UI

    private fun buildUi(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(20), dp(16), dp(32))
            setBackgroundColor(COLOR_BG)
        }

        root.addView(text("OpenSarix Companion", 26f, COLOR_TEXT, bold = true))
        root.addView(
            text(
                "Phone remote hai, operator nahi. Approval, kill switch aur " +
                    "voice-text yahan se; asli kaam computer par core karta hai.",
                14f, COLOR_MUTED
            ).withTopMargin(4)
        )
        root.addView(
            text(
                "⚠ LAN par plain HTTP hai — token aur approval usi Wi-Fi par padha " +
                    "ja sakta hai. Sirf apne ghar ke bharose wale network par use karo, " +
                    "public Wi-Fi ya internet par kabhi nahi.",
                13f, COLOR_WARN
            ).withTopMargin(12)
        )

        // Pairing ------------------------------------------------------------
        val pairing = card()
        pairing.addView(text("Pairing", 17f, COLOR_TEXT, bold = true))
        pairing.addView(text("Server URL (computer ka LAN IP, port 8766)", 13f, COLOR_MUTED).withTopMargin(10))
        urlInput = input("http://192.168.1.10:8766", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        pairing.addView(urlInput.withTopMargin(6))
        pairing.addView(text("Token (computer par token file me hai)", 13f, COLOR_MUTED).withTopMargin(12))
        tokenInput = input(
            "Token type karo",
            InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        )
        pairing.addView(tokenInput.withTopMargin(6))
        pairing.addView(
            text(
                "Token phone par AndroidKeyStore ki chaabi se band karke rakha jata hai, " +
                    "saaf text me kabhi nahi.",
                12f, COLOR_MUTED
            ).withTopMargin(6)
        )
        pairing.addView(button("Save karke connect karo", COLOR_ACCENT, COLOR_BG).apply {
            setOnClickListener { savePairing() }
        }.withTopMargin(14))
        pairing.addView(button("Saved token bhool jao", COLOR_CARD, COLOR_MUTED).apply {
            setOnClickListener { forgetToken() }
        }.withTopMargin(8))
        root.addView(pairing.withTopMargin(16))

        // Status -------------------------------------------------------------
        val statusCard = card()
        statusCard.addView(text("Status", 17f, COLOR_TEXT, bold = true))
        statusText = text("Pairing ke baad status yahan aayega.", 14f, COLOR_MUTED)
        statusCard.addView(statusText.withTopMargin(8))
        statusCard.addView(button("Abhi refresh karo", COLOR_CARD, COLOR_TEXT).apply {
            setOnClickListener { refresh(manual = true) }
        }.withTopMargin(12))
        root.addView(statusCard.withTopMargin(16))

        // Kill switch ----------------------------------------------------------
        val killCard = card()
        killCard.addView(text("Kill switch", 17f, COLOR_TEXT, bold = true))
        killCard.addView(
            text(
                "Rukna hamesha safe hai — yeh button bina confirm maange turant rokta hai.",
                13f, COLOR_MUTED
            ).withTopMargin(6)
        )
        killButton = button("SAB ROKO", COLOR_DANGER, Color.WHITE).apply {
            textSize = 18f
            setOnClickListener { tripKillSwitch() }
        }
        killCard.addView(killButton.withTopMargin(12))
        resetButton = button("Kill switch reset karo", COLOR_CARD, COLOR_WARN).apply {
            visibility = View.GONE
            setOnClickListener { confirmResetKillSwitch() }
        }
        killCard.addView(resetButton.withTopMargin(8))
        root.addView(killCard.withTopMargin(16))

        // Approvals ------------------------------------------------------------
        approvalsHeading = text("Approval card", 17f, COLOR_TEXT, bold = true)
        root.addView(approvalsHeading.withTopMargin(20))
        approvalsBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(approvalsBox)

        // Command --------------------------------------------------------------
        val commandCard = card()
        commandCard.addView(text("Voice-text command", 17f, COLOR_TEXT, bold = true))
        commandCard.addView(
            text(
                "Intent samjha jayega; asli kaam computer par core karega. " +
                    "\"ruk\" ya \"band karo\" kill switch trip kar dega.",
                13f, COLOR_MUTED
            ).withTopMargin(6)
        )
        commandInput = input(
            "Hinglish me likho — jaise: report file dhundho",
            InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        ).apply { minLines = 2 }
        commandCard.addView(commandInput.withTopMargin(10))
        val commandRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        commandRow.addView(button("🎙 Bolo", COLOR_CARD, COLOR_TEXT).apply {
            setOnClickListener { startVoiceInput() }
        }, weightParams(marginEndDp = 8))
        commandRow.addView(button("Command bhejo", COLOR_ACCENT, COLOR_BG).apply {
            setOnClickListener { sendCommand(this) }
        }, weightParams())
        commandCard.addView(commandRow.withTopMargin(10))
        commandCard.addView(
            text(
                "Mic system ke voice input se chalta hai — awaaz us service ke " +
                    "server tak ja sakti hai (jaise Google). Private baat type karo. " +
                    "Bola hua text pehle box me aayega, check karke khud bhejna hoga.",
                12f, COLOR_MUTED
            ).withTopMargin(8)
        )
        commandResult = text("", 14f, COLOR_TEXT)
        commandCard.addView(commandResult.withTopMargin(10))
        root.addView(commandCard.withTopMargin(16))

        root.addView(
            text(
                "Approval har 5 second polling se aata hai (app khula ho tabhi). " +
                    "Push notification abhi nahi hai.",
                12f, COLOR_MUTED
            ).withTopMargin(16)
        )

        return ScrollView(this).apply {
            setBackgroundColor(COLOR_BG)
            addView(root)
        }
    }

    private fun renderStatus(status: CompanionApi.Status) {
        val lines = ArrayList<String>()
        lines.add(
            if (status.killswitchTripped) "⛔ Kill switch TRIPPED hai — core ruka hua hai."
            else "✅ Kill switch band nahi hai — core chal sakta hai."
        )
        lines.add("Pending approval: ${status.pendingApprovals}")
        if (status.serverTime.isNotEmpty()) lines.add("Server time: ${status.serverTime}")
        when (status.auditOk) {
            true -> lines.add("Audit log: sahi hai (hash-chain verify ho gaya).")
            false -> lines.add("⚠ Audit log verify NAHI hua — computer par check karo.")
            null -> Unit
        }
        if (status.warning.isNotEmpty()) lines.add(status.warning)
        statusText.text = lines.joinToString("\n")
        statusText.setTextColor(if (status.killswitchTripped) COLOR_DANGER else COLOR_TEXT)
        resetButton.visibility = if (status.killswitchTripped) View.VISIBLE else View.GONE
    }

    private fun renderApprovals(approvals: List<CompanionApi.Approval>) {
        val pending = approvals.filter { it.status == "pending" }
        approvalsHeading.text = "Approval card (pending: ${pending.size})"
        val signature = pending.joinToString("|") { "${it.id}:${it.status}:${it.expiresAt}" }
        if (signature == lastApprovalSignature) return
        lastApprovalSignature = signature
        approvalsBox.removeAllViews()
        if (pending.isEmpty()) {
            approvalsBox.addView(
                text("Abhi koi pending approval nahi hai.", 14f, COLOR_MUTED).withTopMargin(8)
            )
            return
        }
        for (approval in pending) {
            approvalsBox.addView(approvalCard(approval).withTopMargin(12))
        }
    }

    private fun approvalCard(approval: CompanionApi.Approval): View {
        val card = card()
        card.addView(text(approval.title, 17f, COLOR_TEXT, bold = true))
        val meta = ArrayList<String>()
        if (approval.tier.isNotEmpty()) meta.add("Tier ${approval.tier}")
        if (approval.expiresAt.isNotEmpty()) meta.add("Expire: ${approval.expiresAt}")
        if (meta.isNotEmpty()) {
            card.addView(text(meta.joinToString("  •  "), 12f, COLOR_WARN).withTopMargin(4))
        }
        if (approval.description.isNotEmpty()) {
            card.addView(text(approval.description, 14f, COLOR_MUTED).withTopMargin(8))
        }
        if (approval.actionJson.isNotEmpty()) {
            card.addView(
                text(approval.actionJson, 12f, COLOR_MUTED).apply {
                    typeface = Typeface.MONOSPACE
                }.withTopMargin(8)
            )
        }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val approveButton = button("Approve", COLOR_ACCENT, COLOR_BG)
        val rejectButton = button("Reject", COLOR_DANGER_DARK, Color.WHITE)
        approveButton.setOnClickListener {
            confirmDecision(approval, approved = true, approveButton, rejectButton)
        }
        rejectButton.setOnClickListener {
            confirmDecision(approval, approved = false, approveButton, rejectButton)
        }
        row.addView(approveButton, weightParams(marginEndDp = 8))
        row.addView(rejectButton, weightParams())
        card.addView(row.withTopMargin(14))
        return card
    }

    // -------------------------------------------------------------- Actions

    private fun apiOrNull(): CompanionApi? {
        val url = prefs.getString(KEY_SERVER_URL, null) ?: return null
        val token = tokenStore.load() ?: return null
        return CompanionApi(url, token)
    }

    private fun refresh(manual: Boolean) {
        val api = apiOrNull()
        if (api == null) {
            if (manual) toast("Pehle server URL aur token save karo.")
            return
        }
        if (!refreshing.compareAndSet(false, true)) return
        executor.execute {
            try {
                val status = api.status()
                val approvals = api.approvals()
                ui {
                    lastPollError = null
                    renderStatus(status)
                    renderApprovals(approvals)
                }
            } catch (e: CompanionApi.ApiException) {
                ui {
                    // Polling me wahi error baar-baar toast nahi karte.
                    if (manual || e.message != lastPollError) {
                        lastPollError = e.message
                        statusText.text = "⚠ ${e.message}"
                        statusText.setTextColor(COLOR_WARN)
                    }
                }
            } finally {
                refreshing.set(false)
            }
        }
    }

    private fun savePairing() {
        val url = CompanionApi.normalizeBaseUrl(urlInput.text.toString())
        if (url == null) {
            toast("Server URL galat hai — http://<computer-ka-LAN-IP>:8766 jaisa do, bina path/query ke.")
            return
        }
        val typedToken = tokenInput.text.toString().trim()
        if (typedToken.isNotEmpty() && !CompanionApi.isPlausibleToken(typedToken)) {
            toast("Token galat lag raha hai — kam se kam 16 character, beech me space nahi.")
            return
        }
        if (typedToken.isEmpty() && !tokenStore.hasToken()) {
            toast("Token type karo — computer par ~/.sarix/companion-token file me hai.")
            return
        }
        prefs.edit().putString(KEY_SERVER_URL, url).apply()
        if (typedToken.isNotEmpty()) {
            tokenStore.save(typedToken)
            tokenInput.setText("")
        }
        urlInput.setText(url)
        updateTokenHint()
        lastApprovalSignature = null
        toast("Pairing save ho gayi — connect kar raha hoon.")
        refresh(manual = true)
    }

    private fun forgetToken() {
        tokenStore.clear()
        tokenInput.setText("")
        updateTokenHint()
        lastApprovalSignature = null
        approvalsBox.removeAllViews()
        approvalsHeading.text = "Approval card"
        statusText.text = "Token bhool gaya. Dobara pairing karo."
        statusText.setTextColor(COLOR_MUTED)
        resetButton.visibility = View.GONE
        toast("Saved token hata diya.")
    }

    private fun updateTokenHint() {
        tokenInput.hint = if (tokenStore.hasToken()) {
            "Saved token hai — badalna hai to naya type karo"
        } else {
            "Token type karo"
        }
    }

    private fun confirmDecision(
        approval: CompanionApi.Approval,
        approved: Boolean,
        approveButton: Button,
        rejectButton: Button,
    ) {
        AlertDialog.Builder(this)
            .setTitle(if (approved) "Approve karun?" else "Reject karun?")
            .setMessage(
                approval.title + "\n\nFaisla record hoga; asli kaam computer par " +
                    "core policy dobara check karke karega. Yeh app khud kuch execute nahi karti."
            )
            .setPositiveButton(if (approved) "Approve" else "Reject") { _, _ ->
                decide(approval, approved, approveButton, rejectButton)
            }
            .setNegativeButton("Ruko", null)
            .show()
    }

    private fun decide(
        approval: CompanionApi.Approval,
        approved: Boolean,
        approveButton: Button,
        rejectButton: Button,
    ) {
        val api = apiOrNull() ?: run { toast("Pairing baki hai."); return }
        approveButton.isEnabled = false
        rejectButton.isEnabled = false
        executor.execute {
            try {
                val decided = api.decide(approval.id, approved)
                ui {
                    toast("Faisla record ho gaya: ${decided.status}")
                    lastApprovalSignature = null
                    refresh(manual = true)
                }
            } catch (e: CompanionApi.ApiException) {
                ui {
                    // 409 = faisla/expire pehle ho chuka; list taaza kar do.
                    toast(e.message ?: "Faisla nahi gaya.")
                    lastApprovalSignature = null
                    refresh(manual = true)
                }
            }
        }
    }

    private fun tripKillSwitch() {
        val api = apiOrNull() ?: run { toast("Pairing baki hai — pehle connect karo."); return }
        killButton.isEnabled = false
        executor.execute {
            try {
                api.tripKillSwitch("Android companion se SAB ROKO")
                ui {
                    toast("⛔ Kill switch trip ho gaya — core rukega.")
                    refresh(manual = true)
                }
            } catch (e: CompanionApi.ApiException) {
                ui { toast(e.message ?: "Kill switch trip nahi hua.") }
            } finally {
                ui { killButton.isEnabled = true }
            }
        }
    }

    private fun confirmResetKillSwitch() {
        AlertDialog.Builder(this)
            .setTitle("Kill switch reset karun?")
            .setMessage(
                "Reset ke baad core dobara kaam kar sakega. Server audit log me " +
                    "likh na paye to reset nahi hoga (fail-closed)."
            )
            .setPositiveButton("Reset karo") { _, _ -> resetKillSwitch() }
            .setNegativeButton("Ruko", null)
            .show()
    }

    private fun resetKillSwitch() {
        val api = apiOrNull() ?: run { toast("Pairing baki hai."); return }
        resetButton.isEnabled = false
        executor.execute {
            try {
                val stillTripped = api.resetKillSwitch()
                ui {
                    toast(
                        if (stillTripped) "Reset ke baad bhi switch tripped hai — computer par check karo."
                        else "Kill switch reset ho gaya."
                    )
                    refresh(manual = true)
                }
            } catch (e: CompanionApi.ApiException) {
                ui { toast(e.message ?: "Reset nahi hua.") }
            } finally {
                ui { resetButton.isEnabled = true }
            }
        }
    }

    private fun sendCommand(sendButton: Button) {
        val api = apiOrNull() ?: run { toast("Pairing baki hai — pehle connect karo."); return }
        val commandText = commandInput.text.toString().trim()
        if (commandText.isEmpty()) {
            toast("Command khaali hai.")
            return
        }
        if (commandText.length > MAX_COMMAND_LEN) {
            toast("Command bahut lamba hai (max $MAX_COMMAND_LEN character).")
            return
        }
        sendButton.isEnabled = false
        commandResult.text = "Bhej raha hoon…"
        executor.execute {
            try {
                val result = api.command(commandText)
                ui {
                    val lines = ArrayList<String>()
                    if (result.intentName.isNotEmpty()) {
                        val confidence = result.confidence?.let { " (confidence $it)" } ?: ""
                        lines.add("Intent: ${result.intentName}$confidence")
                    }
                    if (result.slotsJson.isNotEmpty()) lines.add("Slots: ${result.slotsJson}")
                    if (result.error.isNotEmpty()) lines.add("⚠ ${result.error}")
                    if (result.note.isNotEmpty()) lines.add(result.note)
                    if (!result.executed) {
                        lines.add("Executed: nahi — asli kaam core karega.")
                    }
                    if (result.killswitchTripped) lines.add("⛔ Kill switch tripped hai.")
                    commandResult.text = lines.joinToString("\n")
                    if (result.killswitchTripped) refresh(manual = true)
                }
            } catch (e: CompanionApi.ApiException) {
                ui { commandResult.text = "⚠ ${e.message}" }
            } finally {
                ui { sendButton.isEnabled = true }
            }
        }
    }

    private fun startVoiceInput() {
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "hi-IN")
            putExtra(RecognizerIntent.EXTRA_PROMPT, "Hinglish me bolo — text check karke khud bhejna")
        }
        try {
            startActivityForResult(intent, REQUEST_SPEECH)
        } catch (e: ActivityNotFoundException) {
            toast("Is phone par voice input app nahi hai — command type karo.")
        }
    }

    // Framework Activity ka result raasta; AndroidX jaan-bujh kar nahi liya.
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQUEST_SPEECH || resultCode != RESULT_OK) return
        val spoken = data
            ?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
            ?.firstOrNull()
            ?.trim()
        if (!spoken.isNullOrEmpty()) {
            // Auto-send nahi: pehle user padhe, phir khud bheje.
            commandInput.setText(spoken)
            commandInput.setSelection(spoken.length)
        }
    }

    // -------------------------------------------------------------- Helpers

    private fun ui(block: () -> Unit) {
        runOnUiThread { if (!isDestroyed) block() }
    }

    private fun toast(message: String) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun text(value: String, sizeSp: Float, color: Int, bold: Boolean = false): TextView =
        TextView(this).apply {
            text = value
            textSize = sizeSp
            setTextColor(color)
            if (bold) setTypeface(typeface, Typeface.BOLD)
        }

    private fun card(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16), dp(16), dp(16), dp(16))
        background = rounded(COLOR_CARD, COLOR_BORDER)
    }

    private fun input(hintText: String, type: Int): EditText = EditText(this).apply {
        hint = hintText
        inputType = type
        setTextColor(COLOR_TEXT)
        setHintTextColor(COLOR_MUTED)
        setPadding(dp(12), dp(12), dp(12), dp(12))
        background = rounded(COLOR_INPUT, COLOR_BORDER)
    }

    private fun button(label: String, bg: Int, fg: Int): Button = Button(this).apply {
        text = label
        isAllCaps = false
        setTextColor(fg)
        background = rounded(bg, bg)
        setPadding(dp(12), dp(12), dp(12), dp(12))
    }

    private fun rounded(fill: Int, stroke: Int): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        cornerRadius = dp(14).toFloat()
        setColor(fill)
        setStroke(dp(1), stroke)
    }

    private fun weightParams(marginEndDp: Int = 0): LinearLayout.LayoutParams =
        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
            marginEnd = dp(marginEndDp)
        }

    private fun <T : View> T.withTopMargin(marginDp: Int): T {
        layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(marginDp) }
        return this
    }

    companion object {
        private const val PREFS_NAME = "sarix_companion"
        private const val KEY_SERVER_URL = "server_url"
        private const val STATE_COMMAND = "state_command"
        private const val REQUEST_SPEECH = 1001
        private const val POLL_INTERVAL_MS = 5_000L
        private const val MAX_COMMAND_LEN = 2_000 // server ka _MAX_COMMAND_LEN

        // Brand palette: assets/logo.svg (black / acid lime / white / grey).
        private val COLOR_BG = Color.parseColor("#050505")
        private val COLOR_CARD = Color.parseColor("#111111")
        private val COLOR_INPUT = Color.parseColor("#161616")
        private val COLOR_BORDER = Color.parseColor("#2A2A2A")
        private val COLOR_TEXT = Color.parseColor("#F2F2F2")
        private val COLOR_MUTED = Color.parseColor("#A8A8A8")
        private val COLOR_ACCENT = Color.parseColor("#BFFF3C")
        private val COLOR_WARN = Color.parseColor("#FFC93C")
        private val COLOR_DANGER = Color.parseColor("#FF4D4D")
        private val COLOR_DANGER_DARK = Color.parseColor("#5A1414")
    }
}
