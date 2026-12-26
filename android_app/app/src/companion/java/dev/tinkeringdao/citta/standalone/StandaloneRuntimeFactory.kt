package dev.tinkeringdao.citta.standalone

import android.content.Context

/**
 * Companion flavor stub: keeps `citta-<tag>.apk` pure Kotlin (~2.2 MB) with zero native `.so`
 * libraries. Install the `standalone-arm64` APK for on-device sherpa-onnx ASR and llama.cpp LLM.
 */
object StandaloneRuntimeFactory {
    const val nativeEnginesAvailable: Boolean = false

    fun createAsrEngine(
        context: Context,
        modelManager: OnDeviceModelManager,
        getSelectedAsrId: () -> String,
    ): OnDeviceAsrEngine? = null

    fun createLlmEngine(
        context: Context,
        modelManager: OnDeviceModelManager,
        getSelectedLlmId: () -> String,
    ): OnDeviceLlmEngine? = null
}
