package dev.digonto.ssh

import java.nio.ByteBuffer
import java.nio.CharBuffer
import java.nio.charset.CodingErrorAction

/**
 * The same compact VT100/xterm emulator as the desktop app (sshkit/emulator.py), in Kotlin: feed bytes in, read a grid
 * of cells out. Colours (16 / 256 / true colour), bold/underline/inverse, cursor movement, erase, insert/delete,
 * scroll regions, the alternate screen (vim, nano, htop, less), line drawing, bracketed paste, app cursor keys, scrollback.
 * Plain Kotlin: unit-tested.
 */
data class Cell(val ch: String, val fg: Int, val bg: Int, val at: Int)

class Line(cells: List<Cell>, var wrapped: Boolean = false) : ArrayList<Cell>(cells)

class Term(cols: Int = 80, rows: Int = 24, private val maxScroll: Int = 3000) {
    companion object {
        const val BOLD = 1; const val UNDER = 2; const val REVERSE = 4; const val ITALIC = 8; const val DIM = 16
        const val RGB = 0x1000000
        val EMPTY = Cell(" ", -1, -1, 0)
        val LINE_DRAW = mapOf('j' to "┘", 'k' to "┐", 'l' to "┌", 'm' to "└", 'n' to "┼", 'q' to "─", 't' to "├", 'u' to "┤",
            'v' to "┴", 'w' to "┬", 'x' to "│", 'a' to "▒", '`' to "◆", 'f' to "°", 'g' to "±", '~' to "·", '0' to "█")

        fun width(c: Int): Int {
            if (c < 32) return 0
            if (Character.getType(c) == Character.NON_SPACING_MARK.toInt() || Character.getType(c) == Character.ENCLOSING_MARK.toInt()) return 0
            return if ((c in 0x1100..0x115F) || (c in 0x2E80..0xA4CF) || (c in 0xAC00..0xD7A3) || (c in 0xF900..0xFAFF) ||
                (c in 0xFE30..0xFE4F) || (c in 0xFF00..0xFF60) || (c in 0xFFE0..0xFFE6) || (c in 0x1F300..0x1F64F) ||
                (c in 0x1F900..0x1F9FF) || (c in 0x20000..0x3FFFD)) 2 else 1
        }
    }

    var cols = cols; private set
    var rows = rows; private set
    val scroll = ArrayList<Line>()
    private var mainLines = MutableList(rows) { blankLine() }
    private var alt: MutableList<Line>? = null
    var lines: MutableList<Line> = mainLines; private set
    var cx = 0; var cy = 0
    private var fg = -1; private var bg = -1; private var at = 0
    private var top = 0; private var bottom = rows - 1
    private var wrapPending = false
    private var autowrap = true
    private var origin = false
    private var insertMode = false
    var cursorVisible = true; private set
    var appCursor = false; private set
    var bracketed = false; private set
    var title = ""; private set
    private var saved = intArrayOf(0, 0, -1, -1, 0)
    private var g0Draw = false
    private var tabs = (0 until cols step 8).toMutableSet()
    private val dec = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPLACE).onUnmappableCharacter(CodingErrorAction.REPLACE)
    private var pend = ByteArray(0)
    private var state = 'n'
    private val buf = StringBuilder()
    val responses = ArrayList<ByteArray>()
    val altActive get() = alt != null

    private fun blankLine() = Line(List(cols) { EMPTY })
    private fun blankLinePen() = Line(List(cols) { Cell(" ", -1, bg, 0) })
    private fun blank() = Cell(" ", -1, bg, 0)

    fun resize(c: Int, r: Int) {
        val nc = maxOf(2, c); val nr = maxOf(2, r)
        if (nc == cols && nr == rows) return
        fun fit(ls: MutableList<Line>, keepCursor: Boolean): MutableList<Line> {
            val out = ls.map { l -> Line((l + List(maxOf(0, nc - l.size)) { EMPTY }).take(nc), l.wrapped) }.toMutableList()
            while (out.size > nr) {
                if (out.size - 1 > cy && out.last().all { it.ch == " " }) out.removeAt(out.size - 1)
                else if (keepCursor) { scroll.add(out.removeAt(0)); cy = maxOf(0, cy - 1); trimScroll() }
                else out.removeAt(out.size - 1)
            }
            while (out.size < nr) out.add(Line(List(nc) { EMPTY }))
            return out
        }
        mainLines = fit(mainLines, true)
        alt = alt?.let { fit(it, false) }
        cols = nc; rows = nr
        lines = alt ?: mainLines
        top = 0; bottom = nr - 1
        cx = minOf(cx, nc - 1); cy = minOf(cy, nr - 1)
        tabs = (0 until nc step 8).toMutableSet()
        wrapPending = false
    }

    private fun trimScroll() { while (scroll.size > maxScroll) scroll.removeAt(0) }

    private fun scrollUp(n: Int = 1) = repeat(n) {
        val line = lines.removeAt(top)
        if (alt == null && top == 0) { scroll.add(line); trimScroll() }
        lines.add(bottom, blankLinePen())
    }

    private fun scrollDown(n: Int = 1) = repeat(n) {
        lines.removeAt(bottom)
        lines.add(top, blankLinePen())
    }

    private fun lf() { if (cy == bottom) scrollUp() else if (cy < rows - 1) cy++ }

    private fun put(s: String) {
        val w = width(s.codePointAt(0))
        if (w == 0) {
            if (cx > 0 || wrapPending) {
                val x = cx - (if (wrapPending) 0 else 1)
                val c = lines[cy][x]; lines[cy][x] = c.copy(ch = c.ch + s)
            }
            return
        }
        if (wrapPending && autowrap) { lines[cy].wrapped = true; cx = 0; lf() }
        wrapPending = false
        if (cx + w > cols) { if (autowrap) { lines[cy].wrapped = true; cx = 0; lf() } else cx = cols - w }
        val row = lines[cy]
        if (insertMode) repeat(w) { row.add(cx, blank()); row.removeAt(row.size - 1) }
        row[cx] = Cell(s, fg, bg, at)
        if (w == 2 && cx + 1 < cols) row[cx + 1] = Cell("", fg, bg, at)
        cx += w
        if (cx >= cols) { cx = cols - 1; wrapPending = true }
    }

    fun feed(data: ByteArray, len: Int = data.size) {
        val all = pend + data.copyOf(len)
        val bb = ByteBuffer.wrap(all)
        val cb = CharBuffer.allocate(all.size + 2)
        dec.decode(bb, cb, false)
        pend = all.copyOfRange(bb.position(), all.size)
        cb.flip()
        val text = cb.toString()
        var i = 0
        while (i < text.length) {
            val cp = text.codePointAt(i)
            char(cp)
            i += Character.charCount(cp)
        }
    }

    fun feed(s: String) = feed(s.toByteArray())

    private fun char(cp: Int) {
        val ch = cp.toChar()
        when (state) {
            'n' -> when {
                cp == 0x1b -> { state = 'e'; buf.clear() }
                cp < 32 || cp == 127 -> ctrl(cp)
                else -> put(if (g0Draw && LINE_DRAW.containsKey(ch)) LINE_DRAW[ch]!! else String(Character.toChars(cp)))
            }
            'e' -> when (ch) {
                '[' -> { state = 'c'; buf.clear() }
                ']' -> { state = 'o'; buf.clear() }
                '(', ')', '*', '+' -> { state = 'g'; buf.clear(); buf.append(ch) }
                'P', '^', '_', 'X' -> { state = 's'; buf.clear() }
                '#' -> state = 'h'
                else -> { state = 'n'; esc(ch) }
            }
            'c' -> when {
                ch in '0'..'?' || ch in ' '..'/' -> buf.append(ch)
                cp == 0x1b -> state = 'e'
                cp < 32 -> ctrl(cp)
                else -> { state = 'n'; csi(ch, buf.toString()) }
            }
            'o' -> when (cp) {
                7 -> { osc(buf.toString()); state = 'n' }
                0x1b -> { osc(buf.toString()); state = 't' }
                else -> buf.append(ch)
            }
            't' -> state = 'n'
            's' -> when (cp) { 7 -> state = 'n'; 0x1b -> state = 't' }
            'g' -> { if (buf.toString() == "(") g0Draw = ch == '0'; state = 'n' }
            'h' -> { if (ch == '8') for (y in 0 until rows) lines[y] = Line(List(cols) { Cell("E", -1, -1, 0) }); state = 'n' }
        }
    }

    private fun ctrl(c: Int) {
        when (c) {
            10, 11, 12 -> { lf(); wrapPending = false }
            13 -> { cx = 0; wrapPending = false }
            8 -> { cx = maxOf(0, cx - 1); wrapPending = false }
            9 -> { cx = tabs.filter { it > cx }.minOrNull() ?: (cols - 1) }
            14 -> g0Draw = true
            15 -> g0Draw = false
        }
    }

    private fun esc(ch: Char) {
        when (ch) {
            '7' -> saved = intArrayOf(cx, cy, fg, bg, at)
            '8' -> { restore(); wrapPending = false }
            'D' -> lf()
            'E' -> { cx = 0; lf() }
            'M' -> if (cy == top) scrollDown() else if (cy > 0) cy--
            'H' -> tabs.add(cx)
            'c' -> reset()
        }
    }

    private fun restore() { cx = saved[0]; cy = saved[1]; fg = saved[2]; bg = saved[3]; at = saved[4] }

    fun reset() {
        mainLines = MutableList(rows) { blankLine() }; lines = mainLines; alt = null
        cx = 0; cy = 0; fg = -1; bg = -1; at = 0; top = 0; bottom = rows - 1
        wrapPending = false; autowrap = true; origin = false; insertMode = false; cursorVisible = true
        appCursor = false; bracketed = false; g0Draw = false; tabs = (0 until cols step 8).toMutableSet(); state = 'n'
    }

    private fun osc(s: String) { if (s.startsWith("0;") || s.startsWith("2;")) title = s.substring(2) }

    private fun params(s: String): List<Int> {
        val t = s.trimStart('?', '>', '!', '=', ' ').trimEnd(' ', '!', '"', '\'', '$')
        return t.split(';').map { p -> p.substringBefore(':').toIntOrNull() ?: 0 }.ifEmpty { listOf(0) }
    }

    private fun csi(ch: Char, b: String) {
        val private = b.isNotEmpty() && b[0] in "?>!="
        val p = params(b)
        val n = if (p[0] > 0) p[0] else 1
        val p1 = p.getOrElse(1) { 0 }
        when (ch) {
            'H', 'f' -> {
                val r = (if (p[0] == 0) 1 else p[0]) - 1; val c = (if (p1 == 0) 1 else p1) - 1
                cy = (r + if (origin) top else 0).coerceIn(0, rows - 1); cx = c.coerceIn(0, cols - 1); wrapPending = false
            }
            'A' -> { cy = maxOf(if (cy >= top) top else 0, cy - n); wrapPending = false }
            'B', 'e' -> { cy = minOf(if (cy <= bottom) bottom else rows - 1, cy + n); wrapPending = false }
            'C', 'a' -> { cx = minOf(cols - 1, cx + n); wrapPending = false }
            'D' -> { cx = maxOf(0, cx - n); wrapPending = false }
            'E' -> { cx = 0; cy = minOf(rows - 1, cy + n) }
            'F' -> { cx = 0; cy = maxOf(0, cy - n) }
            'G', '`' -> { cx = minOf(cols - 1, n - 1); wrapPending = false }
            'd' -> cy = minOf(rows - 1, n - 1)
            'J' -> when (p[0]) {
                0 -> { erase(cy, cx, cols); for (y in cy + 1 until rows) erase(y, 0, cols) }
                1 -> { for (y in 0 until cy) erase(y, 0, cols); erase(cy, 0, cx + 1) }
                else -> { for (y in 0 until rows) erase(y, 0, cols); if (p[0] == 3) scroll.clear() }
            }
            'K' -> when (p[0]) { 0 -> erase(cy, cx, cols); 1 -> erase(cy, 0, cx + 1); else -> erase(cy, 0, cols) }
            'L' -> if (cy in top..bottom) repeat(minOf(n, bottom - cy + 1)) { lines.removeAt(bottom); lines.add(cy, blankLinePen()) }
            'M' -> if (cy in top..bottom) repeat(minOf(n, bottom - cy + 1)) { lines.removeAt(cy); lines.add(bottom, blankLinePen()) }
            '@' -> { val row = lines[cy]; repeat(n) { row.add(cx, blank()); row.removeAt(row.size - 1) } }
            'P' -> { val row = lines[cy]; repeat(minOf(n, cols - cx)) { row.removeAt(cx); row.add(blank()) } }
            'X' -> erase(cy, cx, minOf(cols, cx + n))
            'S' -> scrollUp(n)
            'T' -> scrollDown(n)
            'r' -> {
                val t = (if (p[0] == 0) 1 else p[0]) - 1; val bt = (if (p1 == 0) rows else p1) - 1
                if (t in 0 until bt && bt < rows) { top = t; bottom = bt }
                cx = 0; cy = if (origin) top else 0
            }
            'm' -> if (!private) sgr(p)
            'h', 'l' -> p.forEach { mode(it, ch == 'h', private) }
            'n' -> if (!private) {
                if (p[0] == 5) responses.add("\u001b[0n".toByteArray())
                else if (p[0] == 6) responses.add("\u001b[${cy + 1};${cx + 1}R".toByteArray())
            }
            'c' -> responses.add((if (b.startsWith(">")) "\u001b[>0;95;0c" else "\u001b[?1;2c").toByteArray())
            's' -> if (b.isEmpty()) saved = intArrayOf(cx, cy, fg, bg, at)
            'u' -> if (b.isEmpty()) restore()
            'g' -> if (p[0] == 3) tabs.clear() else if (p[0] == 0) tabs.remove(cx)
        }
    }

    private fun erase(y: Int, a: Int, b: Int) {
        val blank = Cell(" ", -1, bg, 0)
        val row = lines[y]
        for (x in a until minOf(b, cols)) row[x] = blank
        if (b >= cols) row.wrapped = false
    }

    private fun mode(m: Int, on: Boolean, private: Boolean) {
        if (!private) { if (m == 4) insertMode = on; return }
        when (m) {
            1 -> appCursor = on
            6 -> { origin = on; cx = 0; cy = if (on) top else 0 }
            7 -> autowrap = on
            25 -> cursorVisible = on
            2004 -> bracketed = on
            47, 1047, 1049 -> if (on && alt == null) {
                if (m == 1049) saved = intArrayOf(cx, cy, fg, bg, at)
                alt = MutableList(rows) { blankLine() }; lines = alt!!; top = 0; bottom = rows - 1
            } else if (!on && alt != null) {
                alt = null; lines = mainLines; top = 0; bottom = rows - 1
                if (m == 1049) restore()
            }
        }
    }

    private fun sgr(p: List<Int>) {
        var i = 0
        while (i < p.size) {
            val c = p[i]
            when {
                c == 0 -> { fg = -1; bg = -1; at = 0 }
                c == 1 -> at = at or BOLD
                c == 2 -> at = at or DIM
                c == 3 -> at = at or ITALIC
                c == 4 -> at = at or UNDER
                c == 7 -> at = at or REVERSE
                c == 22 -> at = at and (BOLD or DIM).inv()
                c == 23 -> at = at and ITALIC.inv()
                c == 24 -> at = at and UNDER.inv()
                c == 27 -> at = at and REVERSE.inv()
                c in 30..37 -> fg = c - 30
                c == 39 -> fg = -1
                c in 40..47 -> bg = c - 40
                c == 49 -> bg = -1
                c in 90..97 -> fg = c - 90 + 8
                c in 100..107 -> bg = c - 100 + 8
                c == 38 || c == 48 -> {
                    var col: Int? = null
                    if (i + 2 < p.size && p[i + 1] == 5) { col = p[i + 2] and 255; i += 2 }
                    else if (i + 4 < p.size && p[i + 1] == 2) { col = RGB or ((p[i + 2] and 255) shl 16) or ((p[i + 3] and 255) shl 8) or (p[i + 4] and 255); i += 4 }
                    if (col != null) { if (c == 38) fg = col else bg = col }
                }
            }
            i++
        }
    }

    /** scrollback + screen (no scrollback while the alternate screen is on) */
    fun allLines(): List<Line> = (if (alt == null) scroll else emptyList()) + lines

    fun rowText(y: Int) = lines[y].joinToString("") { it.ch }.trimEnd()

    fun cursorKey(k: Char) = ((if (appCursor) "\u001bO" else "\u001b[") + k).toByteArray()
}
