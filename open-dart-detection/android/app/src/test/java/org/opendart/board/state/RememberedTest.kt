package org.opendart.board.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RememberedTest {
    @Test fun typed_address_beats_remembered_and_remembered_survives_a_failed_connect() {
        val store = MemoryRememberedStore()
        val saved = RememberedPi("192.168.0.10", 1, true, true, "Dart Room")
        store.save(saved)
        assertEquals("10.0.0.9", nextCandidate(store.load(), "10.0.0.9"))
        assertEquals("192.168.0.10", nextCandidate(store.load(), null))
        assertEquals(Landing.Unreachable("192.168.0.10"), decideLaunch(store.load(), true, org.opendart.board.net.ProbeResult.None, false))
        assertEquals(saved, store.load())
    }

    @Test fun a_typed_address_must_be_a_private_ipv4() {
        assertEquals("192.168.0.10", acceptTypedAddress(" 192.168.0.10:8788 "))
        assertNull(acceptTypedAddress("8.8.8.8"))
        assertNull(acceptTypedAddress("example.com"))
        assertNull(acceptTypedAddress(""))
    }
}
