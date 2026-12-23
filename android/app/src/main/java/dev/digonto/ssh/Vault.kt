package dev.digonto.ssh

import android.content.Context
import android.net.Uri
import androidx.documentfile.provider.DocumentFile
import org.bouncycastle.crypto.generators.SCrypt
import org.json.JSONObject
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

class VaultException(msg: String) : Exception(msg)

/**
 * The encrypted host vault, the same file format as the desktop app (sshkit/vault.py): a small JSON header and an
 * AES-256-GCM body, key = scrypt(password, salt + email). Put it in a folder you share with Digonto Sync and the
 * phone and every computer have the same hosts. Crypto and merge are plain Kotlin (unit-tested).
 */
object VaultCrypto {
    const val N = 1 shl 15; const val R = 8; const val P = 1

    fun norm(email: String) = email.trim().lowercase()

    fun fileName(email: String): String {
        val h = MessageDigest.getInstance("SHA-256").digest(norm(email).toByteArray()).joinToString("") { "%02x".format(it) }
        return "digonto-ssh-${h.take(12)}.vault"
    }

    fun key(password: String, salt: ByteArray, email: String): ByteArray =
        SCrypt.generate(password.toByteArray(Charsets.UTF_8), salt + norm(email).toByteArray(), N, R, P, 32)

    private fun b(x: ByteArray) = Base64.getEncoder().encodeToString(x)
    private fun u(x: String) = Base64.getDecoder().decode(x)

    fun decrypt(doc: JSONObject, key: ByteArray): JSONObject {
        val aad = "digonto-ssh|${doc.getInt("v")}|${doc.getString("salt")}".toByteArray()
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, u(doc.getString("nonce"))))
        c.updateAAD(aad)
        val raw = try { c.doFinal(u(doc.getString("ct"))) } catch (e: Exception) { throw VaultException("Wrong password (or the file is damaged).") }
        return JSONObject(String(raw, Charsets.UTF_8))
    }

    fun encrypt(data: JSONObject, key: ByteArray, salt: ByteArray): JSONObject {
        val nonce = ByteArray(12).also { SecureRandom().nextBytes(it) }
        val doc = JSONObject().put("v", 1).put("kdf", "scrypt").put("n", N).put("r", R).put("p", P).put("salt", b(salt)).put("nonce", b(nonce))
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        c.updateAAD("digonto-ssh|1|${doc.getString("salt")}".toByteArray())
        return doc.put("ct", b(c.doFinal(data.toString().toByteArray(Charsets.UTF_8))))
    }

    fun salt(doc: JSONObject) = u(doc.getString("salt"))
    fun newSalt() = ByteArray(16).also { SecureRandom().nextBytes(it) }

    fun empty() = JSONObject().put("hosts", JSONObject()).put("gone", JSONObject()).put("known", JSONObject())
        .put("ktime", JSONObject()).put("kgone", JSONObject()).put("updated", 0.0)

    private fun JSONObject.obj(k: String) = optJSONObject(k) ?: JSONObject().also { put(k, it) }

    /** per host the newest change wins; deleted hosts stay deleted unless edited later (same rules as the desktop) */
    fun merge(mine: JSONObject, other: JSONObject) {
        val hosts = mine.obj("hosts"); val gone = mine.obj("gone")
        other.optJSONObject("gone")?.let { g -> g.keys().forEach { k -> gone.put(k, maxOf(g.getDouble(k), gone.optDouble(k, 0.0))) } }
        other.optJSONObject("hosts")?.let { oh ->
            oh.keys().forEach { k ->
                val h = oh.getJSONObject(k)
                if (!hosts.has(k) || h.optDouble("mod", 0.0) > hosts.getJSONObject(k).optDouble("mod", 0.0)) hosts.put(k, h)
            }
        }
        hosts.keys().asSequence().toList().forEach { k ->
            if (gone.has(k) && gone.getDouble(k) >= hosts.getJSONObject(k).optDouble("mod", 0.0)) hosts.remove(k)
        }
        val known = mine.obj("known"); val ktime = mine.obj("ktime"); val kgone = mine.obj("kgone")
        other.optJSONObject("kgone")?.let { g -> g.keys().forEach { k -> kgone.put(k, maxOf(g.getDouble(k), kgone.optDouble(k, 0.0))) } }
        val ot = other.optJSONObject("ktime") ?: JSONObject()
        other.optJSONObject("known")?.let { ok ->
            ok.keys().forEach { k ->
                if (!known.has(k) || ot.optDouble(k, 0.0) > ktime.optDouble(k, 0.0)) { known.put(k, ok.getString(k)); ktime.put(k, ot.optDouble(k, 0.0)) }
            }
        }
        known.keys().asSequence().toList().forEach { k -> if (kgone.has(k) && kgone.getDouble(k) >= ktime.optDouble(k, 0.0)) known.remove(k) }
        mine.put("updated", maxOf(mine.optDouble("updated", 0.0), other.optDouble("updated", 0.0)))
    }

    val FIELDS = linkedMapOf<String, Any>("name" to "", "host" to "", "port" to 22, "user" to "", "auth" to "password", "password" to "",
        "key" to "", "key_pass" to "", "group" to "", "note" to "", "command" to "", "jump" to "", "forwards" to "")

    fun newHost(): JSONObject {
        val h = JSONObject()
        FIELDS.forEach { (k, v) -> h.put(k, v) }
        return h.put("id", UUID.randomUUID().toString().replace("-", "").take(12))
    }

    fun now() = System.currentTimeMillis() / 1000.0
}

/** where the vault file is: a folder you chose (DocumentFile tree) or the app's own folder */
class Vault private constructor(private val ctx: Context, private val dir: DocumentFile, val email: String,
                                private val key: ByteArray, private val salt: ByteArray) {
    var data: JSONObject = VaultCrypto.empty(); private set
    private var stamp = 0L

    companion object {
        private fun prefs(ctx: Context) = ctx.getSharedPreferences("vault", Context.MODE_PRIVATE)

        fun folder(ctx: Context): DocumentFile {
            prefs(ctx).getString("tree", null)?.let { s ->
                DocumentFile.fromTreeUri(ctx, Uri.parse(s))?.takeIf { it.canWrite() }?.let { return it }
            }
            return DocumentFile.fromFile(java.io.File(ctx.filesDir, "vault").apply { mkdirs() })
        }

        fun folderName(ctx: Context): String {
            val s = prefs(ctx).getString("tree", null) ?: return "On this phone"
            return Uri.decode(s).substringAfterLast(':').ifEmpty { "Chosen folder" }
        }

        fun useFolder(ctx: Context, uri: Uri?) = prefs(ctx).edit().putString("tree", uri?.toString()).apply()
        fun savedEmail(ctx: Context) = prefs(ctx).getString("email", "") ?: ""

        fun exists(ctx: Context, email: String) = folder(ctx).findFile(VaultCrypto.fileName(email)) != null

        fun open(ctx: Context, email: String, password: String): Vault {
            val d = folder(ctx)
            val f = d.findFile(VaultCrypto.fileName(email)) ?: throw VaultException("No account for this e-mail in that folder. Check the folder, or create the account.")
            val doc = JSONObject(read(ctx, f))
            val salt = VaultCrypto.salt(doc)
            val key = VaultCrypto.key(password, salt, email)
            val v = Vault(ctx, d, VaultCrypto.norm(email), key, salt)
            VaultCrypto.merge(v.data, VaultCrypto.decrypt(doc, key))
            v.stamp = f.lastModified()
            prefs(ctx).edit().putString("email", email.trim()).apply()
            return v
        }

        fun create(ctx: Context, email: String, password: String): Vault {
            if (!email.contains("@")) throw VaultException("Enter a valid e-mail address.")
            if (password.length < 8) throw VaultException("Use a password of at least 8 characters - it protects all your saved logins.")
            if (exists(ctx, email)) throw VaultException("This e-mail already has an account in that folder. Use Sign in.")
            val salt = VaultCrypto.newSalt()
            val v = Vault(ctx, folder(ctx), VaultCrypto.norm(email), VaultCrypto.key(password, salt, email), salt)
            v.save()
            prefs(ctx).edit().putString("email", email.trim()).apply()
            return v
        }

        private fun read(ctx: Context, f: DocumentFile) =
            ctx.contentResolver.openInputStream(f.uri)?.use { String(it.readBytes(), Charsets.UTF_8) } ?: throw VaultException("Cannot read the vault file.")
    }

    private fun file() = dir.findFile(VaultCrypto.fileName(email))

    /** pick up what another device wrote meanwhile */
    fun refresh(): Boolean {
        val f = file() ?: return false
        if (f.lastModified() == stamp) return false
        return try {
            VaultCrypto.merge(data, VaultCrypto.decrypt(JSONObject(read(ctx, f)), key)); stamp = f.lastModified(); true
        } catch (_: Exception) { false }
    }

    fun save() {
        refresh()
        data.put("updated", VaultCrypto.now())
        val text = VaultCrypto.encrypt(data, key, salt).toString()
        val f = file() ?: dir.createFile("application/octet-stream", VaultCrypto.fileName(email)) ?: throw VaultException("Cannot write in that folder.")
        if (f.name != VaultCrypto.fileName(email)) f.renameTo(VaultCrypto.fileName(email))
        ctx.contentResolver.openOutputStream(f.uri, "wt")?.use { it.write(text.toByteArray()) } ?: throw VaultException("Cannot write the vault file.")
        stamp = f.lastModified()
    }

    fun hosts(): List<JSONObject> {
        val h = data.getJSONObject("hosts")
        return h.keys().asSequence().map { h.getJSONObject(it) }.sortedWith(compareBy({ it.optString("group").lowercase() }, { it.optString("name").lowercase() })).toList()
    }

    fun host(id: String): JSONObject? = data.getJSONObject("hosts").optJSONObject(id)

    fun put(h: JSONObject) {
        h.put("mod", VaultCrypto.now())
        data.getJSONObject("hosts").put(h.getString("id"), h)
        data.getJSONObject("gone").remove(h.getString("id"))
        save()
    }

    fun delete(id: String) {
        data.getJSONObject("hosts").remove(id)
        data.getJSONObject("gone").put(id, VaultCrypto.now())
        save()
    }

    fun known(hostPort: String): String? = data.getJSONObject("known").optString(hostPort, "").ifEmpty { null }

    fun trust(hostPort: String, fp: String) {
        data.getJSONObject("known").put(hostPort, fp)
        data.optJSONObject("ktime")?.put(hostPort, VaultCrypto.now())
        data.optJSONObject("kgone")?.remove(hostPort)
        save()
    }
}
