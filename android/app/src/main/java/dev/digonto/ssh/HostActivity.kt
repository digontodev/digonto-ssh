package dev.digonto.ssh

import android.content.ClipData
import android.content.ClipboardManager
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jcraft.jsch.JSch
import com.jcraft.jsch.KeyPair
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream

/** add or edit a server */
class HostActivity : AppCompatActivity() {

    private lateinit var key: android.widget.EditText

    private val loadKey = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri ?: return@registerForActivityResult
        val t = contentResolver.openInputStream(uri)?.use { String(it.readBytes()) } ?: ""
        if (!t.contains("PRIVATE KEY")) Toast.makeText(this, tr("That does not look like a private key file"), Toast.LENGTH_LONG).show()
        key.setText(t.trim())
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val v = Sessions.vault ?: run { finish(); return }
        val editing = intent.getStringExtra("host")?.let { v.host(it) }
        val h = editing?.let { org.json.JSONObject(it.toString()) } ?: VaultCrypto.newHost()
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        val bar = header(if (editing != null) "Edit server" else "Add a server", null) { finish() }
        root.addView(bar)
        val scroll = ScrollView(this)
        val body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(6), dp(16), dp(24)) }
        scroll.addView(body)
        root.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))

        fun add(lbl: String, f: android.widget.EditText) = f.also { body.addView(label(lbl)); body.addView(it) }
        val name = add("Name", field(tr("My server"), h.optString("name")))
        val host = add("Address", field(tr("192.168.2.42 or example.com"), h.optString("host")))
        val port = add("Port", field("22", h.optInt("port", 22).toString(), number = true))
        val user = add("User", field(tr("root"), h.optString("user")))
        body.addView(label(tr("Sign in with")))
        val auth = RadioGroup(this).apply { orientation = RadioGroup.HORIZONTAL }
        val rPw = RadioButton(this).apply { text = tr("Password"); id = 1 }
        val rKey = RadioButton(this).apply { text = tr("Key"); id = 2 }
        auth.addView(rPw); auth.addView(rKey)
        body.addView(auth)
        val pwLabel = label(tr("Password (leave empty to be asked each time)"))
        val pw = field("", h.optString("password"), password = true)
        body.addView(pwLabel); body.addView(pw)
        val keyLabel = label(tr("Private key"))
        key = field(tr("-----BEGIN OPENSSH PRIVATE KEY-----"), h.optString("key"), lines = 4)
        val keyPass = field(tr("Key passphrase (if it has one)"), h.optString("key_pass"), password = true)
        val keyButtons = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        keyButtons.addView(plainButton(tr("Load key file")) { loadKey.launch(arrayOf("*/*")) }, LinearLayout.LayoutParams(0, WRAP, 1f).apply { marginEnd = dp(8) })
        keyButtons.addView(plainButton(tr("Make a new key")) { makeKey(name.text.toString()) }, LinearLayout.LayoutParams(0, WRAP, 1f))
        val keyViews = listOf(keyLabel, key, keyPass, keyButtons)
        keyViews.forEach { body.addView(it) }
        (keyPass.layoutParams as? LinearLayout.LayoutParams)?.topMargin = dp(8)
        fun show() {
            val isKey = auth.checkedRadioButtonId == 2
            keyViews.forEach { it.visibility = if (isKey) android.view.View.VISIBLE else android.view.View.GONE }
            pwLabel.visibility = if (isKey) android.view.View.GONE else android.view.View.VISIBLE
            pw.visibility = pwLabel.visibility
        }
        auth.setOnCheckedChangeListener { _, _ -> show() }
        auth.check(if (h.optString("auth") == "key") 2 else 1)
        show()
        val group = add("Group (optional)", field(tr("Home"), h.optString("group")))
        val cmd = add("Run after connecting (optional)", field(tr("tmux attach || tmux"), h.optString("command")))
        val note = add("Note (optional)", field("", h.optString("note")))

        body.addView(mainButton(tr("Save")) {
            if (host.text.isBlank()) { host.error = "Needed"; return@mainButton }
            h.put("name", name.text.toString().trim()).put("host", host.text.toString().trim())
                .put("port", port.text.toString().toIntOrNull() ?: 22).put("user", user.text.toString().trim())
                .put("auth", if (auth.checkedRadioButtonId == 2) "key" else "password")
                .put("password", if (auth.checkedRadioButtonId == 2) "" else pw.text.toString())
                .put("key", if (auth.checkedRadioButtonId == 2) key.text.toString().trim() else "")
                .put("key_pass", if (auth.checkedRadioButtonId == 2) keyPass.text.toString() else "")
                .put("group", group.text.toString().trim()).put("command", cmd.text.toString()).put("note", note.text.toString())
            lifecycleScope.launch {
                val r = withContext(Dispatchers.IO) { runCatching { v.put(h) } }
                r.onSuccess { finish() }.onFailure { Toast.makeText(this@HostActivity, "Could not save: ${it.message}", Toast.LENGTH_LONG).show() }
            }
        }.lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(18) })
        setContentView(root)
    }

    /** a new RSA 3072 key: the private part stays in the vault, the public part is copied to put on the server */
    private fun makeKey(comment: String) {
        lifecycleScope.launch {
            val r = withContext(Dispatchers.Default) {
                runCatching {
                    val kp = KeyPair.genKeyPair(JSch(), KeyPair.RSA, 3072)
                    val priv = ByteArrayOutputStream().also { kp.writePrivateKey(it) }.toString()
                    val pub = ByteArrayOutputStream().also { kp.writePublicKey(it, comment.ifBlank { "digonto-phone" }) }.toString().trim()
                    kp.dispose()
                    priv to pub
                }
            }
            r.onSuccess { (priv, pub) ->
                key.setText(priv.trim())
                (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("public key", pub))
                AlertDialog.Builder(this@HostActivity).setTitle(tr("New key made"))
                    .setMessage("The public key is copied. Add it on the server to ~/.ssh/authorized_keys, then save here.\n\n$pub")
                    .setPositiveButton(tr("OK"), null).show()
            }.onFailure { Toast.makeText(this@HostActivity, "Could not make a key: ${it.message}", Toast.LENGTH_LONG).show() }
        }
    }
}
