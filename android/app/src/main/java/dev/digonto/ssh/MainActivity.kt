package dev.digonto.ssh

import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** sign in to the host vault (the same account as on the computers), then the list of servers */
class MainActivity : AppCompatActivity() {

    private lateinit var body: LinearLayout
    private lateinit var bar: LinearLayout

    private val chooseFolder = registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
            Vault.useFolder(this, uri)
            draw()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        bar = header(tr("Digonto SSH"), "Your servers - terminal and files", null)
        root.addView(bar)
        val scroll = ScrollView(this)
        body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(14), dp(16), dp(24)) }
        scroll.addView(body)
        root.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))
        setContentView(root)
        if (savedInstanceState == null) Splash.show(this, tr("Digonto SSH"))
    }

    override fun onResume() {
        super.onResume()
        val v = Sessions.vault
        if (v != null) lifecycleScope.launch { withContext(Dispatchers.IO) { v.refresh() }; draw() } else draw()
    }

    private fun draw() {
        body.removeAllViews()
        while (bar.childCount > 2) bar.removeViewAt(2)
        if (Sessions.vault == null) signIn() else hosts()
    }

    private fun signIn() {
        body.addView(TextView(this).apply {
            text = tr("Your saved servers are kept in one encrypted file. Use the same e-mail, password and folder as on your computers ") +
                "(for example your Digonto Sync folder) and you get the same servers here."
            textSize = 14f; setTextColor(Dg.INK); setLineSpacing(0f, 1.15f)
        })
        body.addView(label(tr("Folder")))
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = android.view.Gravity.CENTER_VERTICAL }
        row.addView(TextView(this).apply { text = Vault.folderName(this@MainActivity); textSize = 15f; setTextColor(Dg.INK) }, LinearLayout.LayoutParams(0, WRAP, 1f))
        row.addView(plainButton(tr("Choose…")) { chooseFolder.launch(null) })
        body.addView(row)
        body.addView(label(tr("E-mail")))
        val email = field(tr("you@example.com"), Vault.savedEmail(this)).apply { inputType = android.text.InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS or android.text.InputType.TYPE_CLASS_TEXT }
        body.addView(email)
        body.addView(label(tr("Password")))
        val pw = field(tr("Password"), password = true)
        body.addView(pw)
        val status = TextView(this).apply { textSize = 13f; setTextColor(Dg.ACCENT); setPadding(dp(2), dp(8), 0, 0) }
        body.addView(status)
        fun go(create: Boolean) {
            status.setTextColor(Dg.SOFT); status.text = tr("Opening… (this takes a second, the key is made slowly on purpose)")
            lifecycleScope.launch {
                val r = withContext(Dispatchers.IO) {
                    runCatching {
                        if (create) Vault.create(this@MainActivity, email.text.toString(), pw.text.toString())
                        else Vault.open(this@MainActivity, email.text.toString(), pw.text.toString())
                    }
                }
                r.onSuccess { Sessions.vault = it; pw.setText(""); draw() }
                 .onFailure { status.setTextColor(Dg.ACCENT); status.text = it.message ?: "Could not open." }
            }
        }
        body.addView(mainButton(tr("Sign in")) { go(false) }.lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(16) })
        body.addView(plainButton(tr("Create a new account")) {
            AlertDialog.Builder(this).setTitle(tr("Create a new account?"))
                .setMessage("A new encrypted file is made in ${Vault.folderName(this)}. There is no way to get it back if you forget the password.")
                .setPositiveButton(tr("Create")) { _, _ -> go(true) }.setNegativeButton(tr("Cancel"), null).show()
        }.lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(8) })
    }

    private fun hosts() {
        val v = Sessions.vault!!
        headerAction(bar, tr("+ Add")) { startActivity(Intent(this, HostActivity::class.java)) }
        headerAction(bar, "⋯") {
            AlertDialog.Builder(this).setItems(arrayOf(tr("Sign out"), tr("About the vault"))) { _, w ->
                if (w == 0) { Sessions.open.forEach { it.close() }; Sessions.open.clear(); Sessions.vault = null; draw() }
                else AlertDialog.Builder(this).setTitle(tr("Vault")).setMessage("${v.email}\n${Vault.folderName(this)}").setPositiveButton(tr("OK"), null).show()
            }.show()
        }
        val live = Sessions.open.filter { !it.closed }
        if (live.isNotEmpty()) {
            body.addView(label(tr("Connected")))
            live.forEach { c ->
                body.addView(card(c.title, "Tap to go back to the terminal", 0xFF1E9E7A.toInt()) {
                    startActivity(Intent(this, TermActivity::class.java).putExtra("conn", Sessions.open.indexOf(c)))
                }, LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(8) })
            }
        }
        val list = v.hosts()
        if (list.isEmpty()) {
            body.addView(TextView(this).apply {
                text = tr("No servers yet. Tap + Add, or add them in Digonto SSH on your computer - they show up here by themselves.")
                textSize = 14f; setTextColor(Dg.SOFT); setPadding(dp(2), dp(10), 0, 0)
            })
            return
        }
        var group: String? = null
        for (h in list) {
            val g = h.optString("group")
            if (g != group) { group = g; body.addView(label(g.ifEmpty { "Servers" })) }
            val name = h.optString("name").ifEmpty { h.optString("host") }
            val sub = h.optString("user") + "@" + h.optString("host") + (if (h.optInt("port", 22) != 22) ":" + h.optInt("port") else "")
            body.addView(card(name, sub, null) { connect(h.getString("id")) }.apply {
                setOnLongClickListener { menu(h.getString("id"), name); true }
            }, LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(8) })
        }
        body.addView(TextView(this).apply { text = tr("Hold a server for Files, Edit and Delete."); textSize = 12f; setTextColor(Dg.SOFT); setPadding(dp(2), dp(6), 0, 0) })
    }

    private fun connect(id: String) = startActivity(Intent(this, TermActivity::class.java).putExtra("host", id))

    private fun menu(id: String, name: String) {
        AlertDialog.Builder(this).setTitle(name).setItems(arrayOf(tr("Terminal"), "Files (SFTP)", "Edit", "Delete")) { _, w ->
            when (w) {
                0 -> connect(id)
                1 -> startActivity(Intent(this, FilesActivity::class.java).putExtra("host", id))
                2 -> startActivity(Intent(this, HostActivity::class.java).putExtra("host", id))
                3 -> AlertDialog.Builder(this).setMessage("Delete $name from your servers (on all your devices)?")
                    .setPositiveButton(tr("Delete")) { _, _ ->
                        lifecycleScope.launch {
                            val ok = withContext(Dispatchers.IO) { runCatching { Sessions.vault?.delete(id) }.isSuccess }
                            if (!ok) Toast.makeText(this@MainActivity, tr("Could not save"), Toast.LENGTH_LONG).show()
                            draw()
                        }
                    }.setNegativeButton(tr("Cancel"), null).show()
            }
        }.show()
    }

    private fun card(title: String, sub: String, dot: Int?, onClick: () -> Unit) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16), dp(12), dp(16), dp(12))
        background = GradientDrawable().apply { cornerRadius = dpf(14f); setColor(Dg.CARD); setStroke(dp(1), dot ?: Dg.LINE) }
        addView(TextView(this@MainActivity).apply { text = title; textSize = 16f; setTextColor(Dg.INK); setTypeface(typeface, Typeface.BOLD) })
        addView(TextView(this@MainActivity).apply { text = sub; textSize = 13f; setTextColor(Dg.SOFT); typeface = Typeface.MONOSPACE })
        setOnClickListener { onClick() }
    }
}
