package com.udppunch.app

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Encrypts saved wake passwords with a key that Android keeps and never gives out. Called from phone.py. */
object Vault {
    private const val STORE = "AndroidKeyStore"
    private const val NAME = "saved-wake-passwords"

    @Synchronized
    private fun key(): SecretKey {
        val store = KeyStore.getInstance(STORE).apply { load(null) }
        (store.getKey(NAME, null) as? SecretKey)?.let { return it }
        val use = KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE).apply {
            init(
                KeyGenParameterSpec.Builder(NAME, use).setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build(),
            )
        }.generateKey()
    }

    private fun cipher() = Cipher.getInstance("AES/GCM/NoPadding")

    /** [data] and the result are Base64. It opens only with the same [context]. */
    @JvmStatic
    fun protect(data: String, context: String): String {
        val cipher = cipher().apply { init(Cipher.ENCRYPT_MODE, key()); updateAAD(context.toByteArray()) }
        val sealed = cipher.doFinal(Base64.decode(data, Base64.NO_WRAP))
        return Base64.encodeToString(cipher.iv + sealed, Base64.NO_WRAP)
    }

    @JvmStatic
    fun unprotect(text: String, context: String): String {
        val all = Base64.decode(text, Base64.NO_WRAP)
        val cipher = cipher().apply {
            init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, all, 0, 12))
            updateAAD(context.toByteArray())
        }
        return Base64.encodeToString(cipher.doFinal(all, 12, all.size - 12), Base64.NO_WRAP)
    }
}
