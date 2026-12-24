package org.opendart.board.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SubnetTest {
    @Test fun slash_24_enumerates_254_hosts_without_network_and_broadcast() {
        val s = Subnet.fromMask("192.168.1.37", "255.255.255.0")
        assertEquals("192.168.1.0/24", s.cidr)
        assertEquals(254, s.hosts().size)
        assertEquals("192.168.1.1", s.hosts().first())
        assertEquals("192.168.1.254", s.hosts().last())
    }

    @Test fun subnet_enumeration_caps_at_slash_22_and_rejects_public_ranges() {
        assertEquals(1022, Subnet.fromMask("10.0.5.9", "255.255.0.0").hosts().size)
        assertEquals("10.0.4.0/22", Subnet.fromMask("10.0.5.9", "255.255.0.0").cidr)
        assertFalse(Subnet.fromMask("8.8.8.8", "255.255.255.0").isPrivate)
        assertTrue(Subnet.fromMask("100.64.1.2", "255.192.0.0").isPrivate)
    }
}
