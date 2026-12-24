package org.opendart.board.net

import java.util.concurrent.Callable
import java.util.concurrent.ExecutorService

data class FoundPi(val host: String, val mode: ProbeResult.Mode?, val trainer: ProbeResult.Trainer?, val page: ProbeResult.Page?)

/**
 * Pass 1 asks `:8090/api/mode` on every host. Pass 2 asks `:8788/status` only of hosts
 * that answered nothing. Each host that answered is then asked for its trainer version
 * and its config-page title once.
 */
fun scan(subnet: Subnet, api: PiApi, parallelism: Int = 32, executor: ExecutorService): List<FoundPi> {
    val pass1 = chunked(subnet.hosts(), parallelism, executor) { host -> host to api.mode(host) }
    val silent = pass1.filter { it.second is ProbeResult.None }.map { it.first }
    val pass2 = chunked(silent, parallelism, executor) { host -> host to api.status(host) }
    val found = ArrayList<FoundPi>()
    for ((host, result) in pass1) {
        val mode = result as? ProbeResult.Mode ?: continue
        val trainer = api.status(host) as? ProbeResult.Trainer
        val page = api.page(host) as? ProbeResult.Page
        found += FoundPi(host, mode, trainer, page)
    }
    for ((host, result) in pass2) {
        val trainer = result as? ProbeResult.Trainer ?: continue
        val page = api.page(host) as? ProbeResult.Page
        found += FoundPi(host, null, trainer, page)
    }
    return found
}

private fun <T> chunked(hosts: List<String>, parallelism: Int, executor: ExecutorService, block: (String) -> T): List<T> {
    if (hosts.isEmpty()) return emptyList()
    val width = parallelism.coerceAtLeast(1)
    val out = ArrayList<T>(hosts.size)
    for (chunk in hosts.chunked(width)) {
        val tasks = chunk.map { host -> Callable { block(host) } }
        out += executor.invokeAll(tasks).map { it.get() }
    }
    return out
}
