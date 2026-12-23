package dev.digonto.ssh

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.text.InputType
import android.view.GestureDetector
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import android.view.inputmethod.InputMethodManager

/** draws a Term and turns the keyboard into bytes for the server */
class TermView(ctx: Context) : View(ctx) {
    var conn: Conn? = null
    var ctrl = false
    var onCtrlUsed: (() -> Unit)? = null
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = Typeface.MONOSPACE }
    private var textSize = ctx.dpf(13f)
    private var cw = 0f
    private var ch = 0f
    private var scrollBack = 0      // lines scrolled up into the history
    private var acc = 0f

    companion object {
        val BASE = intArrayOf(0xFF1D1548.toInt(), 0xFFE0566F.toInt(), 0xFF4CC38A.toInt(), 0xFFE8B04A.toInt(), 0xFF5B8DEF.toInt(), 0xFFB06FE0.toInt(),
            0xFF4CC3C3.toInt(), 0xFFD8D4E8.toInt(), 0xFF5A5280.toInt(), 0xFFFF6F8E.toInt(), 0xFF7BE0AE.toInt(), 0xFFFFD27A.toInt(),
            0xFF8DB3FF.toInt(), 0xFFD69CFF.toInt(), 0xFF7FE6E6.toInt(), Color.WHITE)
        const val BG = 0xFF140E2E.toInt()
        const val FG = 0xFFE9E4F5.toInt()

        fun colour(c: Int, fallback: Int): Int = when {
            c < 0 -> fallback
            c and Term.RGB != 0 -> 0xFF000000.toInt() or (c and 0xFFFFFF)
            c < 16 -> BASE[c]
            c < 232 -> { val i = c - 16; val l = intArrayOf(0, 95, 135, 175, 215, 255); Color.rgb(l[i / 36], l[i / 6 % 6], l[i % 6]) }
            else -> { val g = 8 + (c - 232) * 10; Color.rgb(g, g, g) }
        }
    }

    init {
        isFocusable = true
        isFocusableInTouchMode = true
        setBackgroundColor(BG)
        measureCell()
    }

    private fun measureCell() {
        paint.textSize = textSize
        cw = paint.measureText("M")
        ch = paint.fontSpacing
    }

    fun gridSize(): Pair<Int, Int> = Pair(maxOf(20, (width / cw).toInt()), maxOf(5, (height / ch).toInt()))

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        super.onSizeChanged(w, h, ow, oh)
        val (c, r) = gridSize()
        conn?.resize(c, r)
    }

    private val scaler = ScaleGestureDetector(ctx, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(d: ScaleGestureDetector): Boolean {
            textSize = (textSize * d.scaleFactor).coerceIn(context.dpf(8f), context.dpf(28f))
            measureCell()
            val (c, r) = gridSize(); conn?.resize(c, r)
            invalidate(); return true
        }
    })

    private val gestures = GestureDetector(ctx, object : GestureDetector.SimpleOnGestureListener() {
        override fun onSingleTapUp(e: MotionEvent): Boolean { showKeyboard(); return true }
        override fun onScroll(e1: MotionEvent?, e2: MotionEvent, dx: Float, dy: Float): Boolean {
            val t = conn?.term ?: return false
            acc += dy
            val n = (acc / ch).toInt()
            if (n == 0) return true
            acc -= n * ch
            if (t.altActive) repeat(kotlin.math.abs(n)) { conn?.send(t.cursorKey(if (n > 0) 'B' else 'A')) }   // vim/less: arrows
            else { scrollBack = (scrollBack - n).coerceIn(0, t.scroll.size); invalidate() }
            return true
        }
        override fun onDown(e: MotionEvent): Boolean { acc = 0f; return true }
    })

    override fun onTouchEvent(e: MotionEvent): Boolean {
        scaler.onTouchEvent(e)
        if (!scaler.isInProgress) gestures.onTouchEvent(e)
        return true
    }

    fun showKeyboard() {
        requestFocus()
        (context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(this, InputMethodManager.SHOW_IMPLICIT)
    }

    fun type(s: String) {
        val c = conn ?: return
        scrollBack = 0
        if (ctrl && s.length == 1) {
            val k = s[0].lowercaseChar()
            val code = when (k) { in 'a'..'z' -> k.code - 96; '[' -> 27; '\\' -> 28; ']' -> 29; ' ' -> 0; else -> -1 }
            ctrl = false; onCtrlUsed?.invoke()
            if (code >= 0) { c.send(byteArrayOf(code.toByte())); return }
        }
        c.send(s.toByteArray())
    }

    fun paste(s: String) {
        val t = conn?.term ?: return
        type(if (t.bracketed) "\u001b[200~$s\u001b[201~" else s)
    }

    override fun onCheckIsTextEditor() = true

    override fun onCreateInputConnection(info: EditorInfo): InputConnection {
        info.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
        info.imeOptions = EditorInfo.IME_FLAG_NO_EXTRACT_UI or EditorInfo.IME_FLAG_NO_FULLSCREEN
        return object : BaseInputConnection(this, false) {
            override fun commitText(text: CharSequence, pos: Int): Boolean { type(text.toString().replace('\n', '\r')); return true }
            override fun deleteSurroundingText(before: Int, after: Int): Boolean { repeat(maxOf(1, before)) { conn?.send(byteArrayOf(0x7f)) }; return true }
            override fun sendKeyEvent(e: KeyEvent): Boolean { if (e.action == KeyEvent.ACTION_DOWN) onKeyDown(e.keyCode, e); return true }
        }
    }

    override fun onKeyDown(keyCode: Int, e: KeyEvent): Boolean {
        val c = conn ?: return super.onKeyDown(keyCode, e)
        val t = c.term
        when (keyCode) {
            KeyEvent.KEYCODE_ENTER -> c.send(byteArrayOf(13))
            KeyEvent.KEYCODE_DEL -> c.send(byteArrayOf(0x7f))
            KeyEvent.KEYCODE_FORWARD_DEL -> c.send("\u001b[3~".toByteArray())
            KeyEvent.KEYCODE_TAB -> c.send(byteArrayOf(9))
            KeyEvent.KEYCODE_ESCAPE -> c.send(byteArrayOf(27))
            KeyEvent.KEYCODE_DPAD_UP -> c.send(t.cursorKey('A'))
            KeyEvent.KEYCODE_DPAD_DOWN -> c.send(t.cursorKey('B'))
            KeyEvent.KEYCODE_DPAD_RIGHT -> c.send(t.cursorKey('C'))
            KeyEvent.KEYCODE_DPAD_LEFT -> c.send(t.cursorKey('D'))
            KeyEvent.KEYCODE_MOVE_HOME -> c.send("\u001b[H".toByteArray())
            KeyEvent.KEYCODE_MOVE_END -> c.send("\u001b[F".toByteArray())
            KeyEvent.KEYCODE_PAGE_UP -> c.send("\u001b[5~".toByteArray())
            KeyEvent.KEYCODE_PAGE_DOWN -> c.send("\u001b[6~".toByteArray())
            else -> {
                val u = e.unicodeChar
                if (u == 0) return super.onKeyDown(keyCode, e)
                if (e.isCtrlPressed && u in 'a'.code..'z'.code) c.send(byteArrayOf((u - 96).toByte())) else type(String(Character.toChars(u)))
            }
        }
        scrollBack = 0
        return true
    }

    override fun onDraw(cv: Canvas) {
        val t = conn?.term ?: return
        synchronized(t) {
            val all = t.allLines()
            val first = maxOf(0, all.size - t.rows - scrollBack)
            val base = paint.fontMetrics.ascent
            for (y in 0 until t.rows) {
                val line = all.getOrNull(first + y) ?: break
                val top = y * ch
                var x = 0
                while (x < line.size) {
                    val c = line[x]
                    var f = colour(c.fg, FG); var b = colour(c.bg, BG)
                    if (c.at and Term.BOLD != 0 && c.fg in 0..7) f = BASE[c.fg + 8]
                    if (c.at and Term.REVERSE != 0) { val s = f; f = b; b = s }
                    val isCursor = scrollBack == 0 && t.cursorVisible && y == t.cy && x == t.cx
                    if (isCursor) { val s = f; f = b; b = 0xFFFF6F8E.toInt() }
                    if (b != BG) { paint.color = b; cv.drawRect(x * cw, top, (x + 1) * cw + 0.5f, top + ch, paint) }
                    if (c.ch.isNotEmpty() && c.ch != " ") {
                        paint.color = f
                        paint.isFakeBoldText = c.at and Term.BOLD != 0
                        paint.isUnderlineText = c.at and Term.UNDER != 0
                        paint.textSkewX = if (c.at and Term.ITALIC != 0) -0.2f else 0f
                        if (c.at and Term.DIM != 0) paint.alpha = 150
                        cv.drawText(c.ch, x * cw, top - base, paint)
                        paint.alpha = 255
                    }
                    x++
                }
            }
            if (scrollBack > 0) {
                paint.color = 0xCCFF6F8E.toInt(); paint.isFakeBoldText = false; paint.isUnderlineText = false
                val s = "↑ history ($scrollBack) - type to jump back"
                cv.drawText(s, width - paint.measureText(s) - cw, -base, paint)
            }
        }
    }
}
