package ai.opensarix.companion

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * sarix/companion.py ke HTTP API ka client. Route aur field ke naam
 * wahi hain jo server bhejta hai — yahan kuch invent nahi hai.
 *
 * Har /api/* route token maangta hai: `Authorization: Bearer <token>`.
 * Token sirf header me jata hai, kabhi URL/query me nahi (server query
 * token support hi nahi karta), aur error message me bhi nahi aata.
 *
 * Saare function blocking hain — background thread se bulao.
 */
class CompanionApi(private val baseUrl: String, private val token: String) {

    /** Server ne mana kiya ya network fail hua. [status] 0 = network. */
    class ApiException(val status: Int, message: String) : Exception(message)

    data class Status(
        val killswitchTripped: Boolean,
        val pendingApprovals: Int,
        val serverTime: String,
        val lanExposed: Boolean,
        val warning: String,
        /** null = server ne audit ki haalat nahi batayi. */
        val auditOk: Boolean?,
    )

    data class Approval(
        val id: String,
        val title: String,
        val description: String,
        /** action object ka JSON text, ya khaali agar action nahi hai. */
        val actionJson: String,
        val tier: String,
        val status: String,
        val createdAt: String,
        val expiresAt: String,
    )

    data class CommandResult(
        val ok: Boolean,
        val intentName: String,
        val confidence: Double?,
        val slotsJson: String,
        val executed: Boolean,
        val killswitchTripped: Boolean,
        val note: String,
        val error: String,
    )

    fun status(): Status {
        val json = request("GET", "/api/status", null)
        val audit = json.optJSONObject("audit")
        return Status(
            killswitchTripped = json.optBoolean("killswitch_tripped", false),
            pendingApprovals = json.optInt("pending_approvals", 0),
            serverTime = json.stringOrEmpty("server_time"),
            lanExposed = json.optBoolean("lan_exposed", false),
            warning = json.stringOrEmpty("warning"),
            auditOk = if (audit != null && audit.has("ok") && !audit.isNull("ok")) {
                audit.optBoolean("ok")
            } else {
                null
            },
        )
    }

    fun approvals(): List<Approval> {
        val json = request("GET", "/api/approvals", null)
        val array = json.optJSONArray("approvals") ?: return emptyList()
        val result = ArrayList<Approval>(array.length())
        for (i in 0 until array.length()) {
            val item = array.optJSONObject(i) ?: continue
            result.add(parseApproval(item))
        }
        return result
    }

    /**
     * Faisla record hota hai; action yahan execute nahi hota — core policy
     * dobara check karke khud chalata hai. Doosri baar faisla = 409,
     * unknown id = 404; dono ApiException me aayenge.
     */
    fun decide(approvalId: String, approved: Boolean): Approval {
        val verb = if (approved) "approve" else "reject"
        val json = request("POST", "/api/approvals/${encodeSegment(approvalId)}/$verb", JSONObject())
        return parseApproval(json.optJSONObject("approval") ?: JSONObject())
    }

    /** Rukna hamesha safe hai — server confirm nahi maangta. */
    fun tripKillSwitch(reason: String): Boolean {
        val body = JSONObject().put("reason", reason)
        val json = request("POST", "/api/killswitch/trip", body)
        return json.optBoolean("killswitch_tripped", true)
    }

    /** Reset ke liye server ko {"confirm": true} chahiye; audit fail ho to reset nahi hota. */
    fun resetKillSwitch(): Boolean {
        val body = JSONObject().put("confirm", true)
        val json = request("POST", "/api/killswitch/reset", body)
        return json.optBoolean("killswitch_tripped", false)
    }

    /**
     * Voice-text command ka intent result. executed hamesha false aata hai
     * (companion execute nahi karta); sirf "ruk / band karo" intent kill
     * switch trip karta hai.
     */
    fun command(text: String): CommandResult {
        val body = JSONObject().put("text", text)
        val json = request("POST", "/api/command", body)
        val intent = json.optJSONObject("intent")
        val slots = intent?.optJSONObject("slots")
        return CommandResult(
            ok = json.optBoolean("ok", false),
            intentName = intent?.stringOrEmpty("intent") ?: "",
            confidence = if (intent != null && intent.has("confidence") && !intent.isNull("confidence")) {
                intent.optDouble("confidence")
            } else {
                null
            },
            slotsJson = if (slots != null && slots.length() > 0) slots.toString() else "",
            executed = json.optBoolean("executed", false),
            killswitchTripped = json.optBoolean("killswitch_tripped", false),
            note = json.stringOrEmpty("note"),
            error = json.stringOrEmpty("error"),
        )
    }

    private fun parseApproval(item: JSONObject): Approval = Approval(
        id = item.stringOrEmpty("id"),
        title = item.stringOrEmpty("title"),
        description = item.stringOrEmpty("description"),
        actionJson = item.optJSONObject("action")?.toString(2) ?: "",
        tier = item.stringOrEmpty("tier"),
        status = item.stringOrEmpty("status"),
        createdAt = item.stringOrEmpty("created_at"),
        expiresAt = item.stringOrEmpty("expires_at"),
    )

    private fun request(method: String, path: String, body: JSONObject?): JSONObject {
        val connection = try {
            URL(baseUrl + path).openConnection() as HttpURLConnection
        } catch (e: IOException) {
            throw ApiException(0, "Server URL khul nahi paya (${e.javaClass.simpleName})")
        }
        try {
            connection.requestMethod = method
            connection.connectTimeout = 5_000
            connection.readTimeout = 10_000
            connection.setRequestProperty("Authorization", "Bearer $token")
            connection.setRequestProperty("Accept", "application/json")
            if (body != null) {
                val bytes = body.toString().toByteArray(Charsets.UTF_8)
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
            val json = try {
                if (text.isBlank()) JSONObject() else JSONObject(text)
            } catch (e: Exception) {
                throw ApiException(status, "Server ka jawab JSON nahi hai (HTTP $status)")
            }
            if (status !in 200..299) {
                val serverError = json.stringOrEmpty("error")
                throw ApiException(
                    status,
                    when {
                        serverError.isNotEmpty() -> serverError
                        status == 401 -> "Token galat hai ya nahi diya (401)"
                        status == 429 -> "Bahut galat token koshish — thodi der ruko (429)"
                        else -> "Server ne mana kiya (HTTP $status)"
                    }
                )
            }
            return json
        } catch (e: ApiException) {
            throw e
        } catch (e: IOException) {
            // Token/header yahan kabhi nahi likhte — sirf fail ki kism.
            throw ApiException(
                0,
                "Computer tak pahuncha nahi (${e.javaClass.simpleName}). " +
                    "Server chal raha hai? Phone aur computer ek hi Wi-Fi par hain? URL sahi hai?"
            )
        } finally {
            connection.disconnect()
        }
    }

    companion object {
        /**
         * User ke diye server URL ko saaf karke wapas, ya null agar galat hai.
         * Sirf http/https, host zaroori, query/fragment/userinfo mana hai —
         * token URL me ghusane ka raasta hi band rakha hai.
         */
        fun normalizeBaseUrl(raw: String): String? {
            val trimmed = raw.trim().trimEnd('/')
            if (trimmed.isEmpty()) return null
            val url = try {
                URL(trimmed)
            } catch (e: Exception) {
                return null
            }
            if (url.protocol != "http" && url.protocol != "https") return null
            if (url.host.isNullOrEmpty()) return null
            if (url.userInfo != null || url.query != null || url.ref != null) return null
            if (!url.path.isNullOrEmpty() && url.path != "/") return null
            if (url.port != -1 && url.port !in 1..65535) return null
            val host = if (url.host.contains(':') && !url.host.startsWith("[")) {
                "[${url.host}]"
            } else {
                url.host
            }
            val portPart = if (url.port != -1) ":${url.port}" else ""
            return "${url.protocol}://$host$portPart"
        }

        /** Server ka niyam: kam se kam 16 character, beech me space nahi. */
        fun isPlausibleToken(token: String): Boolean =
            token.length >= 16 && token.none { it.isWhitespace() }

        private fun encodeSegment(segment: String): String =
            URLEncoder.encode(segment, "UTF-8").replace("+", "%20")
    }
}

/** JSONObject.NULL ka toString "null" hota hai — woh UI me nahi dikhana. */
private fun JSONObject.stringOrEmpty(name: String): String =
    if (has(name) && !isNull(name)) optString(name, "") else ""
