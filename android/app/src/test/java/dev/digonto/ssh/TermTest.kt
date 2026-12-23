package dev.digonto.ssh

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class TermTest {
    @Test fun plainText() {
        val t = Term(20, 5)
        t.feed("hello\r\nworld")
        assertEquals("hello", t.rowText(0))
        assertEquals("world", t.rowText(1))
        assertEquals(5, t.cx); assertEquals(1, t.cy)
    }

    @Test fun cursorAndErase() {
        val t = Term(20, 5)
        t.feed("abcdef\u001b[1;3H\u001b[K")
        assertEquals("ab", t.rowText(0))
        t.feed("\u001b[2J")
        assertEquals("", t.rowText(0))
    }

    @Test fun colours() {
        val t = Term(20, 5)
        t.feed("\u001b[1;31mR\u001b[38;5;200mP\u001b[38;2;1;2;3mT\u001b[0mx")
        assertEquals(1, t.lines[0][0].fg); assertEquals(Term.BOLD, t.lines[0][0].at)
        assertEquals(200, t.lines[0][1].fg)
        assertEquals(Term.RGB or (1 shl 16) or (2 shl 8) or 3, t.lines[0][2].fg)
        assertEquals(-1, t.lines[0][3].fg)
    }

    @Test fun wrapAndScroll() {
        val t = Term(4, 2)
        t.feed("abcdefghij")
        assertEquals("ij", t.rowText(1))
        assertTrue(t.scroll.isNotEmpty())
    }

    @Test fun altScreen() {
        val t = Term(10, 3)
        t.feed("main")
        t.feed("\u001b[?1049h")
        assertTrue(t.altActive)
        assertEquals("", t.rowText(0))
        t.feed("vim\u001b[?1049l")
        assertEquals("main", t.rowText(0))
    }

    @Test fun utf8SplitAcrossReads() {
        val t = Term(10, 2)
        val b = "ü".toByteArray()
        t.feed(byteArrayOf(b[0])); t.feed(byteArrayOf(b[1]))
        assertEquals("ü", t.rowText(0))
    }

    @Test fun cursorReport() {
        val t = Term(10, 3)
        t.feed("ab\u001b[6n")
        assertEquals("\u001b[1;3R", String(t.responses.last()))
    }

    @Test fun resizeKeepsText() {
        val t = Term(10, 3)
        t.feed("one\r\ntwo")
        t.resize(5, 3)
        assertEquals("one", t.rowText(0))
        assertEquals(5, t.cols)
    }
}
