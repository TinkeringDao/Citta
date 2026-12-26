package dev.tinkeringdao.citta.security

import java.io.File

data class IntegrityReport(
    val instrumentationDetected: Boolean,
    val reason: String = "",
)

/**
 * Non-destructive runtime instrumentation inspection for release builds.
 *
 * Pure Kotlin: zero native libraries, zero Play Services dependencies, and zero root/su,
 * bootloader, custom-ROM, or emulator heuristics so GrapheneOS, LineageOS, and emulators
 * operate without false positives.
 */
object ClientIntegrity {
    private val INSTRUMENTATION_TOKENS = listOf(
        "frida-agent",
        "frida-gadget",
        "gum-js-loop",
        "linjector",
    )

    fun inspect(
        isDebugBuild: Boolean,
        mapsProvider: () -> String = ::defaultMaps,
        statusProvider: () -> String = ::defaultStatus,
    ): IntegrityReport {
        if (isDebugBuild) {
            return IntegrityReport(false)
        }
        val maps = mapsProvider()
        val hasInstrumentationLib = maps.lineSequence().any { line ->
            INSTRUMENTATION_TOKENS.any { token -> line.contains(token, ignoreCase = true) }
        }
        if (hasInstrumentationLib) {
            return IntegrityReport(true, "active_instrumentation_library")
        }
        val status = statusProvider()
        val tracerPid = status.lineSequence()
            .map { it.trimStart() }
            .firstOrNull { it.startsWith("TracerPid:") }
            ?.removePrefix("TracerPid:")
            ?.trim()
            ?.toIntOrNull()
            ?: 0
        if (tracerPid > 0) {
            return IntegrityReport(true, "active_ptrace_debugger")
        }
        return IntegrityReport(false)
    }

    private fun defaultMaps(): String =
        runCatching { File("/proc/self/maps").readText() }.getOrDefault("")

    private fun defaultStatus(): String =
        runCatching { File("/proc/self/status").readText() }.getOrDefault("")
}
