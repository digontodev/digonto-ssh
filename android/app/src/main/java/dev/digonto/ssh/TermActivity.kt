package dev.digonto.ssh

import android.content.ClipboardManager
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity

/** the terminal of one server, with a row of keys a phone keyboard does not have */
class TermActivity : AppCompatActivity() {

    private lateinit var view: TermView
    private lateinit var status: TextView
    private var conn: Conn? = null
    private var ctrlKey: TextView? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val existing = intent.getIntExtra("conn", -1).takeIf { it >= 0 }?.let { Sessions.open.getOrNull(it) }
        val c = existing ?: run {
            val h = intent.getStringExtra("host")?.let { Sessions.vault?.host(it) } ?: run { finish(); return }
            Conn(org.json.JSONObject(h.toString()), Sessions.vault).also { Sessions.open.add(it) }
        }
        conn = c

        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(TermView.BG) }
        val bar = header(c.title, null) { finish() }
        bar.setPadding(dp(10), dp(6), dp(8), dp(6))
        headerAction(bar, tr("Files")) { startActivity(Intent(this, FilesActivity::class.java).putExtra("conn", Sessions.open.indexOf(c))) }
        headerAction(bar, "⋯") { more() }
        root.addView(bar)
        status = TextView(this).apply { setTextColor(Color.WHITE); textSize = 13f; setPadding(dp(12), dp(6), dp(12), dp(6)); setBackgroundColor(0xFF8A2150.toInt()) }
        root.addView(status)
        view = TermView(this).also { it.conn = c; it.onCtrlUsed = { drawCtrl() } }
        root.addView(FrameLayout(this).apply { addView(view) }, LinearLayout.LayoutParams(MATCH, 0, 1f))
        root.addView(keys())
        setContentView(root)

        c.onUpdate = { view.postInvalidate(); runOnUiThread { drawStatus() } }
        c.askTrust = { hp, fp, changed ->
            val a = Answer<Boolean>()
            runOnUiThread {
                AlertDialog.Builder(this).setTitle(if (changed) "The server key has CHANGED" else "New server")
                    .setMessage(if (changed) "$hp now shows a different key:\n$fp\n\nIf you did not reinstall that server, someone may be in between. Only go on if you are sure."
                                else "First time connecting to $hp.\nIts key fingerprint is:\n$fp\n\nTrust it? It is remembered on all your devices.")
                    .setPositiveButton(if (changed) "Trust the new key" else "Trust") { _, _ -> a.set(true) }
                    .setNegativeButton(tr("Cancel")) { _, _ -> a.set(false) }
                    .setOnCancelListener { a.set(false) }.show()
            }
            a.await() == true
        }
        c.askPassword = { prompt ->
            val a = Answer<String>()
            runOnUiThread {
                val f = field(tr("Password"), password = true)
                AlertDialog.Builder(this).setTitle(c.title).setMessage(prompt.trim()).setView(FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(f) })
                    .setPositiveButton(tr("OK")) { _, _ -> a.set(f.text.toString()) }
                    .setNegativeButton(tr("Cancel")) { _, _ -> a.set(null) }
                    .setOnCancelListener { a.set(null) }.show()
            }
            a.await()
        }
        if (existing == null) startConn() else drawStatus()
        view.post { view.showKeyboard() }
    }

    private fun startConn() {
        status.text = tr("Connecting…"); status.visibility = android.view.View.VISIBLE
        view.post {
            val (cols, rows) = view.gridSize()
            Thread { conn?.start(cols, rows) }.start()
        }
    }

    private fun drawStatus() {
        val c = conn ?: return
        when {
            c.closed -> { status.visibility = android.view.View.VISIBLE; status.text = (c.error?.let { "Not connected: $it" } ?: "Disconnected") + "  ·  tap to connect again" }
            else -> status.visibility = android.view.View.GONE
        }
        status.setOnClickListener {
            if (!c.closed) return@setOnClickListener
            val fresh = Conn(c.host, Sessions.vault)
            fresh.onUpdate = c.onUpdate; fresh.askTrust = c.askTrust; fresh.askPassword = c.askPassword
            val i = Sessions.open.indexOf(c); if (i >= 0) Sessions.open[i] = fresh else Sessions.open.add(fresh)
            conn = fresh; view.conn = fresh
            startConn()
        }
    }

    private fun more() {
        val c = conn ?: return
        val clip = getSystemService(CLIPBOARD_SERVICE) as ClipboardManager
        AlertDialog.Builder(this).setItems(arrayOf(tr("Copy screen"), tr("Copy all text"), tr("Paste"), tr("Disconnect"))) { _, w ->
            when (w) {
                0 -> copyText(clip, (0 until c.term.rows).joinToString("\n") { c.term.rowText(it) }.trimEnd())
                1 -> copyText(clip, c.term.allLines().joinToString("\n") { l -> l.joinToString("") { it.ch }.trimEnd() }.trimEnd())
                2 -> clip.primaryClip?.getItemAt(0)?.coerceToText(this)?.let { view.paste(it.toString()) }
                3 -> { c.close(); Sessions.open.remove(c); finish() }
            }
        }.show()
    }

    private fun copyText(clip: ClipboardManager, text: String) {
        clip.setPrimaryClip(android.content.ClipData.newPlainText("Digonto SSH", text))
        android.widget.Toast.makeText(this, tr("Copied"), android.widget.Toast.LENGTH_SHORT).show()
    }

    private fun drawCtrl() {
        ctrlKey?.setTextColor(if (view.ctrl) 0xFFFF6F8E.toInt() else Color.WHITE)
    }

    private fun keys(): HorizontalScrollView {
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; setPadding(dp(4), dp(4), dp(4), dp(4)) }
        fun k(label: String, go: () -> Unit) = TextView(this).apply {
            text = label; textSize = 15f; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
            setPadding(dp(14), dp(10), dp(14), dp(10))
            setOnClickListener { go() }
        }.also { row.addView(it) }
        val c = { conn }
        k("Esc") { c()?.send(byteArrayOf(27)) }
        k("Tab") { c()?.send(byteArrayOf(9)) }
        ctrlKey = k("Ctrl") { view.ctrl = !view.ctrl; drawCtrl() }
        k("↑") { c()?.let { it.send(it.term.cursorKey('A')) } }
        k("↓") { c()?.let { it.send(it.term.cursorKey('B')) } }
        k("←") { c()?.let { it.send(it.term.cursorKey('D')) } }
        k("→") { c()?.let { it.send(it.term.cursorKey('C')) } }
        for (s in listOf("|", "/", "-", "~", "$", "*", "&", ">")) k(s) { view.type(s) }
        k("Home") { c()?.send("\u001b[H".toByteArray()) }
        k("End") { c()?.send("\u001b[F".toByteArray()) }
        k("PgUp") { c()?.send("\u001b[5~".toByteArray()) }
        k("PgDn") { c()?.send("\u001b[6~".toByteArray()) }
        return HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false; setBackgroundColor(0xFF1D1548.toInt()); addView(row) }
    }

    override fun onDestroy() {
        super.onDestroy()
        conn?.let { if (it.onUpdate != null) it.onUpdate = null }
    }
}
