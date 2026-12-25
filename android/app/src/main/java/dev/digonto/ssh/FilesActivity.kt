package dev.digonto.ssh

import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jcraft.jsch.ChannelSftp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** browse a server's files over SFTP: download, upload, new folder, rename, delete */
class FilesActivity : AppCompatActivity() {

    private var conn: Conn? = null
    private var own = false
    private var sftp: ChannelSftp? = null
    private var path = "."
    private lateinit var list: LinearLayout
    private lateinit var where: TextView
    private var pendingDownload: String? = null

    private val saveAs = registerForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { uri ->
        val remote = pendingDownload ?: return@registerForActivityResult
        if (uri != null) io("Downloading…") { contentResolver.openOutputStream(uri)?.use { sftp!!.get(remote, it) }; "Downloaded" }
    }

    private val upload = registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isEmpty()) return@registerForActivityResult
        io("Uploading…") {
            for (u in uris) contentResolver.openInputStream(u)?.use { sftp!!.put(it, "$path/${nameOf(u)}") }
            "Uploaded ${uris.size} file(s)"
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        conn = intent.getIntExtra("conn", -1).takeIf { it >= 0 }?.let { Sessions.open.getOrNull(it) }
        if (conn == null) {
            val h = intent.getStringExtra("host")?.let { Sessions.vault?.host(it) } ?: run { finish(); return }
            conn = Conn(org.json.JSONObject(h.toString()), Sessions.vault); own = true
        }
        val c = conn!!
        c.askTrust = { hp, fp, changed ->
            val a = Answer<Boolean>()
            runOnUiThread {
                AlertDialog.Builder(this).setTitle(if (changed) "The server key has CHANGED" else "New server")
                    .setMessage("$hp\n$fp").setPositiveButton(tr("Trust")) { _, _ -> a.set(true) }
                    .setNegativeButton(tr("Cancel")) { _, _ -> a.set(false) }.setOnCancelListener { a.set(false) }.show()
            }
            a.await() == true
        }
        c.askPassword = { prompt ->
            val a = Answer<String>()
            runOnUiThread {
                val f = field(tr("Password"), password = true)
                AlertDialog.Builder(this).setTitle(c.title).setMessage(prompt.trim()).setView(android.widget.FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(f) })
                    .setPositiveButton(tr("OK")) { _, _ -> a.set(f.text.toString()) }.setNegativeButton(tr("Cancel")) { _, _ -> a.set(null) }.show()
            }
            a.await()
        }
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        val bar = header("Files · ${c.title}", null) { finish() }
        headerAction(bar, tr("Upload")) { upload.launch(arrayOf("*/*")) }
        headerAction(bar, "⋯") {
            AlertDialog.Builder(this).setItems(arrayOf(tr("New folder"), tr("Refresh"))) { _, w -> if (w == 0) newFolder() else load() }.show()
        }
        root.addView(bar)
        where = TextView(this).apply { textSize = 13f; setTextColor(Dg.SOFT); typeface = android.graphics.Typeface.MONOSPACE; setPadding(dp(16), dp(10), dp(16), dp(4)) }
        root.addView(where)
        val scroll = ScrollView(this)
        list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(4), dp(12), dp(20)) }
        scroll.addView(list)
        root.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))
        setContentView(root)
        io("Connecting…") { sftp = c.sftp(); path = sftp!!.pwd(); null }
    }

    private fun nameOf(u: Uri): String = contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
        if (it.moveToFirst()) it.getString(0) else null
    } ?: (u.lastPathSegment ?: "file")

    private fun io(busy: String, job: () -> String?) {
        where.text = busy
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) { runCatching { job() } }
            r.onSuccess { msg -> msg?.let { Toast.makeText(this@FilesActivity, it, Toast.LENGTH_SHORT).show() }; load() }
             .onFailure { where.text = "Error: ${it.message}" }
        }
    }

    private fun load() {
        val s = sftp ?: return
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) {
                runCatching {
                    @Suppress("UNCHECKED_CAST")
                    (s.ls(path) as java.util.Vector<ChannelSftp.LsEntry>).filter { it.filename != "." && it.filename != ".." }
                        .sortedWith(compareBy({ !it.attrs.isDir }, { it.filename.lowercase() }))
                }
            }
            r.onSuccess { draw(it) }.onFailure { where.text = "Error: ${it.message}" }
        }
    }

    private fun draw(items: List<ChannelSftp.LsEntry>) {
        where.text = path
        list.removeAllViews()
        if (path != "/") row("⬆  ..", "") { path = path.substringBeforeLast('/').ifEmpty { "/" }; load() }
        for (e in items) {
            val full = if (path.endsWith("/")) path + e.filename else "$path/${e.filename}"
            val dir = e.attrs.isDir
            row((if (dir) "📁  " else "📄  ") + e.filename, if (dir) "" else size(e.attrs.size)) {
                if (dir) { path = full; load() } else { pendingDownload = full; saveAs.launch(e.filename) }
            }.setOnLongClickListener { manage(full, e.filename); true }
        }
    }

    private fun row(title: String, sub: String, onClick: () -> Unit) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        setPadding(dp(14), dp(12), dp(14), dp(12))
        background = GradientDrawable().apply { cornerRadius = dpf(12f); setColor(Dg.CARD); setStroke(dp(1), Dg.LINE) }
        addView(TextView(this@FilesActivity).apply { text = title; textSize = 15f; setTextColor(Dg.INK); maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.MIDDLE }, LinearLayout.LayoutParams(0, WRAP, 1f))
        addView(TextView(this@FilesActivity).apply { text = sub; textSize = 12f; setTextColor(Dg.SOFT) })
        setOnClickListener { onClick() }
        list.addView(this, LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(6) })
    }

    private fun size(b: Long) = when {
        b >= 1L shl 30 -> "%.1f GB".format(b / 1073741824.0)
        b >= 1L shl 20 -> "%.1f MB".format(b / 1048576.0)
        b >= 1024 -> "%.0f KB".format(b / 1024.0)
        else -> "$b B"
    }

    private fun manage(full: String, name: String) {
        AlertDialog.Builder(this).setTitle(name).setItems(arrayOf(tr("Rename"), tr("Delete"))) { _, w ->
            if (w == 0) {
                val f = field(tr("New name"), name)
                AlertDialog.Builder(this).setTitle(tr("Rename")).setView(android.widget.FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(f) })
                    .setPositiveButton(tr("Rename")) { _, _ -> io("Renaming…") { sftp!!.rename(full, full.substringBeforeLast('/') + "/" + f.text.toString().trim()); null } }
                    .setNegativeButton(tr("Cancel"), null).show()
            } else AlertDialog.Builder(this).setMessage("Delete $name on the server? This cannot be undone.")
                .setPositiveButton(tr("Delete")) { _, _ ->
                    io("Deleting…") { val s = sftp!!; if (s.stat(full).isDir) s.rmdir(full) else s.rm(full); "Deleted" }
                }.setNegativeButton(tr("Cancel"), null).show()
        }.show()
    }

    private fun newFolder() {
        val f = field(tr("Folder name"))
        AlertDialog.Builder(this).setTitle(tr("New folder")).setView(android.widget.FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(f) })
            .setPositiveButton(tr("Make")) { _, _ -> io("Making…") { sftp!!.mkdir("$path/${f.text.toString().trim()}"); null } }
            .setNegativeButton(tr("Cancel"), null).show()
    }

    override fun onDestroy() {
        super.onDestroy()
        try { sftp?.disconnect() } catch (_: Exception) {}
        if (own) conn?.close()
    }
}
