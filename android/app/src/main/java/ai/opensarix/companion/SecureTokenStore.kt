package ai.opensarix.companion

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Companion token phone par AES-256-GCM se band karke rakhta hai; chaabi
 * AndroidKeyStore me rehti hai, app ke bahar nahi nikalti. SharedPreferences
 * me sirf IV + ciphertext (Base64) jata hai, token kabhi saaf nahi.
 *
 * Seema: phone unlock karke app kholne wala token use kar sakta hai —
 * yahi companion ka kaam hai. Phone chori ho to computer par token badal
 * do (nayi token file), purana token bekaar ho jayega.
 */
class SecureTokenStore(context: Context) {

    private val prefs: SharedPreferences =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    fun save(token: String) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey())
        val ciphertext = cipher.doFinal(token.toByteArray(Charsets.UTF_8))
        // IV pehle, phir ciphertext — decrypt ke samay alag kar lete hain.
        val blob = cipher.iv + ciphertext
        prefs.edit()
            .putString(KEY_TOKEN_BLOB, Base64.encodeToString(blob, Base64.NO_WRAP))
            .apply()
    }

    /** Saved token, ya null agar hai hi nahi / padha nahi gaya. */
    fun load(): String? {
        val encoded = prefs.getString(KEY_TOKEN_BLOB, null) ?: return null
        return try {
            val blob = Base64.decode(encoded, Base64.NO_WRAP)
            if (blob.size <= IV_BYTES) return null
            val iv = blob.copyOfRange(0, IV_BYTES)
            val ciphertext = blob.copyOfRange(IV_BYTES, blob.size)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, secretKey(), GCMParameterSpec(GCM_TAG_BITS, iv))
            String(cipher.doFinal(ciphertext), Charsets.UTF_8)
        } catch (e: Exception) {
            // Chaabi badal gayi / data kharab hai: jhootha token dene se
            // achha hai "token nahi hai" kehna — user dobara type karega.
            null
        }
    }

    fun hasToken(): Boolean = prefs.contains(KEY_TOKEN_BLOB)

    fun clear() {
        prefs.edit().remove(KEY_TOKEN_BLOB).apply()
    }

    private fun secretKey(): SecretKey {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.SecretKeyEntry)?.let {
            return it.secretKey
        }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build()
        )
        return generator.generateKey()
    }

    companion object {
        private const val PREFS_NAME = "sarix_companion"
        private const val KEY_TOKEN_BLOB = "token_blob"
        private const val KEY_ALIAS = "opensarix_companion_token"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val IV_BYTES = 12 // GCM ka standard IV size
        private const val GCM_TAG_BITS = 128
    }
}
