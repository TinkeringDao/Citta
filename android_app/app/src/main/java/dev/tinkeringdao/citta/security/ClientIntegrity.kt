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
 * operate without false positives. Streams `/proc/self/maps` and `/proc/self/status`
 * line-by-line to avoid heap churn on background BLE relay polls.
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
        mapsProvider: (() -> String)? = null,
        statusProvider: (() -> String)? = null,
    ): IntegrityReport {
        if (isDebugBuild) {
            return IntegrityReport(false)
        }
        val hasInstrumentationLib = if (mapsProvider != null) {
            mapsProvider().lineSequence().any(::lineHasInstrumentationToken)
        } else {
            runCatching {
                File("/proc/self/maps").useLines { lines -> lines.any(::lineHasInstrumentationToken) }
            }.getOrDefault(false)
        }
        if (hasInstrumentationLib) {
            return IntegrityReport(true, "active_instrumentation_library")
        }
        val tracerPid = if (statusProvider != null) {
            extractTracerPid(statusProvider().lineSequence())
        } else {
            runCatching {
                File("/proc/self/status").useLines { lines -> extractTracerPid(lines) }
            }.getOrDefault(0)
        }
        if (tracerPid > 0) {
            return IntegrityReport(true, "active_ptrace_debugger")
        }
        return IntegrityReport(false)
    }

    private fun lineHasInstrumentationToken(line: String): Boolean =
        INSTRUMENTATION_TOKENS.any { token -> line.contains(token, ignoreCase = true) }

    private fun extractTracerPid(lines: Sequence<String>): Int =
        lines.map { it.trimStart() }
            .firstOrNull { it.startsWith("TracerPid:") }
            ?.removePrefix("TracerPid:")
            ?.trim()
            ?.toIntOrNull()
            ?: 0
}
