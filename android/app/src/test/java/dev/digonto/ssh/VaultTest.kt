package dev.digonto.ssh

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VaultTest {
    @Test fun fileNameLikeDesktop() {
        // sha256("me@example.com")[:12]
        assertEquals("digonto-ssh-8c2a47d3bdb8.vault", VaultCrypto.fileName("  Me@Example.com "))
    }

    @Test fun roundTrip() {
        val salt = VaultCrypto.newSalt()
        val key = VaultCrypto.key("long password", salt, "a@b.c")
        val data = VaultCrypto.empty()
        data.getJSONObject("hosts").put("x", JSONObject().put("name", "pi").put("mod", 1.0))
        val doc = VaultCrypto.encrypt(data, key, salt)
        val back = VaultCrypto.decrypt(JSONObject(doc.toString()), key)
        assertEquals("pi", back.getJSONObject("hosts").getJSONObject("x").getString("name"))
    }

    @Test(expected = VaultException::class) fun wrongPassword() {
        val salt = VaultCrypto.newSalt()
        val doc = VaultCrypto.encrypt(VaultCrypto.empty(), VaultCrypto.key("right password", salt, "a@b.c"), salt)
        VaultCrypto.decrypt(doc, VaultCrypto.key("wrong password", salt, "a@b.c"))
    }

    @Test fun newestWinsAndDeletesStay() {
        val mine = VaultCrypto.empty()
        mine.getJSONObject("hosts").put("a", JSONObject().put("name", "old").put("mod", 1.0))
        mine.getJSONObject("hosts").put("b", JSONObject().put("name", "keep").put("mod", 5.0))
        val other = VaultCrypto.empty()
        other.getJSONObject("hosts").put("a", JSONObject().put("name", "new").put("mod", 2.0))
        other.getJSONObject("gone").put("b", 4.0)
        other.getJSONObject("gone").put("c", 9.0)
        VaultCrypto.merge(mine, other)
        assertEquals("new", mine.getJSONObject("hosts").getJSONObject("a").getString("name"))
        assertTrue(mine.getJSONObject("hosts").has("b"))        // edited after it was deleted elsewhere
        val other2 = VaultCrypto.empty(); other2.getJSONObject("gone").put("b", 6.0)
        VaultCrypto.merge(mine, other2)
        assertFalse(mine.getJSONObject("hosts").has("b"))
    }
}
