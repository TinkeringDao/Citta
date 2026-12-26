package dev.tinkeringdao.citta.data

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import dev.tinkeringdao.citta.BuildConfig
import dev.tinkeringdao.citta.security.ClientIntegrity
import dev.tinkeringdao.citta.theme.CittaThemeId
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Hardware-backed Android Keystore AES-256-GCM secret storage for the paired
 * Bearer Device Token alongside non-sensitive endpoint and theme preferences.
 */
class SecurePrefs internal constructor(
    private val prefs: SharedPreferences,
    private val integrityCheck: () -> Boolean,
    private val decryptStoredToken: ((ctB64: String, ivB64: String) -> String?)? = null,
) {
    constructor(
        context: Context,
        integrityCheck: () -> Boolean = { ClientIntegrity.inspect(BuildConfig.DEBUG).instrumentationDetected },
    ) : this(
        prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE),
        integrityCheck = integrityCheck,
        decryptStoredToken = null,
    )

    fun saveDeviceToken(token: String) {
        if (token.isBlank()) {
            prefs.edit().remove(KEY_TOKEN_CT).remove(KEY_TOKEN_IV).apply()
            return
        }
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateSecretKey())
        val encrypted = cipher.doFinal(token.toByteArray(Charsets.UTF_8))
        prefs.edit()
            .putString(KEY_TOKEN_CT, Base64.encodeToString(encrypted, Base64.NO_WRAP))
            .putString(KEY_TOKEN_IV, Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .apply()
    }

    fun readDeviceToken(): String? {
        val ctB64 = prefs.getString(KEY_TOKEN_CT, null)?.takeIf { it.isNotBlank() } ?: return null
        val ivB64 = prefs.getString(KEY_TOKEN_IV, null)?.takeIf { it.isNotBlank() } ?: return null
        if (integrityCheck()) return null
        decryptStoredToken?.let { return it(ctB64, ivB64) }
        return try {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            val iv = Base64.decode(ivB64, Base64.NO_WRAP)
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateSecretKey(), GCMParameterSpec(128, iv))
            String(cipher.doFinal(Base64.decode(ctB64, Base64.NO_WRAP)), Charsets.UTF_8)
        } catch (_: Exception) {
            null
        }
    }

    fun isInstrumentationPaused(): Boolean = integrityCheck()

    fun saveTlsSpkiPin(pin: String) {
        val trimmed = pin.trim()
        if (CittaEndpointPolicy.isValidSpkiPin(trimmed)) {
            prefs.edit().putString(KEY_TLS_SPKI_PIN, trimmed).apply()
        } else {
            prefs.edit().remove(KEY_TLS_SPKI_PIN).apply()
        }
    }

    fun tlsSpkiPin(): String = prefs.getString(KEY_TLS_SPKI_PIN, "") ?: ""

    fun saveEndpoints(lanUrl: String, tailscaleUrl: String) {
        prefs.edit()
            .putString(KEY_LAN_URL, lanUrl.trim().trimEnd('/'))
            .putString(KEY_TS_URL, tailscaleUrl.trim().trimEnd('/'))
            .apply()
    }

    fun lanUrl(): String = prefs.getString(KEY_LAN_URL, "") ?: ""
    fun tailscaleUrl(): String = prefs.getString(KEY_TS_URL, "") ?: ""

    fun saveTheme(themeId: CittaThemeId) {
        prefs.edit().putString(KEY_THEME, themeId.storageKey).apply()
    }

    fun theme(): CittaThemeId = CittaThemeId.fromKey(prefs.getString(KEY_THEME, null))

    fun setOnboardingCompleted(done: Boolean) {
        prefs.edit().putBoolean(KEY_ONBOARDED, done).apply()
    }

    fun isOnboardingCompleted(): Boolean = prefs.getBoolean(KEY_ONBOARDED, false)

    fun savePairedOmiMac(mac: String) {
        prefs.edit().putString(KEY_PAIRED_OMI_MAC, mac.trim().uppercase()).apply()
    }

    fun pairedOmiMac(): String = prefs.getString(KEY_PAIRED_OMI_MAC, "") ?: ""

    fun setBleRelayEnabled(enabled: Boolean) {
        prefs.edit().putBoolean(KEY_BLE_RELAY_ENABLED, enabled).apply()
    }

    fun isBleRelayEnabled(): Boolean = prefs.getBoolean(KEY_BLE_RELAY_ENABLED, false)

    fun setStandaloneMode(enabled: Boolean) {
        prefs.edit().putBoolean(KEY_STANDALONE_MODE, enabled).apply()
    }

    fun isStandaloneMode(): Boolean = prefs.getBoolean(KEY_STANDALONE_MODE, false)

    fun saveOwnerName(name: String) {
        prefs.edit().putString(KEY_OWNER_NAME, name.trim().ifBlank { "Owner" }).apply()
    }

    fun ownerName(): String = prefs.getString(KEY_OWNER_NAME, "Owner") ?: "Owner"

    fun saveSelectedStandaloneAsrId(modelId: String) {
        prefs.edit().putString(KEY_STANDALONE_ASR_ID, modelId.trim()).apply()
    }

    fun selectedStandaloneAsrId(): String =
        prefs.getString(KEY_STANDALONE_ASR_ID, DEFAULT_STANDALONE_ASR_ID)
            ?.takeIf { it.isNotBlank() } ?: DEFAULT_STANDALONE_ASR_ID

    fun saveSelectedStandaloneLlmId(modelId: String) {
        prefs.edit().putString(KEY_STANDALONE_LLM_ID, modelId.trim()).apply()
    }

    fun selectedStandaloneLlmId(): String =
        prefs.getString(KEY_STANDALONE_LLM_ID, DEFAULT_STANDALONE_LLM_ID)
            ?.takeIf { it.isNotBlank() } ?: DEFAULT_STANDALONE_LLM_ID

    fun setAllowLlmOnBattery(allowed: Boolean) {
        prefs.edit().putBoolean(KEY_ALLOW_LLM_ON_BATTERY, allowed).apply()
    }

    fun allowLlmOnBattery(): Boolean = prefs.getBoolean(KEY_ALLOW_LLM_ON_BATTERY, false)

    fun setAutoCheckUpdates(enabled: Boolean) {
        prefs.edit().putBoolean(KEY_AUTO_CHECK_UPDATES, enabled).apply()
    }

    fun isAutoCheckUpdatesEnabled(): Boolean = prefs.getBoolean(KEY_AUTO_CHECK_UPDATES, true)

    fun setLastUpdateCheckMs(epochMs: Long) {
        prefs.edit().putLong(KEY_LAST_UPDATE_CHECK_MS, epochMs).apply()
    }

    fun lastUpdateCheckMs(): Long = prefs.getLong(KEY_LAST_UPDATE_CHECK_MS, 0L)

    fun setDismissedUpdateVersion(version: String) {
        prefs.edit().putString(KEY_DISMISSED_UPDATE_VERSION, version.trim()).apply()
    }

    fun dismissedUpdateVersion(): String = prefs.getString(KEY_DISMISSED_UPDATE_VERSION, "") ?: ""

    fun clearSession() {
        prefs.edit()
            .remove(KEY_TOKEN_CT)
            .remove(KEY_TOKEN_IV)
            .remove(KEY_TLS_SPKI_PIN)
            .putBoolean(KEY_ONBOARDED, false)
            .putBoolean(KEY_BLE_RELAY_ENABLED, false)
            .apply()
    }

    private fun getOrCreateSecretKey(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = ks.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return existing

        val keyGen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        keyGen.init(spec)
        return keyGen.generateKey()
    }

    companion object {
        private const val PREFS_NAME = "citta_secure_prefs"
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "citta_device_token_aes256"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val KEY_TOKEN_CT = "token_ct"
        private const val KEY_TOKEN_IV = "token_iv"
        private const val KEY_TLS_SPKI_PIN = "tls_spki_pin"
        private const val KEY_LAN_URL = "lan_url"
        private const val KEY_TS_URL = "tailscale_url"
        private const val KEY_THEME = "theme_id"
        private const val KEY_ONBOARDED = "onboarded"
        private const val KEY_PAIRED_OMI_MAC = "paired_omi_mac"
        private const val KEY_BLE_RELAY_ENABLED = "ble_relay_enabled"
        private const val KEY_STANDALONE_MODE = "standalone_mode"
        private const val KEY_OWNER_NAME = "owner_name"
        private const val KEY_STANDALONE_ASR_ID = "standalone_asr_id"
        private const val KEY_STANDALONE_LLM_ID = "standalone_llm_id"
        private const val KEY_ALLOW_LLM_ON_BATTERY = "allow_llm_on_battery"
        private const val DEFAULT_STANDALONE_ASR_ID = "parakeet-tdt-0.6b-v3-int8"
        private const val DEFAULT_STANDALONE_LLM_ID = "gemma-3-1b-q4"
        private const val KEY_AUTO_CHECK_UPDATES = "auto_check_updates"
        private const val KEY_LAST_UPDATE_CHECK_MS = "last_update_check_ms"
        private const val KEY_DISMISSED_UPDATE_VERSION = "dismissed_update_version"
    }
}
