package org.opendart.board.net

/** An IPv4 subnet. Open so tests can stand in a short host list. */
open class Subnet(val ip: String, val prefix: Int) {
    val cidr: String
        get() = "${intToIp(networkAddress(ipToInt(ip), prefix))}/$prefix"

    val isPrivate: Boolean
        get() = isPrivateIp(ip)

    open fun hosts(): List<String> {
        if (prefix >= 31) return emptyList()
        val net = networkAddress(ipToInt(ip), prefix)
        val size = 1 shl (32 - prefix)
        return (1 until size - 1).map { intToIp(net + it) }
    }

    companion object {
        /** Narrows any prefix shorter than /22 to the /22 that contains [ip]. */
        fun fromMask(ip: String, mask: String): Subnet {
            val bits = maskToPrefix(mask)
            val prefix = if (bits < 22) 22 else bits
            return Subnet(ip, prefix)
        }
    }
}

fun isPrivateIp(ip: String): Boolean {
    val addr = ipToInt(ip)
    return inPrefix(addr, "10.0.0.0", 8) ||
        inPrefix(addr, "172.16.0.0", 12) ||
        inPrefix(addr, "192.168.0.0", 16) ||
        inPrefix(addr, "169.254.0.0", 16) ||
        inPrefix(addr, "100.64.0.0", 10)
}

internal fun ipToInt(ip: String): Int {
    val parts = ip.split('.')
    require(parts.size == 4) { ip }
    var value = 0
    for (part in parts) {
        val n = part.toInt()
        require(n in 0..255) { ip }
        value = (value shl 8) or n
    }
    return value
}

internal fun intToIp(value: Int): String =
    "${(value ushr 24) and 0xFF}.${(value ushr 16) and 0xFF}.${(value ushr 8) and 0xFF}.${value and 0xFF}"

private fun networkAddress(ip: Int, prefix: Int): Int {
    if (prefix <= 0) return 0
    if (prefix >= 32) return ip
    val mask = -1 shl (32 - prefix)
    return ip and mask
}

private fun inPrefix(ip: Int, base: String, prefix: Int): Boolean = networkAddress(ip, prefix) == networkAddress(ipToInt(base), prefix)

private fun maskToPrefix(mask: String): Int {
    val bits = ipToInt(mask)
    var count = 0
    var seenZero = false
    for (i in 31 downTo 0) {
        val on = ((bits ushr i) and 1) == 1
        if (on) {
            require(!seenZero) { mask }
            count++
        } else {
            seenZero = true
        }
    }
    return count
}
