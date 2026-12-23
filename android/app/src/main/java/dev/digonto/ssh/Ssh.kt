package dev.digonto.ssh

import com.jcraft.jsch.ChannelSftp
import com.jcraft.jsch.ChannelShell
import com.jcraft.jsch.HostKey
import com.jcraft.jsch.HostKeyRepository
import com.jcraft.jsch.JSch
import com.jcraft.jsch.Session
import com.jcraft.jsch.UserInfo
import org.json.JSONObject
import java.io.InputStream
import java.io.OutputStream
import java.security.MessageDigest
import java.util.Base64
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** the same fingerprint text as the desktop app: SHA256:<base64 without '='> of the server key */
fun fingerprint(key: ByteArray) = "SHA256:" + Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-256").digest(key)).trimEnd('=')

/**
 * One open connection: a terminal (shell with a pty) and, when wanted, SFTP. Lives outside the screens (App.sessions),
 * so turning the phone or leaving the screen does not drop it.
 */
class Conn(val host: JSONObject, private val vault: Vault?) {
    val term = Term(80, 24)
    private var session: Session? = null
    private var shell: ChannelShell? = null
    private var out: OutputStream? = null
    @Volatile var closed = false; private set
    @Volatile var error: String? = null
    var onUpdate: (() -> Unit)? = null
    /** asks the person whether to trust a new or changed server key; called on a background thread, answers there */
    var askTrust: ((hostPort: String, fp: String, changed: Boolean) -> Boolean)? = null
    var askPassword: ((prompt: String) -> String?)? = null

    val title: String get() = host.optString("name").ifEmpty { host.optString("user") + "@" + host.optString("host") }
    private val hostPort get() = host.optString("host") + ":" + host.optInt("port", 22)

    private fun open(): Session {
        session?.let { if (it.isConnected) return it }
        val jsch = JSch()
        val keyText = host.optString("key")
        if (host.optString("auth") == "key" && keyText.isNotBlank()) {
            val pass = host.optString("key_pass").ifEmpty { null }?.toByteArray()
            jsch.addIdentity(title, keyText.toByteArray(), null, pass)
        }
        jsch.hostKeyRepository = Trust()
        val s = jsch.getSession(host.optString("user"), host.optString("host"), host.optInt("port", 22))
        val pw = host.optString("password")
        if (pw.isNotEmpty()) s.setPassword(pw)
        s.userInfo = Prompts()
        s.setConfig("PreferredAuthentications", "publickey,keyboard-interactive,password")
        s.setServerAliveInterval(30_000)
        s.connect(15_000)
        session = s
        return s
    }

    /** connect and start the shell; blocks: call it off the main thread */
    fun start(cols: Int, rows: Int) {
        try {
            term.resize(cols, rows)
            val s = open()
            val ch = s.openChannel("shell") as ChannelShell
            ch.setPtyType("xterm-256color", cols, rows, 0, 0)
            ch.setEnv("LANG", "en_US.UTF-8")
            val input: InputStream = ch.inputStream
            out = ch.outputStream
            ch.connect(10_000)
            shell = ch
            host.optString("command").takeIf { it.isNotBlank() }?.let { send((it + "\n").toByteArray()) }
            val buf = ByteArray(16384)
            while (!closed) {
                val n = input.read(buf)
                if (n < 0) break
                synchronized(term) {
                    term.feed(buf, n)
                    if (term.responses.isNotEmpty()) { term.responses.forEach { send(it) }; term.responses.clear() }
                }
                onUpdate?.invoke()
            }
        } catch (e: Exception) {
            if (!closed) error = e.message ?: e.javaClass.simpleName
        } finally {
            closed = true
            onUpdate?.invoke()
        }
    }

    fun send(b: ByteArray) {
        val o = out ?: return
        Thread { try { synchronized(o) { o.write(b); o.flush() } } catch (_: Exception) {} }.start()
    }

    fun resize(cols: Int, rows: Int) {
        synchronized(term) { term.resize(cols, rows) }
        try { shell?.setPtySize(cols, rows, 0, 0) } catch (_: Exception) {}
    }

    fun sftp(): ChannelSftp {
        val ch = open().openChannel("sftp") as ChannelSftp
        ch.connect(10_000)
        return ch
    }

    fun close() {
        closed = true
        try { shell?.disconnect() } catch (_: Exception) {}
        try { session?.disconnect() } catch (_: Exception) {}
    }

    /** known server keys live in the vault (shared with the computers), like the desktop app */
    private inner class Trust : HostKeyRepository {
        override fun check(host: String, key: ByteArray): Int {
            val fp = fingerprint(key)
            val known = vault?.known(hostPort)
            if (known == fp) return HostKeyRepository.OK
            val ok = askTrust?.invoke(hostPort, fp, known != null) ?: false
            if (!ok) return HostKeyRepository.CHANGED
            vault?.trust(hostPort, fp)
            return HostKeyRepository.OK
        }
        override fun add(hostkey: HostKey?, ui: UserInfo?) {}
        override fun remove(host: String?, type: String?) {}
        override fun remove(host: String?, type: String?, key: ByteArray?) {}
        override fun getKnownHostsRepositoryID() = "digonto-vault"
        override fun getHostKey(): Array<HostKey> = emptyArray()
        override fun getHostKey(host: String?, type: String?): Array<HostKey> = emptyArray()
    }

    private inner class Prompts : UserInfo, com.jcraft.jsch.UIKeyboardInteractive {
        private var pw: String? = null
        override fun getPassphrase() = host.optString("key_pass").ifEmpty { null }
        override fun getPassword() = pw
        override fun promptPassword(message: String): Boolean {
            pw = host.optString("password").ifEmpty { askPassword?.invoke(message) }
            return pw != null
        }
        override fun promptPassphrase(message: String) = host.optString("key_pass").isNotEmpty()
        override fun promptYesNo(message: String) = false
        override fun showMessage(message: String) {}
        override fun promptKeyboardInteractive(dest: String?, name: String?, instruction: String?, prompt: Array<out String>, echo: BooleanArray): Array<String>? {
            val stored = host.optString("password")
            return Array(prompt.size) { i -> if (stored.isNotEmpty()) stored else askPassword?.invoke(prompt[i]) ?: return null }
        }
    }
}

/** a simple "wait for the person's answer" helper for the background thread */
class Answer<T> {
    private val latch = CountDownLatch(1)
    @Volatile private var value: T? = null
    fun set(v: T?) { value = v; latch.countDown() }
    fun await(): T? { latch.await(5, TimeUnit.MINUTES); return value }
}

object Sessions {
    val open = ArrayList<Conn>()
    var vault: Vault? = null
}
